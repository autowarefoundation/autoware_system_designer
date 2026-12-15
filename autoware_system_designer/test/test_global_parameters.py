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
from pipeline_harness import run_pipeline, stage_case

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.linter import lint_files


def _nodes(entity, out=None):
    out = {} if out is None else out
    if entity.get("entity_type") == "node":
        out[entity["name"]] = entity
    for child in entity.get("children", []):
        _nodes(child, out)
    return out


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("global_parameters")
    workspace = stage_case("global_parameters", tmp_path)
    return run_pipeline(workspace, "wrapper_pkg/Global.system.yaml", tmp_path, strict=True)


def test_designed_node_holds_globals_below_its_own_values(run):
    user = _nodes(run.structure("default")["data"])["user"]
    params = {p["name"]: (p["value"], p["parameter_type"]) for p in user["parameters"]}

    assert params["max_steer_angle"] == (0.7, "global")
    assert params["use_sim_time"] == (False, "global")
    assert params["wheel_base"] == (1.0, "default")
    assert params["vehicle_code"] == ("001", "global")


def test_structure_lists_the_global_parameters_of_the_system_once(run):
    listed = run.structure("default")["metadata"]["global_parameters"]

    assert {p["name"]: (p["value"], p["parameter_type"]) for p in listed} == {
        "wheel_base": (2.79, "global"),
        "max_steer_angle": (0.7, "global"),
        "use_sim_time": (False, "global"),
        "vehicle_id": ("$(var vehicle_id)", "global"),
        "vehicle_code": ("001", "global"),
    }


def test_launch_file_node_holds_globals_apart_from_launch_arguments(run):
    wrapper = _nodes(run.structure("default")["data"])["map"]

    assert [p["name"] for p in wrapper["parameters"]] == ["map_file"]
    assert {p["name"]: p["value"] for p in wrapper["launcher"]["global_parameters"]} == {
        "wheel_base": 2.79,
        "max_steer_angle": 0.7,
        "use_sim_time": False,
        "vehicle_id": "$(var vehicle_id)",
        "vehicle_code": "001",
    }


def test_mode_overrides_a_global_value(run):
    nodes = _nodes(run.structure("simulation")["data"])

    user = {p["name"]: p["value"] for p in nodes["user"]["parameters"]}
    wrapper = {p["name"]: p["value"] for p in nodes["map"]["launcher"]["global_parameters"]}
    assert user["use_sim_time"] is True
    assert wrapper["use_sim_time"] is True
    assert wrapper["wheel_base"] == 2.79


def test_mode_removes_global_files_and_values(run):
    user = {
        p["name"]: (p["value"], p["parameter_type"])
        for p in _nodes(run.structure("bare")["data"])["user"]["parameters"]
    }

    assert "max_steer_angle" not in user
    assert "vehicle_code" not in user
    assert user["wheel_base"] == (1.0, "default")
    assert user["use_sim_time"] == (False, "global")


@pytest.mark.parametrize(
    "rule, message",
    [
        ("override:\n  global_parameters:\n    param_values:\n      - value: 1\n", "'name' is a required property"),
        ("override:\n  global_parameters:\n    params: []\n", "'params' was unexpected"),
    ],
)
def test_lint_checks_global_parameter_rules(tmp_path, rule, message):
    path = tmp_path / "Variant.system.yaml"
    path.write_text("autoware_system_design_format: 0.5.0\nname: Variant.system\nbase: Global.system\n" + rule)

    (result,) = lint_files([path])
    assert any(message in error["message"] for error in result.errors)


def test_lint_checks_global_parameter_removal(tmp_path):
    # The anyOf error message depends on the jsonschema version; its location does not.
    path = tmp_path / "Variant.system.yaml"
    path.write_text(
        "autoware_system_design_format: 0.5.0\nname: Variant.system\nbase: Global.system\n"
        "default:\n  remove:\n    global_parameters:\n      param_values:\n        - nam: x\n"
    )

    (result,) = lint_files([path])
    assert any(error.get("yaml_path") == "/default/remove/global_parameters/param_values/0" for error in result.errors)


def test_launcher_scopes_the_globals_to_the_included_launch_file(run):
    launcher = (run.launcher_dir("default") / "main_ecu" / "map" / "map.launch.xml").read_text()

    group = launcher[launcher.index("<group>") : launcher.index("</group>")]
    assert '<set_parameter name="wheel_base" value="2.79"/>' in group
    assert '<set_parameter name="use_sim_time" value="false"/>' in group
    assert '<set_parameter name="vehicle_code" value="&#39;001&#39;"/>' in group
    assert '<set_parameter name="vehicle_id" value="&#39;$(var vehicle_id)&#39;"/>' in group
    assert '<arg name="vehicle_id"/>' in launcher
    assert "map_loader.launch.xml" in group

    user = (run.launcher_dir("default") / "main_ecu" / "user" / "user.launch.xml").read_text()
    assert '<param name="max_steer_angle" value="0.7"/>' in user
    assert user.index('name="max_steer_angle"') < user.index('name="wheel_base"')


_LOADER_NODE = """autoware_system_design_format: 0.4.0

name: GlobalParameterLoader.node

package:
  name: autoware_global_parameter_loader
  provider: autoware

launch:
  ros2_launch_file: global_params.launch.py

subscribers: []
publishers: []
param_files: []
param_values: []
processes: []
"""


def test_system_with_global_parameters_rejects_a_loader_node(tmp_path):
    workspace = stage_case("global_parameters", tmp_path)
    loader_dir = workspace / "autoware_global_parameter_loader"
    loader_dir.mkdir()
    (loader_dir / "GlobalParameterLoader.node.yaml").write_text(_LOADER_NODE)
    system = workspace / "wrapper_pkg" / "Global.system.yaml"
    system.write_text(
        system.read_text().replace(
            "components:\n",
            "components:\n  - name: global_params\n    entity: GlobalParameterLoader.node\n    compute_unit: main_ecu\n",
        )
    )

    with pytest.raises(ValidationError, match="must not launch autoware_global_parameter_loader"):
        run_pipeline(workspace, "wrapper_pkg/Global.system.yaml", tmp_path, strict=True)
