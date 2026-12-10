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

"""Runtime plumbing of the measurement: env at spawn, hook order, tracer env, output paths, session lifecycle."""

import asyncio
import json
import logging
import time
from pathlib import Path

import pytest

from autoware_system_designer_runtime import records
from autoware_system_designer_runtime._impl.core import events as ev
from autoware_system_designer_runtime._impl.core import regular_actor
from autoware_system_designer_runtime._impl.core.config import ActorConfig
from autoware_system_designer_runtime._impl.core.coordinator import CoordinatorBuilder
from autoware_system_designer_runtime._impl.core.regular_actor import NodeSpec, RegularNodeActor
from autoware_system_designer_runtime._impl.measure import analysis_job
from autoware_system_designer_runtime._impl.measure import session as session_module
from autoware_system_designer_runtime._impl.measure.node_graph import NodeGraph
from autoware_system_designer_runtime._impl.measure.node_stats import ProcessExit
from autoware_system_designer_runtime._impl.measure.session import (
    MAX_WINDOW_S,
    MeasureOptions,
    MeasureSession,
    analyze_traces,
    default_latency_out,
    tracer_env,
)
from autoware_system_designer_runtime._impl.measure.trace_reader import read_trace_dir, trace_dir_progress
from autoware_system_designer_runtime._impl.measure.tracer import TraceControl, TracerArming, TracerSwitches
from autoware_system_designer_runtime._impl.measure.writer import LATENCY_SCHEMA
from autoware_system_designer_runtime.rates_record import Sample

from .measure_fixtures import MS, US, S, chain_design, write_chain_traces, write_clock_trace

pytestmark = pytest.mark.usefixtures("fake_process_groups")


def _read_latency(path: Path) -> dict:
    """The object of a latency file in either shape: bare JSON or the bundle's script."""
    text = path.read_text()
    _, assign, body = text.partition("] = ")
    return json.loads(body.rstrip().rstrip(";")) if assign else json.loads(text)


class _FakeProc:
    pid = 4321
    returncode = None

    async def wait(self):
        return 0


def test_node_spec_env_reaches_spawn(monkeypatch, tmp_path):
    captured = {}

    async def fake_spawn(cmd, *, env=None, stdout_path=None, stderr_path=None, cwd=None):
        captured["cmd"] = list(cmd)
        captured["env"] = env
        return _FakeProc()

    monkeypatch.setattr(regular_actor, "spawn_pgrp", fake_spawn)

    async def run():
        spec = NodeSpec(name="/n", cmd=["true"], env={"ASD_TRACE_DIR": "/t", "LD_PRELOAD": "/lib.so"})
        actor = RegularNodeActor(
            spec, ActorConfig(output_dir=tmp_path), asyncio.Queue(), asyncio.Queue(), asyncio.Event()
        )
        await actor._handle_pending()

    asyncio.run(run())
    assert captured["env"] == {"ASD_TRACE_DIR": "/t", "LD_PRELOAD": "/lib.so"}
    assert captured["cmd"] == ["true"]


def test_default_env_is_inherited(monkeypatch, tmp_path):
    captured = {}

    async def fake_spawn(cmd, *, env=None, stdout_path=None, stderr_path=None, cwd=None):
        captured["env"] = env
        return _FakeProc()

    monkeypatch.setattr(regular_actor, "spawn_pgrp", fake_spawn)

    async def run():
        actor = RegularNodeActor(
            NodeSpec(name="/n", cmd=["true"]),
            ActorConfig(output_dir=tmp_path),
            asyncio.Queue(),
            asyncio.Queue(),
            asyncio.Event(),
        )
        await actor._handle_pending()

    asyncio.run(run())
    assert captured["env"] is None


def test_hooks_run_pre_start_post_start_shutdown_in_order():
    order = []
    builder = CoordinatorBuilder()
    spec = NodeSpec(name="/n", cmd=["true"])

    async def pre(coord):
        order.append("pre")
        for s in coord.specs():
            s.env = {"X": "1"}

    async def post(coord):
        order.append("post")

    async def shutdown(coord):
        order.append("shutdown")

    builder.add_pre_start_hook(pre)
    builder.add_post_start_hook(post)
    builder.add_shutdown_hook(shutdown)
    # No members: run() returns at once, so the hook sequence is observable without spawning.
    coord = builder.build()
    assert asyncio.run(coord.run()) == 0
    assert order == ["pre", "post", "shutdown"]

    builder2 = CoordinatorBuilder()
    builder2.add_node(spec)
    builder2.add_pre_start_hook(pre)
    coord2 = builder2.build()
    assert coord2.specs() == [spec]


