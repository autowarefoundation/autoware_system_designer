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

"""Per-node statistics from trace records: rates, process time, response, link communication.

The unit of analysis is the node. Each publish is attributed to the trigger that
immediately precedes it on its thread (a take, a timer fire, or, when the input
arrives without a DDS hop, the upstream publish), and the time between them is
the node's process time. Intra-process hops are folded into the downstream
node's process time and carry no transport of their own.

A take is matched to the publish of its message by topic and source timestamp:
the DDS source timestamp lies inside the publish call. Publisher gids are not
comparable across processes under every RMW, so they only break ties. On agnocast
the topic and the entry id name the message. A message agnocast's bridge carried
to or from ROS is matched to the publish of the node it came from; the bridge is
no node of the analysis.

Records are ordered and matched in wall time; every duration is taken through
the analysis clock, which is ROS time when the system ran on ``/clock``.

A publish recorded with its message's stamp gives the stamp age of the output,
the publish time in the analysis clock minus the stamp; a take recorded with its
stamp, or matched to such a publish, gives the stamp age of the link. Stamps are ROS time, so a stamp age
spans everything since the data was stamped, upstream nodes included.
"""

from __future__ import annotations

import logging
import math
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Optional, Union

from ...agnocast import is_bridge_node
from ...special_topics import special_topics
from .clock import Clock, WallClock
from .node_graph import NodeGraph, NodeInfo
from .trace_reader import TRANSPORT_AGNOCAST, TRANSPORT_ROS, Endpoint, TraceSet

logger = logging.getLogger(__name__)

NS_PER_MS = 1_000_000
NS_PER_S = 1_000_000_000

# A take, timer fire or upstream intra-process publish older than this cannot be
# the trigger; a publish from an untraced callback keeps no stale marker.
TRIGGER_HORIZON_NS = 1 * NS_PER_S
# An input older than this is not part of the response to an output.
RESPONSE_HORIZON_NS = 5 * NS_PER_S
# Communication values outside this range come from unrelated clocks and are dropped.
COMM_LIMIT_NS = 10 * NS_PER_S
# Stamp ages outside [0, limit] come from unrelated clocks or stamps that are no data time.
AGE_LIMIT_NS = 10 * NS_PER_S
# Records this far before the window feed thread state without being counted.
PREROLL_NS = 1 * NS_PER_S
# Tolerance around a publish call when placing a source timestamp inside it.
MATCH_SLACK_NS = 200_000
# A take on agnocast may be recorded this long before the publish call of its entry.
ENTRY_LEAD_NS = 100 * NS_PER_MS
# A publish call longer than this is not searched for a source timestamp.
MATCH_SPAN_LIMIT_NS = 1 * NS_PER_S
# Bridges a message may cross on its way.
MAX_BRIDGES = 4

# A link with one end on agnocast and the other on ROS.
TRANSPORT_BRIDGED = "bridged"

# What became of a node's process over the window.
STATE_RUNNING = "running"
STATE_EXITED = "exited"
STATE_NOT_INITIALIZED = "not_initialized"


# ---- summaries ---------------------------------------------------------------


@dataclass(slots=True)
class Summary:
    count: int
    min_ms: float
    mean_ms: float
    max_ms: float
    sd_ms: float
    p99_ms: Optional[float] = None

    def as_dict(self) -> dict:
        out = {
            "count": self.count,
            "min_ms": round(self.min_ms, 4),
            "mean_ms": round(self.mean_ms, 4),
            "max_ms": round(self.max_ms, 4),
            "sd_ms": round(self.sd_ms, 4),
        }
        if self.p99_ms is not None:
            out["p99_ms"] = round(self.p99_ms, 4)
        return out


def summarize(values_ns: list[int], *, p99: bool = False) -> Optional[Summary]:
    """Population summary in ms; with ``p99``, also the nearest-rank 99th percentile."""
    if not values_ns:
        return None
    n = len(values_ns)
    mean = sum(values_ns) / n
    var = sum((v - mean) ** 2 for v in values_ns) / n
    return Summary(
        count=n,
        min_ms=min(values_ns) / NS_PER_MS,
        mean_ms=mean / NS_PER_MS,
        max_ms=max(values_ns) / NS_PER_MS,
        sd_ms=math.sqrt(var) / NS_PER_MS,
        p99_ms=sorted(values_ns)[math.ceil(0.99 * n) - 1] / NS_PER_MS if p99 else None,
    )


# ---- events --------------------------------------------------------------------


@dataclass(slots=True)
class TakeEvent:
    t: int
    tid: int
    pid: int
    node: "NodeObs"
    topic: str
    gid: str
    source_ts: int
    dup: bool
    publisher: Optional["NodeObs"]
    in_window: bool
    # The publish call this message came out of, when one was traced.
    source_pub: Optional["PubEvent"] = None
    stamp_ns: Optional[int] = None
    entry_id: Optional[int] = None


@dataclass(slots=True)
class TimerEvent:
    t: int
    tid: int
    pid: int
    handle: int
    period_ns: Optional[int]
    in_window: bool


@dataclass(slots=True)
class Trigger:
    kind: str  # timer | input | unknown
    t: int
    topic: Optional[str] = None
    period_ns: Optional[int] = None
    intra: bool = False
    ref: Optional[object] = None

    def label(self) -> str:
        if self.kind == "timer":
            period = f"{self.period_ns / NS_PER_MS:g} ms" if self.period_ns else "?"
            return f"timer({period})"
        if self.kind == "input":
            return f"input({self.topic}, intra_process)" if self.intra else f"input({self.topic})"
        return "unknown"

    def key(self) -> tuple:
        return (self.kind, self.topic, self.period_ns, self.intra)


@dataclass(slots=True)
class PubEvent:
    t_in: int
    t_out: int
    tid: int
    pid: int
    node: "NodeObs"
    topic: str
    gid: str
    in_window: bool
    trigger: Optional[Trigger] = None
    exec_ns: Optional[int] = None
    stamp_ns: Optional[int] = None
    entry_id: Optional[int] = None


Event = Union[TakeEvent, TimerEvent, PubEvent]


# ---- observed node ---------------------------------------------------------------


@dataclass
class NodeObs:
    key: str
    fqn: str
    info: Optional[NodeInfo]
    pids: set[int] = field(default_factory=set)
    takes_by_topic: dict[str, list[TakeEvent]] = field(default_factory=dict)
    dup_takes: dict[str, int] = field(default_factory=dict)
    pubs_by_topic: dict[str, list[PubEvent]] = field(default_factory=dict)
    # Parallel sorted times of the two lists above, for bisection.
    take_times_by_topic: dict[str, list[int]] = field(default_factory=dict)
    pub_times_by_topic: dict[str, list[int]] = field(default_factory=dict)
    # Timer handles that triggered this node's outputs: (pid, handle) → period.
    timer_handles: dict[tuple[int, int], Optional[int]] = field(default_factory=dict)
    intra_inputs: set[str] = field(default_factory=set)
    # Output topics the design produces from a periodic process.
    periodic_outputs: set[str] = field(default_factory=set)
    last_arrival: dict[str, int] = field(default_factory=dict)
    # (output topic, input topic) → response values
    response: dict[tuple[str, str], list[int]] = field(default_factory=dict)
    # Topics the node created endpoints for, whether or not any message moved.
    subscribed: set[str] = field(default_factory=set)
    advertised: set[str] = field(default_factory=set)

    @property
    def path(self) -> Optional[str]:
        return self.info.path if self.info else None

    @property
    def matched(self) -> bool:
        return self.info is not None

    @property
    def initialized(self) -> bool:
        """The node got past construction: it owns an endpoint beyond the ones every node creates.

        Only topic endpoints are traced, so a node whose design declares no topic port is not judged.
        """
        if self.info is not None and not self.info.inputs and not self.info.outputs:
            return True
        return bool((self.subscribed | self.advertised) - special_topics().process)


@dataclass(slots=True)
class ProcessExit:
    """A traced process the runtime saw end: wall time and exit code."""

    pid: int
    t_ns: int
    exit_code: Optional[int]
    actor: Optional[str] = None


# ---- analysis -----------------------------------------------------------------------


@dataclass
class Analysis:
    window_start_ns: int
    window_end_ns: int
    clock: Clock = field(default_factory=WallClock)
    nodes: dict[str, NodeObs] = field(default_factory=dict)
    # (topic, publisher key or None, subscriber key) → communication values
    links: dict[tuple[str, Optional[str], str], list[int]] = field(default_factory=dict)
    # same keys → stamp ages of the takes that carried a stamp
    link_ages: dict[tuple[str, Optional[str], str], list[int]] = field(default_factory=dict)
    comm_invalid: int = 0
    # (topic, subscriber key) → takes on agnocast of a topic no traced process publishes on it
    untimed_takes: dict[tuple[str, str], int] = field(default_factory=dict)
    timer_fires: dict[tuple[int, int], int] = field(default_factory=dict)
    # (pid, handle) → key of the node first seen publishing after the timer fired
    timer_owner: dict[tuple[int, int], str] = field(default_factory=dict)
    # trigger event id → publishes it triggered (for chain tracing)
    pubs_by_trigger: dict[int, list[PubEvent]] = field(default_factory=dict)
    # publish event id → takes of that message
    takes_by_pub: dict[int, list[TakeEvent]] = field(default_factory=dict)
    overwritten_records: int = 0
    process_count: int = 0
    # pid → wall time of the process's last trace record
    process_last_ns: dict[int, int] = field(default_factory=dict)
    # pid → the exit the runtime reported, when it reported one
    process_exits: dict[int, ProcessExit] = field(default_factory=dict)
    # (pub | sub, topic, node key) → transports of its endpoints
    transports: dict[tuple[str, str, str], set[str]] = field(default_factory=dict)
    # Topics a traced process publishes on agnocast, the bridge included
    agnocast_outputs: set[str] = field(default_factory=set)

    def link_transport(self, topic: str, publisher: Optional[str], subscriber: str) -> Optional[str]:
        """Transport between two nodes by the endpoints they created; None while one has none."""
        ends = self.transports.get(("pub", topic, publisher or "")), self.transports.get(("sub", topic, subscriber))
        if not ends[0] or not ends[1]:
            return None
        common = ends[0] & ends[1]
        if TRANSPORT_AGNOCAST in common:
            return TRANSPORT_AGNOCAST
        return TRANSPORT_ROS if common else TRANSPORT_BRIDGED

    @property
    def window_s(self) -> float:
        return max(self.clock.elapsed(self.window_start_ns, self.window_end_ns), 0) / NS_PER_S

    @property
    def window_wall_s(self) -> float:
        return max(self.window_end_ns - self.window_start_ns, 0) / NS_PER_S

    def rate(self, count: int) -> Optional[float]:
        return count / self.window_s if self.window_s > 0 else None

    def unmatched_nodes(self) -> list[NodeObs]:
        return [n for n in self.nodes.values() if not n.matched]

    def matched_nodes(self) -> list[NodeObs]:
        return [n for n in self.nodes.values() if n.matched]

    def exit_of(self, node: NodeObs) -> Optional[ProcessExit]:
        """The earliest exit of the node's processes inside the window; exits after it are the shutdown."""
        exits = [
            self.process_exits[pid]
            for pid in node.pids
            if pid in self.process_exits and self.process_exits[pid].t_ns <= self.window_end_ns
        ]
        return min(exits, key=lambda e: e.t_ns) if exits else None

    def node_state(self, node: NodeObs) -> str:
        if self.exit_of(node) is not None:
            return STATE_EXITED
        if not node.initialized:
            return STATE_NOT_INITIALIZED
        return STATE_RUNNING

    def last_record_of(self, node: NodeObs) -> Optional[int]:
        times = [self.process_last_ns[pid] for pid in node.pids if pid in self.process_last_ns]
        return max(times) if times else None


