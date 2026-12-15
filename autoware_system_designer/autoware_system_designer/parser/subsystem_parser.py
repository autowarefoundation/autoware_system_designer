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

"""Subsystem: one instance launched behind a fixed launch-file interface.

A ``*.subsystem.yaml`` file is a local build input, like a deployments table: plain YAML
without a format declaration or schema. It describes the instance (a module or a node),
the launch arguments of the generated launch file, its external interface (instance
ports bound to topic or service names), the launch files included ahead of the instance
(system launches) and node groups. An interface port carries the name of the instance port it
binds. Global parameters reach every node of the instance at the lowest priority. The subsystem
builds as a system whose boundary ports are the interface ports.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.naming import GLOBAL_PARAMETER_LOADER_PACKAGE
from autoware_system_designer.common.path_utils import canonical_path
from autoware_system_designer.common.source_location import format_source, source_from_source_map
from autoware_system_designer.model.config import DEBUG_LEVELS, SystemConfig, debug_level_value
from autoware_system_designer.model.domain import PortDefinition
from autoware_system_designer.parser.data_validator import entity_name_decode, split_package_qualifier
from autoware_system_designer.parser.yaml_parser import yaml_parser

SUBSYSTEM_SUFFIX = ".subsystem.yaml"

# Kind of a built target, as the artifacts manifest records it.
KIND_SYSTEM = "system"
KIND_SUBSYSTEM = "subsystem"

# The subsystem name becomes the launch file stem, the export directory and the compute unit name.
SUBSYSTEM_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
_ARGUMENT_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_/]*$")
# Instance and port names are joined into dot-separated connection endpoints.
_INSTANCE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PORT_NAME = _ARGUMENT_NAME

_KNOWN_KEYS = (
    "name",
    "instance",
    "arguments",
    "variables",
    "global_parameters",
    "debug_level",
    "subscribers",
    "publishers",
    "servers",
    "clients",
    "system_launches",
    "node_groups",
)
_INSTANCE_KEYS = ("name", "entity", "path", "parameter_sets", "parameter_set", "debug")
# Interface sections by direction, each with the port role of its entries.
_INPUT_SECTIONS = (("subscribers", "subscriber"), ("clients", "client"))
_OUTPUT_SECTIONS = (("publishers", "publisher"), ("servers", "server"))
# Lowest debug level at which a launched node outside the subsystem reads a debug output it publishes:
# "local" for a reader in the communication domain of the publisher, "full" for readers in other domains.
DEBUG_READ_LEVELS = ("local", "full")
_SYSTEM_LAUNCH_KEYS = ("package", "file", "scoped", "arguments")
_GLOBAL_PARAMETER_KEYS = ("param_files", "param_values")


def is_subsystem_file(path: str) -> bool:
    return isinstance(path, str) and path.endswith(SUBSYSTEM_SUFFIX)


@dataclass
class SubsystemPort:
    """Instance port bound to a topic or service name."""

    name: str
    topic: str
    role: str
    # Publisher of a debug output: "local" or "full" as DEBUG_READ_LEVELS describes, None when unread.
    debug_read: Optional[str] = None


@dataclass
class SubsystemArgument:
    name: str
    default: Optional[str] = None
    description: str = ""


@dataclass
class SubsystemSystemLaunch:
    """Launch file included ahead of the instance, e.g. the global parameter loader."""

    package: str
    file: str
    scoped: bool = True
    arguments: List[Tuple[str, str]] = field(default_factory=list)


@dataclass
class SubsystemConfig:
    """Parsed subsystem file."""

    name: str
    file_path: Path
    instance: Dict[str, Any] = field(default_factory=dict)
    arguments: List[SubsystemArgument] = field(default_factory=list)
    variables: List[Dict[str, Any]] = field(default_factory=list)
    # Parameters every node receives at the lowest priority: {"param_files": [...], "param_values": [...]}
    global_parameters: Optional[Dict[str, Any]] = None
    # One of DEBUG_LEVELS; None runs at the default level.
    debug_level: Optional[str] = None
    # Interface ports by direction: subscribers and clients, publishers and servers.
    inputs: List[SubsystemPort] = field(default_factory=list)
    outputs: List[SubsystemPort] = field(default_factory=list)
    system_launches: List[SubsystemSystemLaunch] = field(default_factory=list)
    node_groups: List[Dict[str, Any]] = field(default_factory=list)
    source_map: Optional[Dict[str, Dict[str, int]]] = None
    raw: Dict[str, Any] = field(default_factory=dict)


class _Reader:
    """Field access over the subsystem YAML; every error names the file and the field."""

    def __init__(self, file_path: Path, source_map: Optional[Dict[str, Dict[str, int]]]):
        self.file_path = file_path
        self.source_map = source_map

    def error(self, yaml_path: str, message: str) -> ValidationError:
        source = source_from_source_map(self.source_map, self.file_path, yaml_path)
        return ValidationError(f"Subsystem {self.file_path.name}: {message}{format_source(source)}", source=source)

    def string(self, data: Dict[str, Any], key: str, yaml_path: str, required: bool = True) -> Optional[str]:
        value = data.get(key)
        if value is None and not required:
            return None
        if not isinstance(value, str) or not value.strip():
            raise self.error(f"{yaml_path}/{key}", f"'{key}' must be a non-empty string")
        return value.strip()

    def items(self, data: Dict[str, Any], key: str, kind: type = dict) -> List[Any]:
        value = data.get(key)
        if value is None:
            return []
        if not isinstance(value, list):
            raise self.error(f"/{key}", f"'{key}' must be a list")
        for idx, item in enumerate(value):
            if not isinstance(item, kind):
                raise self.error(f"/{key}/{idx}", f"'{key}[{idx}]' must be a {'mapping' if kind is dict else 'list'}")
        return value


def _parse_instance(reader: _Reader, data: Dict[str, Any]) -> Dict[str, Any]:
    item = data.get("instance")
    yaml_path = "/instance"
    if not isinstance(item, dict):
        raise reader.error(yaml_path, "'instance' must be a mapping of 'name', 'entity', 'path' and 'parameter_sets'")
    unknown = sorted(set(item) - set(_INSTANCE_KEYS))
    if unknown:
        raise reader.error(f"{yaml_path}/{unknown[0]}", f"unknown instance key(s) {unknown}")
    name = reader.string(item, "name", yaml_path)
    if not _INSTANCE_NAME.match(name):
        raise reader.error(f"{yaml_path}/name", f"instance name '{name}' must match {_INSTANCE_NAME.pattern}")
    entity = reader.string(item, "entity", yaml_path)
    try:
        _, entity_type = entity_name_decode(split_package_qualifier(entity)[1])
    except ValidationError as exc:
        raise reader.error(f"{yaml_path}/entity", exc.message) from exc
    if entity_type not in ("module", "node"):
        raise reader.error(f"{yaml_path}/entity", f"entity '{entity}' must be a module or a node")
    path = reader.string(item, "path", yaml_path, required=False)
    if path is not None and not path.startswith("/"):
        raise reader.error(f"{yaml_path}/path", f"path '{path}' must be absolute")
    if "parameter_sets" in item and "parameter_set" in item:
        raise reader.error(
            f"{yaml_path}/parameter_set", "give 'parameter_sets' alone; 'parameter_set' is its older name"
        )
    sets_key = "parameter_set" if "parameter_set" in item else "parameter_sets"
    sets = item.get(sets_key, [])
    if not isinstance(sets, list) or not all(isinstance(s, str) and s for s in sets):
        raise reader.error(f"{yaml_path}/{sets_key}", f"'{sets_key}' must be a list of parameter set names")
    if not isinstance(item.get("debug", False), bool):
        raise reader.error(f"{yaml_path}/debug", "'debug' must be a boolean")
    return item


def _parse_arguments(reader: _Reader, data: Dict[str, Any]) -> List[SubsystemArgument]:
    arguments: List[SubsystemArgument] = []
    seen = set()
    for idx, item in enumerate(reader.items(data, "arguments")):
        yaml_path = f"/arguments/{idx}"
        name = reader.string(item, "name", yaml_path)
        if not _ARGUMENT_NAME.match(name):
            raise reader.error(f"{yaml_path}/name", f"argument name '{name}' is not a valid launch argument name")
        if name in seen:
            raise reader.error(f"{yaml_path}/name", f"argument '{name}' is declared twice")
        seen.add(name)
        default = item.get("default")
        if isinstance(default, bool):
            default = "true" if default else "false"
        elif default is not None and not isinstance(default, str):
            default = str(default)
        description = item.get("description", "")
        if not isinstance(description, str):
            raise reader.error(f"{yaml_path}/description", "'description' must be a string")
        arguments.append(SubsystemArgument(name=name, default=default, description=description))
    return arguments


def _parse_variables(reader: _Reader, data: Dict[str, Any], argument_names: set) -> List[Dict[str, Any]]:
    variables = reader.items(data, "variables")
    seen = set()
    for idx, item in enumerate(variables):
        yaml_path = f"/variables/{idx}"
        name = reader.string(item, "name", yaml_path)
        if name in seen:
            raise reader.error(f"{yaml_path}/name", f"variable '{name}' is declared twice")
        if name in argument_names:
            raise reader.error(f"{yaml_path}/name", f"'{name}' is declared as both an argument and a variable")
        if item.get("value") is None:
            raise reader.error(f"{yaml_path}/value", f"variable '{name}' requires 'value'")
        seen.add(name)
    return variables


def _parse_global_parameters(reader: _Reader, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Global parameters in the shape a system declares them; values are checked when they are applied."""
    declared = data.get("global_parameters")
    if declared is None:
        return None
    yaml_path = "/global_parameters"
    if not isinstance(declared, dict):
        raise reader.error(yaml_path, "'global_parameters' must be a mapping of 'param_files' and 'param_values'")
    unknown = sorted(set(declared) - set(_GLOBAL_PARAMETER_KEYS))
    if unknown:
        raise reader.error(f"{yaml_path}/{unknown[0]}", f"unknown global parameter key(s) {unknown}")
    files = declared.get("param_files") or []
    if not isinstance(files, list) or not all(isinstance(path, str) and path for path in files):
        raise reader.error(f"{yaml_path}/param_files", "'param_files' must be a list of parameter file paths")
    values = declared.get("param_values") or []
    if not isinstance(values, list) or not all(isinstance(entry, dict) for entry in values):
        raise reader.error(f"{yaml_path}/param_values", "'param_values' must be a list of mappings")
    return declared if files or values else None


