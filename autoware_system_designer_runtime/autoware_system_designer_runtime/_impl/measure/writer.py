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

"""The ``autoware_system_designer/latency/2`` file.

Records are keyed by node path and topic, never by process name or unique_id.
The file is the whole result of a measurement; ``summary`` carries the counts a
consumer needs to judge a run without walking the records. Every duration and
rate is in the run's clock (``run.clock``): ROS time when the system ran on
``/clock``, wall time otherwise. An output or link whose publishes carried their
message's stamp (stamp ages on) has ``stamp_age``, with its 99th percentile;
``stamp_chains`` are the chains those stamps identify, from the endpoint a stamp
first appeared at to each later output that published it again. ``timelines``
place the events behind each run of a gate joining several inputs relative to
that run.

The file is one JSON object.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence, Union

from ...measurement_schema import LATENCY_SCHEMA
from .chains import ChainSummary
from .detect import NodeDiff, diff_node, observed_trigger
from .node_graph import NodeGraph
from .node_stats import NS_PER_MS, STATE_EXITED, STATE_NOT_INITIALIZED, Analysis, NodeObs, stamp_age, summarize
from .stamp_chains import StampChainSummary
from .timelines import Timeline

TRACER_VERSION = "0.1.0"


def _iso(t_ns: int) -> str:
    return datetime.fromtimestamp(t_ns / 1e9, tz=timezone.utc).isoformat()


def _node_record(graph: NodeGraph, analysis: Analysis, node: NodeObs, diff: NodeDiff) -> dict[str, Any]:
    inputs = []
    for topic in sorted(set(node.takes_by_topic) | set(node.dup_takes)):
        count = len(node.takes_by_topic.get(topic, []))
        record: dict[str, Any] = {"topic": topic, "count": count, "rate_hz": _round(analysis.rate(count))}
        if topic in node.intra_inputs:
            record["intra_process"] = True
        if node.dup_takes.get(topic):
            record["duplicate_count"] = node.dup_takes[topic]
        inputs.append(record)

    timers = []
    for (pid, handle), period_ns in sorted(node.timer_handles.items(), key=lambda item: item[1] or 0):
        if analysis.timer_owner.get((pid, handle)) != node.key:
            continue
        fires = analysis.timer_fires.get((pid, handle), 0)
        timers.append(
            {
                "period_ms": _round(period_ns / NS_PER_MS) if period_ns else None,
                "count": fires,
                "rate_hz": _round(analysis.rate(fires)),
            }
        )

    outputs = []
    for topic in sorted(node.pubs_by_topic):
        pubs = node.pubs_by_topic[topic]
        record = {"topic": topic, "count": len(pubs), "rate_hz": _round(analysis.rate(len(pubs)))}
        observed = observed_trigger(node, topic)
        if observed is not None:
            record["trigger"] = observed.as_dict()
            record["trigger_distribution"] = observed.distribution
        exec_summary = summarize([p.exec_ns for p in pubs if p.exec_ns is not None])
        if exec_summary is not None:
            record["exec"] = exec_summary.as_dict()
        ages = [age for p in pubs if (age := stamp_age(analysis, p.t_in, p.stamp_ns)) is not None]
        age_summary = summarize(ages, p99=True)
        if age_summary is not None:
            record["stamp_age"] = age_summary.as_dict()
        responses = []
        for (out_topic, in_topic), values in sorted(node.response.items()):
            if out_topic != topic:
                continue
            summary = summarize(values)
            if summary is not None:
                responses.append({"from": in_topic, **summary.as_dict()})
        if responses:
            record["response"] = responses
        outputs.append(record)

    record = {
        "node_path": node.path,
        "process": _process_record(analysis, node),
        "inputs": inputs,
        "timers": timers,
        "outputs": outputs,
        "declared_diff": [row.as_dict() for row in diff.rows],
    }
    notes: dict[str, list[str]] = {}
    if diff.never_subscribed:
        notes["declared_input_never_subscribed"] = diff.never_subscribed
    if diff.never_taken:
        notes["declared_trigger_never_taken"] = diff.never_taken
    if diff.never_advertised:
        notes["declared_output_never_advertised"] = diff.never_advertised
    if diff.feeds_nothing:
        notes["input_feeds_nothing_declared"] = diff.feeds_nothing
    if diff.undeclared_inputs:
        notes["input_not_in_design"] = diff.undeclared_inputs
    if notes:
        record["notes"] = notes
    return record


def _round(value: Optional[float], digits: int = 4) -> Optional[float]:
    return None if value is None else round(value, digits)


def _process_record(analysis: Analysis, node: NodeObs) -> dict[str, Any]:
    """What became of the node's process: its state over the window, last trace record and exit."""
    record: dict[str, Any] = {"pids": sorted(node.pids), "state": analysis.node_state(node)}
    last = analysis.last_record_of(node)
    if last is not None:
        record["last_record"] = _iso(last)
    exit_ = analysis.exit_of(node)
    if exit_ is not None:
        record["exit"] = {"at": _iso(exit_.t_ns), "code": exit_.exit_code}
        if exit_.actor:
            record["exit"]["actor"] = exit_.actor
    return record