def test_tracer_env_prepends_preload_and_sets_trace_dir():
    env = tracer_env(Path("/opt/lib/libtracer.so"), Path("/tmp/trace"), {"LD_PRELOAD": "/other.so", "HOME": "/h"})
    assert env["LD_PRELOAD"] == "/opt/lib/libtracer.so:/other.so"
    assert env["ASD_TRACE_DIR"] == "/tmp/trace"
    assert env["HOME"] == "/h"
    again = tracer_env(Path("/opt/lib/libtracer.so"), Path("/tmp/trace"), env)
    assert again["LD_PRELOAD"] == env["LD_PRELOAD"]
    bare = tracer_env(Path("/opt/lib/libtracer.so"), Path("/tmp/trace"), {})
    assert bare["LD_PRELOAD"] == "/opt/lib/libtracer.so"


def test_default_latency_out_is_a_new_record_of_the_export_or_under_the_log_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOWARE_SYSTEM_DESIGNER_RECORD_DIR", str(tmp_path / "records"))
    export = tmp_path / "install" / "pkg" / "share" / "pkg" / "exports" / "Auto"
    json_path = export / "system_structure" / "Runtime.json"
    json_path.parent.mkdir(parents=True)
    json_path.write_text("{}")

    # Without a manifest naming the package, the log directory takes it.
    out = default_latency_out("Runtime", json_path, tmp_path / "logs")
    assert out == tmp_path / "logs" / "latency" / "Runtime_latency.json"

    (export / "deployment.json").write_text(json.dumps({"deployment_package_name": "pkg"}))
    out = default_latency_out("Runtime", json_path, tmp_path / "logs", stamp="20261105-120000")
    assert out == tmp_path / "records" / "pkg" / "Auto" / "latency" / "Runtime" / "20261105-120000.json"

    # A unit of a launch writes its part of the launch's record.
    out = default_latency_out("Runtime", json_path, tmp_path / "logs", launch="20261105_120000-ab12", unit="main_ecu")
    assert (
        out == tmp_path / "records" / "pkg" / "Auto" / "latency" / "Runtime" / "20261105_120000-ab12" / "main_ecu.json"
    )
    out = default_latency_out("Runtime", json_path, tmp_path / "logs", launch="20261105_120000-ab12")
    assert out.name == "system.json"

    # A JSON outside an export tree falls back as well.
    loose = tmp_path / "Psim.json"
    loose.write_text("{}")
    assert default_latency_out("Psim", loose, tmp_path / "logs") == tmp_path / "logs" / "latency" / "Psim_latency.json"


def test_record_root_defaults_under_the_user_home(tmp_path, monkeypatch):
    monkeypatch.delenv("AUTOWARE_SYSTEM_DESIGNER_RECORD_DIR", raising=False)
    monkeypatch.setenv("AUTOWARE_SYSTEM_DESIGNER_HOME", str(tmp_path / "home"))
    assert records.record_root() == tmp_path / "home" / "records"


