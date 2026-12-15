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

"""A subsystem launched alone gets its launching side as nodes of the structure."""

import copy
import json

import pytest

from autoware_system_designer_runtime._impl.ros2.builder import collect_nodes, populate_builder
from autoware_system_designer_runtime._impl.ros2.common.params import parameter_layers
from autoware_system_designer_runtime._impl.ros2.launchers.launch_file import include_cmdline
from autoware_system_designer_runtime.system_runner import bind_deploy_arguments, bind_launching_side

UNIT = "perception"
RECORD = {
    "arguments": [
        {"name": "use_sim_time", "default": "false"},
        {"name": "vehicle_model", "default": "sample_vehicle"},
        {"name": "container_name", "default": "pointcloud_container"},
    ],
    "system_launches": [
        {
            "package": "autoware_global_parameter_loader",
            "file": "launch/global_params.launch.py",
            "scoped": False,
            "arguments": [
                {"name": "use_sim_time", "value": "$(var use_sim_time)"},
                {"name": "vehicle_model", "value": "$(var vehicle_model)"},
            ],
        }
    ],
    "external_containers": [
        {"name": "$(var container_name)", "package": "rclcpp_components", "executable": "component_container_mt"}
    ],
}


def _node(path, state="single_node", **launcher):
    namespace, _, name = path.rpartition("/")
    return {
        "name": name,
        "entity_type": "node",
        "launched": True,
        "namespace": namespace or "/",
        "path": path,
        "compute_unit": UNIT,
        "children": [],
        "parameters": [],
        "launcher": {
            "package": "demo",
            "executable": "node",
            "launch_state": state,
            "ports": [],
            "param_values": [],
            "param_files": [],
            "launch_time_param_files": [],
            **launcher,
        },
    }


def _export(tmp_path, manifest):
    export = tmp_path / "share" / "pkg" / "exports" / UNIT
    (export / "system_structure").mkdir(parents=True)
    (export / "deployment.json").write_text(json.dumps(manifest))
    structure = {
        "data": {
            "name": UNIT,
            "entity_type": "module",
            "compute_unit": "",
            "children": [
                _node(
                    "/perception/filter",
                    "composable_node",
                    plugin="demo::Filter",
                    container_target="$(var container_name)",
                ),
                {**_node("/perception/tracker"), "parameters": [{"name": "use_sim_time", "value": True}]},
                _node("/perception/fusion"),
                _node("/perception/camera", "ros2_launch_file", ros2_launch_file="camera.launch.xml"),
            ],
        }
    }
    path = export / "system_structure" / "default.json"
    path.write_text(json.dumps(structure))
    return str(path), structure


def _launched(tmp_path, manifest, overrides):
    path, structure = _export(tmp_path, manifest)
    data = bind_deploy_arguments(structure, path, deploy=None, overrides=overrides)
    bind_launching_side(data["data"], path, deploy=None, overrides=overrides)
    return {node["path"]: node for node in collect_nodes(data["data"], ecu=UNIT)}


def test_subsystem_gets_its_external_container_and_system_launch(tmp_path):
    nodes = _launched(tmp_path, {"kind": "subsystem", "subsystem": RECORD}, {"use_sim_time": "true"})

    container = nodes["/pointcloud_container"]
    assert container["launcher"]["launch_state"] == "node_container"
    assert container["launcher"]["executable"] == "component_container_mt"
    assert nodes["/perception/filter"]["launcher"]["container_target"] == "/pointcloud_container"

    loader = nodes["/global_params"]
    assert loader["launcher"]["launch_state"] == "ros2_launch_file"
    command = include_cmdline(loader)
    assert command[command.index("--file") + 1] == "global_params.launch.py"
    assert "use_sim_time:=true" in command and "vehicle_model:=sample_vehicle" in command


def test_loader_sim_time_reaches_the_nodes_that_set_none(tmp_path):
    nodes = _launched(tmp_path, {"kind": "subsystem", "subsystem": RECORD}, {"use_sim_time": "true"})

    assert parameter_layers(nodes["/perception/fusion"]) == [{"use_sim_time": True}]
    assert parameter_layers(nodes["/perception/filter"]) == [{"use_sim_time": True}]
    assert [p["value"] for p in nodes["/perception/tracker"]["parameters"]] == [True]
    assert "use_sim_time:=true" in include_cmdline(nodes["/perception/camera"])
    assert nodes["/pointcloud_container"]["parameters"] == []


def _record(**launch):
    record = copy.deepcopy(RECORD)
    record["system_launches"][0].update(launch)
    return record


def test_loader_without_a_vehicle_model_is_not_launched(tmp_path):
    arguments = [{"name": "use_sim_time", "value": "$(var use_sim_time)"}]
    record = _record(arguments=arguments)

    nodes = _launched(tmp_path, {"kind": "subsystem", "subsystem": record}, {"use_sim_time": "true"})

    assert "/global_params" not in nodes
    assert parameter_layers(nodes["/perception/fusion"]) == [{"use_sim_time": True}]


def test_system_launch_besides_the_loader_sets_nothing_on_the_nodes(tmp_path):
    record = _record(package="demo_launch")

    nodes = _launched(tmp_path, {"kind": "subsystem", "subsystem": record}, {})

    assert nodes["/global_params"]["launcher"]["package"] == "demo_launch"
    assert parameter_layers(nodes["/perception/fusion"]) == []


def test_system_launch_named_as_a_node_takes_its_package_in_the_name(tmp_path):
    record = _record(file="launch/pointcloud_container.launch.xml")

    nodes = _launched(tmp_path, {"kind": "subsystem", "subsystem": record}, {})

    assert nodes["/autoware_global_parameter_loader_pointcloud_container"]["launcher"]["ros2_launch_file"] == (
        "pointcloud_container.launch.xml"
    )


def test_argument_only_the_launching_side_uses_must_be_bound(tmp_path):
    record = _record()
    record["arguments"] = [a for a in record["arguments"] if a["name"] != "vehicle_model"]

    with pytest.raises(RuntimeError, match="vehicle_model"):
        _launched(tmp_path, {"kind": "subsystem", "subsystem": record}, {})


def test_subsystem_members_are_built_with_the_launching_side(tmp_path):
    path, structure = _export(tmp_path, {"kind": "subsystem", "subsystem": RECORD})
    data = bind_deploy_arguments(structure, path, deploy=None, overrides={})
    bind_launching_side(data["data"], path, deploy=None, overrides={})

    builder, _ = populate_builder(data["data"], ecu=UNIT)

    assert {"/pointcloud_container", "/global_params", "/perception/fusion"} <= set(builder.build().names())


def test_system_structure_is_left_as_exported(tmp_path):
    nodes = _launched(tmp_path, {"argument_names": []}, {"container_name": "c"})

    assert sorted(nodes) == ["/perception/camera", "/perception/filter", "/perception/fusion", "/perception/tracker"]
