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

# Version for the on-disk system structure JSON payload.
# 1.1: parameter types are canonical ROS 2 names; presentation data (vis_guide) is not exported.
# 1.2: metadata carries the declared compute units of the mode.
# 1.3: parameter values keep their native type; a null parameter type marks text typed at launch.
# 1.4: a compute unit in a communication domain carries `communication_domain` and, with an identifier,
#      `domain_id`; an instance carries the `communication_domain` it runs in; metadata lists the
#      `domain_bridges` with the topics and services each carries.
# 1.5: a design-only node carries `design_only: true` and no `launcher`; a node container launcher lists
#      the `container_components` loaded before its members.
# 1.6: metadata carries the `debug_level` of the mode; debug instances, ports and links carry `debug: true`;
#      a debug node the debug level turns off carries no `launcher`; a parameter resolved from a
#      `${debug}` default carries its `debug_switch` value per debug level up to the one of the mode, and a
#      bridge topic or service carrying debug connections only carries `debug: true`.
# 1.7: metadata lists the `observations` of the observer nodes: the topics each subscribes and the
#      parameters delivering them; an observation input carries `observed: true`.
SCHEMA_VERSION = "1.7"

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