def analyze(
    trace_set: TraceSet,
    graph: NodeGraph,
    window_start_ns: int,
    window_end_ns: int,
    clock: Optional[Clock] = None,
    exits: Optional[dict[int, ProcessExit]] = None,
) -> Analysis:
    analysis = Analysis(window_start_ns=window_start_ns, window_end_ns=window_end_ns, clock=clock or WallClock())
    analysis.overwritten_records = trace_set.total_overwritten()
    analysis.process_count = len(trace_set.processes)
    analysis.process_last_ns = {pid: proc.last_time() for pid, proc in trace_set.processes.items()}
    analysis.process_exits = {pid: exit_ for pid, exit_ in (exits or {}).items() if pid in trace_set.processes}
    nodes: dict[str, NodeObs] = analysis.nodes

    def obs_for(endpoint: Endpoint) -> NodeObs:
        info = graph.node_for_fqn(endpoint.fqn)
        key = info.path if info else endpoint.fqn
        node = nodes.get(key)
        if node is None:
            node = NodeObs(key=key, fqn=endpoint.fqn, info=info)
            if info is not None:
                node.intra_inputs = graph.intra_inputs(info)
                node.periodic_outputs = {
                    topic for topic in info.outputs if graph.declared_trigger(info, topic).kind == "periodic"
                }
            nodes[key] = node
        node.pids.add(endpoint.pid)
        return node

    for proc in trace_set.processes.values():
        for endpoint in proc.endpoints.values():
            node = obs_for(endpoint)
            (node.subscribed if endpoint.kind == "sub" else node.advertised).add(endpoint.topic)
            analysis.transports.setdefault((endpoint.kind, endpoint.topic, node.key), set()).add(endpoint.transport)
            if endpoint.kind == "pub" and endpoint.transport == TRANSPORT_AGNOCAST:
                analysis.agnocast_outputs.add(endpoint.topic)

    # A gid is process-local under some RMWs, so a publisher is only looked up by gid on its topic.
    gid_owner: dict[tuple[str, str], NodeObs] = {}
    for proc in trace_set.processes.values():
        for endpoint in proc.endpoints.values():
            if endpoint.kind == "pub" and endpoint.gid:
                gid_owner[(endpoint.gid, endpoint.topic)] = obs_for(endpoint)

    per_process = [_process_events(proc, analysis, obs_for) for proc in trace_set.processes.values()]
    index = _PublishIndex(event for events in per_process for event in events if isinstance(event, PubEvent))
    for events in per_process:
        for event in events:
            if isinstance(event, TakeEvent):
                _match_take(event, index, gid_owner, graph)
    bridges = {key for key, node in nodes.items() if node.info is None and is_bridge_node(node.fqn)}
    if bridges:
        per_process = _without_bridges(per_process, bridges)
        for key in bridges:
            del nodes[key]
    _drop_untraced_bridge_times(per_process, analysis, bridges)
    for events in per_process:
        _scan_process(events, analysis)

    for node in nodes.values():
        for topic, takes in node.takes_by_topic.items():
            takes.sort(key=lambda e: e.t)
            node.take_times_by_topic[topic] = [e.t for e in takes]
        for topic, pubs in node.pubs_by_topic.items():
            pubs.sort(key=lambda e: e.t_in)
            node.pub_times_by_topic[topic] = [e.t_in for e in pubs]
    for takes in analysis.takes_by_pub.values():
        takes.sort(key=lambda e: e.t)
    return analysis


