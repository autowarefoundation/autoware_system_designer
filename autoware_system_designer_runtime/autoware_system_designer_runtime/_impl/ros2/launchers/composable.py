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

"""Composable-node launcher: spec, actor, and parameter helpers.

A ContainerLoader follows the runs of a container and has a ComposableNodeActor load each component
into every run: Blocked → Loading → Loaded|Failed, then Unloaded when the run ends.

Parameter helpers convert YAML param files into rcl_interfaces/Parameter
messages for the LoadNode service (composition_interfaces has no params_file
field, so files must be read and flattened here).
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Optional, Sequence

import yaml

from ...core import events as ev
from ...core.aio import cancel_and_wait, first_completed
from ...core.config import ActorConfig
from ...core.regular_actor import ProcessRuns
from ...core.state import (
    BlockReason,
    ComposableBlocked,
    ComposableFailed,
    ComposableLoaded,
    ComposableLoading,
    ComposableUnloaded,
)
from ..common.namespace import join_fqn, parent_namespace, unique_node_name
from ..common.params import ParameterLayer, matching_sections, parameter_layers, remap_pairs, walk_parameters
from .container import RosWorkerCrashed

if TYPE_CHECKING:
    from .container import RosWorker

logger = logging.getLogger(__name__)

# ---- Parameter helpers (LoadNode service uses inline params only) -----------


def flatten_for_fqn(yaml_paths: Iterable[str], node_fqn: str) -> "dict[str, Any]":
    """Read YAMLs, merge params that match *node_fqn* from ``/**`` → wildcard → exact."""
    merged: "dict[str, Any]" = {}
    for path in yaml_paths:
        try:
            with open(path) as f:
                doc = yaml.safe_load(f)
        except FileNotFoundError:
            logger.warning("param file not found: %s", path)
            continue
        except yaml.YAMLError as e:
            logger.warning("param file %s parse error: %s", path, e)
            continue

        if not isinstance(doc, Mapping):
            continue

        for key in matching_sections(node_fqn, doc.keys()):
            section = doc.get(key, {})
            if not isinstance(section, Mapping):
                continue
            ros_params = section.get("ros__parameters", {})
            if not isinstance(ros_params, Mapping):
                continue
            for k, v in walk_parameters(ros_params):
                merged[k] = v
    return merged


def to_parameter_msgs(values: "Mapping[str, Any]") -> "list":
    """Convert flat dict to ``rcl_interfaces/Parameter[]``; ROS imports deferred for testability."""
    from rcl_interfaces.msg import Parameter, ParameterType, ParameterValue

    out = []
    for name, value in values.items():
        param = Parameter()
        param.name = name
        param.value = _to_parameter_value(value, ParameterValue, ParameterType)
        out.append(param)
    return out


def _to_parameter_value(value, ParameterValue, ParameterType):
    pv = ParameterValue()
    if value is None:
        pv.type = ParameterType.PARAMETER_NOT_SET
        return pv
    if isinstance(value, bool):
        pv.type = ParameterType.PARAMETER_BOOL
        pv.bool_value = bool(value)
        return pv
    if isinstance(value, int):
        pv.type = ParameterType.PARAMETER_INTEGER
        pv.integer_value = int(value)
        return pv
    if isinstance(value, float):
        pv.type = ParameterType.PARAMETER_DOUBLE
        pv.double_value = float(value)
        return pv
    if isinstance(value, str):
        pv.type = ParameterType.PARAMETER_STRING
        pv.string_value = value
        return pv
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return _seq_to_param_value(list(value), pv, ParameterType)
    pv.type = ParameterType.PARAMETER_STRING
    pv.string_value = str(value)
    return pv


def _seq_to_param_value(items: list, pv, ParameterType):
    if not items:
        pv.type = ParameterType.PARAMETER_STRING_ARRAY
        pv.string_array_value = []
        return pv

    if all(isinstance(x, bool) for x in items):
        pv.type = ParameterType.PARAMETER_BOOL_ARRAY
        pv.bool_array_value = [bool(x) for x in items]
    elif all(isinstance(x, int) and not isinstance(x, bool) for x in items):
        pv.type = ParameterType.PARAMETER_INTEGER_ARRAY
        pv.integer_array_value = [int(x) for x in items]
    elif all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in items):
        pv.type = ParameterType.PARAMETER_DOUBLE_ARRAY
        pv.double_array_value = [float(x) for x in items]
    elif all(isinstance(x, str) for x in items):
        pv.type = ParameterType.PARAMETER_STRING_ARRAY
        pv.string_array_value = list(items)
    else:
        pv.type = ParameterType.PARAMETER_STRING_ARRAY
        pv.string_array_value = [str(x) for x in items]
    return pv


# ---- Spec dataclass ---------------------------------------------------------


@dataclass
class ComposableSpec:
    """Static description of a composable node load request."""

    name: str  # unique identifier (use FQN: namespace + "/" + node_name)
    package: str
    plugin: str
    node_name: str
    namespace: str
    target_container_fqn: str
    remap_rules: Sequence[tuple[str, str]] = field(default_factory=list)
    parameters: Sequence[ParameterLayer] = field(default_factory=list)  # lowest priority first
    extra_arguments: Mapping[str, Any] = field(default_factory=dict)
    log_level: Optional[int] = None


def composable_spec(spec: Mapping, extra_param_files: Optional[list[str]] = None) -> ComposableSpec:
    launcher = spec["launcher"]
    extra = {"use_intra_process_comms": True} if launcher.get("use_intra_process_comms") else {}
    ns = parent_namespace(spec.get("namespace"), spec.get("name"))
    return ComposableSpec(
        name=unique_node_name(spec),
        package=launcher["package"],
        plugin=launcher["plugin"],
        node_name=spec["name"],
        namespace=ns,
        target_container_fqn=launcher.get("container_target", ""),
        remap_rules=remap_pairs(launcher.get("ports", [])),
        parameters=parameter_layers(spec, extra_param_files or []),
        extra_arguments=extra,
    )


def container_component_spec(component: Mapping, container_target_fqn: str) -> ComposableSpec:
    """Component a container loads before its members, in the container namespace."""
    container_ns = container_target_fqn.rpartition("/")[0]
    return ComposableSpec(
        name=f"{container_ns}/{component['name']}",
        package=component["package"],
        plugin=component["plugin"],
        node_name=component["name"],
        namespace=container_ns or "/",
        target_container_fqn=container_target_fqn,
    )


# ---- Actor ------------------------------------------------------------------


class ComposableNodeActor:
    """Loads one composable node into a run of its container; with respawn enabled a failed load is
    tried again as long as the run lasts."""

    def __init__(
        self,
        spec: ComposableSpec,
        *,
        ros_worker: "RosWorker",
        config: ActorConfig,
        state_tx: asyncio.Queue,
        load_call_warn_s: float = 30.0,
    ) -> None:
        self._spec = spec
        self._ros_worker = ros_worker
        self._config = config
        self._state_tx = state_tx
        self._load_call_warn_s = load_call_warn_s
        self._state: Any = ComposableBlocked(reason=BlockReason.NOT_STARTED)

    @property
    def name(self) -> str:
        return self._spec.name

    @property
    def state(self):
        return self._state

    async def begin(self) -> None:
        """The container runs; the load follows once it answers."""
        self._state = ComposableLoading(started_at=time.monotonic())
        await self._emit(ev.LoadStarted(name=self.name))

    async def load(self) -> None:
        for attempt in itertools.count(1):
            try:
                unique_id = await self._load()
            except Exception as e:  # noqa: BLE001
                delay = self._retry_delay(attempt, e)
                await self.fail(e, attempt=attempt, delay=delay)
                if delay is None:
                    return
                await asyncio.sleep(delay)
                continue
            self._state = ComposableLoaded(unique_id=unique_id)
            await self._emit(
                ev.LoadSucceeded(
                    name=self.name,
                    full_node_name=join_fqn(self._spec.namespace, self._spec.node_name),
                    unique_id=unique_id,
                )
            )
            return

    async def fail(self, exc: Exception, *, attempt: int = 1, delay: Optional[float] = None) -> None:
        error = f"{type(exc).__name__}: {exc}"
        self._state = ComposableFailed(error=error)
        await self._emit(ev.LoadFailed(name=self.name, error=error, attempt=attempt, delay=delay))

    async def unload(self) -> None:
        """The container run ended, and the node with it."""
        self._state = ComposableUnloaded()
        await self._emit(ev.Unloaded(name=self.name))

    async def end(self) -> None:
        self._state = ComposableBlocked(reason=BlockReason.SHUTDOWN)
        await self._emit(ev.Terminated(name=self.name))

    def _retry_delay(self, attempt: int, exc: Exception) -> Optional[float]:
        """Seconds until the next attempt; None once the load is given up."""
        max_retries = self._config.max_respawn_attempts
        if not self._config.respawn_enabled or isinstance(exc, RosWorkerCrashed):
            return None
        if max_retries is not None and attempt > max_retries:
            return None
        return self._config.load_retry_delay

    async def _load(self) -> int:
        target_fqn = join_fqn(self._spec.namespace, self._spec.node_name)
        flat: "dict[str, Any]" = {}
        for layer in self._spec.parameters:
            flat.update(flatten_for_fqn([layer], target_fqn) if isinstance(layer, str) else layer)

        param_msgs = to_parameter_msgs(flat) if flat else []
        extra_msgs = to_parameter_msgs(self._spec.extra_arguments) if self._spec.extra_arguments else []
        remap_strs = [f"{src}:={dst}" for src, dst in self._spec.remap_rules]

        unique_id = await self._ros_worker.load_node(
            container_fqn=self._spec.target_container_fqn,
            package=self._spec.package,
            plugin=self._spec.plugin,
            node_name=self._spec.node_name,
            node_namespace=self._spec.namespace,
            remap_rules=remap_strs,
            parameters=param_msgs,
            extra_arguments=extra_msgs,
            log_level=self._spec.log_level or 0,
            load_call_warn_s=self._load_call_warn_s,
        )
        return unique_id

    async def _emit(self, event) -> None:
        await ev.emit_event(self._state_tx, self.name, event)


class ContainerLoader:
    """Loads the components of one container into each of its runs, until shutdown."""

    def __init__(
        self,
        container_fqn: str,
        specs: Sequence[ComposableSpec],
        *,
        runs: ProcessRuns,
        ros_worker: "RosWorker",
        config: ActorConfig,
        state_tx: asyncio.Queue,
        shutdown: asyncio.Event,
    ) -> None:
        self._container_fqn = container_fqn
        self._components = [
            ComposableNodeActor(spec, ros_worker=ros_worker, config=config, state_tx=state_tx) for spec in specs
        ]
        self._runs = runs
        self._ros_worker = ros_worker
        self._shutdown = shutdown

    async def run(self) -> None:
        follow = asyncio.ensure_future(self._follow_runs())
        shutdown = asyncio.ensure_future(self._shutdown.wait())
        try:
            done = await first_completed(follow, shutdown)
            await cancel_and_wait(follow)
            if follow in done:
                follow.result()
        finally:
            for component in self._components:
                await component.end()

    async def _follow_runs(self) -> None:
        while True:
            run = await self._runs.current()
            loads = asyncio.ensure_future(self._load_all())
            try:
                await run.ended.wait()
            finally:
                await cancel_and_wait(loads)
            if self._shutdown.is_set():
                return
            for component in self._components:
                await component.unload()

    async def _load_all(self) -> None:
        for component in self._components:
            await component.begin()
        try:
            await self._ros_worker.wait_for_container(self._container_fqn)
        except Exception as e:  # noqa: BLE001
            for component in self._components:
                await component.fail(e)
            return
        await asyncio.gather(*(component.load() for component in self._components))
