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

"""One latency record of a launch from the parts its compute units wrote.

Each unit analyzes its own trace against its own share of the design, so the parts hold disjoint
nodes; links and chains are those each unit saw. The merged record lists every part's nodes,
links and chains (a record two parts share keeps the one with more samples), sums the summary
counts (those of the node lists recounted), and keeps each unit's run under ``run.units``. The top-level run spans every unit's window.
A design node one unit reports unobserved and another observed is observed; a traced node one
unit could not match and another unit's design holds is no longer unmatched.

Plain Python with no ROS import: the studio reads records without a sourced workspace.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Optional

from .records import record_parts

# Run fields summed over the units.
_RUN_SUMS = ("processes", "overwritten_records", "invalid_communication_samples")


def read_latency_record(record: Path) -> dict[str, Any]:
    """The latency file of a record: a single file as written, a launch directory merged."""
    parts = []
    for path in record_parts(Path(record)):
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        data.setdefault("run", {}).setdefault("compute_unit", path.stem if Path(record).is_dir() else None)
        parts.append(data)
    if not parts:
        raise ValueError(f"{record} holds no latency part")
    return parts[0] if len(parts) == 1 and not Path(record).is_dir() else merge_latency_parts(parts)


def merge_latency_parts(parts: list[dict[str, Any]]) -> dict[str, Any]:
    """One latency file from the parts of one launch, in the order given."""
    schemas = {part.get("schema") for part in parts}
    if len(schemas) != 1:
        raise ValueError(f"the parts of a launch have different schemas: {sorted(map(str, schemas))}")
    nodes: dict[str, dict[str, Any]] = {}
    for part in parts:
        for node in part.get("nodes") or []:
            path = node.get("node_path")
            if path not in nodes:
                nodes[path] = node
    observed = set(nodes)
    unobserved = [
        path
        for path in _unique(p for part in parts for p in part.get("unobserved_nodes") or [])
        if path not in observed
    ]
    unmatched = [
        entry
        for entry in _unique_by(
            (e for part in parts for e in part.get("unmatched_nodes") or []), lambda e: e.get("node")
        )
        if entry.get("node") not in observed
    ]
    merged: dict[str, Any] = {
        "schema": parts[0].get("schema"),
        "mode": next((part.get("mode") for part in parts if part.get("mode")), None),
        "run": _merge_runs([part.get("run") or {} for part in parts]),
        "summary": _sum_counts([part.get("summary") or {} for part in parts]),
        "nodes": list(nodes.values()),
        "links": _most_samples(
            (link for part in parts for link in part.get("links") or []),
            lambda link: (link.get("topic"), link.get("publisher"), link.get("subscriber")),
        ),
        "chains": _most_samples(
            (chain for part in parts for chain in part.get("chains") or []),
            lambda chain: (chain.get("from"), chain.get("to")),
        ),
        "unobserved_nodes": unobserved,
        "unmatched_nodes": unmatched,
    }
    # Counts of the node sets follow the merged lists.
    for field, values in (
        ("observed_nodes", merged["nodes"]),
        ("unobserved_nodes", unobserved),
        ("nodes_not_in_design", unmatched),
    ):
        if field in merged["summary"]:
            merged["summary"][field] = len(values)
    if "processes" in parts[0]:
        merged["processes"] = [p for part in parts for p in part.get("processes") or []]
    return merged


def _merge_runs(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """The launch's run: the earliest start to the latest end, the units' own runs under ``units``."""
    run: dict[str, Any] = {}
    launches = {r.get("launch") for r in runs if r.get("launch")}
    if len(launches) == 1:
        run["launch"] = launches.pop()
    for field, pick in (("started", min), ("window_start", min), ("window_end", max)):
        values = [r[field] for r in runs if isinstance(r.get(field), str)]
        if values:
            run[field] = pick(values)
    for field in ("window_s", "window_wall_s"):
        values = [r[field] for r in runs if isinstance(r.get(field), (int, float))]
        if values:
            run[field] = max(values)
    clocks = [r["clock"] for r in runs if isinstance(r.get("clock"), dict)]
    if clocks:
        run["clock"] = max(clocks, key=lambda c: c.get("samples") or 0)
    probes = [r.get("probe") for r in runs if "probe" in r]
    if probes:
        run["probe"] = all(probes) if all(p is not None for p in probes) else None
    tracer = next((r["tracer"] for r in runs if r.get("tracer")), None)
    if tracer is not None:
        run["tracer"] = tracer
    for field in _RUN_SUMS:
        values = [r[field] for r in runs if isinstance(r.get(field), (int, float))]
        if values:
            run[field] = sum(values)
    run["units"] = runs
    return run


def _sum_counts(summaries: list[dict[str, Any]]) -> dict[str, Any]:
    """Numbers summed key by key, nested objects alike."""
    total: dict[str, Any] = {}
    for summary in summaries:
        for key, value in summary.items():
            if isinstance(value, dict):
                total[key] = _sum_counts([total.get(key) or {}, value])
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                total[key] = total.get(key, 0) + value
            else:
                total.setdefault(key, value)
    return total


def _most_samples(records: Iterable[dict[str, Any]], key) -> list[dict[str, Any]]:
    kept: dict[Any, dict[str, Any]] = {}
    for record in records:
        k = key(record)
        held = kept.get(k)
        if held is None or (record.get("count") or 0) > (held.get("count") or 0):
            kept[k] = record
    return list(kept.values())


def _unique(values: Iterable[Any]) -> list[Any]:
    return list(dict.fromkeys(values))


def _unique_by(values: Iterable[dict[str, Any]], key) -> list[dict[str, Any]]:
    seen: dict[Optional[Any], dict[str, Any]] = {}
    for value in values:
        seen.setdefault(key(value), value)
    return list(seen.values())
