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

"""Launch arguments the launcher data of a system structure refers to."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from autoware_system_designer.common.substitutions import VAR_PATTERN
from autoware_system_designer.model.execution import LaunchState

# Origins of the parameters a launch-file node receives as launch arguments.
_LAUNCH_ARGUMENT_PARAMETER_TYPES = {"DEFAULT", "DEFAULT_FILE", "MODE", "OVERRIDE"}


def launcher_var_names(value: Any, in_launcher: bool = False) -> set:
    """Names of the $(var ...) references left in the launcher data of a system structure."""
    names: set = set()
    if isinstance(value, dict):
        for key, item in value.items():
            names |= launcher_var_names(item, in_launcher or key == "launcher")
    elif isinstance(value, list):
        for item in value:
            names |= launcher_var_names(item, in_launcher)
    elif in_launcher and isinstance(value, str):
        names.update(VAR_PATTERN.findall(value))
    return names


def _used_system_args(value: Any, available_args: set[str]) -> set[str]:
    if not isinstance(value, str):
        return set()
    return {name for name in VAR_PATTERN.findall(value) if name in available_args}


def required_system_arguments(nodes: List[Dict[str, Any]], system_args: Optional[List[str]]) -> List[str]:
    """System arguments the launcher data of *nodes* consumes, in the order the system declares them."""
    if not system_args:
        return []

    available_args = set(system_args)
    required: set[str] = set()

    for node in nodes:
        required |= _used_system_args(node.get("args"), available_args)

        for param_file in node.get("param_files", []):
            required |= _used_system_args(param_file.get("path"), available_args)

        is_launch_file = node.get("launch_state") == LaunchState.ROS2_LAUNCH_FILE
        for param in node.get("param_values", []):
            param_type = param.get("parameter_type", {})
            param_type_name = param_type.get("name") if isinstance(param_type, dict) else str(param_type)
            param_name = param.get("name")
            if (
                is_launch_file
                and param_type_name in _LAUNCH_ARGUMENT_PARAMETER_TYPES
                and isinstance(param_name, str)
                and param_name in available_args
            ):
                required.add(param_name)

            required |= _used_system_args(param.get("value"), available_args)

        for param in node.get("global_parameters", []):
            required |= _used_system_args(param.get("value"), available_args)

    return [arg for arg in system_args if arg in required]
