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

"""On-disk system measurement record contract.

A record is one JSON object per run of one mode, or one part per compute unit of a launch read back
merged (``latency_merge``). It refers to the system structure by name only: a node by its path, an
output or input by node path and topic, never by ``unique_id``. The aliases below name the record shapes
for the writer and for readers of the JSON.

Plain Python with no ROS import.
"""

from __future__ import annotations

from typing import Any, Dict, TypedDict

# Schema id of the record, its last segment the major version.
# latency/1: ``processes[]`` keyed by node path and process name, ``links[]``.
# latency/2: ``nodes[]`` with inputs, timers and outputs keyed by topic, ``links[]``, ``chains[]``.
#   Optional fields added since: ``stamp_age`` of outputs and links, ``stamp_chains``, ``timelines``,
#   ``size`` of outputs with ``bps`` and ``peak_bps``, ``compute_unit`` of nodes and ``publisher_unit`` of links in a
#   merged record.
LATENCY_SCHEMA_V1 = "autoware_system_designer/latency/1"
LATENCY_SCHEMA = "autoware_system_designer/latency/2"
LATENCY_SCHEMAS = (LATENCY_SCHEMA_V1, LATENCY_SCHEMA)


class SizeRecord(TypedDict, total=False):
    """Message size of one output over the window: publishes measured, their mean size in bytes, the
    load in bytes per second, and the highest load over one second of the window; payload without
    protocol overhead."""

    count: int
    mean_bytes: float
    bps: float
    peak_bps: float


# Duration summary in milliseconds: count, min_ms, mean_ms, max_ms, sd_ms, and p99_ms of a stamp age.
SummaryRecord = Dict[str, Any]

# One output of a node: topic, count, rate_hz, and when observed trigger, exec, stamp_age, response, size.
OutputRecord = Dict[str, Any]

# One node: node_path, process, inputs, timers, outputs, declared_diff, notes.
NodeRecord = Dict[str, Any]

# One link: topic, publisher, subscriber with its communication time summary, or intra_process.
LinkRecord = Dict[str, Any]

# schema / mode / run / summary / nodes / links / chains / stamp_chains / timelines envelope of one run.
MeasurementRecord = Dict[str, Any]


def output_key(node_path: str, topic: str) -> str:
    """Key of one output across records and the views that read them."""
    return f"{node_path}|{topic}"


__all__ = [
    "LATENCY_SCHEMA",
    "LATENCY_SCHEMA_V1",
    "LATENCY_SCHEMAS",
    "LinkRecord",
    "MeasurementRecord",
    "NodeRecord",
    "OutputRecord",
    "SizeRecord",
    "SummaryRecord",
    "output_key",
]