def test_analyze_traces_writes_the_latency_file(tmp_path):
    traces = tmp_path / "trace"
    start, end = write_chain_traces(traces)
    graph = NodeGraph.from_system_structure(chain_design())
    latency_out = tmp_path / "latency" / "Test_latency.json"

    data = analyze_traces(
        traces,
        graph,
        window_start_ns=start,
        window_end_ns=end,
        mode="Test",
        probe=True,
        latency_out=latency_out,
    )
    assert list(latency_out.parent.iterdir()) == [latency_out]  # the file is the whole result

    written = json.loads(latency_out.read_text())
    assert written["schema"] == LATENCY_SCHEMA == data["schema"]
    assert written["mode"] == "Test" and written["run"]["probe"] is True
    assert written["run"]["window_s"] == 1.0
    assert written["run"]["clock"] == {"base": "wall"}
    by_path = {n["node_path"]: n for n in written["nodes"]}
    assert "/cc" not in by_path  # a container has nothing to report
    a_out = by_path["/a"]["outputs"][0]
    assert a_out["topic"] == "/x" and a_out["trigger"]["kind"] == "timer" and a_out["exec"]["mean_ms"] == 1.0
    assert by_path["/a"]["timers"] == [{"period_ms": 20.0, "count": 50, "rate_hz": 50.0}]
    assert by_path["/d"]["inputs"][0] == {
        "topic": "/p",
        "count": 0,
        "rate_hz": 0.0,
        "intra_process": True,
        "duplicate_count": 20,
    }
    links = {(l["topic"], l.get("publisher"), l["subscriber"]): l for l in written["links"]}
    assert links[("/x", "/a", "/b")]["mean_ms"] == 0.53
    assert links[("/p", "/c", "/d")] == {"topic": "/p", "publisher": "/c", "subscriber": "/d", "intra_process": True}
    chains = {(c["from"], c["to"]): c for c in written["chains"]}
    assert chains[("/a:timer:20", "/b:/y")]["terminal"] is True
    # Run-level judgement without walking the records.
    summary = written["summary"]
    assert summary["design_nodes"] == len(graph.nodes)
    assert summary["observed_nodes"] == len(graph.nodes) - summary["unobserved_nodes"]
    assert written["unobserved_nodes"] == ["/cc"]  # the fixture registers no endpoint for the container
    assert summary["nodes_not_in_design"] == len(written["unmatched_nodes"])
    assert sum(summary["outputs_by_status"].values()) == sum(len(n["declared_diff"]) for n in written["nodes"])
    f_out = by_path["/f"]["outputs"][0]
    assert f_out["topic"] == "/w" and f_out["trigger"]["kind"] == "unknown"  # approximation stays visible
    # What became of each node's process is on the record, and counted.
    assert by_path["/b"]["process"] == {
        "pids": [200],
        "state": "running",
        "last_record": by_path["/b"]["process"]["last_record"],
    }
    assert by_path["/b"]["process"]["last_record"].startswith("2023-11-14T22:13:20")
    assert summary["nodes_exited"] == 0 and summary["nodes_not_initialized"] == 0


def test_a_process_exit_reported_by_the_runtime_reaches_the_record(tmp_path):
    traces = tmp_path / "trace"
    start, end = write_chain_traces(traces)
    graph = NodeGraph.from_system_structure(chain_design())
    exits = {200: ProcessExit(pid=200, t_ns=start + 300 * MS, exit_code=-6, actor="b_actor")}
    data = analyze_traces(
        traces,
        graph,
        window_start_ns=start,
        window_end_ns=end,
        mode="Test",
        probe=True,
        latency_out=tmp_path / "Test_latency.json",
        exits=exits,
    )
    b = next(n for n in data["nodes"] if n["node_path"] == "/b")
    assert b["process"]["state"] == "exited"
    assert b["process"]["exit"] == {"at": b["process"]["exit"]["at"], "code": -6, "actor": "b_actor"}
    assert data["summary"]["nodes_exited"] == 1


def test_session_keeps_actor_exits_by_pid(tmp_path, monkeypatch):
    session, _worker = _session(tmp_path, monkeypatch)
    builder = CoordinatorBuilder()
    session.install(builder)
    assert builder._state_hooks == [session.on_state_event]
    session.on_state_event(ev.Started(name="/b", pid=200))
    session.on_state_event(ev.Exited(name="/unknown", exit_code=0))
    session.on_state_event(ev.Exited(name="/b", exit_code=-6))
    exits = session.exits
    assert list(exits) == [200] and exits[200].exit_code == -6 and exits[200].actor == "/b"


