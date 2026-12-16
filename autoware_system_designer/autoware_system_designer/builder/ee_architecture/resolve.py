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

"""Resolution of an E/E architecture against a system into its export record."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from autoware_system_designer.builder.ee_architecture.base import DeviceLookup, Node, logger
from autoware_system_designer.builder.ee_architecture.binding import SystemBinding
from autoware_system_designer.builder.ee_architecture.description import DescriptionReader
from autoware_system_designer.builder.ee_architecture.routing import RouteAnalysis
from autoware_system_designer.builder.ee_architecture.system_side import (
    component_units,
    cross_unit_pairs,
    node_component,
    system_requirements,
    system_units,
)
from autoware_system_designer.builder.ee_architecture.time_sync import TimeSync
from autoware_system_designer.builder.ee_architecture.topic_flows import held_paths
from autoware_system_designer.builder.modes import mode_configurations
from autoware_system_designer.common.source_location import format_source, source_from_config
from autoware_system_designer.model.config import EeArchitectureConfig, SystemConfig


class _Resolver(DescriptionReader, RouteAnalysis, SystemBinding, TimeSync):
    """State of one resolution: the description read so far and what is bound to it."""

    def __init__(self, architecture: EeArchitectureConfig, device_lookup: Optional[DeviceLookup] = None) -> None:
        self.architecture = architecture
        self.device_lookup = device_lookup
        self.source = format_source(source_from_config(architecture, None))
        self.networks: Dict[str, Optional[Any]] = {}
        self.daemon_networks: Set[str] = set()
        self.devices: Dict[str, Dict[str, Any]] = {}
        self.environments: Dict[str, Dict[str, Any]] = {}
        self.device_networks: Dict[str, List[Tuple[str, Optional[str]]]] = {}
        # (network, address) of every assigned address; the network is None for an environment's own address.
        self.addresses: List[Tuple[Optional[str], str]] = []
        self.connections: List[Dict[str, Any]] = []
        self.connections_of: Dict[Node, List[int]] = {}
        self.environment_of: Dict[str, Dict[str, Any]] = {}


def resolve_ee_architecture(
    architecture: EeArchitectureConfig,
    system_config: SystemConfig,
    device_lookup: Optional[DeviceLookup] = None,
    structures: Optional[Dict[str, Dict[str, Any]]] = None,
    mode_configs: Optional[List[SystemConfig]] = None,
) -> Dict[str, Any]:
    """Check an E/E architecture against a system and return its export record.

    Every onboard compute unit is bound to exactly one declared environment,
    which provides what the unit requires, and no offboard unit is bound. With units in several environments, each has a
    distinct daemon port and one reachable from the main environment. Every
    peripheral of the system is bound to one device. Once the architecture
    declares connections, a path of them joins each peripheral to the devices
    of its component's units and each time sync member to its grandmaster.

    device_lookup returns the device entity of a name, for instances that are of one.
    structures holds the built system structure of each mode, whose cross-unit topics the analysis reads.
    mode_configs holds the system configuration of each mode; without it the modes are resolved from the system.
    """
    if mode_configs is None:
        mode_configs = mode_configurations(system_config)
    resolver = _Resolver(architecture, device_lookup)
    resolver.read_networks()
    resolver.read_devices()
    resolver.read_connections()
    resolver.bind(system_units(system_config, mode_configs), system_requirements(system_config), system_config.name)
    held: Dict[str, str] = {}
    for structure in (structures or {}).values():
        for path, child in held_paths(structure.get("children") or []).items():
            if child.get("name"):
                held.setdefault(path, child["name"])
    peripherals = resolver.bind_peripherals(
        system_config.peripherals or [],
        component_units(system_config, mode_configs),
        system_config.name,
        lambda node: held.get(node) or node_component(mode_configs, node),
    )
    time_sync = resolver.time_sync()
    resolver.warn_time_sync(peripherals, time_sync)
    main = resolver.check_daemons()
    analysis = resolver.analyze(peripherals, structures or {})
    for peripheral in peripherals:
        for host in peripheral["hosts"]:
            host.pop("hops")
    for warning in resolver.warn_shared_memory(cross_unit_pairs(system_config, mode_configs)):
        logger.warning(warning)
    return {
        "name": architecture.name,
        "description": architecture.config.get("description", ""),
        "main_environment": main,
        "networks": architecture.networks or [],
        "devices": architecture.devices or [],
        "bindings": architecture.bindings or [],
        "environments": list(resolver.environments.values()),
        "wiring": {"devices": list(resolver.devices.values()), "connections": resolver.connections},
        "time_sync": time_sync,
        "peripherals": peripherals,
        "analysis": analysis,
    }