def _parse_ports(reader: _Reader, data: Dict[str, Any], sections: Tuple[Tuple[str, str], ...]) -> List[SubsystemPort]:
    """Interface ports of one direction; a name is used once per direction, as on the instance."""
    ports: List[SubsystemPort] = []
    seen: Dict[str, str] = {}
    for key, role in sections:
        for idx, item in enumerate(reader.items(data, key)):
            yaml_path = f"/{key}/{idx}"
            name = reader.string(item, "name", yaml_path)
            topic = reader.string(item, "topic", yaml_path)
            if not _PORT_NAME.match(name):
                raise reader.error(f"{yaml_path}/name", f"port name '{name}' must match {_PORT_NAME.pattern}")
            if name in seen:
                raise reader.error(f"{yaml_path}/name", f"{role} port '{name}' is already declared in {seen[name]}")
            if not topic.startswith("/") or not all(topic[1:].split("/")):
                raise reader.error(
                    f"{yaml_path}/topic", f"topic '{topic}' must be an absolute ROS name, e.g. '/foo/bar'"
                )
            debug_read = item.get("debug_read")
            if debug_read is not None and (role != "publisher" or debug_read not in DEBUG_READ_LEVELS):
                raise reader.error(
                    f"{yaml_path}/debug_read",
                    f"'debug_read' is one of {list(DEBUG_READ_LEVELS)}, on a publisher only",
                )
            seen[name] = key
            ports.append(SubsystemPort(name=name, topic=topic, role=role, debug_read=debug_read))
    return ports


