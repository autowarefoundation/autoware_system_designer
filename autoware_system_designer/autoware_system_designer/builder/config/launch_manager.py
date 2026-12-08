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

from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

import yaml

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.model.execution import LaunchConfig, LaunchState

if TYPE_CHECKING:
    from autoware_system_designer.builder.instances.instances import Instance


CONTAINER_COMPONENTS_FILE = Path(__file__).resolve().parents[2] / "config" / "container_components.yaml"


@lru_cache(maxsize=None)
def container_components() -> tuple:
    """Components loaded into every node container before its members, as declared in the container components file."""
    with open(CONTAINER_COMPONENTS_FILE) as f:
        components = yaml.safe_load(f) or []
    for component in components:
        if not isinstance(component, dict) or not all(component.get(key) for key in ("package", "plugin", "name")):
            raise ValidationError(
                f"Entry {component!r} in {CONTAINER_COMPONENTS_FILE} needs 'package', 'plugin' and 'name'"
            )
    return tuple(components)


def container_components_for(container_name: str) -> List[Dict[str, str]]:
    """Components of one container, named after it so siblings sharing a namespace stay distinct."""
    return [
        {"package": c["package"], "plugin": c["plugin"], "name": f"{c['name']}_{container_name}"}
        for c in container_components()
    ]


class LaunchManager:
    """Manages launch configuration for a node instance.

    Holds canonical launch config in a single LaunchConfig (runtime) object.
    Used for launcher generation and serialization instead of parsing
    instance.configuration.launch. Handles launch_override via apply_override().
    """

    def __init__(self, *, launch_config: LaunchConfig):
        self.launch_config = launch_config
        # Global parameters of a launch-file node, set on the nodes its launch file starts.
        self.global_parameters: List[Dict[str, Any]] = []

    @classmethod
    def from_config(cls, config: Any) -> "LaunchManager":
        """Build LaunchManager from NodeConfig (config.launch and config.package_name)."""
        launch_config = LaunchConfig.from_config(config)
        return cls(launch_config=launch_config)

    def update(self, container_target: str = "", use_intra_process_comms: Optional[bool] = None):
        """Update launch configuration with a new container target and/or IPC setting."""
        if container_target:
            self.launch_config.container_target = container_target
            self.launch_config.launch_state = LaunchState.COMPOSABLE_NODE
        if use_intra_process_comms is not None:
            self.launch_config.use_intra_process_comms = use_intra_process_comms

    @property
    def package_name(self) -> str:
        """Convenience access for code that expects launch_manager.package_name."""
        return self.launch_config.package_name

    @property
    def design_only(self) -> bool:
        return self.launch_config.launch_state == LaunchState.DESIGN_ONLY

    def get_launcher_data(self, instance: "Instance") -> Dict[str, Any]:
        """Build full launcher dict for this node instance (for generation/serialization); empty when nothing is launched."""

        cfg = self.launch_config
        if self.design_only:
            return {}
        resolved_args = cfg.args if cfg.launch_time_args else instance.parameter_manager.resolve_substitutions(cfg.args)

        launcher_data: Dict[str, Any] = {
            "package": cfg.package_name,
            "node_output": cfg.node_output,
            "args": resolved_args,
            "launch_state": cfg.launch_state.value,
        }

        # Set container name and launch-type-specific fields by launch state
        match cfg.launch_state:
            case LaunchState.ROS2_LAUNCH_FILE:
                launcher_data["ros2_launch_file"] = cfg.ros2_launch_file
                if self.global_parameters:
                    launcher_data["global_parameters"] = list(self.global_parameters)
            case LaunchState.NODE_CONTAINER:
                launcher_data["executable"] = cfg.executable
                launcher_data["container_components"] = container_components_for(instance.name)
            case LaunchState.COMPOSABLE_NODE:
                launcher_data["container_target"] = cfg.container_target
                launcher_data["plugin"] = cfg.plugin
                launcher_data["use_intra_process_comms"] = cfg.use_intra_process_comms
            case _:  # SINGLE_NODE
                launcher_data["executable"] = cfg.executable

        # Ports for topic remapping
        launcher_data["ports"] = instance.link_manager.get_all_remap_ports()

        # param_values and param_files from instance (template-ready: parameter_type as string)
        launcher_data["param_values"] = list(instance.parameter_manager.get_parameters_for_launch())
        launcher_data["param_files"] = list(instance.parameter_manager.get_parameter_files_for_launch())
        launcher_data["launch_time_param_files"] = list(instance.parameter_manager.get_launch_time_parameter_files())

        return launcher_data
