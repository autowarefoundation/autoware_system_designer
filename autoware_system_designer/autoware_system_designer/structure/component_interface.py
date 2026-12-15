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

"""Launch-file interface of the components of a system, read from its system structure."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from autoware_system_designer.model.config import SystemConfig
from autoware_system_designer.structure.launcher_args import required_system_arguments
from autoware_system_designer.subsystem.reader import SubsystemArgument, SubsystemConfig, SubsystemPort
from autoware_system_designer.subsystem.system import subsystem_record


def _component_nodes(component: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    if component.get("entity_type") == "node":
        yield component
    for child in component.get("children", []):
        yield from _component_nodes(child)


def _launcher_nodes(component: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [node["launcher"] for node in _component_nodes(component) if node.get("launcher")]


def _topic(port: Dict[str, Any]) -> str:
    topic = port.get("topic")
    return "/" + "/".join(topic) if isinstance(topic, list) else str(topic or "")


def component_interface(component: Dict[str, Any]) -> Tuple[List[SubsystemPort], List[SubsystemPort]]:
    """Interface of a component in a system structure: its boundary ports on a topic one of its nodes is bound to.

    A topic is declared once: by the first port publishing or serving it, else by the first port
    subscribing to it. A global port keeps its name and is left out.
    """
    bound = {port.get("topic") for launcher in _launcher_nodes(component) for port in launcher.get("ports", [])}
    declared = set()

    def ports(key: str) -> List[SubsystemPort]:
        result = []
        for port in component.get(key, []):
            topic = _topic(port)
            if port.get("is_global") or topic not in bound or topic in declared:
                continue
            declared.add(topic)
            result.append(SubsystemPort(name=port["name"], topic=topic, role=port["role"]))
        return result

    outputs = ports("out_ports")
    return ports("in_ports"), outputs


def component_arguments(component: Dict[str, Any], system_arguments: List[str]) -> List[str]:
    """System arguments the nodes of a component use at launch, in the order the system declares them."""
    return required_system_arguments(_launcher_nodes(component), system_arguments)


def component_subsystem_config(
    component: Dict[str, Any],
    system_arguments: List[str],
    system_file: str,
    descriptions: Optional[Dict[str, str]] = None,
) -> SubsystemConfig:
    """Subsystem of a component in a system structure; the system file stands for its source."""
    inputs, outputs = component_interface(component)
    return SubsystemConfig(
        name=component.get("name", ""),
        file_path=Path(system_file or ""),
        arguments=[
            SubsystemArgument(name=name, description=(descriptions or {}).get(name, ""))
            for name in component_arguments(component, system_arguments)
        ],
        inputs=inputs,
        outputs=outputs,
    )


def _connected(component: Dict[str, Any]) -> bool:
    """Whether a connection of the system reaches a boundary port of the component."""
    return any(port.get("connected_ids") for key in ("in_ports", "out_ports") for port in component.get(key, []))


def component_launch_file(compute_unit: str, component_name: str) -> List[str]:
    """Path segments of the launch file of a component, under the launcher directory of its mode."""
    directory = [part for part in component_name.split("/") if part]
    return [compute_unit, *directory, f"{component_name.replace('/', '__')}.launch.xml"]


def component_subsystem_records(
    system_data: Dict[str, Any],
    system_config: SystemConfig,
    system_arguments: List[str],
    launcher_dir: str,
    launch_units: Optional[List[str]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Launch-file interface of each launched component of a mode, by component name.

    *launcher_dir* is the launcher directory of the mode, which the launch file of a record is under.
    A component on a compute unit outside *launch_units* has no launch file.
    Children the build adds to the system, such as node group containers, are no components, and
    a component that is one node no connection reaches is a node of the system, no subsystem.
    """
    names = {component.get("name") for component in system_config.components or []}
    records: Dict[str, Dict[str, Any]] = {}
    for component in system_data.get("children", []):
        if component.get("name") not in names or not _launcher_nodes(component):
            continue
        subsystem = component_subsystem_config(component, system_arguments, str(system_config.file_path or ""))
        if component.get("entity_type") == "node" and not _connected(component):
            continue
        record = subsystem_record(subsystem)
        compute_unit = component.get("compute_unit", "")
        if launch_units is None or compute_unit in launch_units:
            record["launch_file"] = "/".join(
                [launcher_dir.rstrip("/"), *component_launch_file(compute_unit, component["name"])]
            )
        else:
            del record["launch_file"]
        record.pop("system_launches", None)
        records[component["name"]] = {"compute_unit": compute_unit, **record}
    return records