def _parse_system_launches(reader: _Reader, data: Dict[str, Any]) -> List[SubsystemSystemLaunch]:
    launches: List[SubsystemSystemLaunch] = []
    for idx, item in enumerate(reader.items(data, "system_launches")):
        yaml_path = f"/system_launches/{idx}"
        unknown = sorted(set(item) - set(_SYSTEM_LAUNCH_KEYS))
        if unknown:
            raise reader.error(f"{yaml_path}/{unknown[0]}", f"unknown system launch key(s) {unknown}")
        scoped = item.get("scoped", True)
        if not isinstance(scoped, bool):
            raise reader.error(f"{yaml_path}/scoped", "'scoped' must be a boolean")
        arguments: List[Tuple[str, str]] = []
        raw_arguments = item.get("arguments", [])
        if not isinstance(raw_arguments, list):
            raise reader.error(f"{yaml_path}/arguments", "'arguments' must be a list")
        for arg_idx, argument in enumerate(raw_arguments):
            arg_path = f"{yaml_path}/arguments/{arg_idx}"
            if not isinstance(argument, dict):
                raise reader.error(arg_path, "a system launch argument is a mapping of 'name' and 'value'")
            name = reader.string(argument, "name", arg_path)
            value = argument.get("value")
            if isinstance(value, bool):
                value = "true" if value else "false"
            elif value is None:
                raise reader.error(f"{arg_path}/value", f"system launch argument '{name}' requires 'value'")
            arguments.append((name, str(value)))
        launches.append(
            SubsystemSystemLaunch(
                package=reader.string(item, "package", yaml_path),
                file=reader.string(item, "file", yaml_path),
                scoped=scoped,
                arguments=arguments,
            )
        )
    return launches


