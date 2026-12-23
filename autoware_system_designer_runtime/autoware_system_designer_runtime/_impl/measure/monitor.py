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

"""Live and recorded rates of a running system from the tracer's counters.

A reading sums the counts of every endpoint per key (node, ``in`` / ``out`` /
``timer``, topic or timer label), endpoints and processes that ended included,
so the totals of a key never fall over a run; rates and mean latencies are the
difference of two readings (``rates_record.rates_between``).
Nothing subscribes to a topic: publishes and takes are the ones the nodes make
through rcl or on agnocast, so a publish that reaches intra-process readers only is
not seen. Agnocast's bridge repeats the messages of its topics; its endpoints do not count.

Per node: input topics with take rate and mean communication time (take minus
DDS source timestamp, none on agnocast), output topics with publish rate and mean callback time
(publish minus the thread's latest take or timer fire), both with their transport on agnocast,
timers with fire rate.
rcl timers belong to no node; a timer is listed under its process until a fire
of it leads to a publish, from then on under the node of that publish with the
fires since. Each timer has a key of its own: its label is its period and its
rank among the timers of that period under the same owner.

A publisher's measured bytes and an endpoint's stamp ages start from zero with
each endpoint; a reading sums them the same way, those of ended endpoints at
their last reading.

The recorder appends a reading to the run's ``rates.jsonl`` at a fixed
interval and once more at shutdown, so a past run's rates can be read back.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Union

from ...agnocast import is_bridge_node
from ...rates_record import NO_EXTRAS, Counters, Extras, Key, RatesWriter, Sample, rates_between
from ...special_topics import special_topics
from .node_graph import NodeGraph
from .stats_reader import ProcessStats, SlotCounters, StatsDir, counts_since
from .trace_reader import TRANSPORT_AGNOCAST, Endpoint, TimerInfo

logger = logging.getLogger(__name__)

# Interval of the samples in a run's rates record.
RECORD_INTERVAL_S = 10.0


def _add_extras(totals: dict[Key, Extras], key: Key, values: Extras) -> None:
    if values == NO_EXTRAS:
        return
    held = totals.get(key)
    totals[key] = (
        values if held is None else (held[0] + values[0], held[1] + values[1], held[2] + values[2], held[3] + values[3])
    )


def _add(totals: dict[Key, Counters], key: Key, count: int, lat_sum: int, lat_count: int, last_ns: int) -> None:
    held = totals.get(key)
    if held is None:
        totals[key] = (count, lat_sum, lat_count, last_ns)
    else:
        totals[key] = (held[0] + count, held[1] + lat_sum, held[2] + lat_count, max(held[3], last_ns))


@dataclass
class _Timer:
    """One timer between its creation and its end."""

    t_init: int
    owner: str
    rank: int
    pinned: bool = False  # owned by a node
    seen: int = 0  # fires at the latest reading
    skipped: int = 0  # fires before it was pinned, left out of the node's key


@dataclass
class _Process:
    # Totals of the endpoints that ended, per key.
    retired: dict[Key, Counters] = field(default_factory=dict)
    retired_extras: dict[Key, Extras] = field(default_factory=dict)
    # Per slot, the endpoint and its extras at the latest reading.
    seen_extras: dict[int, tuple[Any, Extras]] = field(default_factory=dict)
    # Live timers by slot.
    timers: dict[int, _Timer] = field(default_factory=dict)


class RateMonitor:
    """Reads the counters of a trace directory into per-key totals over the run."""

    def __init__(self, trace_dir: Union[str, Path], graph: Optional[NodeGraph] = None, *, alive=None) -> None:
        self._dir = StatsDir(trace_dir, **({"alive": alive} if alive is not None else {}))
        self._graph = graph
        self._paths: dict[str, str] = {}
        # Final totals of the processes that ended.
        self._ended: dict[Key, Counters] = {}
        self._ended_extras: dict[Key, Extras] = {}
        self._untracked_ended = 0
        self._processes: dict[int, _Process] = {}
        # Ranks in use per (owner, period).
        self._ranks: dict[tuple[str, int], set[int]] = {}
        # Keys of the agnocast endpoints seen over the run.
        self._agnocast: set[Key] = set()

    def close(self) -> None:
        self._dir.close()

    def read(self) -> Sample:
        procs = self._dir.refresh(self._retire)
        sample = Sample(
            t_ns=time.time_ns(),
            totals=dict(self._ended),
            untracked=self._untracked_ended,
            extras=dict(self._ended_extras),
        )
        for proc in procs.values():
            sample.untracked += self._accumulate(proc, sample.totals, sample.extras)
        sample.processes = len(procs)
        sample.agnocast = set(self._agnocast)
        return sample

    def rates(self, before: Sample, after: Sample) -> dict[str, Any]:
        """Per-node rates over the interval between two readings, ordered by node."""
        return rates_between(before, after)

    def node_key(self, fqn: str) -> str:
        """Design path of a node, its fully qualified name when the design does not know it."""
        key = self._paths.get(fqn)
        if key is None:
            info = self._graph.node_for_fqn(fqn) if self._graph is not None else None
            key = self._paths[fqn] = info.path if info is not None else fqn
        return key

    def _retire(self, proc: ProcessStats) -> None:
        self._untracked_ended += self._accumulate(proc, self._ended, self._ended_extras)
        state = self._processes.pop(proc.pid, None)
        for slot, timer in (state.timers if state is not None else {}).items():
            entry = proc.names.get(slot)
            if isinstance(entry, TimerInfo):
                self._release(timer, entry.period_ns)

    def _accumulate(self, proc: ProcessStats, totals: dict[Key, Counters], extras: dict[Key, Extras]) -> int:
        """Adds one process's endpoints to ``totals`` and ``extras``; returns its endpoints without counters."""
        state = self._processes.setdefault(proc.pid, _Process())
        counters = proc.read()
        names = proc.read_names()
        for entry, counts in proc.take_ended():
            self._end(proc.pid, state, entry, counts)
        for key, counts in state.retired.items():
            _add(totals, key, *counts)
        for key, values in state.retired_extras.items():
            _add_extras(extras, key, values)
        for index, slot in counters.slots.items():
            entry = names.get(index)
            if entry is None:
                continue
            counts = counts_since(entry.base, (slot.count, slot.lat_sum_ns, slot.lat_count, slot.last_ns))
            if isinstance(entry, TimerInfo):
                timer = self._timer(proc.pid, state, entry)
                output = names.get(slot.next_slot) if slot.next_slot is not None else None
                if not timer.pinned and isinstance(output, Endpoint) and output.kind == "pub":
                    self._pin(timer, entry.period_ns, self.node_key(output.fqn))
                timer.seen = counts[0]
                key = self._timer_key(timer, entry)
                _add(totals, key, *self._timer_counts(timer, counts))
                continue
            key = self._endpoint_key(entry)
            if key is not None:
                _add(totals, key, *counts)
                self._note_extras(state, index, entry, slot, extras, key)
        return counters.dropped

    @staticmethod
    def _note_extras(
        state: _Process, index: int, entry: Any, slot: SlotCounters, extras: dict[Key, Extras], key: Key
    ) -> None:
        values = (slot.bytes_sum, slot.bytes_count, slot.age_sum_ns, slot.age_count)
        state.seen_extras[index] = (entry, values)
        _add_extras(extras, key, values)

    def _end_extras(self, state: _Process, entry: Any, key: Key) -> None:
        """Keeps the extras an ended endpoint had at the latest reading."""
        seen = state.seen_extras.get(entry.slot)
        if seen is not None and seen[0] is entry:
            _add_extras(state.retired_extras, key, seen[1])
            del state.seen_extras[entry.slot]

    def _end(self, pid: int, state: _Process, entry: Union[Endpoint, TimerInfo], counts: Counters) -> None:
        """Moves the counts of an endpoint whose slot went to another one to the retired totals."""
        if isinstance(entry, TimerInfo):
            timer = self._timer(pid, state, entry)
            key = self._timer_key(timer, entry)
            _add(state.retired, key, *self._timer_counts(timer, counts))
            self._release(timer, entry.period_ns)
            del state.timers[entry.slot]
            return
        key = self._endpoint_key(entry)
        if key is not None:
            _add(state.retired, key, *counts)
            self._end_extras(state, entry, key)

    def _endpoint_key(self, entry: Endpoint) -> Optional[Key]:
        if entry.topic in special_topics().process or is_bridge_node(entry.fqn):
            return None
        key = self.node_key(entry.fqn), "in" if entry.kind == "sub" else "out", entry.topic
        if entry.transport == TRANSPORT_AGNOCAST:
            self._agnocast.add(key)
        return key

    # ---- timers ------------------------------------------------------------------

    def _timer(self, pid: int, state: _Process, entry: TimerInfo) -> _Timer:
        timer = state.timers.get(entry.slot)
        if timer is None or timer.t_init != entry.t_init:
            owner = f"(process {pid})"
            timer = state.timers[entry.slot] = _Timer(entry.t_init, owner, self._claim(owner, entry.period_ns))
        return timer

    def _pin(self, timer: _Timer, period_ns: int, node: str) -> None:
        """Hands a timer to the node it publishes for; the fires read so far stay out of the node's key."""
        self._release(timer, period_ns)
        timer.owner, timer.rank, timer.pinned = node, self._claim(node, period_ns), True
        timer.skipped = timer.seen

    @staticmethod
    def _timer_key(timer: _Timer, entry: TimerInfo) -> Key:
        return timer.owner, "timer", (entry.period_ns, timer.rank)

    @staticmethod
    def _timer_counts(timer: _Timer, counts: Counters) -> Counters:
        fires = max(counts[0] - timer.skipped, 0)
        return (fires, 0, 0, counts[3] if fires else 0)

    def _claim(self, owner: str, period_ns: int) -> int:
        used = self._ranks.setdefault((owner, period_ns), set())
        rank = next(n for n in range(len(used) + 1) if n not in used)
        used.add(rank)
        return rank

    def _release(self, timer: _Timer, period_ns: int) -> None:
        used = self._ranks.get((timer.owner, period_ns))
        if used is not None:
            used.discard(timer.rank)
            if not used:
                del self._ranks[(timer.owner, period_ns)]


class RatesRecorder:
    """Appends a reading of the monitor to the run's rates record every interval, and once at close."""

    def __init__(self, monitor: RateMonitor, path: Union[str, Path], *, interval_s: float = RECORD_INTERVAL_S) -> None:
        self._monitor = monitor
        self._interval_s = interval_s
        self._writer = RatesWriter(path, interval_s=interval_s)

    async def run(self) -> None:
        while True:
            self.sample()
            await asyncio.sleep(self._interval_s)

    def sample(self) -> None:
        try:
            self._writer.write(self._monitor.read())
        except Exception:  # noqa: BLE001
            logger.exception("recording the rates failed")

    def close(self) -> None:
        """Records the final totals; called once every process has ended."""
        self.sample()
        self._writer.close()
