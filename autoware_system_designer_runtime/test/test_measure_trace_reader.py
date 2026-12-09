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

"""The trace reader mirrors the tracer's on-disk layout and tolerates unfinished slots."""

import pytest

from autoware_system_designer_runtime._impl.measure.trace_reader import FLAG_CLOCK_LAST, read_trace_dir, read_trace_file

from .measure_fixtures import MS, T0, TraceBuilder, gid


def test_records_and_names_round_trip(tmp_path):
    b = TraceBuilder(pid=11)
    b.pub(0x10, "/a", "/x", gid(1)).sub(0x20, "/b", "/x").timer(0x30, 20 * MS)
    b.fire(T0 + 1 * MS, tid=5, handle=0x30)
    b.publish(T0 + 2 * MS, T0 + 2 * MS + 100, tid=5, handle=0x10)
    b.take(T0 + 3 * MS, tid=6, handle=0x20, source_ts=T0 + 2 * MS + 50, gid=gid(1), flags=0, seq=7)
    path = b.write(tmp_path, unfinished=1)

    proc = read_trace_file(path)
    assert proc.pid == 11
    assert proc.claimed == 4 and proc.capacity == 4 and proc.overwritten == 0 and proc.retained_from_ns is None
    assert [t.t for t in proc.timers] == [T0 + 1 * MS]
    assert proc.publishes[0].t_out - proc.publishes[0].t_in == 100
    take = proc.takes[0]
    assert take.source_ts == T0 + 2 * MS + 50 and take.gid == gid(1) and take.seq == 7
    assert proc.endpoint(0x10, T0 + 2 * MS).topic == "/x"
    assert proc.endpoint(0x20, T0).fqn == "/b"
    assert proc.timer(0x30, T0).period_ns == 20 * MS
    assert proc.record_count == 3  # the unfinished slot is skipped


def test_a_wrapped_ring_holds_the_latest_records(tmp_path):
    b = TraceBuilder(pid=12)
    # Claims 5 and 6 of a ring of 3 sit in slots 2 and 0, claim 4 in slot 1.
    for i in (6, 4, 5):
        b.fire(T0 + i * MS, tid=1, handle=0x1)
    path = b.write(tmp_path, capacity=3)
    data = bytearray(path.read_bytes())
    data[32:40] = (7).to_bytes(8, "little")  # count
    path.write_bytes(bytes(data))

    proc = read_trace_file(path)
    assert proc.capacity == 3 and proc.claimed == 7 and proc.overwritten == 4
    assert [fire.t for fire in proc.timers] == [T0 + 4 * MS, T0 + 5 * MS, T0 + 6 * MS]
    assert proc.retained_from_ns == T0 + 4 * MS


def test_handle_reuse_resolves_by_time(tmp_path):
    b = TraceBuilder(pid=13)
    b.pub(0x10, "/a", "/x", gid(1), t=T0).pub(0x10, "/a", "/z", gid(2), t=T0 + 10 * MS)
    b.publish(T0 + 1 * MS, T0 + 1 * MS, tid=1, handle=0x10)
    b.publish(T0 + 11 * MS, T0 + 11 * MS, tid=1, handle=0x10)
    path = b.write(tmp_path)

    proc = read_trace_file(path)
    assert proc.endpoint(0x10, T0 + 1 * MS).topic == "/x"
    assert proc.endpoint(0x10, T0 + 11 * MS).topic == "/z"


def test_directory_reader_skips_foreign_files(tmp_path):
    TraceBuilder(pid=21).pub(0x1, "/a", "/x", gid(1)).publish(T0, T0, 1, 0x1).write(tmp_path)
    (tmp_path / "junk.trace").write_bytes(b"not a trace file at all, definitely not")

    trace_set = read_trace_dir(tmp_path)
    assert list(trace_set.processes) == [21]
    assert trace_set.publishers_by_gid[gid(1)].fqn == "/a"
    assert trace_set.time_span() == (T0, T0)


def test_bad_magic_is_rejected(tmp_path):
    path = tmp_path / "1.trace"
    path.write_bytes(b"X" * 64)
    with pytest.raises(ValueError):
        read_trace_file(path)


def test_only_the_claimed_records_of_a_capacity_sized_file_are_read(tmp_path):
    from .measure_fixtures import T0, TraceBuilder

    path = TraceBuilder(77).fire(T0, 1, 0xA).write(tmp_path, capacity=1 << 16)
    # The tracer sizes the file for its capacity; the reader stops at the claimed count.
    with path.open("r+b") as handle:
        handle.truncate(64 + (1 << 16) * 64)
    proc = read_trace_file(path)
    assert proc.capacity == 1 << 16 and proc.claimed == 1 and len(proc.timers) == 1


def test_clock_records_carry_their_flags(tmp_path):
    from .measure_fixtures import T0, TraceBuilder

    TraceBuilder(78).clock(T0, 5, flags=0).clock(T0 + 10, 5, flags=FLAG_CLOCK_LAST).write(tmp_path)
    clocks = read_trace_file(tmp_path / "78.trace").clocks
    assert [(c.ros_ns, c.flags) for c in clocks] == [(5, 0), (5, FLAG_CLOCK_LAST)]


def test_clock_records_are_read_and_merged_by_wall_time(tmp_path):
    TraceBuilder(pid=31).clock(T0 + 2 * MS, 5_000).clock(T0 + 0 * MS, 4_000).write(tmp_path)
    TraceBuilder(pid=32).clock(T0 + 1 * MS, 4_000, tid=3, handle=0xC2).write(tmp_path)

    trace_set = read_trace_dir(tmp_path)
    proc = trace_set.processes[31]
    assert [(s.t, s.ros_ns) for s in proc.clocks] == [(T0, 4_000), (T0 + 2 * MS, 5_000)]
    assert proc.record_count == 2
    merged = trace_set.clock_samples()
    assert [(s.pid, s.ros_ns) for s in merged] == [(31, 4_000), (32, 4_000), (31, 5_000)]
    assert merged[1].handle == 0xC2


def test_a_take_carries_its_stamp_in_the_gid_tail(tmp_path):
    publisher = "ab" * 16 + "00" * 8  # a 16-byte gid
    b = TraceBuilder(pid=11).sub(0x20, "/b", "/x")
    b.take(T0 + 3 * MS, tid=6, handle=0x20, source_ts=T0 + 2 * MS, gid=publisher, stamp=T0 - 40 * MS)
    b.take(T0 + 4 * MS, tid=6, handle=0x20, source_ts=T0 + 3 * MS, gid=publisher)
    proc = read_trace_file(b.write(tmp_path))
    stamped, plain = proc.takes
    assert stamped.stamp_ns == T0 - 40 * MS and stamped.gid == publisher
    assert plain.stamp_ns is None and plain.gid == publisher


def test_publish_and_take_stamps_read_alike_when_negative(tmp_path):
    a = TraceBuilder(pid=12).pub(0x30, "/a", "/x", "ab" * 16)
    a.publish(T0, T0 + 1 * MS, tid=1, handle=0x30, stamp=-5 * MS)
    a.sub(0x31, "/a", "/y").take(T0 + 2 * MS, tid=1, handle=0x31, source_ts=T0, gid="cd" * 16, stamp=-5 * MS)
    proc = read_trace_file(a.write(tmp_path))
    assert proc.publishes[0].stamp_ns == proc.takes[0].stamp_ns == -5 * MS
