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

"""Timelines: the events behind each run of a joining gate, relative to that run."""

import pytest

from autoware_system_designer_runtime._impl.measure.node_graph import NodeGraph
from autoware_system_designer_runtime._impl.measure.node_stats import analyze
from autoware_system_designer_runtime._impl.measure.timelines import trace_timelines
from autoware_system_designer_runtime._impl.measure.trace_reader import read_trace_dir

from .measure_fixtures import MS, T0, S, TraceBuilder, gid, in_port, node, out_port, process, system

US = 1_000


def join_design() -> dict:
    """/a (timer → /x) and /c (timer → /z) feed /j, which publishes /o on either input."""
    return system(
        [
            node(
                "/a",
                out_ports=[out_port("x", "/x", "a.out", ["a.tick"])],
                events=[process("tick", "a.tick", "periodic", [], ["a.out"], 50.0)],
            ),
            node(
                "/c",
                out_ports=[out_port("z", "/z", "c.out", ["c.tick"])],
                events=[process("tick", "c.tick", "periodic", [], ["c.out"], 50.0)],
            ),
            node(
                "/j",
                in_ports=[in_port("x", "/x", "j.x"), in_port("z", "/z", "j.z")],
                out_ports=[out_port("o", "/o", "j.out", ["j.run"])],
                events=[process("run", "j.run", "or", ["j.x", "j.z"], ["j.out"])],
            ),
        ]
    )


def _timelines(tmp_path, *builders):
    for builder in builders:
        builder.write(tmp_path)
    graph = NodeGraph.from_system_structure(join_design())
    return {t.anchor: t for t in trace_timelines(analyze(read_trace_dir(tmp_path), graph, T0, T0 + 1 * S), graph)}


def _events(timeline):
    return {(e.node, e.topic, e.kind): e for e in timeline.events}


def test_each_branch_keeps_its_phase_relative_to_the_run(tmp_path):
    a = TraceBuilder(100).timer(0xA1, 20 * MS).pub(0xA2, "/a", "/x", gid(1))
    c = TraceBuilder(200).timer(0xC1, 20 * MS).pub(0xC2, "/c", "/z", gid(2))
    j = TraceBuilder(300).sub(0x31, "/j", "/x").sub(0x32, "/j", "/z").pub(0x33, "/j", "/o", gid(3))
    t = T0 + 1 * MS
    while t < T0 + 1 * S - 20 * MS:
        a.fire(t, 1, 0xA1).publish(t + 1 * MS, t + 1 * MS + 50 * US, 1, 0xA2)
        j.take(t + 1 * MS + 500 * US, 3, 0x31, t + 1 * MS + 20 * US, gid(1))
        # /c runs 7 ms behind /a; /j answers its take 1 ms later
        c.fire(t + 7 * MS, 2, 0xC1).publish(t + 8 * MS, t + 8 * MS + 50 * US, 2, 0xC2)
        j.take(t + 8 * MS + 500 * US, 3, 0x32, t + 8 * MS + 20 * US, gid(2))
        j.publish(t + 9 * MS + 500 * US, t + 9 * MS + 550 * US, 3, 0x33)
        t += 20 * MS
    timeline = _timelines(tmp_path, a, c, j)["/j:/o"]
    events = _events(timeline)

    assert timeline.runs >= 40
    assert events[("/j", "/o", "publish")].median_ms == pytest.approx(0.0)
    assert events[("/j", "/z", "take")].median_ms == pytest.approx(-1.0)
    assert events[("/c", "/z", "publish")].median_ms == pytest.approx(-1.5)
    assert events[("/a", "/x", "publish")].median_ms == pytest.approx(-8.5)
    assert not any(e.inferred for e in timeline.events)


def test_an_input_never_taken_is_bridged_by_the_stamp_or_inferred(tmp_path):
    a = TraceBuilder(100).timer(0xA1, 20 * MS).pub(0xA2, "/a", "/x", gid(1))
    c = TraceBuilder(200).timer(0xC1, 20 * MS).pub(0xC2, "/c", "/z", gid(2))
    # /j takes neither input over a traced transport.
    j = TraceBuilder(300).pub(0x33, "/j", "/o", gid(3))
    t = T0 + 1 * MS
    while t < T0 + 1 * S - 20 * MS:
        stamp = t - 3 * MS
        a.fire(t, 1, 0xA1).publish(t + 1 * MS, t + 1 * MS + 50 * US, 1, 0xA2, stamp=stamp)
        c.fire(t + 7 * MS, 2, 0xC1).publish(t + 8 * MS, t + 8 * MS + 50 * US, 2, 0xC2, stamp=t + 7 * MS)
        j.publish(t + 9 * MS, t + 9 * MS + 50 * US, 3, 0x33, stamp=stamp)
        t += 20 * MS
    events = _events(_timelines(tmp_path, a, c, j)["/j:/o"])

    # /x carries the run's stamp; /z only precedes it.
    assert events[("/a", "/x", "publish")].median_ms == pytest.approx(-8.0)
    assert events[("/a", "/x", "publish")].inferred == 0
    assert events[("/c", "/z", "publish")].median_ms == pytest.approx(-1.0)
    assert events[("/c", "/z", "publish")].inferred == events[("/c", "/z", "publish")].summary.count
