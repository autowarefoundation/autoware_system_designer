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
"""Loads of a container's components over the runs of the container."""

import asyncio
import os
import signal
import sys

import pytest

from autoware_system_designer_runtime._impl.core import events as ev
from autoware_system_designer_runtime._impl.core.config import ActorConfig
from autoware_system_designer_runtime._impl.core.coordinator import CoordinatorBuilder
from autoware_system_designer_runtime._impl.core.regular_actor import NodeSpec
from autoware_system_designer_runtime._impl.ros2.launchers.composable import ComposableSpec, ContainerLoader
from autoware_system_designer_runtime._impl.ros2.launchers.container import ComponentMissing, RosWorkerCrashed


class _Worker:
    """Ros worker whose container answers at once; ``outcomes`` holds per component what its loads end with
    in turn: an exception, ``"hang"``, or a success once used up."""

    def __init__(self, **outcomes):
        self.outcomes = outcomes
        self.waits = 0
        self.loads = []
        self.pending = 0  # unanswered load requests
        self.most_pending = 0

    async def wait_for_container(self, container_fqn):
        self.waits += 1

    async def load_node(self, *, node_name, **_):
        self.pending += 1
        self.most_pending = max(self.most_pending, self.pending)
        try:
            await asyncio.sleep(0.01)
            return await self._answer(node_name)
        finally:
            self.pending -= 1

    async def _answer(self, node_name):
        self.loads.append(node_name)
        outcome = next(iter(self.outcomes.get(node_name, [])), None)
        if outcome is not None:
            self.outcomes[node_name].pop(0)
        if outcome == "hang":
            await asyncio.Event().wait()
        if isinstance(outcome, Exception):
            raise outcome
        return len(self.loads)


def _run(tmp_path, worker, drive, *, script="import time; time.sleep(60)", **config):
    """Run a container of the components a and b until ``drive(coord, seen)`` ends; return the exit code
    and the events."""
    options = {"respawn_enabled": True, "respawn_delay": 0.01, "load_retry_delay": 0.01, **config}
    builder = CoordinatorBuilder(default_config=ActorConfig(output_dir=tmp_path, **options))
    entry = builder.add_node(NodeSpec(name="/c", cmd=[sys.executable, "-c", script]))
    specs = [
        ComposableSpec(
            name=f"/c/{name}",
            node_name=name,
            namespace="/",
            package="demo",
            plugin="demo::Node",
            target_container_fqn="/c",
        )
        for name in ("a", "b")
    ]
    seen = []
    builder.add_state_hook(seen.append)

    async def attach(coord):
        loader = ContainerLoader(
            "/c",
            specs,
            runs=entry.spec.runs,
            ros_worker=worker,
            config=entry.config,
            state_tx=coord.state_queue,
            shutdown=coord.shutdown_event,
        )
        coord.schedule_task(loader.run())

    builder.add_post_start_hook(attach)

    async def run():
        coord = builder.build()
        task = asyncio.ensure_future(coord.run())
        await asyncio.wait_for(drive(coord, seen), timeout=20)
        coord.request_shutdown()
        return await asyncio.wait_for(task, timeout=20)

    return asyncio.run(run()), seen


async def _until(condition):
    while not condition():
        await asyncio.sleep(0.01)


def _of(seen, kind, name=None):
    return [event for event in seen if isinstance(event, kind) and name in (None, event.name)]


def test_a_respawned_container_gets_its_components_again(tmp_path):
    worker = _Worker()

    async def drive(coord, seen):
        await _until(lambda: len(_of(seen, ev.LoadSucceeded)) == 2)
        await coord.handle("/c").restart()
        await _until(lambda: len(_of(seen, ev.LoadSucceeded)) == 4)

    code, seen = _run(tmp_path, worker, drive)
    assert code == 0 and worker.waits == 2 and sorted(worker.loads) == ["a", "a", "b", "b"]
    names = [type(event).__name__ for event in seen if event.name == "/c/a"]
    assert names == ["LoadStarted", "LoadSucceeded", "Unloaded", "LoadStarted", "LoadSucceeded", "Terminated"]


def test_the_components_of_a_container_are_loaded_one_at_a_time_in_order(tmp_path):
    worker = _Worker()

    async def drive(coord, seen):
        await _until(lambda: len(_of(seen, ev.LoadSucceeded)) == 2)

    code, _ = _run(tmp_path, worker, drive)
    assert code == 0 and worker.loads == ["a", "b"] and worker.most_pending == 1


def test_a_load_pending_when_its_container_ends_starts_over_in_the_next_run(tmp_path):
    worker = _Worker(b=["hang"])

    async def drive(coord, seen):
        await _until(lambda: "b" in worker.loads and _of(seen, ev.LoadSucceeded, "/c/a"))
        await coord.handle("/c").restart()
        await _until(lambda: _of(seen, ev.LoadSucceeded, "/c/b"))

    code, seen = _run(tmp_path, worker, drive)
    assert code == 0 and worker.loads.count("b") == 2 and not _of(seen, ev.LoadFailed)


