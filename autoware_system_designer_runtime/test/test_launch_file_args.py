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

import pytest

from autoware_system_designer_runtime._impl.ros2.launchers.launch_file import include_cmdline


def _launch_args(parameters):
    spec = {"launcher": {"package": "pkg", "ros2_launch_file": "a.launch.xml"}, "parameters": parameters}
    cmd = include_cmdline(spec)
    return [cmd[i + 1] for i, token in enumerate(cmd) if token == "--launch-arg"]


def test_boolean_launch_args_are_lowercase():
    args = _launch_args(
        [
            {"name": "as_bool", "value": False},
            {"name": "as_string", "value": "false", "type": "string"},
            {"name": "as_true", "value": True},
        ]
    )
    assert args == ["as_bool:=false", "as_string:=false", "as_true:=true"]


def test_list_and_scalar_launch_args():
    args = _launch_args([{"name": "items", "value": [1, 2]}, {"name": "rate", "value": 10}])
    assert args == ["items:=[1, 2]", "rate:=10"]


def test_global_parameters_are_typed_json_apart_from_launch_args():
    spec = {
        "launcher": {
            "package": "pkg",
            "ros2_launch_file": "a.launch.xml",
            "global_parameters": [
                {"name": "wheel_base", "value": "2.79", "type": "double"},
                {"name": "use_sim_time", "value": False, "type": "bool"},
                {"name": "vehicle_code", "value": "001", "type": "string"},
            ],
        },
        "parameters": [],
    }
    cmd = include_cmdline(spec)
    assert "--launch-arg" not in cmd
    assert [cmd[i + 1] for i, token in enumerate(cmd) if token == "--global-param"] == [
        "wheel_base:=2.79",
        "use_sim_time:=false",
        'vehicle_code:="001"',
    ]


def _member(namespace, package="ros2_socketcan", name="socket_can_receiver"):
    return {
        "name": name,
        "namespace": namespace,
        "launcher": {"package": package, "ros2_launch_file": "socket_can_receiver.launch.py"},
        "parameters": [],
    }


def _namespace_arg(cmd):
    return cmd[cmd.index("--namespace") + 1] if "--namespace" in cmd else None


def test_launch_file_below_the_root_runs_in_its_parent_namespace():
    assert _namespace_arg(include_cmdline(_member("/sensing/imu/main"))) == "/sensing/imu/main"


def test_namespace_that_ends_with_the_node_name_gives_its_parent():
    # The same rule as the __ns of a single node (parent_namespace).
    cmd = include_cmdline(_member("/sensing/imu/main/socket_can_receiver"))
    assert _namespace_arg(cmd) == "/sensing/imu/main"


@pytest.mark.parametrize("namespace", ["/", "", None])
def test_launch_file_at_the_root_gets_no_namespace(namespace):
    assert _namespace_arg(include_cmdline(_member(namespace))) is None


def test_global_parameter_loader_gets_no_namespace():
    member = _member("/ros2_system", package="autoware_global_parameter_loader", name="global_parameter_loader")
    assert _namespace_arg(include_cmdline(member)) is None


def _actions(tmp_path, namespace):
    from autoware_system_designer_runtime._impl.ros2.launchers.launch_file import _build_actions

    launch_file = tmp_path / "a.launch.xml"
    launch_file.write_text('<launch><arg name="interface"/></launch>')
    return _build_actions(
        str(launch_file), {"interface": "can0", "undeclared": "1"}, [], {"use_sim_time": False}, namespace
    )


def test_build_actions_pushes_the_namespace_around_the_include_only(tmp_path):
    pytest.importorskip("launch_ros")
    from launch import LaunchContext
    from launch.actions import GroupAction, IncludeLaunchDescription
    from launch.utilities import perform_substitutions
    from launch_ros.actions import PushRosNamespace, SetParameter

    actions = _actions(tmp_path, "/sensing/imu/main")
    # Parameter actions stay outside the group so that they reach every node of the process.
    assert all(isinstance(action, SetParameter) for action in actions[:-1])
    group = actions[-1]
    assert isinstance(group, GroupAction)
    # A scoped group adds its own push/pop of launch configurations around the entities.
    inner = group.get_sub_entities()
    push = next(i for i, action in enumerate(inner) if isinstance(action, PushRosNamespace))
    include = next(i for i, action in enumerate(inner) if isinstance(action, IncludeLaunchDescription))
    assert push < include
    assert perform_substitutions(LaunchContext(), inner[push].namespace) == "/sensing/imu/main"


def test_build_actions_without_namespace_includes_directly(tmp_path):
    pytest.importorskip("launch_ros")
    from launch.actions import IncludeLaunchDescription

    actions = _actions(tmp_path, None)
    assert isinstance(actions[-1], IncludeLaunchDescription)