def _link_records(graph: NodeGraph, analysis: Analysis) -> list[dict[str, Any]]:
    """Links with their communication time and stamp age; a link without a valid communication time
    carries its stamp age alone, a design link without a message its transport alone."""
    records: list[dict[str, Any]] = []
    timed: set[tuple[str, Optional[str], str]] = set()
    keys = set(analysis.links) | set(analysis.link_ages)
    for topic, publisher, subscriber in sorted(keys, key=lambda key: (key[0], key[1] or "", key[2])):
        summary = summarize(analysis.links.get((topic, publisher, subscriber), []))
        age_summary = summarize(analysis.link_ages.get((topic, publisher, subscriber), []), p99=True)
        if summary is None and age_summary is None:
            continue
        record: dict[str, Any] = {"topic": topic}
        if publisher is not None:
            record["publisher"] = _path_of(analysis, publisher)
        record["subscriber"] = _path_of(analysis, subscriber)
        transport = analysis.link_transport(topic, publisher, subscriber)
        if transport is not None:
            record["transport"] = transport
        if summary is not None:
            record.update(summary.as_dict())
        if age_summary is not None:
            record["stamp_age"] = age_summary.as_dict()
        records.append(record)
        timed.add((topic, publisher, subscriber))
    for (topic, subscriber), count in sorted(analysis.untimed_takes.items()):
        records.append({"topic": topic, "subscriber": _path_of(analysis, subscriber), "untimed_takes": count})
    for link in graph.links:
        if link.intra_process:
            records.append(
                {"topic": link.topic, "publisher": link.publisher, "subscriber": link.subscriber, "intra_process": True}
            )
            continue
        transport = analysis.link_transport(link.topic, link.publisher, link.subscriber)
        if transport is not None and (link.topic, link.publisher, link.subscriber) not in timed:
            records.append(
                {
                    "topic": link.topic,
                    "publisher": _path_of(analysis, link.publisher),
                    "subscriber": _path_of(analysis, link.subscriber),
                    "transport": transport,
                }
            )
    return records


def _links_by_transport(graph: NodeGraph, analysis: Analysis) -> dict[str, int]:
    """Design links per transport, those whose two ends were seen; ``intra_process`` for the ones without."""
    counts = Counter(
        "intra_process" if link.intra_process else analysis.link_transport(link.topic, link.publisher, link.subscriber)
        for link in graph.links
    )
    counts.pop(None, None)
    return dict(sorted(counts.items()))


def _path_of(analysis: Analysis, key: str) -> str:
    node = analysis.nodes.get(key)
    return node.path if node is not None and node.path else key


def build_latency_file(
    graph: NodeGraph,
    analysis: Analysis,
    chains: list[ChainSummary],
    *,
    mode: Optional[str],
    probe: bool,
    started_ns: Optional[int] = None,
    stamp_chains: Sequence[StampChainSummary] = (),
    timelines: Sequence[Timeline] = (),
) -> tuple[dict[str, Any], dict[str, NodeDiff]]:
    diffs = {node.key: diff_node(graph, analysis, node) for node in analysis.matched_nodes()}
    nodes = []
    for node in sorted(analysis.matched_nodes(), key=lambda n: n.path or ""):
        record = _node_record(graph, analysis, node, diffs[node.key])
        # A node seen only through its infrastructure endpoints (containers) has nothing to say.
        if record["inputs"] or record["timers"] or record["outputs"] or record["declared_diff"]:
            nodes.append(record)
    unmatched = [
        {
            "node": node.fqn,
            "pids": sorted(node.pids),
            "publishes": sum(len(p) for p in node.pubs_by_topic.values()),
            "takes": sum(len(t) for t in node.takes_by_topic.values()),
        }
        for node in sorted(analysis.unmatched_nodes(), key=lambda n: n.fqn)
    ]
    observed_paths = {node.path for node in analysis.matched_nodes()}
    unobserved = sorted(set(graph.nodes) - observed_paths)
    output_status = Counter(row.status for diff in diffs.values() for row in diff.rows)
    node_states = Counter(record["process"]["state"] for record in nodes)
    data = {
        "schema": LATENCY_SCHEMA,
        "mode": mode,
        "run": {
            "started": _iso(started_ns or analysis.window_start_ns),
            "window_start": _iso(analysis.window_start_ns),
            "window_end": _iso(analysis.window_end_ns),
            "window_s": _round(analysis.window_s, 3),
            "window_wall_s": _round(analysis.window_wall_s, 3),
            "clock": analysis.clock.as_dict(),
            "probe": probe,
            "tracer": TRACER_VERSION,
            "processes": analysis.process_count,
            "overwritten_records": analysis.overwritten_records,
            "invalid_communication_samples": analysis.comm_invalid,
        },
        "summary": {
            "design_nodes": len(graph.nodes),
            "observed_nodes": len(observed_paths),
            "unobserved_nodes": len(unobserved),
            "nodes_exited": node_states[STATE_EXITED],
            "nodes_not_initialized": node_states[STATE_NOT_INITIALIZED],
            "nodes_not_in_design": len(unmatched),
            "outputs_by_status": dict(sorted(output_status.items())),
            "links_by_transport": _links_by_transport(graph, analysis),
        },
        "nodes": nodes,
        "links": _link_records(graph, analysis),
        "chains": [chain.as_dict() for chain in chains],
        "stamp_chains": [chain.as_dict() for chain in stamp_chains],
        "timelines": [timeline.as_dict() for timeline in timelines],
        "unobserved_nodes": unobserved,
        "unmatched_nodes": unmatched,
    }
    return data, diffs


def write_latency_file(data: dict[str, Any], path: Union[str, Path]) -> Path:
    """Write the latency file as JSON; a reader of the record directory never sees it half written."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}.part")
    partial.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(partial, path)
    return path
