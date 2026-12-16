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

"""A subsystem as a build target: the system built for it and the launch-file interface the manifest records."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

from autoware_system_designer.model.config import Component, SystemConfig
from autoware_system_designer.model.domain import PortDefinition
from autoware_system_designer.registry.config_registry import ConfigRegistry
from autoware_system_designer.subsystem.reader import INPUT_SECTIONS, OUTPUT_SECTIONS, SubsystemConfig, SubsystemPort


def subsystem_launch_file(name: str) -> str:
    """Launch file of a subsystem, relative to the share directory of the package installing it."""
    return f"launch/{name}.launch.xml"


@dataclass
class ComponentSubsystemFiles:
    """Subsystem file of one component and the narrowed parameter sets it names, as YAML data."""

    subsystem: Dict[str, Any]
    # Narrowed parameter sets by name, without the entity suffix.
    parameter_sets: Dict[str, Dict[str, Any]] = field(default_factory=dict)


def subsystem_record(subsystem: SubsystemConfig) -> Dict[str, Any]:
    """Launch-file interface of a subsystem as the artifacts manifest carries it."""
    return {
        "launch_file": subsystem_launch_file(subsystem.name),
        "arguments": [
            {"name": a.name, "default": a.default, "description": a.description} for a in subsystem.arguments
        ],
        **{
            key: [{"name": p.name, "topic": p.topic} for p in ports if p.role == role]
            for sections, ports in ((INPUT_SECTIONS, subsystem.inputs), (OUTPUT_SECTIONS, subsystem.outputs))
            for key, role in sections
        },
        "system_launches": [
            {
                "package": launch.package,
                "file": launch.file,
                "scoped": launch.scoped,
                "arguments": [{"name": name, "value": value} for name, value in launch.arguments],
            }
            for launch in subsystem.system_launches
        ],
    }


def _interface_ports(ports: List[SubsystemPort]) -> List[PortDefinition]:
    return [PortDefinition(name=port.name, port_role=port.role, topic=port.topic) for port in ports]


def subsystem_system_config(subsystem: SubsystemConfig, config_registry: ConfigRegistry) -> SystemConfig:
    """System the deployment build runs for the subsystem, on one compute unit.

    The interface ports are the boundary ports of the system, each bound to its topic and
    connected to the instance port of the same name.
    """
    instance = subsystem.instance["name"]
    connections = [[f"{p.role}.{p.name}", f"{instance}.{p.role}.{p.name}"] for p in subsystem.inputs] + [
        [f"{instance}.{p.role}.{p.name}", f"{p.role}.{p.name}"] for p in subsystem.outputs
    ]

    return SystemConfig(
        name=subsystem.name,
        full_name=f"{subsystem.name}.system",
        entity_type="system",
        config=subsystem.raw,
        file_path=subsystem.file_path,
        source_map=subsystem.source_map,
        package=config_registry.deployment_package_name,
        arguments=[{"name": argument.name} for argument in subsystem.arguments],
        components=[Component.from_dict({**subsystem.instance, "compute_unit": subsystem.name})],
        connections=connections,
        variables=subsystem.variables or None,
        node_groups=subsystem.node_groups or None,
        inputs=_interface_ports(subsystem.inputs),
        outputs=_interface_ports(subsystem.outputs),
        global_parameters=subsystem.global_parameters,
        debug_level=subsystem.debug_level,
        debug_reads={p.name: p.debug_read for p in subsystem.outputs if p.debug_read} or None,
    )
