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

"""Subsystem of each component of a built system.

A component of a system is a subsystem: its boundary ports are the interface, bound to the
topics the system build resolved, and the system arguments its nodes use are its arguments.
A component that is one node no connection reaches is left out.
The interface and the arguments derive from the system structure of a mode. The subsystem
file of a component adds what the system gives the component: its parameter sets, narrowed
to the entries that reach a node of the component, the variables, the global parameters,
the node groups its nodes load into, and on each debug publisher how the rest of the system
reads it (`debug_read`).
"""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Iterator, List, Optional, Tuple

from autoware_system_designer.builder.parameters.debug_switch import debug_read
from autoware_system_designer.builder.parameters.parameter_manager import ParameterManager
from autoware_system_designer.builder.parameters.parameter_resolver import ParameterResolver
from autoware_system_designer.model.config import SystemConfig, component_parameter_sets
from autoware_system_designer.model.namespace import (
    is_root_namespace,
    namespace_path_is_descendant,
    node_group_pattern_matches,
    resolve_common_namespace_from_paths,
)
from autoware_system_designer.parser.data_validator import entity_name_decode, split_package_qualifier
from autoware_system_designer.parser.subsystem_parser import (
    SUBSYSTEM_NAME_PATTERN,
    SubsystemArgument,
    SubsystemConfig,
    SubsystemPort,
    subsystem_record,
)

if TYPE_CHECKING:
    from autoware_system_designer.builder.config.config_registry import ConfigRegistry
    from autoware_system_designer.builder.instances.instances import Instance

logger = logging.getLogger(__name__)

PARAMETER_SET_SUFFIX = ".parameter_set"
_INTERFACE_SECTIONS = {
    "subscriber": "subscribers",
    "client": "clients",
    "publisher": "publishers",
    "server": "servers",
}


@dataclass
class ComponentSubsystemFiles:
    """Subsystem file of one component and the narrowed parameter sets it names, as YAML data."""

    subsystem: Dict[str, Any]
    # Narrowed parameter sets by name, without the entity suffix.
    parameter_sets: Dict[str, Dict[str, Any]] = field(default_factory=dict)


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
    return ParameterManager.collect_component_required_system_args(_launcher_nodes(component), system_arguments)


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


def _iter_nodes(instance: "Instance") -> Iterator["Instance"]:
    if instance.entity_type == "node":
        yield instance
    for child in instance.children.values():
        yield from _iter_nodes(child)


def _set_names(parameter_set: Any) -> List[str]:
    if not parameter_set:
        return []
    return [parameter_set] if isinstance(parameter_set, str) else list(parameter_set)


def _entry_reaches(component: "Instance", node_target: Any, check_namespace: bool) -> bool:
    """Whether a parameter set entry applies to a node of the component, as the build applies it."""
    if not isinstance(node_target, str):
        return False
    if check_namespace:
        scope = node_target
        if any(ch in node_target for ch in "*?["):
            prefix = resolve_common_namespace_from_paths([node_target])
            scope = f"/{'/'.join(prefix)}" if prefix else ""
        if not (
            is_root_namespace(scope) or namespace_path_is_descendant(scope, component.resolved_path, include_self=True)
        ):
            return False
    return bool(component.parameter_manager.find_matching_nodes(node_target))


