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

"""Schema ids of the on-disk system measurement record.

A record is one JSON object per run of one mode, or one part per compute unit of a launch read back
merged (``latency_merge``). It refers to the system structure by name only: a node by its path, an
output or input by node path and topic, never by ``unique_id``.

Plain Python with no ROS import.
"""

# Schema id of the record, its last segment the major version.
# latency/1: ``processes[]`` keyed by node path and process name, ``links[]``.
# latency/2: ``nodes[]`` with inputs, timers and outputs keyed by topic, ``links[]``, ``chains[]``.
#   Optional fields added since: ``stamp_age`` of outputs and links, ``stamp_chains``, ``timelines``,
#   ``size`` of outputs with ``bytes_per_s`` and ``peak_bytes_per_s``, ``compute_unit`` of nodes and
#   ``publisher_unit`` of links in a merged record.
LATENCY_SCHEMA_V1 = "autoware_system_designer/latency/1"
LATENCY_SCHEMA = "autoware_system_designer/latency/2"
LATENCY_SCHEMAS = (LATENCY_SCHEMA_V1, LATENCY_SCHEMA)

__all__ = ["LATENCY_SCHEMA", "LATENCY_SCHEMA_V1", "LATENCY_SCHEMAS"]
