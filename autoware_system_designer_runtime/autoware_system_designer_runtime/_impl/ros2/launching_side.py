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

"""Launching side of a subsystem, as nodes of its system structure.

The ROS launch file of a subsystem is included by a launch tree that starts its external
containers, and it includes its system launches ahead of the instance. A subsystem launched
alone gets both as nodes: a container per external node group and a launch-file wrapper per
system launch. Plain Python with no ROS import.
"""

from __future__ import annotations

import logging
import posixpath
from typing import Any, Iterable, Mapping

from ..measure.node_graph import walk_entities
from ..replay.scope import add_external_containers
from .common.substitutions import bind_variables, unresolved_var_names
from .launchers.launch_file import GLOBAL_PARAMETER_LOADER_PACKAGE as GLOBAL_PARAMETER_LOADER

logger = logging.getLogger(__name__)

SIM_TIME = "use_sim_time"
VEHICLE_MODEL = "vehicle_model"
# Directory of a package share the launch-file wrapper resolves its file under.
LAUNCH_DIR = "launch"
_LAUNCH_SUFFIXES = (".launch.py", ".launch.xml", ".launch.yaml")
_SYSTEM_LAUNCH_ID = "system_launch:"
_PARTS = ("external_containers", "system_launches")


def add_launching_side(data: dict[str, Any], record: Mapping[str, Any], arguments: Mapping[str, str]) -> None:
    """Adds the launching side the subsystem *record* declares to the structure *data*.

    The record is bound with *arguments*, and so are the container targets of the structure.
    Every argument the record uses must be bound; a record without either part adds nothing.
    """
    bound = {part: bind_variables(_records(record.get(part)), arguments) for part in _PARTS}
    missing = unresolved_var_names(bound)
    if missing:
        raise ValueError(f"unbound launch argument(s) of the subsystem's launching side: {', '.join(sorted(missing))}")
    for entity in _launched_nodes(data):
        target = entity["launcher"].get("container_target")
        if isinstance(target, str):
            entity["launcher"]["container_target"] = bind_variables(target, arguments)
    add_external_containers(data, bound["external_containers"])
    add_system_launches(data, bound["system_launches"])


def add_system_launches(data: dict[str, Any], launches: Iterable[Mapping[str, Any]]) -> None:
    """Adds each system launch as a launch-file node of the structure, its arguments as parameters.

    Each one runs in a process of its own, so what it sets reaches no other node. The two
    settings of the global parameter loader are carried over: its ``use_sim_time`` as a global
    parameter of the nodes that set none, and its vehicle info by the node added for it, which
    needs the ``vehicle_model`` argument.
    """
    unit = _compute_unit(data)
    paths = {str(entity.get("path") or "") for entity in _launched_nodes(data)}
    for launch in launches:
        package = str(launch.get("package") or "")
        file = str(launch.get("file") or "")
        if not package or not file:
            continue
        arguments = {str(a["name"]): a.get("value", "") for a in _records(launch.get("arguments")) if a.get("name")}
        if package == GLOBAL_PARAMETER_LOADER:
            if SIM_TIME in arguments:
                _set_sim_time(data, arguments[SIM_TIME])
            if not arguments.get(VEHICLE_MODEL):
                logger.warning("%s/%s is given no %s: the vehicle info is not loaded", package, file, VEHICLE_MODEL)
                continue
        elif launch.get("scoped") is False:
            logger.warning("%s/%s is not scoped, but what it sets does not reach the subsystem's nodes", package, file)
        name = _unique_name(_launch_name(file), package, paths)
        paths.add(f"/{name}")
        data.setdefault("children", []).append(
            {
                "name": name,
                "unique_id": f"{_SYSTEM_LAUNCH_ID}{package}/{file}",
                "entity_type": "node",
                "namespace": "/",
                "path": f"/{name}",
                "compute_unit": unit,
                "children": [],
                "parameters": [
                    {"name": key, "value": value, "type": "string", "parameter_type": "DEFAULT"}
                    for key, value in arguments.items()
                ],
                "launcher": {
                    "package": package,
                    "node_output": "both",
                    "args": "",
                    "launch_state": "ros2_launch_file",
                    "ros2_launch_file": posixpath.relpath(file, LAUNCH_DIR),
                    "ports": [],
                    "param_values": [],
                    "param_files": [],
                    "launch_time_param_files": [],
                },
            }
        )


def _launched_nodes(data: Mapping[str, Any]) -> Iterable[Mapping[str, Any]]:
    for entity in walk_entities(data):
        if entity.get("entity_type") == "node" and entity.get("launcher"):
            yield entity


def _compute_unit(data: Mapping[str, Any]) -> str:
    """Compute unit of the subsystem: the one its launched nodes carry."""
    for entity in _launched_nodes(data):
        if entity.get("compute_unit"):
            return str(entity["compute_unit"])
    return ""


def _set_sim_time(data: Mapping[str, Any], value: Any) -> None:
    """Sets ``use_sim_time`` on the nodes and launch files of the instance that set none."""
    for entity in _launched_nodes(data):
        if entity["launcher"].get("launch_state") == "node_container":
            continue
        if str(entity.get("unique_id") or "").startswith(_SYSTEM_LAUNCH_ID):
            continue
        parameters = entity.setdefault("parameters", [])
        if any(p.get("name") == SIM_TIME for p in parameters):
            continue
        parameters.append({"name": SIM_TIME, "value": value, "type": "bool", "parameter_type": "GLOBAL"})


def _launch_name(file: str) -> str:
    name = posixpath.basename(file)
    for suffix in _LAUNCH_SUFFIXES:
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return posixpath.splitext(name)[0]


def _unique_name(name: str, package: str, paths: set[str]) -> str:
    """*name*, prefixed by its package and then numbered while a node of the structure holds its path."""
    unique, index = name, 1
    while f"/{unique}" in paths:
        unique = f"{package}_{name}" if index == 1 else f"{package}_{name}_{index}"
        index += 1
    return unique


def _records(value: Any) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []
