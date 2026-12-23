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

"""Chains identified by message stamps: from where a stamp entered to each output that published it again.

A recorded stamp value is one message's data time. A publish of a stamp is
walked back to where the value entered: through the take of that value its node
made before the publish, to the publish that message came from, or through the
intra-process publish that triggered it, until a node published the value
without having taken it (it stamped the message, or took the value under
another stamp) or took it from a publish that was not traced (a bag player,
another compute unit). Agnocast records hold no stamp: a node that took such a
message may have carried its stamp, so the walk does not go past the node's
publishes and starts at the take of them. The time from that origin to the
publish is one sample of the chain between them. Equal stamps without such a walk are separate
messages (nodes stamping one ``/clock`` value); a gate that renews the stamp
ends its chain and the output it stamps starts a new one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Union

from .node_stats import Analysis, NodeObs, PubEvent, Summary, TakeEvent, summarize

# A stamp value carried by more endpoints than this is no single message's (a constant stamp).
MAX_ENDPOINTS_PER_STAMP = 64


@dataclass
class StampChainSummary:
    source: str  # <node_path>:<topic> of the root publish, or of the take the stamp entered by
    target: str  # <node_path>:<topic>
    from_take: bool
    summary: Summary
    path: list[str] = field(default_factory=list)

    @property
    def hops(self) -> int:
        return max(len(self.path) - 1, 0)

    def as_dict(self) -> dict:
        out: dict = {"from": self.source, "to": self.target, "hops": self.hops}
        if self.from_take:
            out["from_take"] = True
        out.update(self.summary.as_dict())
        out["path"] = self.path
        return out


def _node_key(node: NodeObs) -> str:
    return node.path or node.key


def _time(event: Union[PubEvent, TakeEvent]) -> int:
    return event.t_in if isinstance(event, PubEvent) else event.t


def _stamp_of(take: TakeEvent) -> Optional[int]:
    return take.stamp_ns or (take.source_pub.stamp_ns if take.source_pub is not None else None)


def _unstamped_readers(analysis: Analysis) -> set[str]:
    """Keys of the nodes that took a message on agnocast whose stamp is not known."""
    return {
        node.key
        for node in analysis.nodes.values()
        if any(
            take.entry_id is not None and not _stamp_of(take)
            for takes in node.takes_by_topic.values()
            for take in takes
        )
    }


def trace_stamp_chains(analysis: Analysis) -> list[StampChainSummary]:
    by_stamp: dict[int, list[Union[PubEvent, TakeEvent]]] = {}
    for node in analysis.matched_nodes():
        for pubs in node.pubs_by_topic.values():
            for pub in pubs:
                if pub.stamp_ns:
                    by_stamp.setdefault(pub.stamp_ns, []).append(pub)
        for takes in node.takes_by_topic.values():
            for take in takes:
                stamp = _stamp_of(take)
                if stamp:
                    by_stamp.setdefault(stamp, []).append(take)

    unstamped = _unstamped_readers(analysis)
    samples: dict[tuple[str, str], list[int]] = {}
    from_take: dict[tuple[str, str], bool] = {}
    paths: dict[tuple[str, str], list[str]] = {}
    for events in by_stamp.values():
        if len(events) > MAX_ENDPOINTS_PER_STAMP:
            continue
        events.sort(key=_time)
        takes = [e for e in events if isinstance(e, TakeEvent)]
        seen: set[tuple[str, str]] = set()
        for event in events:
            if not isinstance(event, PubEvent):
                continue
            walked = _walk(event, takes, unstamped)
            if walked is None:
                continue
            origin, path = walked
            key = (f"{_node_key(origin.node)}:{origin.topic}", f"{_node_key(event.node)}:{event.topic}")
            if key in seen:
                continue
            seen.add(key)
            samples.setdefault(key, []).append(analysis.clock.elapsed(_time(origin), event.t_in))
            from_take.setdefault(key, isinstance(origin, TakeEvent))
            paths.setdefault(key, path)

    chains: list[StampChainSummary] = []
    for key, values in samples.items():
        summary: Optional[Summary] = summarize(values)
        if summary is None:
            continue
        chains.append(StampChainSummary(key[0], key[1], from_take[key], summary, paths[key]))
    chains.sort(key=lambda c: (c.source, -c.hops, c.target))
    return chains


def _intra_upstream(event: Union[PubEvent, TakeEvent]) -> Optional[PubEvent]:
    """The intra-process publish of the same stamp that triggered a publish."""
    if not isinstance(event, PubEvent) or event.trigger is None or not event.trigger.intra:
        return None
    ref = event.trigger.ref
    return ref if isinstance(ref, PubEvent) and ref.stamp_ns == event.stamp_ns else None


def _walk(
    sink: PubEvent, takes: list[TakeEvent], unstamped: set[str]
) -> Optional[tuple[Union[PubEvent, TakeEvent], list[str]]]:
    """Where the sink's stamp entered and the nodes from there to the sink; None when the sink stamped it.

    A publish of an *unstamped* reader is no origin; the last take on the way is.
    """
    path = [_node_key(sink.node)]
    current: PubEvent = sink
    entry: Optional[tuple[TakeEvent, list[str]]] = None
    for _ in range(MAX_ENDPOINTS_PER_STAMP):
        upstream = _intra_upstream(current)
        if upstream is not None:
            current = upstream
            path.append(_node_key(current.node))
            continue
        take = next((t for t in reversed(takes) if t.node is current.node and t.t <= current.t_in), None)
        if take is None:
            break
        if take.source_pub is None:
            return take, path[::-1]
        entry = take, path[::-1]
        current = take.source_pub
        path.append(_node_key(current.node))
    if current is sink:
        return None
    if current.node.key in unstamped:
        return entry
    return current, path[::-1]
