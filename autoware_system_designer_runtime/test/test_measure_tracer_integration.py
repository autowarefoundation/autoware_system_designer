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

"""The preloaded tracer records a talker/listener pair; skipped without the library or the demo nodes."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from autoware_system_designer_runtime._impl.measure.clock import RosClock, clock_for
from autoware_system_designer_runtime._impl.measure.monitor import RateMonitor
from autoware_system_designer_runtime._impl.measure.node_graph import NodeGraph
from autoware_system_designer_runtime._impl.measure.node_stats import analyze
from autoware_system_designer_runtime._impl.measure.session import locate_tracer, tracer_env
from autoware_system_designer_runtime._impl.measure.trace_reader import FLAG_CLOCK_LAST, FLAG_NO_INFO, read_trace_dir
from autoware_system_designer_runtime._impl.measure.tracer import TraceControl

from .measure_fixtures import in_port, node, out_port, process, system


def _demo(executable: str):
    try:
        from ament_index_python.packages import get_package_prefix

        path = Path(get_package_prefix("demo_nodes_cpp")) / "lib" / "demo_nodes_cpp" / executable
    except Exception:  # noqa: BLE001
        return None
    return path if path.is_file() else None


def _tracer():
    try:
        return locate_tracer()
    except FileNotFoundError:
        return None


pytestmark = [
    pytest.mark.timing,
    pytest.mark.skipif(
        _tracer() is None or _demo("talker") is None or _demo("listener") is None,
        reason="tracer library or demo_nodes_cpp not installed",
    ),
]


def _terminate(procs):
    for proc in procs:
        os.killpg(proc.pid, signal.SIGTERM)
    for proc in procs:
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)


# Longest wait for traced processes to start up and record what a test reads.
RECORD_TIMEOUT_S = 60.0


def _wait_until(recorded, timeout=RECORD_TIMEOUT_S):
    """Polls until ``recorded()`` holds; the test's assertions report what is missing past the timeout."""
    deadline = time.monotonic() + timeout
    while not recorded() and time.monotonic() < deadline:
        time.sleep(0.1)


# Publishes /clock at 50 Hz with ROS time running at half wall speed, frozen (as a
# paused bag keeps publishing) between 1.0 s and 2.5 s after its first subscriber matched; untraced.
CLOCK_PUBLISHER = """
import time, rclpy
from rclpy.node import Node
from rosgraph_msgs.msg import Clock
rclpy.init()
node = Node("fake_clock")
pub = node.create_publisher(Clock, "/clock", 10)
while rclpy.ok() and pub.get_subscription_count() == 0:
    time.sleep(0.02)
t0 = time.time_ns()
pause_from, pause_to = t0 + 1_000_000_000, t0 + 2_500_000_000
while rclpy.ok():
    now = time.time_ns()
    active = min(now, pause_from) - t0 + max(now - pause_to, 0)
    ros_ns = active // 2 + 1_600_000_000_000_000_000
    msg = Clock()
    msg.clock.sec, msg.clock.nanosec = divmod(ros_ns, 1_000_000_000)
    pub.publish(msg)
    time.sleep(0.02)
"""


def test_talker_listener_are_traced_and_linked(tmp_path, ros_domain_id):
    trace_dir = tmp_path / "trace"
    trace_dir.mkdir()
    env = tracer_env(_tracer(), trace_dir)
    env["ROS_DOMAIN_ID"] = str(ros_domain_id)
    procs = [
        subprocess.Popen(
            [str(_demo(name))], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
        )
        for name in ("talker", "listener")
    ]
    design = system(
        [
            node(
                "/talker",
                out_ports=[out_port("chatter", "/chatter", "t.out", ["t.tick"])],
                events=[process("tick", "t.tick", "periodic", [], ["t.out"], 1.0)],
            ),
            node(
                "/listener",
                in_ports=[in_port("chatter", "/chatter", "l.in")],
                events=[process("hear", "l.hear", "on_input", ["l.in"], [])],
            ),
        ]
    )
    graph = NodeGraph.from_system_structure(design)
    link = ("/chatter", "/talker", "/listener")

    def linked_twice():
        live = analyze(read_trace_dir(trace_dir), graph, t_start, time.time_ns())
        return "/talker" in live.nodes and len(live.links.get(link, ())) >= 2

    t_start = time.time_ns()
    try:
        _wait_until(linked_twice)
    finally:
        _terminate(procs)
    t_end = time.time_ns()

    trace_set = read_trace_dir(trace_dir)
    assert len(trace_set.processes) == 2
    analysis = analyze(trace_set, graph, t_start, t_end)

    talker = analysis.nodes["/talker"]
    pubs = talker.pubs_by_topic["/chatter"]
    assert len(pubs) >= 2
    assert {p.trigger.kind for p in pubs} == {"timer"}
    assert all(p.exec_ns is not None and 0 < p.exec_ns < 100_000_000 for p in pubs)

    comm = analysis.links[link]
    assert len(comm) >= 2
    assert all(0 < v < 1_000_000_000 for v in comm)