def test_coordinator_state_hooks_see_actor_events(monkeypatch, tmp_path):
    seen = []

    class _ExitingProc(_FakeProc):
        pid = 4242

    async def fake_spawn(cmd, *, env=None, stdout_path=None, stderr_path=None, cwd=None):
        return _ExitingProc()

    monkeypatch.setattr(regular_actor, "spawn_pgrp", fake_spawn)
    builder = CoordinatorBuilder(default_config=ActorConfig(output_dir=tmp_path, respawn_enabled=False))
    builder.add_node(NodeSpec(name="/n", cmd=["true"]))

    # A stopped actor waits for a shutdown; the exit is what ends the run here.
    def hook(event):
        seen.append(event)
        if isinstance(event, ev.Exited):
            coord.request_shutdown()

    builder.add_state_hook(hook)
    coord = builder.build()
    asyncio.run(asyncio.wait_for(coord.run(), timeout=10))
    kinds = [(type(e).__name__, getattr(e, "pid", None), getattr(e, "exit_code", None)) for e in seen]
    assert ("Started", 4242, None) in kinds and ("Exited", None, 0) in kinds


class _StubCoord:
    """The coordinator surface the session touches: readiness, shutdown, task tracking."""

    def __init__(self):
        self.launch_ready = asyncio.Event()
        self.shutdown_event = asyncio.Event()
        self.shutdown_requests = 0
        self.tasks = []

    def schedule_task(self, coro):
        task = asyncio.ensure_future(coro)
        self.tasks.append(task)
        return task

    def request_shutdown(self):
        self.shutdown_requests += 1
        self.shutdown_event.set()


class _StubWorker:
    def __init__(self):
        self.probes = []
        self.removed = 0

    async def add_probe(self, topic, msg_type):
        self.probes.append(topic)

    async def remove_probes(self):
        self.removed += 1


def _session(tmp_path, monkeypatch, *, monitor=None, fixed=None, **options):
    tracer = tmp_path / "libtracer.so"
    tracer.write_bytes(b"")
    monkeypatch.setenv("ASD_TRACER_LIB", str(tracer))
    write_chain_traces(tmp_path / "trace")
    graph = NodeGraph.from_system_structure(chain_design())
    worker = _StubWorker()
    arming = TracerArming(tracer, tmp_path / "trace", flags=fixed)
    arming.control.create(**arming.fixed)
    session = MeasureSession(
        graph,
        worker,
        MeasureOptions(**options),
        arming=arming,
        latency_out=tmp_path / "out" / "Test_latency.json",
        mode="Test",
        monitor=monitor,
        switches=TracerSwitches(arming.control, arming.fixed),
    )
    return session, worker


def test_the_window_is_the_latest_part_every_ring_holds(tmp_path):
    traces = tmp_path / "trace"
    start, end = write_chain_traces(traces)
    graph = NodeGraph.from_system_structure(chain_design())

    def window_wall_s(**window):
        out = tmp_path / "Test_latency.json"
        return analyze_traces(traces, graph, mode="Test", probe=True, latency_out=out, **window)["run"]["window_wall_s"]

    assert window_wall_s(window_start_ns=start, window_end_ns=end) == 1.0
    assert window_wall_s(window_start_ns=start, window_end_ns=start + 3 * 3600 * S) == MAX_WINDOW_S

    # /b's ring wrapped: its oldest record, the first take, is where the window starts.
    path = traces / "200.trace"
    data = bytearray(path.read_bytes())
    capacity = int.from_bytes(data[24:32], "little")
    data[32:40] = (capacity + 1).to_bytes(8, "little")  # count
    path.write_bytes(bytes(data))
    first_take = start + 1 * MS + 50 * US + 500 * US
    assert window_wall_s(window_start_ns=start, window_end_ns=end) == round((end - first_take) / S, 3)


def test_trace_dir_progress_reads_headers_only(tmp_path):
    write_chain_traces(tmp_path)
    progress = trace_dir_progress(tmp_path)
    full = read_trace_dir(tmp_path)
    assert progress.processes == len(full.processes)
    assert progress.records == sum(p.record_count for p in full.processes.values())
    assert progress.overwritten == 0
    assert progress.describe().endswith(f"{progress.records} records")


def _wait_analysis(session, timeout=60.0) -> dict:
    """The status the analysis process ends with."""
    path = Path(session.view()["analysis_status"])
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = analysis_job.read_status(path)
        if status and status["state"] in ("done", "failed"):
            return status
        time.sleep(0.1)
    raise AssertionError(f"analysis did not end: {analysis_job.read_status(path)}")


