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

"""Timelines of joining gates: where each event upstream of one run happened, relative to that run.

An anchor is an output the design fires from two or more input topics. Every
publish of it is one run; from the run, each declared trigger input is walked
back to the message the node last took on it, the publish that message came
from, and on through that publisher's own declared triggers, to the events
without a traced upstream (a bag player, a clock, another compute unit). The
time of every event reached, minus the time of the run, is one sample of that
event's offset; an event branches reach in several instances counts the
latest. The offsets of an anchor keep the phase between its branches that a
sum of per-hop latencies loses; the median offset is the typical run, which a
branch that now and then delivers an older frame does not pull.

An input the node never took rides a transport the tracer does not see. The
walk then continues to the publish on that topic carrying the same header
stamp, else to the latest publish before (an intra-process input), else through
the design's publisher of the topic without an event of its own. Samples found
past such a step are counted as inferred.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from typing import Optional

from .node_graph import NodeGraph, NodeInfo
from .node_stats import NS_PER_MS, RESPONSE_HORIZON_NS, Analysis, NodeObs, PubEvent, Summary, summarize

# Events one run may reach; a walk past this is cut.
MAX_EVENTS_PER_RUN = 256

KIND_PUBLISH = "publish"
KIND_TAKE = "take"


@dataclass
class TimelineEvent:
    node: str
    topic: str
    kind: str  # publish | take
    summary: Summary
    median_ms: float
    inferred: int = 0

    def as_dict(self) -> dict:
        out: dict = {"node": self.node, "topic": self.topic, "kind": self.kind}
        out.update(self.summary.as_dict())
        out["median_ms"] = round(self.median_ms, 4)
        if self.inferred:
            out["inferred"] = self.inferred
        return out


@dataclass
class Timeline:
    anchor: str  # <node_path>:<topic>
    runs: int
    events: list[TimelineEvent] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"anchor": self.anchor, "runs": self.runs, "events": [e.as_dict() for e in self.events]}


class _Index:
    """In-window publishes by topic in time order, and by topic and stamp."""

    def __init__(self, analysis: Analysis) -> None:
        self.by_topic: dict[str, list[PubEvent]] = {}
        self.by_stamp: dict[tuple[str, int], list[PubEvent]] = {}
        for node in analysis.matched_nodes():
            for topic, pubs in node.pubs_by_topic.items():
                self.by_topic.setdefault(topic, []).extend(pubs)
                for pub in pubs:
                    if pub.stamp_ns:
                        self.by_stamp.setdefault((topic, pub.stamp_ns), []).append(pub)
        for pubs in self.by_topic.values():
            pubs.sort(key=lambda p: p.t_in)
        self.times = {topic: [p.t_in for p in pubs] for topic, pubs in self.by_topic.items()}

    def latest(self, topic: str, t: int) -> Optional[PubEvent]:
        pubs = self.by_topic.get(topic)
        if not pubs:
            return None
        at = bisect_right(self.times[topic], t) - 1
        return pubs[at] if at >= 0 else None

    def stamped(self, topic: str, stamp: Optional[int], t: int) -> Optional[PubEvent]:
        if not stamp:
            return None
        candidates = [p for p in self.by_stamp.get((topic, stamp), []) if p.t_in <= t]
        return max(candidates, key=lambda p: p.t_in) if candidates else None


def trace_timelines(analysis: Analysis, graph: NodeGraph) -> list[Timeline]:
    index = _Index(analysis)
    by_path = {node.path: node for node in analysis.matched_nodes() if node.path}
    timelines: list[Timeline] = []
    for node in analysis.matched_nodes():
        if node.info is None:
            continue
        for topic, pubs in sorted(node.pubs_by_topic.items()):
            trigger = graph.declared_trigger(node.info, topic)
            if trigger.kind != "input" or len(trigger.topics) < 2:
                continue
            timeline = _timeline(analysis, graph, index, by_path, node, topic, pubs)
            if timeline is not None:
                timelines.append(timeline)
    timelines.sort(key=lambda t: t.anchor)
    return timelines


def _timeline(
    analysis: Analysis,
    graph: NodeGraph,
    index: _Index,
    by_path: dict[str, NodeObs],
    node: NodeObs,
    topic: str,
    pubs: list[PubEvent],
) -> Optional[Timeline]:
    offsets: dict[tuple[str, str, str], list[int]] = {}
    inferred: dict[tuple[str, str, str], int] = {}
    runs = 0
    for pub in pubs:
        reached = _walk_run(analysis, graph, index, by_path, pub)
        if not reached:
            continue
        runs += 1
        for key, (t, guessed) in reached.items():
            offsets.setdefault(key, []).append(analysis.clock.elapsed(pub.t_in, t))
            if guessed:
                inferred[key] = inferred.get(key, 0) + 1
    if not runs:
        return None
    events = []
    for key, values in offsets.items():
        summary = summarize(values)
        if summary is not None:
            median = sorted(values)[len(values) // 2] / NS_PER_MS
            events.append(TimelineEvent(key[0], key[1], key[2], summary, median, inferred.get(key, 0)))
    events.sort(key=lambda e: (e.median_ms, e.node, e.topic, e.kind))
    return Timeline(f"{node.path}:{topic}", runs, events)


def _walk_run(
    analysis: Analysis,
    graph: NodeGraph,
    index: _Index,
    by_path: dict[str, NodeObs],
    anchor: PubEvent,
) -> dict[tuple[str, str, str], tuple[int, bool]]:
    """Every event behind one run: (node path, topic, kind) → (wall time, inferred)."""
    reached: dict[tuple[str, str, str], tuple[int, bool]] = {}
    seen: set[tuple[str, str, int]] = set()
    elapsed = analysis.clock.elapsed

    # An event two branches reach in different instances keeps the latest one.
    def note(key: tuple[str, str, str], t: int, guessed: bool) -> bool:
        if key in reached:
            if t > reached[key][0]:
                reached[key] = (t, guessed)
            return True
        if len(reached) >= MAX_EVENTS_PER_RUN:
            return False
        reached[key] = (t, guessed)
        return True

    # (node observed, node in the design, output topic, time bound, stamp, inferred)
    stack: list[tuple[Optional[NodeObs], NodeInfo, str, int, Optional[int], bool]] = []

    # A publisher outside the design has no place on its timeline.
    def publish(pub: PubEvent, guessed: bool) -> None:
        if pub.node.path is None:
            return
        if not note((pub.node.path, pub.topic, KIND_PUBLISH), pub.t_in, guessed):
            return
        if pub.node.info is not None:
            stack.append((pub.node, pub.node.info, pub.topic, pub.t_in, pub.stamp_ns, guessed))

    publish(anchor, False)
    while stack:
        obs, info, out_topic, t, stamp, guessed = stack.pop()
        if (info.path, out_topic, t) in seen or len(seen) >= MAX_EVENTS_PER_RUN:
            continue
        seen.add((info.path, out_topic, t))
        trigger = graph.declared_trigger(info, out_topic)
        if trigger.kind != "input":
            continue
        for topic in trigger.topics:
            take = _last_take(obs, topic, t, elapsed)
            if take is not None:
                if note((info.path, topic, KIND_TAKE), take.t, guessed) and take.source_pub is not None:
                    publish(take.source_pub, guessed)
                continue
            upstream = index.stamped(topic, stamp, t)
            step_guessed = guessed
            if upstream is None:
                latest = index.latest(topic, t)
                if latest is not None and elapsed(latest.t_in, t) <= RESPONSE_HORIZON_NS:
                    upstream = latest
                    intra = obs is not None and topic in obs.intra_inputs
                    step_guessed = guessed or not intra
            if upstream is not None:
                publish(upstream, step_guessed)
                continue
            for link in graph.links:
                if link.topic != topic or link.subscriber != info.path:
                    continue
                publisher = graph.nodes.get(link.publisher)
                if publisher is not None:
                    stack.append((by_path.get(publisher.path), publisher, topic, t, stamp, True))
    return reached


def _last_take(obs: Optional[NodeObs], topic: str, t: int, elapsed):
    if obs is None:
        return None
    takes = obs.takes_by_topic.get(topic)
    if not takes:
        return None
    for take in reversed(takes):
        if take.t > t:
            continue
        return take if elapsed(take.t, t) <= RESPONSE_HORIZON_NS else None
    return None
