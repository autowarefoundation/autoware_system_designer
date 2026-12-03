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

import posixpath
from typing import Any, Iterable, Mapping

from ..measure.node_graph import walk_entities
from ..replay.scope import add_external_containers

GLOBAL_PARAMETER_LOADER = "autoware_global_parameter_loader"
SIM_TIME = "use_sim_time"
# Directory of a package share the launch-file wrapper resolves its file under.
LAUNCH_DIR = "launch"
_LAUNCH_SUFFIXES = (".launch.py", ".launch.xml", ".launch.yaml")


def add_launching_side(data: dict[str, Any], record: Mapping[str, Any]) -> None:
    """Adds the launching side the subsystem *record* declares to the structure *data*.

    The record's substitutions are bound; a record without either part adds nothing.
    """
    add_external_containers(data, _records(record.get("external_containers")))
    add_system_launches(data, _records(record.get("system_launches")))


def add_system_launches(data: dict[str, Any], launches: Iterable[Mapping[str, Any]]) -> None:
    """Adds each system launch as a launch-file node of the structure, its arguments as parameters.

    The global parameter loader sets its ``use_sim_time`` on every node of the including launch
    tree: the nodes that set none get it as a global parameter.
    """
    unit = _compute_unit(data)
    for launch in launches:
        package = str(launch.get("package") or "")
        file = str(launch.get("file") or "")
        if not package or not file:
            continue
        arguments = {str(a["name"]): a.get("value", "") for a in _records(launch.get("arguments")) if a.get("name")}
        if package == GLOBAL_PARAMETER_LOADER and SIM_TIME in arguments:
            _set_sim_time(data, arguments[SIM_TIME])
        name = _launch_name(file)
        data.setdefault("children", []).append(
            {
                "name": name,
                "unique_id": f"system_launch:{package}/{file}",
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


def _compute_unit(data: Mapping[str, Any]) -> str:
    """Compute unit of the subsystem: the one its launched nodes carry."""
    for entity in walk_entities(data):
        if entity.get("entity_type") == "node" and entity.get("launcher") and entity.get("compute_unit"):
            return str(entity["compute_unit"])
    return ""


def _set_sim_time(data: Mapping[str, Any], value: Any) -> None:
    for entity in walk_entities(data):
        launcher = entity.get("launcher")
        if entity.get("entity_type") != "node" or not launcher:
            continue
        if launcher.get("launch_state") in ("node_container", "ros2_launch_file"):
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


def _records(value: Any) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []
