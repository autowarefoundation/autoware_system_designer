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
from typing import TYPE_CHECKING, Any, Container, Dict, Iterator, List, Optional, Tuple

from autoware_system_designer.builder.parameters.debug_switch import debug_read
from autoware_system_designer.builder.parameters.parameter_resolver import ParameterResolver
from autoware_system_designer.common.naming import PARAMETER_SET_SUFFIX
from autoware_system_designer.model.config import SystemConfig, component_parameter_sets, declaring_package
from autoware_system_designer.model.namespace import node_group_pattern_matches, node_target_in_scope
from autoware_system_designer.parser.data_validator import entity_name_decode, split_package_qualifier
from autoware_system_designer.subsystem.reader import SUBSYSTEM_NAME_PATTERN
from autoware_system_designer.subsystem.system import ComponentSubsystemFiles

if TYPE_CHECKING:
    from autoware_system_designer.builder.instances.instances import Instance
    from autoware_system_designer.registry.config_registry import ConfigRegistry

logger = logging.getLogger(__name__)

_INTERFACE_SECTIONS = {
    "subscriber": "subscribers",
    "client": "clients",
    "publisher": "publishers",
    "server": "servers",
}


def _iter_nodes(instance: "Instance") -> Iterator["Instance"]:
    if instance.entity_type == "node":
        yield instance
    for child in instance.children.values():
        yield from _iter_nodes(child)


def _entry_reaches(component: "Instance", node_target: Any, check_namespace: bool) -> bool:
    """Whether a parameter set entry applies to a node of the component, as the build applies it."""
    if not isinstance(node_target, str):
        return False
    if check_namespace and not node_target_in_scope(node_target, component.resolved_path):
        return False
    return bool(component.parameter_manager.find_matching_nodes(node_target))


def _subsystem_reference(
    reference: str, resolved_package: Optional[str], referrer_package: Optional[str], deployment_package: Optional[str]
) -> str:
    """Reference a subsystem file names an entity by.

    The subsystem file resolves a bare reference in the deployment package; a bare reference the system holds in a
    design of another package is qualified with the package of the definition the system resolved.
    """
    if split_package_qualifier(reference)[0] is not None or not resolved_package:
        return reference
    if referrer_package in (None, deployment_package):
        return reference
    return f"{resolved_package}/{reference}"


def _unused_name(name: str, used: Container[str]) -> str:
    """*name*, numbered when it is used: sets of one name may come from several packages."""
    if name not in used:
        return name
    number = 2
    while f"{name}_{number}" in used:
        number += 1
    return f"{name}_{number}"


def _narrowed_parameter_set(
    system_instance: "Instance",
    component: "Instance",
    reference: str,
    config_registry: "ConfigRegistry",
    check_namespace: bool,
    narrowed_name: str,
    referrer_package: Optional[str],
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Reference a component subsystem names for a parameter set, and the narrowed set when it is a new one.

    A set reaching no node of another component is named as it is. A set that also reaches other
    components is narrowed to the entries of this one under *narrowed_name*; a set reaching the
    component with no entry is left out.
    """
    qualified_name, _ = entity_name_decode(reference)
    config = config_registry.get_parameter_set(qualified_name, referrer_package)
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
        return (
            _subsystem_reference(reference, config.package, referrer_package, config_registry.deployment_package_name),
            None,
        )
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
        name = cfg_component.name
        record = records.get(name)
        component = system_instance.children.get(name)
        if record is None or component is None:
            continue
        if not SUBSYSTEM_NAME_PATTERN.match(name):
            logger.warning(f"Component '{name}' gets no subsystem file: a subsystem name is lowercase with underscores")
            continue

        result = ComponentSubsystemFiles(subsystem={})
        references: List[str] = []
        component_package = declaring_package(system_config, "components", name)
        applied = [(reference, True, component_package) for reference in cfg_component.parameter_sets]
        applied += [
            (reference, False, declaring_package(system_config, "parameter_sets", position))
            for position, reference in enumerate(
                component_parameter_sets({"parameter_sets": system_config.parameter_sets})
            )
        ]
        for reference, check_namespace, referrer_package in applied:
            set_name, _ = entity_name_decode(split_package_qualifier(reference)[1])
            narrowed_name = _unused_name(f"{set_name}_{name}_{mode_key}", result.parameter_sets)
            named, data = _narrowed_parameter_set(
                system_instance,
                component,
                reference,
                config_registry,
                check_namespace,
                narrowed_name,
                referrer_package,
            )
            if named is None:
                continue
            references.append(named)
            if data is not None:
                result.parameter_sets[narrowed_name] = data

        resolved = component.configuration
        entity = _subsystem_reference(
            cfg_component.entity,
            resolved.package if resolved is not None else None,
            component_package,
            config_registry.deployment_package_name,
        )
        instance: Dict[str, Any] = {"name": name, "entity": entity}
        if cfg_component.path:
            instance["path"] = cfg_component.path
        if cfg_component.debug:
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
