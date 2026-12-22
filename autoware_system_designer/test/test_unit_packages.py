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

"""Packages of each compute unit, exported as unit_packages.json."""

import json

from pipeline_harness import run_pipeline, stage_case

from autoware_system_designer.generator.subsystem_parameters import PackagePaths
from autoware_system_designer.generator.unit_packages import design_packages, referenced_packages, unit_packages


def _node(unit, package, launched=True, **launcher):
    return {
        "entity_type": "node",
        "compute_unit": unit,
        "package": package,
        "launched": launched,
        "launcher": {"package": package, **launcher},
    }


def test_run_packages_cover_nodes_and_container_components():
    data = {
        "entity_type": "system",
        "children": [
            _node("main_ecu", "rclcpp_components", container_components=[{"package": "glog_pkg"}]),
            _node("main_ecu", "filter_pkg"),
            _node("sub_ecu", "driver_pkg"),
            _node("sub_ecu", "debug_pkg", launched=False),
        ],
    }
    units = unit_packages(data, PackagePaths([]))
    assert units["main_ecu"]["run"] == ["filter_pkg", "glog_pkg", "rclcpp_components"]
    assert units["sub_ecu"]["run"] == ["driver_pkg"]


def test_data_packages_are_named_by_path_substitution_or_resource_url():
    data = _node(
        "main_ecu",
        "filter_pkg",
        param_files=[{"path": "/ws/src/config_pkg/config/filter.param.yaml"}],
        param_values=[
            {"name": "model", "value": "$(find-pkg-share model_pkg)/model.onnx"},
            {"name": "info", "value": "package://calibration_pkg/camera.yaml"},
            {"name": "own", "value": "/ws/src/filter_pkg/config/own.yaml"},
        ],
    )
    package_paths = PackagePaths([("/ws/src/config_pkg", "config_pkg"), ("/ws/src/filter_pkg", "filter_pkg")])
    units = unit_packages(data, package_paths)
    assert units == {"main_ecu": {"run": ["filter_pkg"], "data": ["calibration_pkg", "config_pkg", "model_pkg"]}}


def test_url_naming_its_package_through_an_argument_names_no_package():
    url = "package://robot_$(var id)_description/x"
    assert referenced_packages(url, PackagePaths([])) == set()
    assert referenced_packages("package://robot_a_description", PackagePaths([])) == {"robot_a_description"}


def test_parameter_files_expanded_at_build_time_name_data_packages():
    data = _node("main_ecu", "filter_pkg")
    data["parameter_files"] = [{"name": "tuning", "path": "/ws/src/tuning_pkg/config/filter.param.yaml"}]
    units = unit_packages(data, PackagePaths([("/ws/src/tuning_pkg", "tuning_pkg")]))
    assert units["main_ecu"]["data"] == ["tuning_pkg"]


def test_design_packages_own_the_design_files_of_the_structure_and_the_files_read():
    data = {"source_file": "/ws/a/A.system.yaml", "children": [{"source_file": "/ws/b/B.node.yaml"}]}
    file_package_map = {"/ws/a/A.system.yaml": "a_pkg", "/ws/b/B.node.yaml": "b_pkg", "/ws/c/C.node.yaml": "c_pkg"}
    package_paths = PackagePaths([("/ws/d", "d_pkg")])
    assert design_packages([data], file_package_map, [], package_paths) == ["a_pkg", "b_pkg"]
    read = ["/ws/c/C.node.yaml", "/ws/d/config/global.param.yaml"]
    assert design_packages([data], file_package_map, read, package_paths) == ["a_pkg", "b_pkg", "c_pkg", "d_pkg"]


def test_export_lists_units_of_each_mode_with_their_launch_file(tmp_path):
    workspace = stage_case("compute_units", tmp_path)
    run = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path)

    export = json.loads((run.exports_dir / "unit_packages.json").read_text())
    assert export["name"] == "Multi"
    assert sorted(export["modes"]) == ["default", "solo"]
    units = export["modes"]["solo"]["compute_units"]
    assert units["main_ecu"]["launch_file"] == "exports/Multi/launcher/solo/main_ecu/main_ecu.launch.xml"
    assert (run.out_root / units["main_ecu"]["launch_file"]).is_file()
    # A unit no node of the mode runs on keeps its launcher and needs no package.
    assert units["sub_ecu"]["run"] == []
    # An offboard unit has no launcher.
    assert "launch_file" not in units["remote_ecu"]


def test_design_only_node_package_is_a_design_package_only(tmp_path):
    workspace = stage_case("design_only", tmp_path)
    run = run_pipeline(workspace, "app_pkg/Tool.system.yaml", tmp_path)

    mode = json.loads((run.exports_dir / "unit_packages.json").read_text())["modes"]["default"]
    assert mode["design"] == ["app_pkg", "tools_pkg"]
    assert "tools_pkg" not in mode["compute_units"]["main_ecu"]["run"]