def _narrowed_parameter_set(
    system_instance: "Instance",
    component: "Instance",
    reference: str,
    config_registry: "ConfigRegistry",
    check_namespace: bool,
    narrowed_name: str,
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Reference a component subsystem names for a parameter set, and the narrowed set when it is a new one.

    A set reaching no node of another component is named as it is. A set that also reaches other
    components is narrowed to the entries of this one under *narrowed_name*; a set reaching the
    component with no entry is left out.
    """
    qualified_name, _ = entity_name_decode(reference)
    config = config_registry.get_parameter_set(qualified_name)
    entries = [entry for entry in config.parameters or [] if isinstance(entry, dict)]
    kept = [entry for entry in entries if _entry_reaches(component, entry.get("node"), check_namespace)]
    observations = _delivered_observations(component, config, qualified_name, check_namespace)
    if not kept and not observations:
        return None, None
    kept_ids = {id(entry) for entry in kept}
    shared = any(
        id(entry) not in kept_ids
        and isinstance(entry.get("node"), str)
        and system_instance.parameter_manager.find_matching_nodes(entry["node"])
        for entry in entries
    )
    if not shared and not config.observations:
        return reference, None
    data: Dict[str, Any] = {}
    format_version = (config.config or {}).get("autoware_system_design_format")
    if format_version:
        data["autoware_system_design_format"] = format_version
    data["name"] = f"{narrowed_name}{PARAMETER_SET_SUFFIX}"
    if config.local_variables:
        data["local_variables"] = copy.deepcopy(config.local_variables)
    data["parameters"] = copy.deepcopy(kept) + observations
    return data["name"], data


def _delivered_observations(
    component: "Instance", config: Any, qualified_name: str, check_namespace: bool
) -> List[Dict[str, Any]]:
    """Entries setting the values the observations of a set delivered to the nodes of the component.

    A selection reads the whole system, which a subsystem build does not hold; the subsystem takes
    the values it resolved to. An observation another set replaced, or a value dropped, gives none.
    """
    set_name = f"{qualified_name}{PARAMETER_SET_SUFFIX}"
    entries = []
    for idx, entry in enumerate(config.observations or []):
        if not isinstance(entry, dict) or not _entry_reaches(component, entry.get("node"), check_namespace):
            continue
        for node in component.parameter_manager.find_matching_nodes(entry["node"]):
            delivery = node.observation_delivery
            if delivery and delivery["parameter_set"] == set_name and delivery["yaml_path"] == f"/observations/{idx}":
                values = [copy.deepcopy(value) for value in delivery["param_values"]]
                entries.append({"node": entry["node"], "param_values": values})
    return entries


def _component_node_groups(
    system_instance: "Instance", component: "Instance", system_config: SystemConfig
) -> List[Dict[str, Any]]:
    """Node groups of the system the nodes of the component load into; their containers start outside it.

    A group is named by the path of the container the system starts for it.
    """
    paths = [node.path for node in _iter_nodes(component) if node.launched]
    groups = []
    for group in system_config.node_groups or []:
        patterns = [
            pattern
            for pattern in group.get("nodes") or []
            if isinstance(pattern, str) and any(node_group_pattern_matches(pattern, path) for path in paths)
        ]
        if patterns:
            container = system_instance.children.get(group["name"])
            name = container.path if container is not None else group["name"]
            groups.append({"name": name, "type": group["type"], "external": True, "nodes": patterns})
    return groups


def _debug_read(component: "Instance", name: str) -> Optional[str]:
    """`debug_read` of a boundary publisher of the component: how the system outside it reads a debug output."""
    port = component.link_manager.out_ports.get(name)
    if port is None or not port.is_debug:
        return None
    node_port = port.get_reference_list()[0]
    publisher = next(
        (node for node in _iter_nodes(component) if any(p is node_port for p in node.link_manager.out_ports.values())),
        None,
    )
    return debug_read(publisher, node_port, component) if publisher is not None else None


def _system_variables(system_config: SystemConfig, package_paths: Dict[str, str]) -> List[Dict[str, Any]]:
    """Variables of the system: the declared ones holding a value as written, then the ones its variable files hold."""
    variables = [
        copy.deepcopy(v) for v in system_config.variables or [] if isinstance(v, dict) and v.get("value") is not None
    ]
    if system_config.variable_files:
        resolver = ParameterResolver(variables=[], package_paths=package_paths)
        resolver.load_system_variables(system_config.variables or [])
        declared = set(resolver.variable_map)
        resolver.load_system_variable_files(system_config.variable_files)
        variables.extend(
            {"name": name, "value": value} for name, value in resolver.variable_map.items() if name not in declared
        )
    return variables


def component_subsystem_files(
    system_instance: "Instance",
    system_config: SystemConfig,
    records: Dict[str, Dict[str, Any]],
    config_registry: "ConfigRegistry",
    package_paths: Dict[str, str],
    mode_key: str,
) -> Dict[str, ComponentSubsystemFiles]:
    """Subsystem file of each component of a built mode, by component name.

    The parameter sets follow the order the system applies them in: the sets of the component,
    then the sets of the system.
    """
    descriptions = {
        argument.get("name"): argument.get("description", "")
        for argument in system_config.arguments or []
        if isinstance(argument, dict)
    }
    variables = _system_variables(system_config, package_paths)
    files: Dict[str, ComponentSubsystemFiles] = {}

    for cfg_component in system_config.components or []:
        name = cfg_component.get("name")
        record = records.get(name)
        component = system_instance.children.get(name)
        if record is None or component is None:
            continue
        if not SUBSYSTEM_NAME_PATTERN.match(name):
            logger.warning(f"Component '{name}' gets no subsystem file: a subsystem name is lowercase with underscores")
            continue

        result = ComponentSubsystemFiles(subsystem={})
        references: List[str] = []
        applied = [(reference, True) for reference in component_parameter_sets(cfg_component)]
        applied += [(reference, False) for reference in _set_names(system_config.parameter_sets)]
        for reference, check_namespace in applied:
            set_name, _ = entity_name_decode(split_package_qualifier(reference)[1])
            narrowed_name = f"{set_name}_{name}_{mode_key}"
            named, data = _narrowed_parameter_set(
                system_instance, component, reference, config_registry, check_namespace, narrowed_name
            )
            if named is None:
                continue
            references.append(named)
            if data is not None:
                result.parameter_sets[narrowed_name] = data

        instance: Dict[str, Any] = {"name": name, "entity": cfg_component.get("entity")}
        if cfg_component.get("path"):
            instance["path"] = cfg_component["path"]
        if cfg_component.get("debug") is True:
            instance["debug"] = True
        if references:
            instance["parameter_sets"] = references

        subsystem: Dict[str, Any] = {"name": name, "instance": instance}
        arguments = [
            {"name": a["name"], **({"description": descriptions[a["name"]]} if descriptions.get(a["name"]) else {})}
            for a in record.get("arguments", [])
        ]
        if arguments:
            subsystem["arguments"] = arguments
        if variables:
            subsystem["variables"] = copy.deepcopy(variables)
        if system_config.global_parameters:
            subsystem["global_parameters"] = copy.deepcopy(system_config.global_parameters)
        if system_config.debug_level:
            subsystem["debug_level"] = system_config.debug_level
        for section in _INTERFACE_SECTIONS.values():
            if record.get(section):
                subsystem[section] = [{"name": p["name"], "topic": p["topic"]} for p in record[section]]
        for entry in subsystem.get("publishers", []):
            read = _debug_read(component, entry["name"])
            if read:
                entry["debug_read"] = read
        node_groups = _component_node_groups(system_instance, component, system_config)
        if node_groups:
            subsystem["node_groups"] = node_groups
        result.subsystem = subsystem
        files[name] = result
    return files