def test_a_node_on_sim_time_records_the_clock_overrides(tmp_path, ros_domain_id):
    trace_dir = tmp_path / "trace"
    trace_dir.mkdir()
    env = tracer_env(_tracer(), trace_dir)
    env["ROS_DOMAIN_ID"] = str(ros_domain_id)
    plain_env = {k: v for k, v in env.items() if k not in ("LD_PRELOAD", "ASD_TRACE_DIR")}
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", CLOCK_PUBLISHER],
            env=plain_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        ),
        subprocess.Popen(
            [str(_demo("listener")), "--ros-args", "-p", "use_sim_time:=true"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        ),
    ]

    def resumed_after_the_pause():
        samples = read_trace_dir(trace_dir).clock_samples()
        held = [s.t for s in samples if s.flags & FLAG_CLOCK_LAST]
        return bool(held) and max(s.t for s in samples) > held[0] + 1_000_000_000

    try:
        _wait_until(resumed_after_the_pause)
    finally:
        _terminate(procs)

    trace_set = read_trace_dir(trace_dir)
    assert len(trace_set.processes) == 1
    samples = [s for s in trace_set.clock_samples() if s.ros_ns > 0]  # zero: the clock before its first message
    moving = [s for s in samples if not s.flags & FLAG_CLOCK_LAST]
    assert len(moving) >= 20
    assert len({s.ros_ns for s in moving}) == len(moving)  # one record per distinct ROS time
    clock = clock_for(trace_set)
    assert isinstance(clock, RosClock)
    # The frozen value is recorded once more at its last sighting; the curve is flat between.
    held = [s for s in samples if s.flags & FLAG_CLOCK_LAST]
    assert len(held) == 1
    first = min(s.t for s in moving if s.ros_ns == held[0].ros_ns)
    assert held[0].t - first > 1_000_000_000
    assert clock.elapsed(first + 100_000_000, held[0].t - 100_000_000) == 0
    assert abs(clock.elapsed(held[0].t + 200_000_000, held[0].t + 800_000_000) - 300_000_000) < 60_000_000


# One rclpy timer at 10 Hz; on Jazzy rclpy fires it through rcl_timer_call, which reaches
# rcl_timer_call_with_info inside rcl.
RCLPY_TIMER = """
import rclpy
rclpy.init()
node = rclpy.create_node("asd_rclpy_timer")
node.create_timer(0.1, lambda: None)
rclpy.spin(node)
"""


