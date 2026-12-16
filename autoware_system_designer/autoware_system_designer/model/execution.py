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

from enum import Enum
from typing import Any, Dict, Optional


class LaunchState(str, Enum):
    """Launch mode for a node instance."""

    ROS2_LAUNCH_FILE = "ros2_launch_file"
    SINGLE_NODE = "single_node"
    COMPOSABLE_NODE = "composable_node"
    NODE_CONTAINER = "node_container"
    # In the graph for its ports only; served by a process started outside the design, so nothing is built or launched.
    DESIGN_ONLY = "design_only"

    @classmethod
    def from_config(cls, launch: Optional[Dict[str, Any]]) -> "LaunchState":
        """Launch state a node design declares: design-only, a launch file, or a single node."""
        if not launch:
            return cls.SINGLE_NODE
        if launch.get("launch_state") == cls.DESIGN_ONLY.value:
            return cls.DESIGN_ONLY
        if launch.get("ros2_launch_file") not in (None, ""):
            return cls.ROS2_LAUNCH_FILE
        return cls.SINGLE_NODE


class LaunchConfig:
    """Canonical launch configuration for a node instance.

    Holds all launch-related fields; used by LaunchManager for launcher
    generation and serialization.
    """

    def __init__(
        self,
        *,
        package_name: str = "",
        ros2_launch_file: Optional[str] = None,
        node_output: str = "screen",
        args: str = "",
        plugin: str = "",
        executable: str = "",
        container_target: str = "",
        launch_state: LaunchState = LaunchState.SINGLE_NODE,
        use_intra_process_comms: bool = False,
        launch_time_args: bool = False,
    ):
        self.package_name = package_name
        self.ros2_launch_file = ros2_launch_file
        self.node_output = node_output
        self.args = args
        self.plugin = plugin
        self.executable = executable
        self.container_target = container_target
        self.launch_state = launch_state
        self.use_intra_process_comms = use_intra_process_comms
        # The args hold launch-time substitutions and stay as written at build time.
        self.launch_time_args = launch_time_args

    @classmethod
    def from_config(cls, config: Any) -> "LaunchConfig":
        """Build LaunchConfig from NodeConfig (config.launch and config.package_name)."""
        launch = getattr(config, "launch", None) or {}
        package_name = getattr(config, "package_name", None) or ""

        ros2_launch_file = launch.get("ros2_launch_file")
        node_output = launch.get("node_output", "screen")
        args = launch.get("args", "")
        plugin = launch.get("plugin", "")
        executable = launch.get("executable", "")
        launch_state = LaunchState.from_config(launch)

        return cls(
            package_name=package_name,
            ros2_launch_file=ros2_launch_file,
            node_output=node_output,
            args=args,
            plugin=plugin,
            executable=executable,
            launch_state=launch_state,
        )