def _without_bridges(per_process: list[list[Event]], bridges: set[str]) -> list[list[Event]]:
    """The events of the other nodes, each take of a bridged message matched to the publish it came from.

    A take whose way through the bridge was not traced to its end has no publisher and no communication time.
    """
    # Bridge publish → the take of the message it passes on, made on the same thread.
    relayed: dict[int, TakeEvent] = {}
    kept: list[list[Event]] = []
    for events in per_process:
        latest: dict[tuple[int, str], TakeEvent] = {}
        others: list[Event] = []
        for event in events:
            if isinstance(event, TimerEvent) or event.node.key not in bridges:
                others.append(event)
            elif isinstance(event, TakeEvent):
                latest[(event.tid, event.topic)] = event
            elif (take := latest.pop((event.tid, event.topic), None)) is not None:
                relayed[id(event)] = take
        kept.append(others)
    for events in kept:
        for event in events:
            if not isinstance(event, TakeEvent):
                continue
            for _ in range(MAX_BRIDGES):
                origin = relayed.get(id(event.source_pub))
                if origin is None:
                    break
                event.source_pub, event.publisher = origin.source_pub, origin.publisher
                event.source_ts = origin.source_ts
            if event.publisher is not None and event.publisher.key in bridges:
                event.source_pub, event.publisher, event.source_ts = None, None, 0
    return kept


def _drop_untraced_bridge_times(per_process: list[list[Event]], analysis: Analysis, bridges: set[str]) -> None:
    """Clears the source time of ROS takes that came over a bridge outside the trace.

    One bridge serves the units of a host, so a unit may not trace it: a take from no traced publisher, of a
    topic a node of the unit publishes on agnocast, holds the time of the bridge's publish. Where the bridge's
    publisher is traced, such a take comes from a ROS publisher outside the trace and its time is valid.
    """
    topics: set[str] = set()
    traced: set[str] = set()
    for (kind, topic, node), transports in analysis.transports.items():
        if kind != "pub":
            continue
        if node in bridges:
            if TRANSPORT_ROS in transports:
                traced.add(topic)
        elif TRANSPORT_AGNOCAST in transports:
            topics.add(topic)
    topics -= traced
    for events in per_process:
        for event in events:
            if (
                isinstance(event, TakeEvent)
                and event.entry_id is None
                and event.publisher is None
                and event.topic in topics
            ):
                event.source_ts = 0