def test_a_failed_load_is_retried_while_the_other_members_keep_running(tmp_path):
    worker = _Worker(a=[RuntimeError("no device"), RuntimeError("no device")])

    async def drive(coord, seen):
        await _until(lambda: _of(seen, ev.LoadSucceeded, "/c/a"))
        assert not coord.shutdown_event.is_set()

    code, seen = _run(tmp_path, worker, drive)
    assert code == 0 and worker.waits == 1 and worker.loads.count("b") == 1
    assert [(e.attempt, e.delay) for e in _of(seen, ev.LoadFailed)] == [(1, 0.01), (2, 0.01)]
    assert len(_of(seen, ev.LoadStarted, "/c/a")) == 1


@pytest.mark.parametrize(
    "error, config, attempts",
    [
        (RuntimeError("no plugin"), {"respawn_enabled": False}, 1),
        (RuntimeError("no plugin"), {"max_respawn_attempts": 2}, 3),
        (RosWorkerCrashed("gone"), {}, 1),
        (ComponentMissing("no package"), {}, 1),
    ],
)
def test_a_load_given_up_ends_the_run_with_a_failure(tmp_path, error, config, attempts):
    async def drive(coord, seen):
        await coord.shutdown_event.wait()

    code, seen = _run(tmp_path, _Worker(a=[error] * 5), drive, **config)
    failures = _of(seen, ev.LoadFailed, "/c/a")
    assert code == 1 and len(failures) == attempts and failures[-1].delay is None


def _crash(seen):
    """Kill the live container from outside, as a crash of a component does."""
    os.killpg(_of(seen, ev.Started, "/c")[-1].pid, signal.SIGKILL)


def test_a_container_crash_during_a_load_is_a_failed_load(tmp_path):
    worker = _Worker(b=["hang", "hang"])

    async def drive(coord, seen):
        for loads in (1, 2):
            await _until(lambda: worker.loads.count("b") == loads and len(_of(seen, ev.LoadSucceeded, "/c/a")) == loads)
            _crash(seen)
        await _until(lambda: _of(seen, ev.LoadSucceeded, "/c/b"))

    code, seen = _run(tmp_path, worker, drive)
    failures = _of(seen, ev.LoadFailed)
    assert code == 0 and [(e.name, e.attempt, e.delay) for e in failures] == [("/c/b", 1, 0.01), ("/c/b", 2, 0.01)]
    assert "exited with code -9" in failures[0].error
    # The failed component stays failed over the runs, its sibling is unloaded and loaded again.
    assert not _of(seen, ev.Unloaded, "/c/b") and len(_of(seen, ev.Unloaded, "/c/a")) == 2


def test_the_retries_of_a_load_are_limited_over_the_container_runs(tmp_path):
    worker = _Worker(a=[RuntimeError("no device"), "hang"])

    async def drive(coord, seen):
        await _until(lambda: worker.loads.count("a") == 2)
        _crash(seen)
        await coord.shutdown_event.wait()

    code, seen = _run(tmp_path, worker, drive, max_respawn_attempts=1)
    assert code == 1 and [(e.attempt, e.delay) for e in _of(seen, ev.LoadFailed, "/c/a")] == [(1, 0.01), (2, None)]


@pytest.mark.parametrize("action", ["stop", "kill"])
def test_a_container_stopped_on_request_fails_no_load(tmp_path, action):
    worker = _Worker(a=["hang"])

    async def drive(coord, seen):
        await _until(lambda: "a" in worker.loads)
        await getattr(coord.handle("/c"), action)()
        await _until(lambda: _of(seen, ev.Unloaded, "/c/a") and _of(seen, ev.Exited, "/c"))

    code, seen = _run(tmp_path, worker, drive)
    assert code == 0 and not _of(seen, ev.LoadFailed)


def test_a_container_crash_fails_only_the_component_it_was_loading(tmp_path):
    worker = _Worker(a=["hang"])

    async def drive(coord, seen):
        await _until(lambda: "a" in worker.loads)
        _crash(seen)
        await _until(lambda: len(_of(seen, ev.LoadSucceeded)) == 2)

    code, seen = _run(tmp_path, worker, drive)
    assert code == 0 and [e.name for e in _of(seen, ev.LoadFailed)] == ["/c/a"] and _of(seen, ev.Unloaded, "/c/b")


@pytest.mark.parametrize("outcome", ["hang", RuntimeError("no device")])
def test_a_clean_exit_of_the_container_gives_up_an_unfinished_load(tmp_path, outcome):
    async def drive(coord, seen):
        await coord.shutdown_event.wait()

    script = "import time; time.sleep(0.5)"
    code, seen = _run(tmp_path, _Worker(a=[outcome]), drive, script=script, load_retry_delay=60)
    failure = _of(seen, ev.LoadFailed, "/c/a")[-1]
    assert code == 1 and failure.delay is None and "exited with code 0" in failure.error


