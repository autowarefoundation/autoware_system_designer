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

"""On-disk system structure payload contract.

The record schema is declared once, on the model dataclasses (ports, events,
links, parameters); ``model.serde`` derives the JSON from those declarations.
The aliases below name the payload shapes for readers of the exported JSON.
"""

from __future__ import annotations

from typing import Any, Dict

# Version of the system structure file. A reader refuses another major version and warns on a newer minor
# one: a change a reader cannot ignore bumps the major, an added record or key the minor. Each version
# lists what it brings to the one before.
# 2.0: baseline. The payload is a `schema_version` / `metadata` / `data` envelope; enum values are lower
#      snake case; an unset scalar is absent. A port carries its `role`, `message_type` and resolved `topic`;
#      a link names its ports by id with the side of each end (`from_outward`, `to_outward`); a port and its
#      event are written once, on the instance owning the port. Event rates carry their unit (`frequency_hz`,
#      `timeout_s`, ...). A node carries `launched`; metadata lists the `communication_domains` and the
#      `global_parameters` of the system.
# 2.1: a node port carries the `qos` its design declares, and a topic of a domain bridge the `qos` it is
#      bridged with.
SCHEMA_VERSION = "2.1"

# Serialized record shapes (JSON objects), keyed as written by model.serde.
EventData = Dict[str, Any]
PortData = Dict[str, Any]
ParameterData = Dict[str, Any]
ParameterFileData = Dict[str, Any]
LinkData = Dict[str, Any]

# Launcher payload assembled by the launch manager for one node.
LauncherData = Dict[str, Any]
LauncherPortData = Dict[str, Any]
LauncherParamValueData = Dict[str, Any]
LauncherParamFileData = Dict[str, Any]

# One instance-tree node: identity, ports, links, events, parameters, children.
InstanceData = Dict[str, Any]

# schema_version / metadata / data envelope of one exported mode.
SystemStructureMetadata = Dict[str, Any]
SystemStructurePayload = Dict[str, Any]

DeploymentDataByMode = Dict[str, InstanceData]

__all__ = [
    "SCHEMA_VERSION",
    "EventData",
    "PortData",
    "ParameterData",
    "ParameterFileData",
    "LinkData",
    "LauncherData",
    "LauncherPortData",
    "LauncherParamValueData",
    "LauncherParamFileData",
    "InstanceData",
    "SystemStructureMetadata",
    "SystemStructurePayload",
    "DeploymentDataByMode",
]