class _CollectLogs(logging.Handler):
    """Attached to the session logger directly: the launch package's logger class bypasses caplog."""

    def __init__(self):
        super().__init__(logging.INFO)
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


def test_timed_window_closes_then_shuts_down_then_hands_the_analysis_off(tmp_path, monkeypatch):
    session, worker = _session(tmp_path, monkeypatch, duration=0.1, settle=0.05, heartbeat=0.02)
    coord = _StubCoord()
    logs = _CollectLogs()
    session_logger = logging.getLogger("autoware_system_designer_runtime._impl.measure.session")
    session_logger.addHandler(logs)
    session_logger.setLevel(logging.INFO)

    async def run():
        await session._post_start(coord)
        assert session.state == "armed"
        coord.launch_ready.set()
        await asyncio.wait_for(coord.shutdown_event.wait(), timeout=5)
        # The window is closed and the shutdown requested before any analysis ran.
        assert session.state == "closed"
        assert coord.shutdown_requests == 1
        assert not session.latency_out.exists()
        await asyncio.gather(*coord.tasks)
        await session._on_shutdown(coord)

    try:
        asyncio.run(run())
    finally:
        session_logger.removeHandler(logs)
    # The hook returns once the analysis process started; the process writes the result.
    assert session.state == "analyzing"
    status = _wait_analysis(session)
    assert status["state"] == "done", status
    assert status["message"].startswith("analysis done in ")
    assert status["latency_out"] == str(session.latency_out)
    assert not (session.trace_dir / analysis_job.INPUT_FILE).exists()
    assert worker.probes and worker.removed == 1
    assert _read_latency(session.latency_out)["schema"] == LATENCY_SCHEMA
    messages = logs.messages
    assert any(m.startswith("measure: window open: settle 0.05 s, record 0.1 s, closes at ") for m in messages)
    assert any("measure: settling " in m or "measure: recording " in m for m in messages)  # heartbeat
    assert any(m.startswith("measure: window closed (duration elapsed): ") for m in messages)
    assert any("shutting the system down" in m for m in messages)
    assert any(m.startswith("measure: analysis continues in process ") for m in messages)


@pytest.mark.timing
def test_open_window_closes_at_shutdown_and_reports_each_state(tmp_path, monkeypatch):
    session, worker = _session(tmp_path, monkeypatch, settle=0.0, heartbeat=0.02)
    coord = _StubCoord()
    views = []
    session.subscribe(views.append)

    async def run():
        await session._post_start(coord)
        coord.launch_ready.set()
        await asyncio.sleep(0.05)
        assert session.state == "running"
        assert session.status().startswith("recording ")
        coord.request_shutdown()
        await asyncio.gather(*coord.tasks)
        assert session.state == "closed"  # closed the moment the shutdown was requested
        assert worker.removed == 1
        await session._on_shutdown(coord)

    asyncio.run(run())
    assert session.state == "analyzing"
    assert _wait_analysis(session)["state"] == "done"
    assert [v["state"] for v in views if v["state"] != "armed"] == ["running", "closed", "analyzing"]
    running, closed, analyzing = (next(v for v in views if v["state"] == s) for s in ("running", "closed", "analyzing"))
    assert running["records_from"] is not None and running["closes_at"] is None
    assert closed["closed_at"] >= closed["records_from"]
    assert analyzing["analysis_status"] == str(session.trace_dir / analysis_job.STATUS_FILE)


def test_console_close_and_analyze_are_idempotent(tmp_path, monkeypatch):
    session, _worker = _session(tmp_path, monkeypatch, settle=0.0)

    async def run():
        assert await session.close("console stop") == "measurement is armed, nothing to close"
        control = TraceControl(session.trace_dir)
        assert not control.events()
        await session.start()
        assert control.events()  # the window switches event recording on in every traced process
        assert await session.start() == "measurement already running"
        assert (await session.close("console stop")).startswith("window closed (console stop): ")
        assert not control.events()
        assert (await session.analyze()).startswith("analysis done in ")
        assert await session.analyze() == "measurement is done, nothing to analyze"
        assert await session.start() == "measurement done; one window per launch"

    asyncio.run(run())


def test_latency_file_is_json(tmp_path):
    traces = tmp_path / "trace"
    start, end = write_chain_traces(traces)
    graph = NodeGraph.from_system_structure(chain_design())
    json_out = tmp_path / "data" / "Test" / "20261105-120000.json"

    data = analyze_traces(
        traces, graph, window_start_ns=start, window_end_ns=end, mode="Test", probe=True, latency_out=json_out
    )

    assert json.loads(json_out.read_text()) == data
    assert sorted(json_out.parent.iterdir()) == [json_out]


def test_analyze_traces_counts_in_ros_time_when_the_run_had_a_clock(tmp_path):
    traces = tmp_path / "trace"
    start, end = write_chain_traces(traces)
    write_clock_trace(traces, start, end, rate=0.5)
    graph = NodeGraph.from_system_structure(chain_design())
    latency_out = tmp_path / "latency" / "Test_latency.json"

    data = analyze_traces(
        traces, graph, window_start_ns=start, window_end_ns=end, mode="Test", probe=True, latency_out=latency_out
    )

    run = data["run"]
    assert run["clock"] == {"base": "ros", "rate": 0.5, "samples": 103}
    assert run["window_s"] == 0.5 and run["window_wall_s"] == 1.0
    by_path = {n["node_path"]: n for n in data["nodes"]}
    # 50 fires in 0.5 ROS seconds: the declared 50 Hz timer runs at its declared rate in ROS time.
    assert by_path["/a"]["timers"] == [{"period_ms": 20.0, "count": 50, "rate_hz": 100.0}]
    assert by_path["/a"]["outputs"][0]["exec"]["mean_ms"] == 0.5

    wall = analyze_traces(
        traces,
        graph,
        window_start_ns=start,
        window_end_ns=end,
        mode="Test",
        probe=True,
        latency_out=latency_out,
        clock="wall",
    )
    assert wall["run"]["clock"] == {"base": "wall"} and wall["run"]["window_s"] == 1.0


def test_analysis_reads_a_snapshot_of_the_exits(tmp_path, monkeypatch):
    session, _worker = _session(tmp_path, monkeypatch, settle=0.0)
    seen = {}

    def fake_analyze_traces(trace_dir, graph, **kwargs):
        seen["exits"] = kwargs["exits"]
        return {
            "run": {"window_s": 0, "clock": {"base": "wall"}},
            "summary": {"observed_nodes": 0, "design_nodes": 0},
            "links": [],
            "chains": [],
        }

    monkeypatch.setattr("autoware_system_designer_runtime._impl.measure.session.analyze_traces", fake_analyze_traces)
    session.on_state_event(ev.Started(name="/n", pid=77))
    session.on_state_event(ev.Exited(name="/n", exit_code=0))

    async def run():
        await session.start()
        await session.close("console stop")
        await session.analyze()

    asyncio.run(run())
    assert seen["exits"] == session.exits
    assert seen["exits"] is not session._exits


@pytest.mark.timing
def test_coordinator_run_ends_as_soon_as_the_last_task_finishes_after_shutdown(monkeypatch, tmp_path):
    async def fake_spawn(cmd, *, env=None, stdout_path=None, stderr_path=None, cwd=None):
        return _FakeProc()

    monkeypatch.setattr(regular_actor, "spawn_pgrp", fake_spawn)
    builder = CoordinatorBuilder(
        default_config=ActorConfig(output_dir=tmp_path, respawn_enabled=False, graceful_shutdown_timeout=0.1)
    )
    builder.add_node(NodeSpec(name="/n", cmd=["true"]))
    task_done = asyncio.Event()

    # A task that outlives the last actor: it ends shortly after the Terminated event,
    # with no actor event left to wake the run loop before its shutdown deadline.
    async def extra():
        await task_done.wait()

    def hook(event):
        if isinstance(event, ev.Exited):
            coord.request_shutdown()
        if isinstance(event, ev.Terminated):
            asyncio.get_running_loop().call_later(0.1, task_done.set)

    async def post_start(c):
        c.schedule_task(extra())

    builder.add_state_hook(hook)
    builder.add_post_start_hook(post_start)
    coord = builder.build()
    began = time.monotonic()
    assert asyncio.run(asyncio.wait_for(coord.run(), timeout=10)) == 0
    assert time.monotonic() - began < 2.0  # the deadline is the grace period + 5 s


def test_a_unit_without_members_is_ready_and_stops_on_request():
    builder = CoordinatorBuilder()
    seen = {}

    async def post(coord):
        async def waiter():
            await coord.launch_ready.wait()
            seen["ready"] = True
            await coord.shutdown_event.wait()  # ends with the run, like the measurement's window task

        coord.schedule_task(waiter())
        asyncio.get_running_loop().call_later(0.2, coord.request_shutdown)

    builder.add_post_start_hook(post)
    coord = builder.build()

    async def run():
        return await asyncio.wait_for(coord.run(), timeout=5)

    started = time.monotonic()
    assert asyncio.run(run()) == 0
    assert seen == {"ready": True} and time.monotonic() - started < 3


def test_window_sizes_are_the_mean_bytes_of_the_publishes_measured_in_the_window():
    from autoware_system_designer_runtime._impl.measure.session import window_sizes

    before = Sample(
        t_ns=0,
        totals={("/a", "out", "/t"): (100, 0, 0, 0)},
        extras={("/a", "out", "/t"): (1000, 10, 0, 0), ("/a", "out", "/idle"): (50, 1, 0, 0)},
    )
    # Sizes are sampled: /t published 200 times in the span and 20 of them were measured.
    after = Sample(
        t_ns=2_000_000_000,
        totals={("/a", "out", "/t"): (300, 0, 0, 0), ("/a", "out", "/new"): (2, 0, 0, 0)},
        extras={
            ("/a", "out", "/t"): (4000, 30, 0, 0),
            ("/a", "out", "/idle"): (50, 1, 0, 0),
            ("/a", "out", "/new"): (300, 2, 0, 0),
            ("/a", "in", "/t"): (0, 0, 500, 5),
        },
    )
    assert window_sizes(before, after) == {
        ("/a", "/t"): {"count": 20, "mean_bytes": 150.0, "bytes_per_s": 15000.0},
        ("/a", "/new"): {"count": 2, "mean_bytes": 150.0, "bytes_per_s": 150.0},
    }


def test_the_window_reads_the_counters_periodically_for_the_peak_load(tmp_path, monkeypatch):
    monkeypatch.setattr(session_module, "LOAD_READING_S", 0.01)
    key = ("/a", "out", "/t")

    class Bursty:
        """One publish of 100 bytes per reading, twenty in the third."""

        def __init__(self):
            self.reads = 0
            self.published = 0

        def read(self):
            self.published += 20 if self.reads == 3 else 1
            self.reads += 1
            total = self.published
            return Sample(
                t_ns=self.reads * 1_000_000_000,
                totals={key: (total, 0, 0, 0)},
                extras={key: (100 * total, total, 0, 0)},
            )

    monitor = Bursty()
    session, _worker = _session(tmp_path, monkeypatch, monitor=monitor, settle=0.0)

    async def run():
        await session.start()
        while monitor.reads < 6:
            await asyncio.sleep(0.01)
        await session.close("console stop")
        reads = monitor.reads
        await asyncio.sleep(0.05)
        assert monitor.reads == reads

    asyncio.run(run())
    size = session._window_sizes()[("/a", "/t")]
    spans = monitor.reads - 1
    assert size["mean_bytes"] == 100.0 and size["peak_bytes_per_s"] == 2000.0
    assert size["bytes_per_s"] == round(100 * (spans + 19) / spans, 1)


def test_the_closing_reading_of_the_window_sets_no_peak(tmp_path, monkeypatch):
    monkeypatch.setattr(session_module, "LOAD_READING_S", 0.01)
    key = ("/a", "out", "/t")

    class Closing:
        """One publish of 100 bytes per reading of a second; the closing reading, 10 ms after the last,
        holds two."""

        def __init__(self):
            self.reads = 0
            self.published = 0
            self.t_ns = 0
            self.closing = False

        def read(self):
            self.reads += 1
            self.published += 2 if self.closing else 1
            self.t_ns += 10_000_000 if self.closing else 1_000_000_000
            total = self.published
            return Sample(t_ns=self.t_ns, totals={key: (total, 0, 0, 0)}, extras={key: (100 * total, total, 0, 0)})

    monitor = Closing()
    session, _worker = _session(tmp_path, monkeypatch, monitor=monitor, settle=0.0)

    async def run():
        await session.start()
        while monitor.reads < 4:
            await asyncio.sleep(0.01)
        monitor.closing = True
        await session.close("console stop")

    asyncio.run(run())
    size = session._window_sizes()[("/a", "/t")]
    # The two publishes of the closing 10 ms count in the window's load, not as a peak of 20 kB/s.
    assert size["peak_bytes_per_s"] == size["bytes_per_s"] < 200.0


def test_interval_loads_size_a_span_without_a_measured_publish_by_the_mean_of_the_run():
    from autoware_system_designer_runtime._impl.measure.session import interval_loads

    key = ("/a", "out", "/t")
    before = Sample(t_ns=0, totals={key: (10, 0, 0, 0)}, extras={key: (400, 2, 0, 0)})
    after = Sample(
        t_ns=1_000_000_000,
        totals={key: (20, 0, 0, 0), ("/a", "out", "/unsized"): (5, 0, 0, 0)},
        extras={key: (400, 2, 0, 0), ("/a", "out", "/unsized"): (0, 0, 0, 0)},
    )
    assert interval_loads(before, after) == {("/a", "/t"): 2000.0}


class _ScriptedMonitor:
    """Counter readings in which the nodes of each step have published, the last step repeated."""

    def __init__(self, steps):
        self.steps = steps
        self.reads = 0

    def read(self):
        nodes = self.steps[min(self.reads, len(self.steps) - 1)]
        self.reads += 1
        return Sample(t_ns=time.time_ns(), totals={(node, "out", f"{node}/out"): (1, 0, 0, 0) for node in nodes})


def test_the_window_holds_sizes_and_ages_on_while_open(tmp_path, monkeypatch):
    session, _worker = _session(tmp_path, monkeypatch, settle=0.0, fixed={"sizes": True})
    control = TraceControl(session.trace_dir)

    async def run():
        assert control.flags() == {"sizes": True, "ages": False}
        await session.start()
        assert control.flags() == {"sizes": True, "ages": True}
        await session.close("console stop")
        # A switch fixed for the run stays on.
        assert control.flags() == {"sizes": True, "ages": False}

    asyncio.run(run())


def test_a_launch_window_opens_once_every_node_with_outputs_published(tmp_path, monkeypatch):
    monkeypatch.setattr(session_module, "STABLE_POLL_S", 0.01)
    every = ["/a", "/b", "/e", "/c", "/d", "/f"]
    monitor = _ScriptedMonitor([[], ["/a"], ["/a", "/b"], every])
    session, _worker = _session(tmp_path, monkeypatch, monitor=monitor, settle=0.0, stable_quiet=60.0)
    coord = _StubCoord()

    async def run():
        await session._post_start(coord)
        await asyncio.sleep(0.02)
        assert session.status().startswith("armed, waiting for every member to start")
        coord.launch_ready.set()
        for _ in range(200):
            if session.state == "running":
                break
            await asyncio.sleep(0.01)
        assert session.state == "running" and monitor.reads >= 4
        coord.request_shutdown()
        await asyncio.gather(*coord.tasks)

    asyncio.run(run())


def test_a_launch_window_opens_when_no_further_node_starts_publishing(tmp_path, monkeypatch):
    monkeypatch.setattr(session_module, "STABLE_POLL_S", 0.01)
    monitor = _ScriptedMonitor([["/a"]])
    session, _worker = _session(tmp_path, monkeypatch, monitor=monitor, settle=0.0, stable_quiet=0.1)
    coord = _StubCoord()

    async def run():
        await session._post_start(coord)
        coord.launch_ready.set()
        await asyncio.sleep(0.03)
        assert session.state == "armed"
        assert "1/6 design nodes with outputs published" in session.status()
        for _ in range(100):
            if session.state == "running":
                break
            await asyncio.sleep(0.01)
        assert session.state == "running"
        coord.request_shutdown()
        await asyncio.gather(*coord.tasks)

    asyncio.run(run())
