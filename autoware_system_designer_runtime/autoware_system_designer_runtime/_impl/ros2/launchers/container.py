# Copyright 2026 TIER IV, inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Command-line builder and ROS worker for node_container launch type.

RosWorker owns the rclpy node and serves LoadNode requests on a dedicated
thread. rclpy runs on a dedicated thread; ``load_node()`` bridges to asyncio.
This is the only module that imports ``rclpy`` / ``composition_interfaces``.
"""

from __future__ import annotations

import asyncio
import logging
import queue
import re
import threading
from typing import Callable, Iterable, Mapping, Optional

from ...core.aio import resolve
from ..common.params import _ros_args, build_cmd

logger = logging.getLogger(__name__)

# Poll period of the LoadNode service and response waits; bounds how late a shutdown is noticed.
WAIT_POLL_S = 1.0
# Longest interval between the requests that probe a container for an answer.
PROBE_INTERVAL_MAX_S = 5.0
# Starts of the LoadNode errors of rclcpp_components that every further attempt would meet again.
MISSING_COMPONENT_ERRORS = (
    "Could not find requested resource in ament index",
    "Invalid resource entry",
    "Failed to load library",
    "Failed to find class with the requested plugin name",
)


def container_cmdline(spec: Mapping) -> list[str]:
    launcher = spec["launcher"]
    cmd = build_cmd(launcher)
    cmd += _ros_args(
        name=spec["name"],
        namespace=spec["namespace"],
        parameter_files=[],
        remaps=[],
    )
    return cmd


class RosWorkerCrashed(RuntimeError):
    """The rclpy thread is gone for the rest of the process."""


class ComponentMissing(RuntimeError):
    """The package or the plugin of a component is not installed."""


class RosWorker:
    """Owns the rclpy node and serves LoadNode requests on a dedicated thread."""

    NODE_NAME = "autoware_system_designer_launcher"

    def __init__(self, ecu: Optional[str] = None) -> None:
        # One launcher process runs per compute unit; the unit suffix keeps their node names distinct.
        self._node_name = self.NODE_NAME if not ecu else f"{self.NODE_NAME}_{re.sub(r'[^A-Za-z0-9_]', '_', ecu)}"
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._crashed = threading.Event()
        self._node = None  # rclpy.node.Node
        self._executor = None  # rclpy.executors.Executor
        self._clients: "dict[str, object]" = {}
        self._clients_lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._init_error: Optional[Exception] = None
        # Callables run on the rclpy thread between spins; entity creation happens there.
        self._jobs: "queue.Queue[tuple[Callable[[], object], asyncio.Future]]" = queue.Queue()
        self._probes: list = []

    @property
    def node(self):
        """The rclpy node; entities on it are created on the ros thread."""
        return self._node

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        if self._thread is not None:
            return
        loop = asyncio.get_running_loop()
        self._loop = loop
        self._thread = threading.Thread(target=self._run, name="ros-worker", daemon=True)
        self._thread.start()
        ok = await loop.run_in_executor(None, self._ready.wait, 10.0)
        if not ok:
            raise RuntimeError("rclpy worker failed to initialize within 10s")
        if self._init_error is not None:
            raise RuntimeError(f"rclpy worker failed to start: {self._init_error}") from self._init_error

    async def stop(self) -> None:
        if self._thread is None:
            return
        self._stop.set()
        if self._executor is not None:
            try:
                self._executor.wake()
            except Exception:  # noqa: BLE001
                pass
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._thread.join, 5.0)
        self._thread = None

    def _run(self) -> None:
        try:
            import rclpy
            from rclpy.signals import SignalHandlerOptions
        except ImportError as e:
            logger.error("rclpy not available: %s", e)
            self._init_error = RuntimeError(f"rclpy not available: {e}")
            self._ready.set()
            return

        try:
            if not rclpy.ok():
                # The coordinator owns SIGINT/SIGTERM; the context lives until the worker stops.
                rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
            self._node = rclpy.create_node(self._node_name)
            self._executor = make_executor()
            self._executor.add_node(self._node)
            self._ready.set()

            while not self._stop.is_set():
                self._run_jobs()
                try:
                    self._executor.spin_once(timeout_sec=0.1)
                except Exception:  # noqa: BLE001
                    # A failing callback costs only its own message; a lost context still ends the worker.
                    if not rclpy.ok():
                        raise
                    logger.exception("ros worker callback failed")
        except Exception as exc:  # noqa: BLE001
            logger.exception("ros worker crashed")
            self._init_error = exc
            self._ready.set()
        finally:
            try:
                if self._node is not None:
                    self._node.destroy_node()
                if rclpy.ok():
                    rclpy.shutdown()
            except Exception:  # noqa: BLE001
                pass
            if not self._stop.is_set():
                logger.error("ros worker exited unexpectedly")
                self._crashed.set()

    def _run_jobs(self) -> None:
        while True:
            try:
                fn, future = self._jobs.get_nowait()
            except queue.Empty:
                return
            try:
                result = fn()
            except Exception as exc:  # noqa: BLE001
                self._loop.call_soon_threadsafe(resolve, future, None, exc)
            else:
                self._loop.call_soon_threadsafe(resolve, future, result, None)

    async def run_on_ros_thread(self, fn: Callable[[], object], timeout: float = 10.0):
        """Run *fn* on the rclpy thread and return its result."""
        if self._thread is None or self._loop is None:
            raise RuntimeError("ros worker not running")
        if self._crashed.is_set():
            raise RuntimeError("ros worker has crashed")
        future: asyncio.Future = self._loop.create_future()
        self._jobs.put((fn, future))
        try:
            self._executor.wake()
        except Exception:  # noqa: BLE001
            pass
        return await asyncio.wait_for(future, timeout=timeout)

    # ------------------------------------------------------------------
    # Probe subscriptions (system measurement)
    # ------------------------------------------------------------------

    async def add_probe(self, topic: str, msg_type: str) -> None:
        """Subscribe best-effort/volatile to *topic*; messages are dropped unread."""

        def _create() -> None:
            from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
            from rosidl_runtime_py.utilities import get_message

            qos = QoSProfile(
                depth=1,
                reliability=ReliabilityPolicy.BEST_EFFORT,
                durability=DurabilityPolicy.VOLATILE,
            )
            sub = self._node.create_subscription(get_message(msg_type), topic, _discard, qos, raw=True)
            self._probes.append(sub)

        await self.run_on_ros_thread(_create)

    async def remove_probes(self) -> int:
        def _destroy() -> int:
            count = 0
            for sub in self._probes:
                try:
                    self._node.destroy_subscription(sub)
                    count += 1
                except Exception:  # noqa: BLE001
                    pass
            self._probes.clear()
            return count

        return await self.run_on_ros_thread(_destroy)

    # ------------------------------------------------------------------
    # LoadNode dispatch
    # ------------------------------------------------------------------

    async def wait_for_container(self, container_fqn: str, *, warn_s: float = 30.0) -> None:
        """Return once the container answers a call.

        The services of a dead container stay discovered until its participant expires, and a request
        sent to them is lost; only an answer tells that LoadNode requests reach a live container.
        Requests are repeated at growing intervals and the answer of any of them counts, however late.
        The wait is unbounded: past *warn_s* it logs once and goes on.
        """
        from composition_interfaces.srv import ListNodes

        # The container and this node discover each other's services in creation order, load_node first:
        # an answer of list_nodes covers load_node.
        self._load_client(container_fqn)
        client = self._list_client(container_fqn)
        loop = asyncio.get_running_loop()
        started = next_request = loop.time()
        interval = WAIT_POLL_S
        warned = False
        requests: "dict[asyncio.Future, object]" = {}
        try:
            while True:
                self._check_alive("waiting for a container")
                if loop.time() >= next_request and await loop.run_in_executor(
                    None, client.wait_for_service, WAIT_POLL_S
                ):
                    rcl_future, answer = self._call(client, ListNodes.Request())
                    requests[answer] = rcl_future
                    next_request = loop.time() + interval
                    interval = min(2 * interval, PROBE_INTERVAL_MAX_S)
                if requests:
                    done, _ = await asyncio.wait(requests, timeout=WAIT_POLL_S, return_when=asyncio.FIRST_COMPLETED)
                    if done:
                        done.pop().result()
                        return
                if not warned and loop.time() - started >= warn_s:
                    warned = True
                    logger.warning("container %s does not answer after %gs; still waiting", container_fqn, warn_s)
        finally:
            for rcl_future in requests.values():
                rcl_future.cancel()

    async def load_node(
        self,
        *,
        container_fqn: str,
        package: str,
        plugin: str,
        node_name: str,
        node_namespace: str,
        remap_rules: Iterable[str],
        parameters: list,
        extra_arguments: list,
        log_level: int = 0,
        load_call_warn_s: float = 30.0,
    ) -> int:
        """Load a component into a container that answers (see :meth:`wait_for_container`).

        The container is asked for its nodes while the answer is missing. A component it lists counts as
        loaded. The request counts as lost, and the load fails, when two listings lack the component, the
        second one requested after the first was answered.
        """
        self._check_alive("loading a component")
        from composition_interfaces.srv import ListNodes, LoadNode

        req = LoadNode.Request()
        req.package_name = package
        req.plugin_name = plugin
        req.node_name = node_name
        req.node_namespace = node_namespace
        req.log_level = log_level
        req.remap_rules = list(remap_rules)
        req.parameters = parameters
        req.extra_arguments = extra_arguments

        full_node_name = f"{node_namespace.rstrip('/')}/{node_name}"
        rcl_future, answer = self._call(self._load_client(container_fqn), req)
        calls = [rcl_future]
        listings: "dict[asyncio.Future, float]" = {}  # unanswered list_nodes requests and their send times
        unlisted_at: Optional[float] = None  # first listing without the component

        # Unbounded while the container answers nothing, as in launch_ros: past the warn threshold it logs
        # once and keeps waiting until cancellation (shutdown, end of the container) or a crashed ros worker.
        loop = asyncio.get_running_loop()
        started = loop.time()
        next_listing = started + PROBE_INTERVAL_MAX_S
        warned = False
        try:
            while True:
                done, _ = await asyncio.wait(
                    {answer, *listings}, timeout=WAIT_POLL_S, return_when=asyncio.FIRST_COMPLETED
                )
                if answer.done():
                    break
                self._check_alive("waiting for a LoadNode response")
                for listing in done:
                    sent_at = listings.pop(listing)
                    loaded = listing.result()
                    if full_node_name in loaded.full_node_names:
                        logger.warning("LoadNode answer for %s lost; %s lists it", full_node_name, container_fqn)
                        return int(loaded.unique_ids[list(loaded.full_node_names).index(full_node_name)])
                    if unlisted_at is None:
                        unlisted_at = loop.time()
                    elif sent_at > unlisted_at:
                        raise RuntimeError(f"LoadNode request lost: {container_fqn} answers without {full_node_name}")
                if loop.time() >= next_listing:
                    rcl_future, listing = self._call(self._list_client(container_fqn), ListNodes.Request())
                    calls.append(rcl_future)
                    listings[listing] = loop.time()
                    next_listing = loop.time() + PROBE_INTERVAL_MAX_S
                if not warned and loop.time() - started >= load_call_warn_s:
                    warned = True
                    logger.warning(
                        "LoadNode call for %s into %s not answered after %gs; still waiting",
                        full_node_name,
                        container_fqn,
                        load_call_warn_s,
                    )
        finally:
            for call in calls:
                call.cancel()
        response = answer.result()

        if not response.success:
            message = response.error_message or "(no error message)"
            missing = message.startswith(MISSING_COMPONENT_ERRORS)
            raise (ComponentMissing if missing else RuntimeError)(f"LoadNode rejected: {message}")

        return int(response.unique_id)

    def _check_alive(self, doing: str) -> None:
        if self._crashed.is_set():
            raise RosWorkerCrashed(f"ros worker crashed while {doing}")

    @staticmethod
    def _call(client, request) -> "tuple[object, asyncio.Future]":
        """The rclpy future of a service call and the asyncio future of its response."""
        loop = asyncio.get_running_loop()
        answer: "asyncio.Future" = loop.create_future()

        def _on_done(f) -> None:
            try:
                result = f.result()
            except Exception as e:  # noqa: BLE001
                loop.call_soon_threadsafe(resolve, answer, None, e)
                return
            loop.call_soon_threadsafe(resolve, answer, result, None)

        rcl_future = client.call_async(request)
        rcl_future.add_done_callback(_on_done)
        return rcl_future, answer

    def _load_client(self, container_fqn: str):
        from composition_interfaces.srv import LoadNode

        return self._client_for(LoadNode, f"{container_fqn.rstrip('/')}/_container/load_node")

    def _list_client(self, container_fqn: str):
        from composition_interfaces.srv import ListNodes

        return self._client_for(ListNodes, f"{container_fqn.rstrip('/')}/_container/list_nodes")

    def _client_for(self, srv_type, service_name: str):
        with self._clients_lock:
            client = self._clients.get(service_name)
            if client is None:
                if self._node is None:
                    raise RuntimeError("ros worker not running")
                client = self._node.create_client(srv_type, service_name)
                self._clients[service_name] = client
            return client


def takes_message_info(callback: Callable) -> bool:
    """Whether rclpy (Iron and later) calls *callback* with the message and its message info."""
    import inspect

    signature = inspect.signature(callback)
    try:
        signature.bind(object())
        return False
    except TypeError:
        pass
    try:
        signature.bind(object(), object())
        return True
    except TypeError:
        return False


def make_executor(context=None):
    """Single-threaded executor that passes message info to two-argument subscription callbacks.

    rclpy does so from Iron on; on Humble the message info that rcl returns with each take reaches
    such callbacks through this executor.
    """
    from rclpy.executors import SingleThreadedExecutor, await_or_execute
    from rclpy.subscription import Subscription

    if hasattr(Subscription, "CallbackType"):
        return SingleThreadedExecutor(context=context)

    class _MessageInfoExecutor(SingleThreadedExecutor):
        def _take_subscription(self, sub):
            with sub.handle:
                return sub.handle.take_message(sub.msg_type, sub.raw)

        async def _execute_subscription(self, sub, taken):
            if taken is None:
                return
            msg, info = taken
            if takes_message_info(sub.callback):
                await await_or_execute(sub.callback, msg, info)
            else:
                await await_or_execute(sub.callback, msg)

    return _MessageInfoExecutor(context=context)


def _discard(_msg) -> None:
    return None
