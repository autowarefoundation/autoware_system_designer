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

from __future__ import annotations

import os
from typing import Any, Dict, Optional

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.naming import pascal_to_snake
from autoware_system_designer.common.parameter_types import to_launch_arg_attr
from autoware_system_designer.common.path_utils import export_path
from autoware_system_designer.common.template_renderer import TemplateRenderer
from autoware_system_designer.model.config import ConfigType, NodeConfig
from autoware_system_designer.model.domain import PortDefinition, default_remap_target
from autoware_system_designer.model.execution import LaunchState
from autoware_system_designer.model.parameters import canonical_parameter_type
from autoware_system_designer.parser.data_parser import ConfigParser


def _process_parameter_path(path: Any, package_name: Optional[str]) -> Any:
    """Process parameter path and add package prefix for relative paths."""

    if (
        isinstance(path, str)
        and package_name
        and not path.startswith("/")
        and not path.startswith("$(")
        and ("/" in path or path.endswith((".yaml", ".json", ".pcd", ".onnx", ".xml")))
    ):
        return f"$(find-pkg-share {package_name})/{path}"
    return path


def _launcher_port(port: PortDefinition) -> Dict[str, str]:
    """Launch argument of a port and the node-local name it is remapped from."""
    return {"name": port.name, "remap_from": port.remap_target or default_remap_target(port.port_role, port.name)}


def create_node_launcher_xml(node_config: NodeConfig) -> str:
    """Generate a single-node launch XML (as a string) from a NodeConfig."""

    template_data: Dict[str, Any] = {}
    template_data["node_name"] = pascal_to_snake(node_config.name)

    launch_config = node_config.launch or {}

    package_name = node_config.package_name
    template_data["package_name"] = package_name
    template_data["ros2_launch_file"] = launch_config.get("ros2_launch_file", None)
    template_data["node_output"] = launch_config.get("node_output", "screen")
    launch_state = LaunchState.from_config(launch_config)
    template_data["launch_state"] = launch_state.value

    if launch_state != LaunchState.ROS2_LAUNCH_FILE:
        template_data["executable_name"] = launch_config.get("executable")

    template_data["inputs"] = [_launcher_port(port) for port in node_config.inputs or []]
    template_data["outputs"] = [_launcher_port(port) for port in node_config.outputs or []]

    template_data["param_files"] = [
        {
            "name": pf.name,
            "default": _process_parameter_path(pf.path, package_name),
            "allow_substs": str(pf.allow_substs).lower(),
        }
        for pf in (node_config.param_files or [])
    ]

    template_data["param_values"] = [
        {
            "name": pv.name,
            "default_value": to_launch_arg_attr(pv.value),
            "is_string": canonical_parameter_type(pv.type, pv.value) == "string",
        }
        for pv in (node_config.param_values or [])
    ]

    renderer = TemplateRenderer()
    return renderer.render_template("node_launcher.xml.jinja2", **template_data)


def generate_node_launcher(
    node_yaml_path: str,
    output_dir: str,
    *,
    strict_mode: bool = True,
) -> Optional[str]:
    """Generate a ROS 2 launch XML file for a single node YAML config.

    Returns the generated launch file path, or None for a design-only node, which has nothing to launch.
    """

    parser = ConfigParser(strict_mode=strict_mode)
    config = parser.parse_entity_file(node_yaml_path)

    if config.entity_type != ConfigType.NODE or not isinstance(config, NodeConfig):
        raise ValidationError(f"Expected a node config file, got '{config.entity_type}': {node_yaml_path}")
    if config.design_only:
        return None

    node_name = pascal_to_snake(config.name)
    launcher_xml = create_node_launcher_xml(config)

    launch_file_path = export_path(output_dir, f"{node_name}.launch.xml")
    os.makedirs(os.path.dirname(launch_file_path), exist_ok=True)

    with open(launch_file_path, "w") as f:
        f.write(launcher_xml)

    return launch_file_path
