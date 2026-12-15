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

"""E/E architecture of a system: checks of the description and its resolved export.

The description holds networks, device instances with their interfaces and
execution environments, the connections between interfaces, time
synchronization domains, and binds each compute unit of a system to one
environment and each peripheral to one device. Resolution checks the
description against the system, expands composite devices into their parts,
and derives what export consumers read: one record per environment, the
wiring, the path of every synchronized interface to its grandmaster, the
interfaces and addresses a peripheral is reached by with the node parameter
values they give, and per mode the data flows into and out of each compute
unit with the load they put on each connection.
"""

from autoware_system_designer.builder.ee_architecture.base import parse_bitrate
from autoware_system_designer.builder.ee_architecture.peripherals import (
    peripheral_argument,
    peripheral_arguments,
    peripheral_nodes,
)
from autoware_system_designer.builder.ee_architecture.resolve import resolve_ee_architecture
from autoware_system_designer.builder.ee_architecture.system_side import (
    component_units,
    cross_unit_pairs,
    node_component,
    system_requirements,
    system_units,
)
from autoware_system_designer.builder.ee_architecture.topic_flows import topic_flows

__all__ = [
    "component_units",
    "cross_unit_pairs",
    "node_component",
    "parse_bitrate",
    "peripheral_argument",
    "peripheral_arguments",
    "peripheral_nodes",
    "resolve_ee_architecture",
    "system_requirements",
    "system_units",
    "topic_flows",
]