def parse_subsystem(subsystem_path: str) -> SubsystemConfig:
    """Parse and validate a subsystem file; interface ports are checked against the entity when the system is linked."""
    file_path = Path(canonical_path(subsystem_path))
    if not file_path.is_file():
        raise ValidationError(f"Subsystem file not found: {subsystem_path}")
    data, source_map = yaml_parser.load_config_with_source(file_path)
    reader = _Reader(file_path, source_map)
    if not isinstance(data, dict):
        raise reader.error("", "top level must be a mapping")

    unknown = sorted(set(data) - set(_KNOWN_KEYS))
    if unknown:
        raise reader.error(f"/{unknown[0]}", f"unknown key(s) {unknown}; supported: {list(_KNOWN_KEYS)}")

    name = reader.string(data, "name", "")
    if not SUBSYSTEM_NAME_PATTERN.match(name):
        raise reader.error("/name", f"name '{name}' must match {SUBSYSTEM_NAME_PATTERN.pattern}")
    expected_stem = file_path.name[: -len(SUBSYSTEM_SUFFIX)]
    if name != expected_stem:
        raise reader.error("/name", f"name '{name}' differs from the file name '{expected_stem}{SUBSYSTEM_SUFFIX}'")

    arguments = _parse_arguments(reader, data)
    global_parameters = _parse_global_parameters(reader, data)
    debug_level = debug_level_value(data.get("debug_level"))
    if debug_level is not None and debug_level not in DEBUG_LEVELS:
        raise reader.error("/debug_level", f"debug_level '{debug_level}' must be one of {list(DEBUG_LEVELS)}")
    system_launches = _parse_system_launches(reader, data)
    loaders = [i for i, launch in enumerate(system_launches) if launch.package == GLOBAL_PARAMETER_LOADER_PACKAGE]
    if global_parameters and loaders:
        raise reader.error(
            f"/system_launches/{loaders[0]}/package",
            f"a subsystem declaring global_parameters must not launch {GLOBAL_PARAMETER_LOADER_PACKAGE}",
        )
    return SubsystemConfig(
        name=name,
        file_path=file_path,
        instance=_parse_instance(reader, data),
        arguments=arguments,
        variables=_parse_variables(reader, data, {a.name for a in arguments}),
        global_parameters=global_parameters,
        debug_level=debug_level,
        inputs=_parse_ports(reader, data, _INPUT_SECTIONS),
        outputs=_parse_ports(reader, data, _OUTPUT_SECTIONS),
        system_launches=system_launches,
        node_groups=reader.items(data, "node_groups"),
        source_map=source_map,
        raw=data,
    )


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
            for sections, ports in ((_INPUT_SECTIONS, subsystem.inputs), (_OUTPUT_SECTIONS, subsystem.outputs))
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


def subsystem_system_config(subsystem: SubsystemConfig, config_registry: Any) -> SystemConfig:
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
        components=[{**subsystem.instance, "compute_unit": subsystem.name}],
        connections=connections,
        variables=subsystem.variables or None,
        node_groups=subsystem.node_groups or None,
        inputs=_interface_ports(subsystem.inputs),
        outputs=_interface_ports(subsystem.outputs),
        global_parameters=subsystem.global_parameters,
        debug_level=subsystem.debug_level,
        debug_reads={p.name: p.debug_read for p in subsystem.outputs if p.debug_read} or None,
    )