class _PublishIndex:
    """Publishes of every topic ordered by entry time, for placing source timestamps.

    Every publish call that contains the source timestamp is a candidate; the
    scan reaches back over the longest call of the topic. A same-process gid
    picks among overlapping candidates, the nearest call midpoint otherwise.
    Publishes on agnocast are found by their entry id, which starts over when a
    topic lost all its endpoints: the nearest in time is the one, within
    ENTRY_LEAD_NS before the publish and COMM_LIMIT_NS after it.
    """

    def __init__(self, pubs) -> None:
        self._by_topic: dict[str, tuple[list[int], list[PubEvent], int]] = {}
        self._by_entry: dict[tuple[str, int], list[PubEvent]] = {}
        grouped: dict[str, list[PubEvent]] = {}
        for pub in pubs:
            if pub.entry_id is not None:
                self._by_entry.setdefault((pub.topic, pub.entry_id), []).append(pub)
                continue
            grouped.setdefault(pub.topic, []).append(pub)
        for topic, events in grouped.items():
            events.sort(key=lambda e: e.t_in)
            span = max((e.t_out - e.t_in for e in events), default=0)
            self._by_topic[topic] = ([e.t_in for e in events], events, min(max(span, 0), MATCH_SPAN_LIMIT_NS))

    def entry(self, topic: str, entry_id: int, t: int) -> Optional[PubEvent]:
        near = (p for p in self._by_entry.get((topic, entry_id), ()) if -ENTRY_LEAD_NS <= t - p.t_in <= COMM_LIMIT_NS)
        return min(near, key=lambda p: abs(t - p.t_in), default=None)

    def match(self, topic: str, source_ts: int, gid: str = "", pid: Optional[int] = None) -> Optional[PubEvent]:
        entry = self._by_topic.get(topic)
        if entry is None or source_ts <= 0:
            return None
        t_ins, events, span = entry
        index = bisect_right(t_ins, source_ts + MATCH_SLACK_NS) - 1
        earliest = source_ts - MATCH_SLACK_NS - span
        candidates: list[PubEvent] = []
        for position in range(index, -1, -1):
            pub = events[position]
            if pub.t_in < earliest:
                break
            if pub.t_in - MATCH_SLACK_NS <= source_ts <= pub.t_out + MATCH_SLACK_NS:
                candidates.append(pub)
        if not candidates:
            return None
        if len(candidates) > 1 and gid:
            same = [p for p in candidates if p.pid == pid and p.gid == gid]
            if same:
                candidates = same
        return min(candidates, key=lambda p: abs(source_ts - (p.t_in + p.t_out) // 2))


def _match_take(
    take: TakeEvent, index: _PublishIndex, gid_owner: dict[tuple[str, str], NodeObs], graph: NodeGraph
) -> None:
    if take.entry_id is not None:
        pub = index.entry(take.topic, take.entry_id, take.t)
        if pub is not None:
            take.source_pub, take.publisher = pub, pub.node
            # A subscriber may take the message before the publish call is recorded.
            take.source_ts = min(pub.t_in, take.t)
        return
    pub = index.match(take.topic, take.source_ts, take.gid, take.pid)
    if pub is not None:
        take.source_pub = pub
        take.publisher = pub.node
        same_pid = pub.pid == take.pid
    else:
        take.publisher = gid_owner.get((take.gid, take.topic))
        same_pid = take.publisher is not None and take.pid in take.publisher.pids and len(take.publisher.pids) == 1
    take.dup = _is_duplicate(take.node, take.publisher, same_pid, graph, take.topic)


def _is_duplicate(
    take_node: NodeObs, publisher: Optional[NodeObs], same_pid: bool, graph: NodeGraph, topic: str
) -> bool:
    """An inter-process copy of a message the node already received intra-process."""
    if publisher is None or not same_pid:
        return False
    if take_node.info is None or publisher.info is None:
        return False
    if graph.link(topic, publisher.info.path, take_node.info.path) is not None:
        return graph.is_intra_link(topic, publisher.info.path, take_node.info.path)
    return take_node.info.intra_process and publisher.info.intra_process


def _process_events(proc, analysis: Analysis, obs_for) -> list[Event]:
    t0 = analysis.window_start_ns - PREROLL_NS
    t1 = analysis.window_end_ns
    process_topics = special_topics().process
    events: list[Event] = []

    for take in proc.takes:
        if take.t < t0 or take.t > t1:
            continue
        endpoint = proc.endpoint(take.handle, take.t)
        if endpoint is None or endpoint.topic in process_topics:
            continue
        events.append(
            TakeEvent(
                t=take.t,
                tid=take.tid,
                pid=take.pid,
                node=obs_for(endpoint),
                topic=endpoint.topic,
                gid=take.gid,
                source_ts=take.source_ts,
                dup=False,
                publisher=None,
                in_window=take.t >= analysis.window_start_ns,
                stamp_ns=take.stamp_ns,
                entry_id=take.entry_id,
            )
        )

    for fire in proc.timers:
        if fire.t < t0 or fire.t > t1:
            continue
        info = proc.timer(fire.handle, fire.t)
        events.append(
            TimerEvent(
                t=fire.t,
                tid=fire.tid,
                pid=fire.pid,
                handle=fire.handle,
                period_ns=info.period_ns if info else None,
                in_window=fire.t >= analysis.window_start_ns,
            )
        )
        if fire.t >= analysis.window_start_ns:
            key = (fire.pid, fire.handle)
            analysis.timer_fires[key] = analysis.timer_fires.get(key, 0) + 1

    for pub in proc.publishes:
        if pub.t_in < t0 or pub.t_in > t1:
            continue
        endpoint = proc.endpoint(pub.handle, pub.t_in)
        if endpoint is None or endpoint.topic in process_topics:
            continue
        node = obs_for(endpoint)
        events.append(
            PubEvent(
                t_in=pub.t_in,
                t_out=pub.t_out,
                tid=pub.tid,
                pid=pub.pid,
                node=node,
                topic=endpoint.topic,
                gid=endpoint.gid,
                in_window=pub.t_in >= analysis.window_start_ns,
                stamp_ns=pub.stamp_ns,
                entry_id=pub.entry_id,
            )
        )

    events.sort(key=_event_time)
    return events


def _event_time(event: Event) -> int:
    return event.t_in if isinstance(event, PubEvent) else event.t


def _scan_process(events: list[Event], analysis: Analysis) -> None:
    elapsed = analysis.clock.elapsed
    last_marker: dict[int, Union[TakeEvent, TimerEvent]] = {}
    recent_pubs: dict[str, Deque[PubEvent]] = {}
    # Intra-process readers of a topic within this process.
    intra_readers: dict[str, list[NodeObs]] = {}
    seen_nodes: set[str] = set()

    def note_node(node: NodeObs) -> None:
        if node.key in seen_nodes:
            return
        seen_nodes.add(node.key)
        for topic in node.intra_inputs:
            intra_readers.setdefault(topic, []).append(node)

    for event in events:
        if isinstance(event, TakeEvent):
            note_node(event.node)
            if event.dup:
                if event.in_window:
                    event.node.dup_takes[event.topic] = event.node.dup_takes.get(event.topic, 0) + 1
                continue
            last_marker[event.tid] = event
            event.node.last_arrival[event.topic] = event.t
            if event.in_window:
                event.node.takes_by_topic.setdefault(event.topic, []).append(event)
                if event.source_pub is not None:
                    analysis.takes_by_pub.setdefault(id(event.source_pub), []).append(event)
                _note_link(analysis, event)

        elif isinstance(event, TimerEvent):
            last_marker[event.tid] = event

        else:
            node = event.node
            note_node(node)
            marker = last_marker.get(event.tid)
            own = _own_marker(marker, node, analysis, event.t_in)
            upstream = _latest_intra_upstream(node, recent_pubs, event.t_in, analysis)
            trigger = _choose_trigger(own, upstream, node, event.topic, analysis)
            event.trigger = trigger
            if trigger.kind != "unknown":
                event.exec_ns = elapsed(trigger.t, event.t_in)
                if trigger.ref is not None:
                    analysis.pubs_by_trigger.setdefault(id(trigger.ref), []).append(event)
            if event.in_window:
                node.pubs_by_topic.setdefault(event.topic, []).append(event)
                for topic, t_arrival in node.last_arrival.items():
                    delta = elapsed(t_arrival, event.t_in)
                    if 0 <= delta <= RESPONSE_HORIZON_NS:
                        node.response.setdefault((event.topic, topic), []).append(delta)
            recent = recent_pubs.setdefault(event.topic, deque(maxlen=256))
            recent.append(event)
            for reader in intra_readers.get(event.topic, []):
                if reader is not node:
                    reader.last_arrival[event.topic] = event.t_in


def _latest_intra_upstream(
    node: NodeObs, recent_pubs: dict[str, Deque[PubEvent]], t_in: int, analysis: Analysis
) -> Optional[PubEvent]:
    best: Optional[PubEvent] = None
    for topic in node.intra_inputs:
        recent = recent_pubs.get(topic)
        if not recent:
            continue
        for candidate in reversed(recent):
            if candidate.node is node:
                continue
            if candidate.t_in >= t_in:
                continue
            if analysis.clock.elapsed(candidate.t_in, t_in) > TRIGGER_HORIZON_NS:
                break
            if best is None or candidate.t_in > best.t_in:
                best = candidate
            break
    return best


def _choose_trigger(
    own: Optional[Union[TakeEvent, TimerEvent]],
    upstream: Optional[PubEvent],
    node: NodeObs,
    topic: str,
    analysis: Analysis,
) -> Trigger:
    """The later of the node's own thread marker and an intra-process upstream publish.

    A timer marker belongs to no node in rcl; it is attributed through the publish
    that follows it on the same thread, so a timer marker counts as the node's own.
    An unclaimed timer left on the thread by another node's callback is not credited
    to an output the design drives from an input when such an upstream is in reach.
    """
    if isinstance(own, TimerEvent) and upstream is not None and not _timer_claimable(own, node, topic, analysis):
        own = None
    own_t = own.t if own is not None else None
    up_t = upstream.t_in if upstream is not None else None
    if own is not None and (up_t is None or own_t >= up_t):
        if isinstance(own, TimerEvent):
            node.timer_handles[(own.pid, own.handle)] = own.period_ns
            analysis.timer_owner.setdefault((own.pid, own.handle), node.key)
            return Trigger(kind="timer", t=own.t, period_ns=own.period_ns, ref=own)
        return Trigger(kind="input", t=own.t, topic=own.topic, ref=own)
    if upstream is not None:
        return Trigger(kind="input", t=upstream.t_in, topic=upstream.topic, intra=True, ref=upstream)
    return Trigger(kind="unknown", t=0)


# A timer the node already owns stays its own; a timer nobody owns yet is claimed
# for an output the design makes periodic, or by a node the design does not know.
def _timer_claimable(marker: TimerEvent, node: NodeObs, topic: str, analysis: Analysis) -> bool:
    if analysis.timer_owner.get((marker.pid, marker.handle)) == node.key:
        return True
    return node.info is None or topic in node.periodic_outputs


def stamp_age(analysis: Analysis, t_ns: int, stamp_ns: Optional[int]) -> Optional[int]:
    """Age of a stamp at wall time ``t_ns`` in the analysis clock; None out of range or without one."""
    if not stamp_ns:
        return None
    age = analysis.clock.at(t_ns) - stamp_ns
    return age if 0 <= age <= AGE_LIMIT_NS else None


def _note_link(analysis: Analysis, take: TakeEvent) -> None:
    publisher_key = take.publisher.key if take.publisher is not None else None
    stamp = take.stamp_ns or (take.source_pub.stamp_ns if take.source_pub is not None else None)
    if stamp:
        age = stamp_age(analysis, take.t, stamp)
        if age is not None:
            analysis.link_ages.setdefault((take.topic, publisher_key, take.node.key), []).append(age)
    if take.source_ts <= 0:
        analysis.comm_invalid += 1
        if take.entry_id is not None and take.topic not in analysis.agnocast_outputs:
            key = (take.topic, take.node.key)
            analysis.untimed_takes[key] = analysis.untimed_takes.get(key, 0) + 1
        return
    comm = analysis.clock.elapsed(take.source_ts, take.t)
    if comm < -COMM_LIMIT_NS or comm > COMM_LIMIT_NS:
        analysis.comm_invalid += 1
        return
    analysis.links.setdefault((take.topic, publisher_key, take.node.key), []).append(comm)


# A take marker is the node's own when the same node took it. A timer belongs to
# no node in rcl, so a timer marker is the node's own unless an earlier publish
# already attributed that timer to another node. A marker older than the trigger
# horizon is stale: the publish came from a callback the tracer does not see.
def _own_marker(marker: Optional[Union[TakeEvent, TimerEvent]], node: NodeObs, analysis: Analysis, t_in: int):
    if marker is None:
        return None
    if analysis.clock.elapsed(marker.t, t_in) > TRIGGER_HORIZON_NS:
        return None
    if isinstance(marker, TimerEvent):
        owner = analysis.timer_owner.get((marker.pid, marker.handle))
        return marker if owner is None or owner == node.key else None
    return marker if marker.node is node else None
