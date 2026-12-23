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

"""Stamp chains: from the endpoint a stamp first appeared at to each output that published it again."""

import pytest

from autoware_system_designer_runtime._impl.measure.node_graph import NodeGraph
from autoware_system_designer_runtime._impl.measure.node_stats import analyze
from autoware_system_designer_runtime._impl.measure.stamp_chains import trace_stamp_chains
from autoware_system_designer_runtime._impl.measure.trace_reader import read_trace_dir

from .measure_fixtures import MS, T0, S, TraceBuilder, chain_design, gid

US = 1_000
G16 = "ab" * 16 + "00" * 8  # a gid that leaves the take's stamp bytes free


def _analysis(tmp_path, *builders):
    for builder in builders:
        builder.write(tmp_path)
    return analyze(read_trace_dir(tmp_path), NodeGraph.from_system_structure(chain_design()), T0, T0 + 1 * S)


def test_a_carried_stamp_chains_the_publish_to_the_output_that_publishes_it_again(tmp_path):
    a = TraceBuilder(100).timer(0xA1, 20 * MS).pub(0xA2, "/a", "/x", G16)
    b = TraceBuilder(200).sub(0xB1, "/b", "/x").pub(0xB2, "/b", "/y", gid(2))
    t = T0
    for k in range(10):
        stamp = t - 5 * MS
        a.fire(t, 1, 0xA1)
        a.publish(t + 1 * MS, t + 1 * MS + 50 * US, 1, 0xA2, stamp=stamp)
        b.take(t + 1 * MS + 500 * US, 2, 0xB1, t + 1 * MS + 20 * US, G16, stamp=stamp)
        # /b carries the stamp on even messages and renews it on odd ones.
        b.publish(t + 4 * MS, t + 4 * MS + 50 * US, 2, 0xB2, stamp=stamp if k % 2 == 0 else t + 4 * MS)
        t += 20 * MS
    chains = {(c.source, c.target): c for c in trace_stamp_chains(_analysis(tmp_path, a, b))}

    chain = chains[("/a:/x", "/b:/y")]
    assert not chain.from_take and chain.path == ["/a", "/b"] and chain.hops == 1
    assert chain.summary.count == 5 and chain.summary.mean_ms == pytest.approx(3.0)
    # A renewed stamp roots a chain of its own, with nothing published again.
    assert set(chains) == {("/a:/x", "/b:/y")}


def test_a_stamp_taken_from_an_untraced_publisher_roots_at_the_take(tmp_path):
    b = TraceBuilder(200).sub(0xB1, "/b", "/x").pub(0xB2, "/b", "/y", gid(2))
    t = T0
    for _ in range(10):
        stamp = t - 30 * MS
        b.take(t, 2, 0xB1, t - 100 * US, G16, stamp=stamp)
        b.publish(t + 2 * MS, t + 2 * MS + 50 * US, 2, 0xB2, stamp=stamp)
        t += 20 * MS
    (chain,) = trace_stamp_chains(_analysis(tmp_path, b))

    assert (chain.source, chain.target) == ("/b:/x", "/b:/y")
    assert chain.from_take and chain.hops == 0 and chain.summary.mean_ms == pytest.approx(2.0)
    assert chain.as_dict()["from_take"] is True


@pytest.mark.parametrize("carried", [True, False])
def test_a_stamp_from_a_node_with_unstamped_agnocast_inputs_roots_at_the_take(tmp_path, carried):
    """/b publishes /y on agnocast; /c takes it over the bridge and publishes /z with its stamp."""
    bridge = "/agnocast_bridge_node_1_2"
    b = TraceBuilder(200).agnocast("pub", 0xB2, "/b", "/y")
    if carried:
        b.agnocast("sub", 0xB1, "/b", "/x")
    relay = TraceBuilder(400).agnocast("sub", 0xD1, bridge, "/y").pub(0xD2, bridge, "/y", G16)
    c = TraceBuilder(300).sub(0xC1, "/c", "/y").pub(0xC2, "/c", "/z", gid(3))
    for i in range(10):
        t = T0 + i * 20 * MS
        stamp = t - 5 * MS
        if carried:
            b.agnocast_take(t, 2, 0xB1, i)
        b.agnocast_publish(t + 2 * MS, 2, 0xB2, i)
        relay.agnocast_take(t + 2 * MS + 100 * US, 4, 0xD1, i)
        relay.publish(t + 2 * MS + 200 * US, t + 2 * MS + 250 * US, 4, 0xD2, stamp=stamp)
        c.take(t + 3 * MS, 3, 0xC1, t + 2 * MS + 220 * US, G16, stamp=stamp)
        c.publish(t + 7 * MS, t + 7 * MS + 50 * US, 3, 0xC2, stamp=stamp)
    (chain,) = trace_stamp_chains(_analysis(tmp_path, b, relay, c))

    assert chain.target == "/c:/z" and chain.summary.count == 10
    if carried:
        assert (chain.source, chain.from_take, chain.path) == ("/c:/y", True, ["/c"])
        assert chain.summary.mean_ms == pytest.approx(4.0)
    else:
        assert (chain.source, chain.from_take, chain.path) == ("/b:/y", False, ["/b", "/c"])
        assert chain.summary.mean_ms == pytest.approx(5.0)
