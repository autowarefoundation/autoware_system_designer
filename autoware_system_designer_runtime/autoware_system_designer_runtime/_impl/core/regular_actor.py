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

"""Regular-node actor.

Mirrors ``src/play_launch/src/member_actor/regular_node_actor.rs``: one
asyncio task per supervised member, owning a Popen handle, transitioning
through :class:`~.state.NodePending`, :class:`~.state.NodeRunning`,
:class:`~.state.NodeRespawning`, :class:`~.state.NodeStopped`,
:class:`~.state.NodeFailed`.
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from typing import Mapping, Optional, Sequence

from ...run_log import MEMBER_PID, member_dir_name
from . import events as ev
from .aio import first_completed
from .config import ActorConfig
from .process import graceful_kill, reap_group, spawn_pgrp
from .state import (
    NodeDone,
    NodeFailed,
    NodePending,
    NodeRespawning,
    NodeRunning,
    NodeStopped,
    is_terminal_node,
)

logger = logging.getLogger(__name__)


class ProcessRun:
    """One run of a supervised process, from its spawn to its exit or the start of its stop.
    ``exit_code`` is None for a run ended on request. A run that ``respawns`` is ``settled`` once the next
    run starts or the respawn is ``called_off``."""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.ended = asyncio.Event()
        self.exit_code: Optional[int] = None
        self.respawns = False
        self.settled = asyncio.Event()
        self.called_off = False


class ProcessRuns:
    """The runs of a supervised process, one at a time, for those who follow its restarts.
    ``respawn_enabled`` is the present respawn setting of the process."""

    def __init__(self) -> None:
        self.respawn_enabled = False
        self._current: Optional[ProcessRun] = None
        self._respawning: Optional[ProcessRun] = None  # ended, its respawn is due
        self._started = asyncio.Event()

    def start(self, pid: int) -> None:
        self._settle()
        self._current = ProcessRun(pid)
        self._started.set()

    def end(self, exit_code: Optional[int] = None, *, respawns: bool = False) -> None:
        if self._current is not None:
            self._current.exit_code = exit_code
            self._current.respawns = respawns
            self._current.ended.set()
            self._respawning = self._current if respawns else None
            self._current = None
            self._started.clear()

    def call_off(self) -> None:
        """The process stays stopped; no-op unless its respawn is due."""
        self._settle(called_off=True)

    def _settle(self, *, called_off: bool = False) -> None:
        if self._respawning is not None:
            self._respawning.called_off = called_off
            self._respawning.settled.set()
            self._respawning = None

    async def current(self) -> ProcessRun:
        """The live run, once there is one."""
        while self._current is None:
            await self._started.wait()
        return self._current


@dataclass
class NodeSpec:
    """Static description of a regular node (or container) for the actor."""

    name: str  # unique, used for routing and log directory
    cmd: Sequence[str]
    # Full environment of the spawned process; None inherits the runtime's.
    env: Optional[Mapping[str, str]] = field(default=None, repr=False)
    # Followed by the loader of a container's components.
    runs: ProcessRuns = field(default_factory=ProcessRuns, repr=False)


class RegularNodeActor:
    """Asyncio actor supervising one OS process."""

    def __init__(
        self,
        spec: NodeSpec,
        config: ActorConfig,
        control_rx: asyncio.Queue,
        state_tx: asyncio.Queue,
        shutdown: asyncio.Event,
    ) -> None:
        self._spec = spec
        self._config = config
        self._control_rx = control_rx
        self._state_tx = state_tx
        self._shutdown = shutdown
        self._state = NodePending()
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._spec.runs.respawn_enabled = config.respawn_enabled
        self._killed = False  # a killed process stays stopped until a restart
        self._respawn_count: int = 0

    @property
    def name(self) -> str:
        return self._spec.name

    @property
    def state(self):
        return self._state

    def _respawns(self, exit_code: int) -> bool:
        """Whether the exited process is respawned: abnormal exits only, a clean exit (code 0) stays stopped."""
        enabled = self._spec.runs.respawn_enabled and not self._killed
        return enabled and exit_code != 0 and not self._shutdown.is_set()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def run(self) -> None:
        try:
            while not is_terminal_node(self._state):
                if isinstance(self._state, NodePending):
                    await self._handle_pending()
                elif isinstance(self._state, NodeRunning):
                    await self._handle_running()
                elif isinstance(self._state, NodeRespawning):
                    await self._handle_respawning()
                elif isinstance(self._state, NodeStopped):
                    await self._handle_stopped()
        finally:
            # put_nowait fallback: CancelledError must not silently drop the Terminated event.
            try:
                await self._emit(ev.Terminated(name=self.name))
            except (asyncio.CancelledError, Exception):
                try:
                    self._state_tx.put_nowait(ev.Terminated(name=self.name))
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # State handlers
    # ------------------------------------------------------------------

    async def _handle_pending(self) -> None:
        if self._shutdown.is_set():
            self._transition_stopped(None)
            return

        # Drain the commands that arrived while we were not Running.
        while not self._control_rx.empty():
            cmd = self._control_rx.get_nowait()
            if isinstance(cmd, ev.Stop):
                self._transition_stopped(None)
                return
            if isinstance(cmd, ev.ToggleRespawn):
                self._toggle_respawn(cmd.enabled)
            # All other commands (Restart, KillSignal, …) are irrelevant before spawn.

        node_dir = self._config.output_dir / member_dir_name(self.name)
        node_dir.mkdir(parents=True, exist_ok=True)
        (node_dir / "cmdline").write_text(" ".join(self._spec.cmd) + "\n")

        try:
            self._proc = await spawn_pgrp(
                self._spec.cmd,
                env=self._spec.env,
                stdout_path=node_dir / "out",
                stderr_path=node_dir / "err",
            )
        except FileNotFoundError as e:
            logger.error("[%s] executable not found: %s", self.name, e)
            await self._emit(ev.Failed(name=self.name, error=f"spawn failed: {e}"))
            self._state = NodeFailed(error=str(e))
            return
        except OSError as e:
            logger.error("[%s] spawn failed: %s", self.name, e)
            if not self._spec.runs.respawn_enabled:
                await self._emit(ev.Failed(name=self.name, error=f"spawn failed: {e}"))
                self._state = NodeFailed(error=str(e))
            else:
                await self._transition_respawning(None)
            return

        pid = self._proc.pid
        (node_dir / MEMBER_PID).write_text(f"{pid}\n")
        self._state = NodeRunning(pid=pid)
        self._killed = False
        await self._emit(ev.Started(name=self.name, pid=pid))
        self._spec.runs.start(pid)

    async def _handle_running(self) -> None:
        assert self._proc is not None
        wait_task = asyncio.create_task(self._proc.wait())
        ctrl_task = asyncio.create_task(self._control_rx.get())
        shutdown_task = asyncio.create_task(self._shutdown.wait())

        done = await first_completed(wait_task, ctrl_task, shutdown_task)

        if wait_task in done:
            exit_code = wait_task.result()
            self._spec.runs.end(exit_code, respawns=self._respawns(exit_code))
            # Requeue a simultaneous control command; don't discard it on process exit.
            if ctrl_task in done:
                try:
                    self._control_rx.put_nowait(ctrl_task.result())
                except Exception:  # noqa: BLE001
                    pass
            await self._reap_group()
            await self._emit(ev.Exited(name=self.name, exit_code=exit_code))
            if self._respawns(exit_code):
                await self._transition_respawning(exit_code)
            else:
                self._transition_stopped(exit_code)
            return

        if shutdown_task in done:
            if ctrl_task in done:
                try:
                    self._control_rx.put_nowait(ctrl_task.result())
                except Exception:  # noqa: BLE001
                    pass
            await self._stop_proc()
            return

        # Control event
        cmd = ctrl_task.result()
        await self._handle_control(cmd)

    async def _handle_stopped(self) -> None:
        """Suspended state: wait for Restart (→ Pending) or shutdown (→ Done)."""
        assert isinstance(self._state, NodeStopped)
        exit_code = self._state.exit_code

        if self._shutdown.is_set():
            self._state = NodeDone(exit_code=exit_code)
            return

        ctrl_task = asyncio.create_task(self._control_rx.get())
        shutdown_task = asyncio.create_task(self._shutdown.wait())
        done = await first_completed(ctrl_task, shutdown_task)

        if shutdown_task in done:
            self._state = NodeDone(exit_code=exit_code)
            return

        cmd = ctrl_task.result()
        if isinstance(cmd, ev.Restart):
            self._respawn_count = 0
            self._state = NodePending()
        elif isinstance(cmd, ev.ToggleRespawn):
            self._toggle_respawn(cmd.enabled)
        # Stop, KillSignal, etc. are no-ops without a live process.

    async def _handle_respawning(self) -> None:
        assert isinstance(self._state, NodeRespawning)
        await self._emit(
            ev.Respawning(
                name=self.name,
                attempt=self._state.attempt,
                delay=self._config.respawn_delay,
            )
        )
        delay_task = asyncio.create_task(asyncio.sleep(self._config.respawn_delay))
        ctrl_task = asyncio.create_task(self._control_rx.get())
        shutdown_task = asyncio.create_task(self._shutdown.wait())
        done = await first_completed(delay_task, ctrl_task, shutdown_task)

        if shutdown_task in done:
            self._transition_stopped(self._state.exit_code)
            return

        if ctrl_task in done:
            cmd = ctrl_task.result()
            if isinstance(cmd, ev.Stop):
                self._transition_stopped(self._state.exit_code)
                return
            if isinstance(cmd, ev.ToggleRespawn):
                self._toggle_respawn(cmd.enabled)
                if not cmd.enabled:
                    self._transition_stopped(self._state.exit_code)
                    return
            # Other commands (Restart, KillSignal, …) are irrelevant without a live process.

        # Delay elapsed (or irrelevant control command); re-enter Pending to spawn.
        self._state = NodePending()

    # ------------------------------------------------------------------
    # Control handling
    # ------------------------------------------------------------------

    async def _handle_control(self, cmd) -> None:
        if isinstance(cmd, ev.Stop):
            await self._stop_proc()
        elif isinstance(cmd, ev.Restart):
            self._respawn_count = 0  # user-initiated restart resets the counter
            await self._stop_proc(then_respawn=True)
        elif isinstance(cmd, ev.ToggleRespawn):
            self._toggle_respawn(cmd.enabled)
        elif isinstance(cmd, ev.KillSignal):
            self._killed = True
            self._spec.runs.end()
            self._send_signal(cmd.signum)
        else:
            logger.debug("[%s] ignoring control %r in Running", self.name, cmd)

    async def _reap_group(self) -> None:
        """Ends what the exited leader left in its group. A kill signal reaches the group and a respawn
        toggle applies meanwhile; other commands are kept for the state that follows.
        """
        assert self._proc is not None
        reap_task = asyncio.create_task(
            reap_group(self._proc.pid, name=self.name, timeout=self._config.graceful_shutdown_timeout)
        )
        kept = []
        try:
            while not reap_task.done():
                ctrl_task = asyncio.create_task(self._control_rx.get())
                done, _ = await asyncio.wait({reap_task, ctrl_task}, return_when=asyncio.FIRST_COMPLETED)
                if ctrl_task not in done:
                    ctrl_task.cancel()
                    continue
                cmd = ctrl_task.result()
                if isinstance(cmd, ev.KillSignal):
                    self._killed = True
                    self._send_signal(cmd.signum)
                elif isinstance(cmd, ev.ToggleRespawn):
                    self._toggle_respawn(cmd.enabled)
                else:
                    kept.append(cmd)
            reap_task.result()
        finally:
            reap_task.cancel()
            for cmd in kept:
                self._control_rx.put_nowait(cmd)

    def _toggle_respawn(self, enabled: bool) -> None:
        self._spec.runs.respawn_enabled = enabled
        self._killed = False

    def _send_signal(self, signum: int) -> None:
        if self._proc is None:
            return
        try:
            os.killpg(self._proc.pid, signum)
        except ProcessLookupError:
            pass
        except OSError as e:
            logger.warning("[%s] kill signal %d failed: %s", self.name, signum, e)

    async def _stop_proc(self, *, then_respawn: bool = False) -> None:
        if self._proc is None:
            self._transition_stopped(None)
            return
        self._spec.runs.end()
        exit_code = await graceful_kill(
            self._proc,
            name=self.name,
            timeout=self._config.graceful_shutdown_timeout,
        )
        await self._emit(ev.Exited(name=self.name, exit_code=exit_code))
        if then_respawn and not self._shutdown.is_set():
            await self._transition_respawning(exit_code)
        else:
            self._transition_stopped(exit_code)

    # ------------------------------------------------------------------
    # Transitions
    # ------------------------------------------------------------------

    def _transition_stopped(self, exit_code: Optional[int]) -> None:
        if self._shutdown.is_set():
            self._state = NodeDone(exit_code=exit_code)
        else:
            self._spec.runs.call_off()
            self._state = NodeStopped(exit_code=exit_code)

    async def _transition_respawning(self, exit_code: Optional[int]) -> None:
        max_attempts = self._config.max_respawn_attempts
        if max_attempts is not None and self._respawn_count >= max_attempts:
            err = f"max respawn attempts ({max_attempts}) reached"
            await self._emit(ev.Failed(name=self.name, error=err))
            self._state = NodeFailed(error=err)
            return
        self._state = NodeRespawning(exit_code=exit_code, attempt=self._respawn_count)
        self._respawn_count += 1

    async def _emit(self, event) -> None:
        await ev.emit_event(self._state_tx, self.name, event)