def test_an_rclpy_timer_is_recorded_once_per_fire(tmp_path, ros_domain_id):
    trace_dir = tmp_path / "trace"
    trace_dir.mkdir()
    env = tracer_env(_tracer(), trace_dir)
    env["ROS_DOMAIN_ID"] = str(ros_domain_id)
    proc = subprocess.Popen(
        [sys.executable, "-c", RCLPY_TIMER],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        _wait_until(lambda: any(len(p.timers) > 10 for p in read_trace_dir(trace_dir).processes.values()))
    finally:
        _terminate([proc])

    trace_set = read_trace_dir(trace_dir)
    assert len(trace_set.processes) == 1
    (proc_trace,) = trace_set.processes.values()
    fires = proc_trace.timers
    assert len(fires) >= 10
    gaps = [b.t - a.t for a, b in zip(fires, fires[1:]) if a.handle == b.handle]
    assert min(gaps) > 50_000_000
    # rclpy sets the value of the wall-time node's clocks without enabling the override: no sample.
    assert trace_set.clock_samples() == []


def _rows(snapshot, node, direction):
    for record in snapshot["nodes"]:
        if record["node"] == node:
            return record[direction]
    return []


def test_counters_give_live_rates_and_events_follow_the_control_file(tmp_path, ros_domain_id):
    trace_dir = tmp_path / "trace"
    control = TraceControl(trace_dir)
    control.create(events=False)
    env = tracer_env(_tracer(), trace_dir)
    env["ROS_DOMAIN_ID"] = str(ros_domain_id)
    procs = [
        subprocess.Popen(
            [str(_demo(name))], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
        )
        for name in ("talker", "listener")
    ]
    monitor = RateMonitor(trace_dir)
    try:
        started = monitor.read()
        _wait_until(
            lambda: any(row["hz"] > 0 for row in _rows(monitor.rates(started, monitor.read()), "/listener", "inputs"))
        )
        before = monitor.read()
        time.sleep(3.0)
        snapshot = monitor.rates(before, monitor.read())
        # Counters alone: no event file while recording is off.
        assert not list(trace_dir.glob("*.trace"))
        control.set_events(True)
        _wait_until(lambda: any(p.publishes for p in read_trace_dir(trace_dir).processes.values()))
    finally:
        _terminate(procs)
        monitor.close()

    assert snapshot["processes"] == 2
    (out,) = _rows(snapshot, "/talker", "outputs")
    assert out["topic"] == "/chatter" and 0.6 <= out["hz"] <= 1.4  # the demo talker publishes at 1 Hz
    assert 0 <= out["callback_ms"] < 100
    (timer,) = _rows(snapshot, "/talker", "timers")  # the timer is attributed through its publish
    assert timer["period_ms"] == 1000.0 and 0.6 <= timer["hz"] <= 1.4
    (inp,) = _rows(snapshot, "/listener", "inputs")
    assert inp["topic"] == "/chatter" and 0.6 <= inp["hz"] <= 1.4
    assert 0 <= inp["comm_ms"] < 1000

    trace_set = read_trace_dir(trace_dir)
    assert len(trace_set.processes) == 2
    publishes = [p for proc in trace_set.processes.values() for p in proc.publishes]
    assert publishes and min(p.t_in for p in publishes) > before.t_ns + 3_000_000_000


def test_sizes_follow_their_switch(tmp_path, ros_domain_id):
    trace_dir = tmp_path / "trace"
    control = TraceControl(trace_dir)
    control.create(events=False)
    env = tracer_env(_tracer(), trace_dir)
    env["ROS_DOMAIN_ID"] = str(ros_domain_id)
    procs = [
        subprocess.Popen(
            [str(_demo(name))], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
        )
        for name in ("talker", "listener")
    ]
    monitor = RateMonitor(trace_dir)
    try:
        started = monitor.read()
        _wait_until(
            lambda: any(row["hz"] > 0 for row in _rows(monitor.rates(started, monitor.read()), "/listener", "inputs"))
        )
        before = monitor.read()
        time.sleep(2.5)
        off = monitor.rates(before, monitor.read())
        control.set_flag("sizes", True)
        before = monitor.read()
        time.sleep(3.5)
        on = monitor.rates(before, monitor.read())
    finally:
        _terminate(procs)
        monitor.close()

    (out,) = _rows(off, "/talker", "outputs")
    assert "size_b" not in out
    (out,) = _rows(on, "/talker", "outputs")
    # "Hello World: <n>" in a CDR string: a 4-byte encapsulation, a 4-byte length and the text.
    assert 20 <= out["size_b"] <= 40 and out["bps"] > 0


_STAMPED_NODE = """
import rclpy
from rclpy.duration import Duration
from geometry_msgs.msg import PoseStamped

rclpy.init()
node = rclpy.create_node("stamped")
pub = node.create_publisher(PoseStamped, "/pose", 10)
node.create_subscription(PoseStamped, "/pose", lambda msg: None, 10)


def tick():
    msg = PoseStamped()
    msg.header.stamp = (node.get_clock().now() - Duration(nanoseconds=30_000_000)).to_msg()
    pub.publish(msg)


node.create_timer(0.05, tick)
rclpy.spin(node)
"""


def test_stamp_ages_follow_their_switch(tmp_path, ros_domain_id):
    trace_dir = tmp_path / "trace"
    control = TraceControl(trace_dir)
    control.create(events=False)
    env = tracer_env(_tracer(), trace_dir)
    env["ROS_DOMAIN_ID"] = str(ros_domain_id)
    proc = subprocess.Popen(
        [sys.executable, "-c", _STAMPED_NODE],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    monitor = RateMonitor(trace_dir)
    try:
        started = monitor.read()
        _wait_until(
            lambda: any(row["hz"] > 0 for row in _rows(monitor.rates(started, monitor.read()), "/stamped", "inputs"))
        )
        before = monitor.read()
        time.sleep(1.5)
        off = monitor.rates(before, monitor.read())
        control.set_flag("ages", True)
        control.set_events(True)
        before = monitor.read()
        time.sleep(2.0)
        on = monitor.rates(before, monitor.read())
    finally:
        _terminate([proc])
        monitor.close()

    (out,) = _rows(off, "/stamped", "outputs")
    assert "age_ms" not in out
    (out,) = _rows(on, "/stamped", "outputs")
    (inp,) = _rows(on, "/stamped", "inputs")
    assert 30 <= out["age_ms"] < 40 and out["age_ms"] <= inp["age_ms"] < 60
    (proc_trace,) = read_trace_dir(trace_dir).processes.values()
    stamps = [p for p in proc_trace.publishes if p.stamp_ns is not None]
    assert stamps and all(25_000_000 <= p.t_in - p.stamp_ns < 40_000_000 for p in stamps)
    taken = [t for t in proc_trace.takes if t.stamp_ns is not None]
    assert taken and all(25_000_000 <= t.t - t.stamp_ns < 60_000_000 for t in taken)
    # In one process a take names its publisher by the gid of the publisher's name-table line.
    publisher = {e.gid for e in proc_trace.endpoints.values() if e.topic == "/pose" and e.kind == "pub"}
    takes = {t.gid for t in proc_trace.takes if not t.flags & FLAG_NO_INFO}
    assert len(publisher) == 1 and takes == publisher