def test_a_clean_exit_of_the_container_after_its_loads_is_no_failure(tmp_path):
    async def drive(coord, seen):
        await _until(lambda: len(_of(seen, ev.Unloaded)) == 2)

    code, seen = _run(tmp_path, _Worker(), drive, script="import time; time.sleep(0.5)")
    assert code == 0 and not _of(seen, ev.LoadFailed)


def test_a_container_restarted_after_a_kill_respawns_again(tmp_path):
    worker = _Worker()

    async def drive(coord, seen):
        await _until(lambda: len(_of(seen, ev.LoadSucceeded)) == 2)
        await coord.handle("/c").kill()
        await _until(lambda: _of(seen, ev.Exited, "/c"))
        assert not _of(seen, ev.Respawning)
        worker.outcomes["a"] = ["hang"]
        await coord.handle("/c").restart()
        await _until(lambda: worker.loads.count("a") == 2)
        _crash(seen)
        await _until(lambda: len(_of(seen, ev.LoadSucceeded, "/c/a")) == 2)

    code, seen = _run(tmp_path, worker, drive)
    assert code == 0 and [e.delay for e in _of(seen, ev.LoadFailed)] == [0.01]


async def _set_respawn(coord, enabled):
    await coord.handle("/c").set_respawn(enabled)
    await _until(lambda: coord._entries["/c"].spec.runs.respawn_enabled == enabled)


def test_a_crash_during_a_load_with_respawn_turned_off_gives_the_load_up(tmp_path):
    worker = _Worker(a=["hang"])

    async def drive(coord, seen):
        await _until(lambda: "a" in worker.loads)
        await _set_respawn(coord, False)
        _crash(seen)
        await coord.shutdown_event.wait()

    code, seen = _run(tmp_path, worker, drive)
    assert code == 1 and [e.delay for e in _of(seen, ev.LoadFailed)] == [None]


def test_a_crash_during_a_load_with_respawn_turned_on_is_retried(tmp_path):
    worker = _Worker(a=["hang"])

    async def drive(coord, seen):
        await _until(lambda: "a" in worker.loads)
        await _set_respawn(coord, True)
        _crash(seen)
        await _until(lambda: _of(seen, ev.LoadSucceeded, "/c/a"))

    code, seen = _run(tmp_path, worker, drive, respawn_enabled=False)
    assert code == 0 and [e.delay for e in _of(seen, ev.LoadFailed)] == [0.01]


def test_a_load_that_fails_with_respawn_turned_off_is_given_up(tmp_path):
    worker = _Worker(a=[RuntimeError("no device")] * 2)

    async def drive(coord, seen):
        await _until(lambda: _of(seen, ev.LoadFailed))
        await _set_respawn(coord, False)
        await coord.shutdown_event.wait()

    code, seen = _run(tmp_path, worker, drive, load_retry_delay=0.5)
    assert code == 1 and [e.delay for e in _of(seen, ev.LoadFailed)] == [0.5, None]


def test_respawn_turned_off_while_the_container_is_stopped_holds_after_its_restart(tmp_path):
    async def drive(coord, seen):
        await _until(lambda: len(_of(seen, ev.LoadSucceeded)) == 2)
        await coord.handle("/c").kill()
        await _until(lambda: _of(seen, ev.Exited, "/c"))
        await coord.handle("/c").set_respawn(False)
        await coord.handle("/c").restart()
        await _until(lambda: len(_of(seen, ev.LoadSucceeded)) == 4)
        _crash(seen)
        await _until(lambda: len(_of(seen, ev.Exited, "/c")) == 2)
        await asyncio.sleep(0.1)

    _, seen = _run(tmp_path, _Worker(), drive)
    assert not _of(seen, ev.Respawning) and len(_of(seen, ev.Started, "/c")) == 2


@pytest.mark.parametrize("command", ["stop", "respawn off"])
def test_a_respawn_called_off_clears_the_failed_load(tmp_path, command):
    worker = _Worker(a=["hang"])

    async def drive(coord, seen):
        await _until(lambda: "a" in worker.loads)
        _crash(seen)
        await _until(lambda: _of(seen, ev.Respawning, "/c") and _of(seen, ev.LoadFailed, "/c/a"))
        handle = coord.handle("/c")
        await (handle.stop() if command == "stop" else handle.set_respawn(False))
        await _until(lambda: _of(seen, ev.Unloaded, "/c/a"))
        await handle.restart()
        await _until(lambda: _of(seen, ev.LoadSucceeded, "/c/a"))

    code, seen = _run(tmp_path, worker, drive, respawn_delay=60)
    assert code == 0 and len(_of(seen, ev.LoadFailed)) == 1


def test_a_component_still_failed_at_the_end_fails_the_run(tmp_path):
    async def drive(coord, seen):
        await _until(lambda: _of(seen, ev.LoadFailed, "/c/a") and _of(seen, ev.LoadSucceeded, "/c/b"))

    code, seen = _run(tmp_path, _Worker(a=[RuntimeError("no device")]), drive, load_retry_delay=60)
    assert code == 1 and _of(seen, ev.LoadFailed)[-1].delay == 60
