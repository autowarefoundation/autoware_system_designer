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

"""Launch of a compute unit as a supervised runtime process, driven over its control socket.

A session is ``starting`` until the channel connects, ``running`` while it is, ``stopping`` once
the runtime closed the channel for a requested shutdown, and ``exited`` when the job has ended.

A launch is a job running ``autoware-system-designer-launch --control <socket>``, one job key per
compute unit. The daemon connects to the socket once the runtime serves it, keeps the runtime's
member records, forwards its ``member``, ``member.log`` and ``member.activity`` events to the event
stream and relays the
``launch.*`` and ``measure.*`` methods as requests over the socket. A ``launch`` event carries the
session view (without members) whenever its job, connection or runtime state changes.

Every member record the daemon keeps or forwards carries the runtime's ``restarts``, the times the
member was started again within the launch, and ``respawns``, the respawns among them.

Member output flows only for followed members: ``launch.follow`` asks the runtime to tail one
member and answers with the current tail of its files, ``launch.unfollow`` releases it. The daemon
is one runtime client, so follows are shared by every event stream and released together once the
last stream closes. Once the channel is gone, a follow answers the tails read from the runtime's log
directory, with no lines to come.

Topic rates and resource use flow only while followed: ``monitor.follow`` and ``resources.follow``
ask the runtime for a ``monitor`` or ``resources`` event per interval, forwarded as the topic of the
same name, and ``monitor.unfollow`` and ``resources.unfollow`` release them. A feed of a unit is
followed while any caller, told apart by its ``client`` name, follows it; all are released together
once the last event stream closes.

The tracer's size sampling and stamp ages load the nodes, so they are off unless asked for:
``monitor.options`` switches them for a caller while it wants them, and a system measurement holds them
on while it runs. The daemon asks the runtime for
the union of its callers' wants, and drops them all with the last event stream; the session's
``control.tracer_options`` holds the state the runtime reports.

The session's ``control.measure`` is the runtime's measurement: its state, status line and window
times, from ``hello`` and each ``measure`` event. A window closed by the shutdown is analyzed in a
process of its own that outlives the launch; once the job has exited, the daemon reads that
process's status file until the analysis is done or failed.

A launcher writes its output to ``launcher.log`` in its run directory and does not depend on the
daemon: it outlives a daemon that ends without stopping it. Its control socket and a record of the
launch beside it are named by the daemon's key (its port and network namespace, see daemon_key) and the
compute unit, so a daemon started again on the same port in the same network namespace finds them: it adopts each launch whose launcher still runs and stops the
members left by each whose launcher has ended. Whenever a launcher ends, the members it leaves running
are stopped, and a daemon that stops stops its launches.

RViz is a job of its own (``rviz2``, one per daemon) in the same launch environment.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import os
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping, Optional, Sequence

from autoware_system_designer_runtime.communication_domain import domain_id_variable
from autoware_system_designer_runtime.control_protocol import DEFAULT_POLICY
from autoware_system_designer_runtime.records import RECORD_DIR_ENV
from autoware_system_designer_runtime.run_log import member_dir_name, member_pids, new_run_dir, read_run_exit

from ..exports import SystemExport
from . import api, jobs
from .events import EventHub
from .runs import RunArchive, member_tails
from .storage import Storage, settings_file
from .tasks import TaskSet

logger = logging.getLogger(__name__)

TOPIC_MEMBER = "member"
TOPIC_MEMBER_LOG = "member.log"
TOPIC_MEMBER_ACTIVITY = "member.activity"
TOPIC_MONITOR = "monitor"
TOPIC_RESOURCES = "resources"
# Feeds a caller follows per unit; each is also its SSE topic and its flag in the runtime's hello.
FEEDS = (TOPIC_MONITOR, TOPIC_RESOURCES)
TOPIC_LAUNCH = "launch"

LAUNCH_JOB_KIND = "launch"
LAUNCHER = "autoware-system-designer-launch"
RUNTIME_PACKAGE = "autoware_system_designer_runtime"
RVIZ_JOB_KIND = "rviz"
RVIZ = "rviz2"
# Default RViz configuration, looked up under the launch environment's ament prefixes.
RVIZ_CONFIG_SHARE = Path("share/autoware_launch/rviz/autoware.rviz")

SESSION_STARTING = "starting"
SESSION_RUNNING = "running"
SESSION_STOPPING = "stopping"
SESSION_EXITED = "exited"

CONNECT_POLL_S = 0.2
ANALYSIS_POLL_S = 1.0
# Time an analysis process has to report its pid in the status file.
ANALYSIS_START_S = 30.0
# Measurement states an analysis ends in.
ANALYSIS_ENDED = ("done", "failed")
REQUEST_TIMEOUT_S = 30.0
# Longest ``monitor.sample`` interval: its answer comes after the interval, within the request timeout.
MONITOR_SAMPLE_MAX_S = 20.0
# Longest line read from a runtime; a ``monitor`` snapshot of a large unit is hundreds of KB.
MAX_LINE = 8 << 20
# A launch id is a launcher argument and a grouping key of runs.
LAUNCH_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
SOCKET_DIR = "asd-studio"
# Output of a launcher, in its run directory.
LAUNCHER_LOG = "launcher.log"
# Record of a launch, beside its control socket.
RECORD_SUFFIX = ".launch.json"
# Time the launches have to stop when the daemon stops: the job cancel escalation and a margin.
LAUNCH_STOP_S = jobs.CANCEL_TERM_AFTER_S + jobs.CANCEL_KILL_AFTER_S + 5.0
# Time the members left by an ended launcher have to stop before they are killed.
MEMBER_STOP_S = 5.0
MEMBER_POLL_S = 0.1
_ARG_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class LaunchEnvError(Exception):
    pass


def capture_env(script: Optional[Path]) -> dict[str, str]:
    """Environment launch jobs run in: this process's, with ``script`` sourced over it when given."""
    if script is None:
        return dict(os.environ)
    result = subprocess.run(
        ["bash", "-c", 'source "$1" >/dev/null && env -0', "env", str(script)],
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise LaunchEnvError(f"cannot source {script}: {detail or f'exit {result.returncode}'}")
    env: dict[str, str] = {}
    for entry in result.stdout.split(b"\0"):
        key, sep, value = entry.partition(b"=")
        if sep:
            env[key.decode("utf-8", "replace")] = value.decode("utf-8", "replace")
    return env


def find_launcher(install_root: Path, env: Mapping[str, str]) -> Optional[Path]:
    """The runtime launcher: on the launch environment's PATH, else under the install tree's ``bin/``."""
    found = shutil.which(LAUNCHER, path=env.get("PATH"))
    if found:
        return Path(found)
    for candidate in (install_root / RUNTIME_PACKAGE / "bin" / LAUNCHER, install_root / "bin" / LAUNCHER):
        if os.access(candidate, os.X_OK):
            return candidate
    return None


def find_rviz_config(env: Mapping[str, str]) -> Optional[Path]:
    """The Autoware RViz configuration of the first ament prefix that ships one."""
    for prefix in filter(None, env.get("AMENT_PREFIX_PATH", "").split(os.pathsep)):
        candidate = Path(prefix) / RVIZ_CONFIG_SHARE
        if candidate.is_file():
            return candidate
    return None


def daemon_key(port: int) -> str:
    """Key of the daemon on ``port``: the port and this network namespace, within which no other daemon holds
    the port, so daemons sharing the socket directory from other namespaces keep their launches apart."""
    try:
        return f"{port}-{os.stat('/proc/self/ns/net').st_ino:x}"
    except OSError:
        return str(port)


def socket_dir() -> Path:
    """Private directory of the control sockets; short, since socket paths are capped near 108 bytes."""
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
    path = base / f"{SOCKET_DIR}-{os.getuid()}"
    path.mkdir(mode=0o700, exist_ok=True)
    return path


class ControlClient:
    """One connection to a runtime control socket: events to ``on_event``, requests answered by id."""

    def __init__(self, path: Path, on_event: Callable[[dict[str, Any]], None]) -> None:
        self._path = path
        self._on_event = on_event
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._pending: dict[int, asyncio.Future] = {}
        self._ids = itertools.count(1)

    async def connect(self) -> None:
        self._reader, self._writer = await asyncio.open_unix_connection(str(self._path), limit=MAX_LINE)

    async def run(self) -> None:
        """Reads until the runtime closes the socket; every request still pending then fails."""
        assert self._reader is not None
        try:
            while True:
                try:
                    line = await self._reader.readline()
                except (asyncio.LimitOverrunError, ValueError):
                    logger.warning("control line over %d bytes from %s; connection dropped", MAX_LINE, self._path)
                    return
                if not line:
                    return
                self._receive(line)
        finally:
            self.close()

    def _receive(self, line: bytes) -> None:
        try:
            obj = json.loads(line)
        except ValueError:
            logger.warning("control message is not JSON: %r", line[:80])
            return
        if not isinstance(obj, dict):
            return
        if "event" in obj:
            self._on_event(obj)
            return
        future = self._pending.pop(obj.get("id"), None)
        if future is not None and not future.done():
            future.set_result(obj)

    async def call(self, method: str, params: dict[str, Any]) -> Any:
        if self._writer is None or self._writer.is_closing():
            raise api.ApiError(api.UNAVAILABLE, "control channel is closed")
        request_id = next(self._ids)
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        payload = json.dumps({"id": request_id, "method": method, "params": params}, separators=(",", ":"))
        try:
            self._writer.write(payload.encode() + b"\n")
            await self._writer.drain()
            reply = await asyncio.wait_for(future, REQUEST_TIMEOUT_S)
        except asyncio.TimeoutError:
            self._pending.pop(request_id, None)
            raise api.ApiError(api.UNAVAILABLE, f"runtime did not answer {method} within {REQUEST_TIMEOUT_S:g}s")
        except (ConnectionError, asyncio.CancelledError):
            self._pending.pop(request_id, None)
            raise api.ApiError(api.UNAVAILABLE, "control channel closed while waiting for the runtime")
        return api.result_of(reply, "runtime error")

    def close(self) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(api.ApiError(api.UNAVAILABLE, "control channel closed"))
        self._pending.clear()
        if self._writer is not None and not self._writer.is_closing():
            self._writer.close()


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


class LaunchSession:
    """One launch of a compute unit: its job, the control connection and the runtime's member records."""

    def __init__(
        self,
        system: SystemExport,
        compute_unit: str,
        mode: str,
        deploy: Optional[str],
        socket: Path,
        launch_id: Optional[str] = None,
    ):
        self.system = system
        self.compute_unit = compute_unit
        self.mode = mode
        self.deploy = deploy
        # The launch the session's run belongs to, shared with the system's other units.
        self.launch_id = launch_id
        self.socket = socket
        self.job: Optional[jobs.Job] = None
        self.client: Optional[ControlClient] = None
        self.members: dict[str, dict[str, Any]] = {}
        self.follows: set[str] = set()
        # Callers following each feed of the unit; the runtime sends a feed while any caller follows it.
        self.feeds: dict[str, set[str]] = {feed: set() for feed in FEEDS}
        # Caller -> the tracer switches it wants on.
        self.tracer_wants: dict[str, set[str]] = {}
        self.control: dict[str, Any] = {
            "pid": None,
            "policy": None,
            "methods": [],
            "measure_armed": False,
            "monitor": False,
            "resources": False,
            "tracer_options": None,
            "measure": None,
        }
        self.log_dir: Optional[Path] = None
        # Run directory the daemon gave the launcher, and the launcher's start time in clock ticks.
        self.run_dir: Optional[Path] = None
        self.runner_started: Optional[int] = None
        # Stop of the members the ended launcher left.
        self.leftovers: Optional[asyncio.Task] = None
        self.launch_ready = False
        self.shutting_down = False
        self.started_at = time.time()
        self.updated_at = self.started_at

    @staticmethod
    def count(record: dict[str, Any]) -> dict[str, Any]:
        """``record`` with the runtime's ``restarts`` and ``respawns``, 0 where it reports none."""
        return {**record, "restarts": _count(record.get("restarts")), "respawns": _count(record.get("respawns"))}

    @property
    def active(self) -> bool:
        return self.job is not None and self.job.active

    @property
    def scope(self) -> dict[str, str]:
        """What an event of the session is keyed by."""
        return {"compute_unit": self.compute_unit, "system": self.system.id, "mode": self.mode}

    @property
    def state(self) -> str:
        if not self.active:
            return SESSION_EXITED
        if self.client is not None:
            return SESSION_RUNNING
        return SESSION_STOPPING if self.shutting_down else SESSION_STARTING

    def to_view(self, *, members: bool = False) -> dict[str, Any]:
        job = self.job
        view = {
            "compute_unit": self.compute_unit,
            "system": self.system.id,
            "mode": self.mode,
            "deploy": self.deploy,
            "launch": self.launch_id,
            "state": self.state,
            "job": None if job is None else job.id,
            "job_state": None if job is None else job.state,
            "exit_code": None if job is None else job.exit_code,
            "connected": self.client is not None,
            "control": dict(self.control),
            "log_dir": None if self.log_dir is None else str(self.log_dir),
            "launch_ready": self.launch_ready,
            "shutting_down": self.shutting_down,
            "member_count": len(self.members),
            "updated_at": self.updated_at,
        }
        if members:
            view["members"] = list(self.members.values())
        return view


class LaunchManager:
    """Launch sessions of this daemon: one running per compute unit, and one mode of a system at a time
    across its units. The last session of each mode of a system on a unit stays until that mode's next."""

    def __init__(
        self,
        hub: EventHub,
        runner: jobs.JobRunner,
        *,
        install_root: Path,
        cwd: Path,
        env: Optional[Mapping[str, str]] = None,
        env_script: Optional[Path] = None,
        launcher: Optional[Path] = None,
        rviz_config: Optional[Path] = None,
        storage: Optional[Storage] = None,
    ) -> None:
        self._hub = hub
        self._jobs = runner
        self._cwd = cwd
        self.env = dict(os.environ if env is None else env)
        self.env_script = env_script
        self.launcher = launcher or find_launcher(install_root, self.env)
        self.rviz_config = rviz_config or find_rviz_config(self.env)
        # (compute unit, system id, mode) -> the last session of that mode on the unit.
        self.sessions: dict[tuple[str, str, str], LaunchSession] = {}
        # Names the control sockets and launch records of this daemon; a later daemon of the same key adopts them.
        self.key: Optional[str] = None
        self._tasks = TaskSet()
        self.storage = storage or Storage(settings_path=settings_file())
        self.archive = RunArchive(lambda: self.storage.launch_logs, self._log_dirs)

    def info(self) -> dict[str, Any]:
        rviz = shutil.which(RVIZ, path=self.env.get("PATH"))
        return {
            "launcher": None if self.launcher is None else str(self.launcher),
            "env_script": None if self.env_script is None else str(self.env_script),
            "ros_distro": self.env.get("ROS_DISTRO"),
            "rviz": rviz,
            "rviz_config": None if self.rviz_config is None else str(self.rviz_config),
        }

    def running_units(self, system_id: str) -> set[str]:
        return {
            session.compute_unit
            for session in self.sessions.values()
            if session.active and session.system.id == system_id
        }

    def views(self, compute_unit: Optional[str] = None) -> list[dict[str, Any]]:
        sessions = list(self.sessions.values()) if compute_unit is None else self._of_unit(compute_unit)
        sessions.sort(key=lambda s: (s.compute_unit, s.started_at))
        return [session.to_view(members=True) for session in sessions]

    def _of_unit(self, compute_unit: str) -> list[LaunchSession]:
        sessions = [session for session in self.sessions.values() if session.compute_unit == compute_unit]
        if not sessions:
            raise api.ApiError(api.NOT_FOUND, f"no launch of compute unit {compute_unit!r}")
        return sessions

    def session(
        self, compute_unit: str, *, system_id: Optional[str] = None, mode: Optional[str] = None
    ) -> LaunchSession:
        """The unit's session of ``mode`` of a system; without both the running one, else the latest."""
        sessions = self._of_unit(compute_unit)
        if (system_id is None) != (mode is None):
            raise api.ApiError(api.INVALID_PARAMS, "a launch scope needs both system and mode, or neither")
        if system_id is not None:
            session = self.sessions.get((compute_unit, system_id, mode))
            if session is None:
                raise api.ApiError(api.NOT_FOUND, f"no launch of mode {mode!r} on compute unit {compute_unit!r}")
            return session
        return max(sessions, key=lambda s: (s.active, s.started_at))

    def active_session(self, compute_unit: str) -> LaunchSession:
        session = self.session(compute_unit)
        if not session.active:
            raise _exited(compute_unit)
        return session

    async def start(
        self,
        system: SystemExport,
        *,
        compute_unit: str,
        mode: str,
        deploy: Optional[str] = None,
        args: Optional[Mapping[str, str]] = None,
        policy: str = DEFAULT_POLICY,
        measure: bool = False,
        respawn: bool = True,
        launch_id: Optional[str] = None,
        debug_level: Optional[str] = None,
        agnocast: Optional[bool] = None,
        rclcpp_nodes: Sequence[str] = (),
    ) -> LaunchSession:
        if self.launcher is None:
            raise api.ApiError(api.UNAVAILABLE, f"{LAUNCHER} not found on the launch PATH or under the install tree")
        self._require_ros()
        for running in self.sessions.values():
            if running.active and running.compute_unit == compute_unit:
                raise api.ApiError(
                    api.CONFLICT, f"compute unit {compute_unit!r} is already launched (job {running.job.id})"
                )
        self.require_mode(system.id, mode)
        socket = self._socket(compute_unit)
        argv = [
            str(self.launcher),
            str(system.structure_path(mode)),
            "--compute-unit",
            compute_unit,
            "--control",
            str(socket),
            "--control-policy",
            policy,
        ]
        if deploy:
            argv += ["--deploy", deploy]
        if launch_id:
            argv += ["--launch-id", launch_id]
        for name, value in (args or {}).items():
            argv += ["--arg", f"{name}={value}"]
        if measure:
            argv.append("--measure")
        argv.append("--respawn" if respawn else "--no-respawn")
        if debug_level:
            argv += ["--debug-level", debug_level]
        if agnocast is not None:
            argv.append("--agnocast" if agnocast else "--no-agnocast")
        for path in rclcpp_nodes:
            argv += ["--rclcpp-node", path]
        try:
            run_dir = await asyncio.to_thread(new_run_dir, self.storage.launch_logs)
        except OSError as exc:
            raise api.ApiError(api.UNAVAILABLE, f"cannot create a run directory: {exc}") from exc
        argv += ["--log-dir", str(run_dir)]
        session = LaunchSession(system, compute_unit, mode, deploy, socket, launch_id)
        session.run_dir = run_dir
        _unlink(socket)
        params = {
            "system": system.id,
            "mode": mode,
            "compute_unit": compute_unit,
            "deploy": deploy,
            "launch": launch_id,
            "args": dict(args or {}),
            "policy": policy,
            "measure": measure,
            "respawn": respawn,
            "debug_level": debug_level,
            "agnocast": agnocast,
            "rclcpp_nodes": list(rclcpp_nodes),
        }
        session.job = await self._jobs.start(self._job_spec(session, argv, params))
        session.runner_started = process_start(session.job.pid)
        record = {
            "pid": session.job.pid,
            "started": session.runner_started,
            "argv": argv,
            "params": params,
            "run_dir": str(run_dir),
        }
        try:
            _write_json(_record_path(socket), record)
        except OSError as exc:
            logger.warning("no launch record of %s, so no later daemon adopts it: %s", compute_unit, exc)
        self._add(session)
        return session

    async def adopt(self, find_system: Callable[[str], Awaitable[SystemExport]]) -> list[LaunchSession]:
        """Takes over the launches the records of this daemon's key name whose launcher still runs; the
        members of the others' ended launchers are stopped."""
        adopted = []
        for path in sorted(socket_dir().glob(f"{self.key}-*{RECORD_SUFFIX}")):
            record = _launch_record(path)
            if record is None:
                logger.warning("launch record %s is unreadable; dropped", path)
                _unlink(path)
                continue
            pid, started, run_dir, params = record["pid"], record["started"], Path(record["run_dir"]), record["params"]
            unit = params["compute_unit"]
            if process_start(pid) != started:
                await stop_members(run_dir, started)
                _unlink(path)
                continue
            try:
                system = await find_system(params["system"])
            except api.ApiError as exc:
                logger.error("the launch of %s (pid %d) is of no exported system (%s); stopping it", unit, pid, exc)
                self._tasks.spawn(self._stop_unknown(pid, started, run_dir, path), failure="stop of a launch")
                continue
            if params["mode"] not in system.mode_keys():
                logger.error("the launch of %s (pid %d) is of no mode of %s; stopping it", unit, pid, system.id)
                self._tasks.spawn(self._stop_unknown(pid, started, run_dir, path), failure="stop of a launch")
                continue
            socket = path.with_name(path.name[: -len(RECORD_SUFFIX)] + ".sock")
            session = LaunchSession(system, unit, params["mode"], params.get("deploy"), socket, params.get("launch"))
            session.run_dir = run_dir
            session.runner_started = started
            spec = self._job_spec(session, record["argv"], params)
            session.job = self._jobs.adopt(spec, pid, read_exit=lambda run_dir=run_dir: read_run_exit(run_dir))
            self._add(session)
            logger.info("adopted the running launch of %s (pid %d)", unit, pid)
            adopted.append(session)
        return adopted

    def _job_spec(self, session: LaunchSession, argv: list[str], params: dict[str, Any]) -> jobs.JobSpec:
        assert session.run_dir is not None
        return jobs.JobSpec(
            key=f"{LAUNCH_JOB_KIND}:{session.compute_unit}",
            kind=LAUNCH_JOB_KIND,
            title=f"launch {session.system.name} {session.mode}/{session.compute_unit}",
            argv=argv,
            cwd=self._cwd,
            env={**self.env, RECORD_DIR_ENV: str(self.storage.records)},
            params=params,
            detail={"socket": str(session.socket)},
            on_exit=lambda job: self._on_exit(session),
            log_path=session.run_dir / LAUNCHER_LOG,
        )

    def _add(self, session: LaunchSession) -> None:
        self.sessions[(session.compute_unit, session.system.id, session.mode)] = session
        self._publish(session)
        self._tasks.spawn(self._attach(session))

    def _socket(self, compute_unit: str) -> Path:
        return socket_dir() / f"{self.key or os.getpid()}-{compute_unit}.sock"

    async def _stop_unknown(self, pid: int, started: int, run_dir: Path, record: Path) -> None:
        """Stops a launcher no session holds, then the members it leaves."""
        _signal_group(pid, signal.SIGINT)
        try:
            await asyncio.wait_for(jobs.process_exit(pid), LAUNCH_STOP_S)
        except asyncio.TimeoutError:
            _signal_group(pid, signal.SIGKILL)
        await stop_members(run_dir, started)
        _unlink(record)

    def launch_of(self, system_id: str, mode: str) -> Optional[str]:
        """The launch of this daemon's units running ``mode`` of the system; None while none runs it."""
        for running in self.sessions.values():
            if running.active and running.system.id == system_id and running.mode == mode and running.launch_id:
                return running.launch_id
        return None

    def require_mode(self, system_id: str, mode: str) -> None:
        """Refuses ``mode`` while a unit of this daemon runs another system or another mode of the system,
        or shuts ``mode`` down."""
        for running in self.sessions.values():
            if not running.active:
                continue
            if running.system.id != system_id:
                raise api.ApiError(api.CONFLICT, f"{running.system.id} runs on compute unit {running.compute_unit!r}")
            if running.mode != mode:
                raise api.ApiError(
                    api.CONFLICT,
                    f"{system_id} runs mode {running.mode!r} on compute unit {running.compute_unit!r}",
                )
            if running.shutting_down:
                raise api.ApiError(
                    api.CONFLICT,
                    f"{system_id} is shutting down mode {mode!r} on compute unit {running.compute_unit!r}",
                )

    def launched_domain_id(self) -> Optional[int]:
        """Domain identifier of the launched unit its system declares first, among the launched units having one."""
        launched = {
            (session.system.id, session.compute_unit): session for session in self.sessions.values() if session.active
        }
        for system in {session.system.id: session.system for session in launched.values()}.values():
            for unit in system.compute_units():
                if (system.id, unit["name"]) in launched and "domain_id" in unit:
                    return unit["domain_id"]
        return None

    async def start_rviz(self) -> jobs.Job:
        """RViz on the daemon's configuration as a job; one RViz per daemon (``conflict`` while it runs).

        It joins the communication domain of the launched units, else the launch environment's.
        """
        self._require_ros()
        rviz = shutil.which(RVIZ, path=self.env.get("PATH"))
        if rviz is None:
            raise api.ApiError(api.UNAVAILABLE, f"{RVIZ} not found on the launch PATH")
        argv = [rviz]
        if self.rviz_config is not None:
            argv += ["-d", str(self.rviz_config)]
        domain_id = self.launched_domain_id()
        variable = domain_id_variable()
        spec = jobs.JobSpec(
            key=RVIZ_JOB_KIND,
            kind=RVIZ_JOB_KIND,
            title="rviz",
            argv=argv,
            cwd=self._cwd,
            env=self.env if domain_id is None or not variable else {**self.env, variable: str(domain_id)},
            params={
                "config": None if self.rviz_config is None else str(self.rviz_config),
                "domain_id": domain_id,
            },
        )
        return await self._jobs.start(spec)

    def connected_session(self, compute_unit: str) -> LaunchSession:
        session = self.active_session(compute_unit)
        if session.client is None:
            raise _not_connected(compute_unit)
        return session

    async def call(self, compute_unit: str, method: str, params: dict[str, Any]) -> Any:
        return await self.connected_session(compute_unit).client.call(method, params)

    async def follow(
        self, compute_unit: str, path: str, *, system_id: Optional[str] = None, mode: Optional[str] = None
    ) -> dict[str, Any]:
        """Tails one member on the runtime; the result carries the current ``out`` and ``err`` tails.
        Without a channel, the tails come from the member's files in the runtime's log directory."""
        session = self.session(compute_unit, system_id=system_id, mode=mode)
        if session.client is not None:
            result = await session.client.call("log.follow", {"path": path})
            session.follows.add(path)
            return result
        if session.log_dir is None:
            if not session.active:
                raise _exited(compute_unit)
            raise _not_connected(compute_unit)
        if path not in session.members:
            raise api.ApiError(api.NOT_FOUND, f"no member {path!r}")
        return {"path": path, **member_tails(session.log_dir / member_dir_name(path))}

    async def unfollow(
        self, compute_unit: str, path: Optional[str], *, system_id: Optional[str] = None, mode: Optional[str] = None
    ) -> dict[str, Any]:
        """Releases one followed member, or every one of the unit when no path is given; a session
        without a channel has nothing to release."""
        session = self.session(compute_unit, system_id=system_id, mode=mode)
        if session.client is None:
            session.follows.clear()
            return {"released": []}
        result = await session.client.call("log.unfollow", {} if path is None else {"path": path})
        if path is None:
            session.follows.clear()
        else:
            session.follows.discard(path)
        return result

    async def feed_follow(self, feed: str, compute_unit: str, client: str = "") -> dict[str, Any]:
        """Makes ``client`` a follower of a feed of the unit; following twice is following once."""
        session = self.connected_session(compute_unit)
        followers = session.feeds[feed]
        known = client in followers
        followers.add(client)
        try:
            return await session.client.call(f"{feed}.follow", {})
        except Exception:
            if not known:
                followers.discard(client)
            raise

    async def feed_unfollow(self, feed: str, compute_unit: str, client: str = "") -> dict[str, Any]:
        """Ends the follow of ``client``; the last follower releases the runtime's feed."""
        session = self.active_session(compute_unit)
        followers = session.feeds[feed]
        followers.discard(client)
        if followers or session.client is None:
            return {"released": False}
        return await session.client.call(f"{feed}.unfollow", {})

    async def tracer_options(self, compute_unit: str, client: str, wants: Mapping[str, bool]) -> dict[str, Any]:
        """Sets the tracer switches ``client`` wants among those in ``wants``; the runtime gets the
        union over the callers. Returns the state the runtime reports."""
        session = self.connected_session(compute_unit)
        held = set(session.tracer_wants.get(client, set()))
        for name, on in wants.items():
            if on:
                held.add(name)
            else:
                held.discard(name)
        if held:
            session.tracer_wants[client] = held
        else:
            session.tracer_wants.pop(client, None)
        return await session.client.call("monitor.options", _union(session.tracer_wants))

    def _log_dirs(self) -> list[tuple[Path, bool]]:
        return [(session.log_dir, session.active) for session in self.sessions.values() if session.log_dir]

    def release_follows(self) -> None:
        """Drops every follow of every connected runtime; called once no event stream is left to read them."""
        for session in self.sessions.values():
            if session.client is None:
                continue
            if session.follows:
                session.follows.clear()
                self._request(session, "log.unfollow")
            for feed, followers in session.feeds.items():
                if followers:
                    followers.clear()
                    self._request(session, f"{feed}.unfollow")
            if session.tracer_wants:
                session.tracer_wants.clear()
                self._request(session, "monitor.options", _union({}))

    def _request(self, session: LaunchSession, method: str, params: Optional[dict[str, Any]] = None) -> None:
        """Sends a request whose answer nobody waits for; a failure is logged."""
        self._tasks.spawn(session.client.call(method, params or {}), failure="control request")

    async def shutdown(self, compute_unit: str) -> dict[str, Any]:
        """Shutdown through the runtime; a launch without a channel yet is cancelled as a job."""
        session = self.active_session(compute_unit)
        if session.client is None:
            assert session.job is not None
            self._jobs.cancel(session.job.id)
            return {"shutting_down": True, "cancelled": True}
        result = await session.client.call("shutdown", {})
        session.shutting_down = True
        self._publish(session)
        return result

    async def stop_all(self) -> None:
        """Stops every running launch and the members its launcher leaves."""
        active = [session for session in self.sessions.values() if session.active]
        for session in active:
            assert session.job is not None
            self._jobs.cancel(session.job.id)
        if active:
            waits = [asyncio.ensure_future(s.job.done.wait()) for s in active]
            _, pending = await asyncio.wait(waits, timeout=LAUNCH_STOP_S)
            for wait in pending:
                wait.cancel()
        leftovers = [s.leftovers for s in self.sessions.values() if s.leftovers is not None and not s.leftovers.done()]
        if leftovers:
            await asyncio.wait(leftovers, timeout=MEMBER_STOP_S + 1.0)

    async def close(self) -> None:
        for session in self.sessions.values():
            if session.client is not None:
                session.client.close()
        await self._tasks.cancel()

    # -- internals ---------------------------------------------------------

    def _require_ros(self) -> None:
        if not self.env.get("ROS_DISTRO"):
            raise api.ApiError(
                api.UNAVAILABLE,
                "the launch environment has no ROS setup sourced (start serve from a sourced shell "
                "or pass --env-script)",
            )

    async def _attach(self, session: LaunchSession) -> None:
        """Connects once the runtime serves its socket; a connection lost while the job lives is remade."""
        while session.active:
            client = ControlClient(session.socket, lambda obj: self._on_event(session, obj))
            try:
                await client.connect()
            except (OSError, ConnectionError):
                await asyncio.sleep(CONNECT_POLL_S)
                continue
            session.client = client
            try:
                await client.run()
            finally:
                if session.client is client:
                    session.client = None
                    self._publish(session)

    def _on_event(self, session: LaunchSession, obj: dict[str, Any]) -> None:
        kind = obj.get("event")
        if kind == "hello":
            session.control = {
                "pid": obj.get("pid"),
                "policy": obj.get("policy"),
                "methods": obj.get("methods") or [],
                "measure_armed": bool(obj.get("measure_armed")),
                "monitor": bool(obj.get("monitor")),
                "resources": bool(obj.get("resources")),
                "tracer_options": _options(obj.get("tracer_options")),
                "agnocast": _agnocast(obj.get("agnocast")),
                "measure": obj.get("measure") if isinstance(obj.get("measure"), dict) else None,
            }
            log_dir = obj.get("log_dir")
            session.log_dir = Path(log_dir) if isinstance(log_dir, str) and log_dir else None
            session.launch_ready = bool(obj.get("launch_ready"))
            session.shutting_down = bool(obj.get("shutting_down"))
            records = obj.get("members") if isinstance(obj.get("members"), list) else []
            listed = [r for r in records if isinstance(r, dict) and isinstance(r.get("path"), str)]
            session.members = {r["path"]: session.count(r) for r in listed}
            session.follows.clear()
            # A reconnected channel is a new runtime client: the followers keep their feeds.
            for feed, followers in session.feeds.items():
                if followers and session.control[feed]:
                    self._request(session, f"{feed}.follow")
            if session.tracer_wants and session.control["tracer_options"] is not None:
                self._request(session, "monitor.options", _union(session.tracer_wants))
            self._publish(session)
        elif kind == "launch_ready":
            session.launch_ready = True
            self._publish(session)
        elif kind == "member" and isinstance(obj.get("path"), str):
            record = session.count({k: v for k, v in obj.items() if k != "event"})
            session.members[record["path"]] = record
            self._hub.publish(TOPIC_MEMBER, {**session.scope, **record})
        elif kind == "member.log" and isinstance(obj.get("path"), str):
            self._hub.publish(
                TOPIC_MEMBER_LOG,
                {
                    "compute_unit": session.compute_unit,
                    "path": obj["path"],
                    "stream": obj.get("stream"),
                    "lines": obj.get("lines") or [],
                },
            )
        elif kind == "member.activity" and isinstance(obj.get("rates"), dict):
            self._hub.publish(
                TOPIC_MEMBER_ACTIVITY, {**session.scope, "window": obj.get("window"), "rates": obj["rates"]}
            )
        elif kind == "monitor" and isinstance(obj.get("nodes"), list):
            self._hub.publish(TOPIC_MONITOR, {**session.scope, **{k: v for k, v in obj.items() if k != "event"}})
        elif kind == "monitor.options":
            session.control["tracer_options"] = _options(obj)
            self._publish(session)
        elif kind == "measure":
            session.control["measure"] = {k: v for k, v in obj.items() if k != "event"}
            self._publish(session)
        elif kind == "resources" and isinstance(obj.get("members"), dict):
            self._hub.publish(TOPIC_RESOURCES, {**session.scope, **{k: v for k, v in obj.items() if k != "event"}})

    def _on_exit(self, session: LaunchSession) -> None:
        if session.client is not None:
            session.client.close()
            session.client = None
        _unlink(session.socket)
        _unlink(_record_path(session.socket))
        if session.run_dir is not None and session.runner_started is not None:
            session.leftovers = self._tasks.spawn(
                stop_members(session.run_dir, session.runner_started), failure="stop of the members left"
            )
        self._publish(session)
        measure = session.control.get("measure")
        if isinstance(measure, dict) and measure.get("state") == "analyzing" and measure.get("analysis_status"):
            self._tasks.spawn(self._follow_analysis(session, Path(measure["analysis_status"])))

    async def _follow_analysis(self, session: LaunchSession, status_path: Path) -> None:
        """Reads the status file of the analysis that outlives the launch into the session until it ends."""
        reported: Optional[dict[str, Any]] = None
        begin = time.monotonic()
        while True:
            status = await asyncio.to_thread(_read_json, status_path)
            pid = status.get("pid") if status else None
            ended = bool(status) and status.get("state") in ANALYSIS_ENDED
            if not ended and isinstance(pid, int) and not _alive(pid):
                status = await asyncio.to_thread(_read_json, status_path)
                if not (status and status.get("state") in ANALYSIS_ENDED):
                    status = {"state": "failed", "message": f"analysis process {pid} ended without a result"}
                ended = True
            elif not ended and pid is None and time.monotonic() - begin > ANALYSIS_START_S:
                status = {"state": "failed", "message": f"the analysis process did not start; see {status_path.parent}"}
                ended = True
            if status and status != reported:
                reported = status
                measure = dict(session.control.get("measure") or {})
                measure.update({k: status[k] for k in ("state", "message", "latency_out") if k in status})
                measure["analysis"] = {k: status[k] for k in ("pid", "started_at", "finished_at") if k in status}
                session.control["measure"] = measure
                self._publish(session)
            if ended:
                return
            await asyncio.sleep(ANALYSIS_POLL_S)

    def _publish(self, session: LaunchSession) -> None:
        session.updated_at = time.time()
        self._hub.publish(TOPIC_LAUNCH, session.to_view())


TRACER_OPTIONS = ("sizes", "ages")


def _options(value: Any) -> Optional[dict[str, bool]]:
    """The tracer switches a runtime reports; None from a runtime without the tracer."""
    if not isinstance(value, dict):
        return None
    return {name: bool(value.get(name)) for name in TRACER_OPTIONS}


def _agnocast(value: Any) -> Optional[dict[str, Any]]:
    """What a runtime reports to run on agnocast: member paths, and the composable nodes moved out of their
    containers; None while agnocast is off."""
    if not isinstance(value, dict):
        return None
    members, moved = value.get("members"), value.get("moved")
    return {
        "members": [path for path in members if isinstance(path, str)] if isinstance(members, list) else [],
        "moved": dict(moved) if isinstance(moved, dict) else {},
    }


def _union(wants: Mapping[str, set[str]]) -> dict[str, bool]:
    return {name: any(name in held for held in wants.values()) for name in TRACER_OPTIONS}


def _read_json(path: Path) -> Optional[dict[str, Any]]:
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _record_path(socket: Path) -> Path:
    return socket.with_name(socket.name[: -len(".sock")] + RECORD_SUFFIX)


def _write_json(path: Path, value: dict[str, Any]) -> None:
    partial = path.with_name(path.name + ".tmp")
    partial.write_text(json.dumps(value) + "\n")
    os.replace(partial, path)


def _launch_record(path: Path) -> Optional[dict[str, Any]]:
    """A launch record with every field a daemon adopting its launch reads; None for any other content."""
    record = _read_json(path)
    if record is None:
        return None
    params = record.get("params")
    argv = record.get("argv")
    valid = (
        isinstance(record.get("pid"), int)
        and isinstance(record.get("started"), int)
        and isinstance(record.get("run_dir"), str)
        and isinstance(argv, list)
        and all(isinstance(arg, str) for arg in argv)
        and isinstance(params, dict)
        and all(isinstance(params.get(key), str) for key in ("system", "mode", "compute_unit"))
    )
    return record if valid else None


def _proc_stat(pid: int) -> Optional[list[str]]:
    """The fields of ``/proc/<pid>/stat`` after the command name, from the state on."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rpartition(")")[2].split()
    except OSError:
        return None


def process_start(pid: Optional[int]) -> Optional[int]:
    """Start time of a running process in clock ticks since boot, which tells it from a later process of
    the same pid; None for no process, or an ended one."""
    fields = None if pid is None else _proc_stat(pid)
    if not fields or len(fields) < 20 or fields[0] == "Z" or not fields[19].isdigit():
        return None
    return int(fields[19])


def _running_groups(groups: set[int], since: int) -> set[int]:
    """The groups of ``groups`` holding a running process started at ``since`` or later."""
    found: set[int] = set()
    try:
        entries = os.listdir("/proc")
    except OSError:
        return found
    for entry in entries:
        if not entry.isdigit():
            continue
        fields = _proc_stat(int(entry))
        if not fields or len(fields) < 20 or fields[0] == "Z":
            continue
        if fields[2].isdigit() and int(fields[2]) in groups and fields[19].isdigit() and int(fields[19]) >= since:
            found.add(int(fields[2]))
    return found


def _signal_group(pgid: int, sig: signal.Signals) -> None:
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


async def stop_members(run_dir: Path, since: int) -> None:
    """Stops the process groups of a run's members started since its launcher: SIGINT, then SIGKILL
    to those still running after ``MEMBER_STOP_S``."""
    groups = await asyncio.to_thread(_running_groups, set(member_pids(run_dir).values()), since)
    if not groups:
        return
    logger.warning("stopping %d member process group(s) the launcher of %s left", len(groups), run_dir)
    for pgid in groups:
        _signal_group(pgid, signal.SIGINT)
    deadline = time.monotonic() + MEMBER_STOP_S
    while groups and time.monotonic() < deadline:
        await asyncio.sleep(MEMBER_POLL_S)
        groups = await asyncio.to_thread(_running_groups, groups, since)
    for pgid in groups:
        _signal_group(pgid, signal.SIGKILL)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _exited(compute_unit: str) -> api.ApiError:
    return api.ApiError(api.NOT_FOUND, f"the launch of compute unit {compute_unit!r} has exited")


def _not_connected(compute_unit: str) -> api.ApiError:
    return api.ApiError(api.UNAVAILABLE, f"the control channel of {compute_unit!r} is not connected yet")


def new_launch_id() -> str:
    """An id for a launch: its start time, and a suffix keeping launches of one second apart."""
    return f"{time.strftime('%Y%m%d_%H%M%S')}-{secrets.token_hex(2)}"


def valid_launch_id(launch_id: str) -> bool:
    return LAUNCH_ID.fullmatch(launch_id) is not None


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.warning("cannot remove %s: %s", path, exc)


def parse_args_param(value: Any) -> dict[str, str]:
    """System argument bindings of a ``launch.start`` request, ``{name: value}`` with plain scalar values."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise api.ApiError(api.INVALID_PARAMS, "args must be an object of name -> value")
    bound: dict[str, str] = {}
    for name, item in value.items():
        if not isinstance(name, str) or not _ARG_NAME.match(name):
            raise api.ApiError(api.INVALID_PARAMS, f"invalid argument name {name!r}")
        if isinstance(item, bool):
            item = "true" if item else "false"
        elif not isinstance(item, (str, int, float)):
            raise api.ApiError(api.INVALID_PARAMS, f"argument {name} must be a string or a number")
        bound[name] = str(item)
    return bound
