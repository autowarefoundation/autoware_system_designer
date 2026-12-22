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

"""Bare references inherited from a base design resolve in the package of the design holding them."""

import json
from pathlib import Path

import pytest
import yaml
from pipeline_harness import run_pipeline

from autoware_system_designer.common.exceptions import NodeConfigurationError, ValidationError

_FORMAT = "autoware_system_design_format: 0.4.0\n"


def _node(name: str, package: str, param_values: str = "[]") -> str:
    return f"""{_FORMAT}
name: {name}.node
package:
  name: {package}
  provider: dummy
launch:
  plugin: dummy::{name}
  executable: {name.lower()}_node
subscribers: []
publishers: []
param_files: []
param_values: {param_values}
processes: []
"""


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _node_packages(structure: dict) -> dict:
    found = {}

    def walk(instance):
        if instance.get("entity_type") == "node":
            found[instance["path"]] = instance["package"]
        for child in instance.get("children", []):
            walk(child)

    walk(structure["data"])
    return found


@pytest.fixture
def inherited_workspace(tmp_path):
    """`Sensor.node` in alt_pkg and common_pkg, alt_pkg first in load order; the deployment package robot_pkg
    declares none. Base designs in common_pkg reference it bare; their variants live in other packages."""
    ws = tmp_path / "ws"
    _write(ws / "alt_pkg/Sensor.node.yaml", _node("Sensor", "alt_pkg"))
    _write(ws / "common_pkg/Sensor.node.yaml", _node("Sensor", "common_pkg"))
    _write(
        ws / "common_pkg/Base.module.yaml",
        f"""{_FORMAT}
name: Base.module
instances:
  - name: sensor
    entity: Sensor.node
subscribers: []
publishers: []
connections: []
""",
    )
    _write(
        ws / "common_pkg/Base.system.yaml",
        f"""{_FORMAT}
name: Base.system
modes:
  - name: default
    default: true
  - name: sim
components:
  - name: cam
    entity: Sensor.node
    compute_unit: main_ecu
  - name: front
    entity: Base.module
    compute_unit: main_ecu
connections: []
sim:
  override:
    components:
      - name: cam_sim
        entity: Sensor.node
        compute_unit: main_ecu
""",
    )
    _write(
        ws / "alt_pkg/Custom.module.yaml",
        f"""{_FORMAT}
name: Custom.module
base: Base.module
override:
  instances:
    - name: extra
      entity: Sensor.node
""",
    )
    _write(
        ws / "robot_pkg/Robot.system.yaml",
        f"""{_FORMAT}
name: Robot.system
base: Base.system
override:
  components:
    - name: custom
      entity: Custom.module
      compute_unit: main_ecu
""",
    )
    return ws


def test_inherited_references_resolve_in_the_package_of_their_base_design(inherited_workspace, tmp_path):
    run = run_pipeline(inherited_workspace, "robot_pkg/Robot.system.yaml", tmp_path)

    default = _node_packages(run.structure("default"))
    assert default["/cam"] == "common_pkg"
    assert default["/front/sensor"] == "common_pkg"
    assert default["/custom/sensor"] == "common_pkg"
    assert default["/custom/extra"] == "alt_pkg"
    assert _node_packages(run.structure("sim"))["/cam_sim"] == "common_pkg"


def test_component_subsystem_qualifies_a_reference_inherited_from_another_package(inherited_workspace, tmp_path):
    run = run_pipeline(inherited_workspace, "robot_pkg/Robot.system.yaml", tmp_path)

    subsystem_dir = run.exports_dir / "subsystem" / "default"
    front = yaml.safe_load((subsystem_dir / "front.subsystem.yaml").read_text())
    custom = yaml.safe_load((subsystem_dir / "custom.subsystem.yaml").read_text())
    assert front["instance"]["entity"] == "common_pkg/Base.module"
    assert custom["instance"]["entity"] == "Custom.module"


@pytest.fixture
def base_package_workspace(tmp_path):
    """Robot.system in robot_pkg extends Base.system of base_pkg, whose node names its parameter file's package
    through a launch argument."""
    ws = tmp_path / "ws"
    _write(
        ws / "node_pkg/Driver.node.yaml",
        _node(
            "Driver",
            "node_pkg",
            "\n  - name: info\n    type: string\n"
            "    default: $(find-pkg-share  $(var model)_description )/config/info.yaml",
        ),
    )
    _write(
        ws / "base_pkg/Base.system.yaml",
        f"""{_FORMAT}
name: Base.system
arguments:
  - name: model
modes:
  - name: default
    default: true
components:
  - name: driver
    entity: Driver.node
    compute_unit: main_ecu
connections: []
""",
    )
    _write(ws / "robot_pkg/Robot.system.yaml", f"{_FORMAT}\nname: Robot.system\nbase: Base.system\n")
    _write(
        ws / "robot_pkg/deployment/robot.deployments.yaml",
        "base: Robot.system\ndeploy_list:\n  - name: robot_a\n    arguments:\n"
        "      - name: model\n        value: robot_a\n",
    )
    return ws


def test_unit_packages_list_base_designs_and_packages_named_through_arguments(base_package_workspace, tmp_path):
    run = run_pipeline(base_package_workspace, "robot_pkg/deployment/robot.deployments.yaml", tmp_path)

    export = json.loads((run.exports_dir / "unit_packages.json").read_text())
    assert export["modes"]["default"]["design"] == ["base_pkg", "node_pkg", "robot_pkg"]
    assert export["deploys"] == {"robot_a": ["robot_a_description"]}


def test_deployments_table_deploys_a_system_of_its_own_package(base_package_workspace, tmp_path):
    _write(
        base_package_workspace / "robot_pkg/deployment/robot.deployments.yaml",
        "base: Base.system\ndeploy_list:\n  - name: robot_a\n",
    )
    with pytest.raises(ValidationError, match="deploys a system of its own package"):
        run_pipeline(base_package_workspace, "robot_pkg/deployment/robot.deployments.yaml", tmp_path)


def _parameters(structure: dict, path: str) -> dict:
    found = {}

    def walk(instance):
        if instance.get("path") == path:
            found.update({p["name"]: p["value"] for p in instance["parameters"]})
        for child in instance.get("children", []):
            walk(child)

    walk(structure["data"])
    return found


def _system(name: str, body: str) -> str:
    return f"{_FORMAT}\nname: {name}.system\n{body}"


def _parameter_set(name: str, *entries: tuple) -> str:
    lines = [f"{_FORMAT}\nname: {name}.parameter_set\nparameters:"]
    for node, parameter, value in entries:
        lines.append(f"  - node: {node}\n    param_values:\n      - name: {parameter}\n        value: {value}")
    return "\n".join(lines) + "\n"


_AB_VALUES = "\n  - name: a\n    type: int\n    default: 0\n  - name: b\n    type: int\n    default: 0"


def test_variant_naming_its_base_like_itself_extends_the_other_definition(tmp_path):
    ws = tmp_path / "ws"
    _write(ws / "base_pkg/Sensor.node.yaml", _node("Sensor", "base_pkg"))
    _write(ws / "var_pkg/Sensor.node.yaml", f"{_FORMAT}\nname: Sensor.node\nbase: Sensor.node\noverride: {{}}\n")
    components = "components:\n  - name: cam\n    entity: var_pkg/Sensor.node\n    compute_unit: main_ecu\n"
    _write(ws / "robot_pkg/Robot.system.yaml", _system("Robot", components + "connections: []\n"))

    run = run_pipeline(ws, "robot_pkg/Robot.system.yaml", tmp_path, strict=True)
    assert _node_packages(run.structure("default")) == {"/cam": "base_pkg"}
    export = json.loads((run.exports_dir / "unit_packages.json").read_text())
    assert export["modes"]["default"]["design"] == ["base_pkg", "robot_pkg", "var_pkg"]


def test_ambiguous_base_named_like_its_variant_fails_a_strict_build(tmp_path):
    ws = tmp_path / "ws"
    _write(ws / "base_pkg/Sensor.node.yaml", _node("Sensor", "base_pkg"))
    _write(ws / "other_pkg/Sensor.node.yaml", _node("Sensor", "other_pkg"))
    _write(ws / "var_pkg/Sensor.node.yaml", f"{_FORMAT}\nname: Sensor.node\nbase: Sensor.node\noverride: {{}}\n")
    components = "components:\n  - name: cam\n    entity: var_pkg/Sensor.node\n    compute_unit: main_ecu\n"
    _write(ws / "robot_pkg/Robot.system.yaml", _system("Robot", components + "connections: []\n"))

    with pytest.raises(ValidationError, match="duplicated entity name"):
        run_pipeline(ws, "robot_pkg/Robot.system.yaml", tmp_path, strict=True)


@pytest.mark.parametrize("base", ["A.system", "robot_pkg/A.system"])
def test_variant_as_its_own_base_is_reported(tmp_path, base):
    ws = tmp_path / "ws"
    _write(ws / "robot_pkg/A.system.yaml", _system("A", f"base: {base}\n"))
    with pytest.raises(ValidationError, match="base of A.system is the variant itself"):
        run_pipeline(ws, "robot_pkg/A.system.yaml", tmp_path)


def test_variant_of_a_variant_is_an_error(tmp_path):
    ws = tmp_path / "ws"
    _write(ws / "base_pkg/Sensor.node.yaml", _node("Sensor", "base_pkg"))
    _write(ws / "base_pkg/Sensor_a.node.yaml", f"{_FORMAT}\nname: Sensor_a.node\nbase: Sensor.node\n")
    _write(ws / "var_pkg/Sensor_b.node.yaml", f"{_FORMAT}\nname: Sensor_b.node\nbase: Sensor_a.node\n")
    components = "components:\n  - name: cam\n    entity: {}\n    compute_unit: main_ecu\nconnections: []\n"
    _write(ws / "robot_pkg/Robot.system.yaml", _system("Robot", components.format("Sensor_a.node")))
    run = run_pipeline(ws, "robot_pkg/Robot.system.yaml", tmp_path)
    assert _node_packages(run.structure("default")) == {"/cam": "base_pkg"}

    _write(ws / "robot_pkg/Robot.system.yaml", _system("Robot", components.format("Sensor_b.node")))
    with pytest.raises(NodeConfigurationError, match=r"base of Sensor_b.node is itself a variant: Sensor_a.node"):
        run_pipeline(ws, "robot_pkg/Robot.system.yaml", tmp_path)


@pytest.mark.parametrize("variant", ["Sensor", "Sensor_fast"])
def test_base_is_the_original_when_a_nearer_package_declares_a_variant_of_its_name(tmp_path, variant):
    ws = tmp_path / "ws"
    same_name = f"{_FORMAT}\nname: Sensor.node\nbase: Sensor.node\n"
    _write(ws / "base_pkg/deep/Sensor.node.yaml", _node("Sensor", "base_pkg"))
    _write(ws / "kit_b/Sensor.node.yaml", same_name)
    _write(ws / f"kit_a/{variant}.node.yaml", same_name.replace("name: Sensor", f"name: {variant}"))
    components = f"components:\n  - name: cam\n    entity: kit_a/{variant}.node\n    compute_unit: main_ecu\n"
    _write(ws / "robot_pkg/Robot.system.yaml", _system("Robot", components + "connections: []\n"))

    run = run_pipeline(ws, "robot_pkg/Robot.system.yaml", tmp_path, strict=True)
    assert _node_packages(run.structure("default")) == {"/cam": "base_pkg"}


@pytest.mark.parametrize("variant_package", ["kit_a", "robot_pkg"])
def test_base_naming_a_variant_in_scope_is_an_error(tmp_path, variant_package):
    ws = tmp_path / "ws"
    _write(ws / "base_pkg/deep/Sensor.node.yaml", _node("Sensor", "base_pkg"))
    _write(ws / variant_package / "Sensor.node.yaml", f"{_FORMAT}\nname: Sensor.node\nbase: Sensor.node\n")
    _write(ws / "kit_a/Sensor_fast.node.yaml", f"{_FORMAT}\nname: Sensor_fast.node\nbase: Sensor.node\n")
    components = "components:\n  - name: cam\n    entity: Sensor_fast.node\n    compute_unit: main_ecu\n"
    _write(ws / "robot_pkg/Robot.system.yaml", _system("Robot", components + "connections: []\n"))

    with pytest.raises(NodeConfigurationError, match=r"base of Sensor_fast.node is itself a variant: Sensor.node"):
        run_pipeline(ws, "robot_pkg/Robot.system.yaml", tmp_path, strict=True)


def test_base_naming_a_variant_of_the_deployment_package_is_an_error(tmp_path):
    """The package of the variant declaring an original of the name does not change the definition named."""
    ws = tmp_path / "ws"
    _write(ws / "base_pkg/Sensor.node.yaml", _node("Sensor", "base_pkg"))
    _write(ws / "kit_a/deep/Sensor.node.yaml", _node("Sensor", "kit_a"))
    _write(ws / "kit_a/deep/Sensor_fast.node.yaml", f"{_FORMAT}\nname: Sensor_fast.node\nbase: {{}}\n")
    _write(ws / "robot_pkg/Sensor.node.yaml", f"{_FORMAT}\nname: Sensor.node\nbase: base_pkg/Sensor.node\n")
    components = "components:\n  - name: cam\n    entity: Sensor_fast.node\n    compute_unit: main_ecu\n"
    _write(ws / "robot_pkg/Robot.system.yaml", _system("Robot", components + "connections: []\n"))
    fast = ws / "kit_a/deep/Sensor_fast.node.yaml"
    template = fast.read_text()

    fast.write_text(template.format("Sensor.node"))
    with pytest.raises(NodeConfigurationError, match=r"base of Sensor_fast.node is itself a variant: Sensor.node"):
        run_pipeline(ws, "robot_pkg/Robot.system.yaml", tmp_path, strict=True)

    fast.write_text(template.format("kit_a/Sensor.node"))
    run = run_pipeline(ws, "robot_pkg/Robot.system.yaml", tmp_path, strict=True)
    assert _node_packages(run.structure("default")) == {"/cam": "kit_a"}


def test_variant_runs_and_builds_the_package_of_its_base(tmp_path):
    """The parameter files a variant adds are files of that package too."""
    ws = tmp_path / "ws"
    for name in ("sensor", "extra"):
        _write(ws / f"base_pkg/config/{name}.param.yaml", f"/**:\n  ros__parameters:\n    {name}: 1\n")
    param_files = "param_files:\n  - name: sensor_file\n    default: config/sensor.param.yaml\n"
    _write(ws / "base_pkg/Sensor.node.yaml", _node("Sensor", "base_pkg").replace("param_files: []\n", param_files))
    _write(
        ws / "var_pkg/Sensor_a.node.yaml",
        f"{_FORMAT}\nname: Sensor_a.node\nbase: Sensor.node\noverride:\n"
        "  param_files:\n    - name: extra_file\n      default: config/extra.param.yaml\n",
    )
    components = "components:\n  - name: cam\n    entity: Sensor_a.node\n    compute_unit: main_ecu\n"
    _write(ws / "robot_pkg/Robot.system.yaml", _system("Robot", components + "connections: []\n"))

    _write(ws / "workspace.yaml", "workspace:\n  - provider: dummy\n    resolution: source\n")
    run = run_pipeline(
        ws, "robot_pkg/Robot.system.yaml", tmp_path, strict=True, workspace_yaml=str(ws / "workspace.yaml")
    )
    assert _parameters(run.structure("default"), "/cam") == {"sensor": 1, "extra": 1}
    launchers = [path.read_text() for path in run.launcher_dir("default").rglob("*.launch.xml")]
    assert sum('<node pkg="base_pkg" exec="sensor_node"' in launcher for launcher in launchers) == 1
    script = (run.exports_dir / "build_scripts/default/build_main_ecu.sh").read_text()
    assert "base_pkg" in script and "var_pkg" not in script
    units = json.loads((run.exports_dir / "unit_packages.json").read_text())["modes"]["default"]["compute_units"]
    assert units["main_ecu"]["run"] == ["base_pkg"]


@pytest.fixture
def tuned_workspace(tmp_path):
    """`Tune.parameter_set` in base_pkg sets `a` and in mid_pkg sets `b`; the system of each lists it bare.

    robot_pkg, the deployment package, declares neither."""
    ws = tmp_path / "ws"
    _write(ws / "node_pkg/Sensor.node.yaml", _node("Sensor", "node_pkg", _AB_VALUES))
    _write(
        ws / "node_pkg/Unit.module.yaml",
        f"{_FORMAT}\nname: Unit.module\ninstances:\n  - name: sensor\n    entity: Sensor.node\n"
        "subscribers: []\npublishers: []\nconnections: []\n",
    )
    _write(
        ws / "base_pkg/Tune.parameter_set.yaml",
        _parameter_set("Tune", ("/cam/sensor", "a", 1), ("/rear/sensor", "a", 1)),
    )
    _write(
        ws / "mid_pkg/Tune.parameter_set.yaml",
        _parameter_set("Tune", ("/cam/sensor", "b", 2), ("/rear/sensor", "b", 2)),
    )
    components = "".join(
        f"  - name: {name}\n    entity: Unit.module\n    compute_unit: main_ecu\n" for name in ("cam", "rear")
    )
    modes = "modes:\n  - name: default\n    default: true\n  - name: sim\n"
    _write(
        ws / "base_pkg/Base.system.yaml",
        _system("Base", f"{modes}parameter_sets:\n  - Tune.parameter_set\ncomponents:\n{components}connections: []\n"),
    )
    _write(
        ws / "mid_pkg/Mid.system.yaml",
        _system("Mid", "base: Base.system\noverride:\n  parameter_sets:\n    - Tune.parameter_set\n"),
    )
    (ws / "robot_pkg").mkdir()
    return ws


def test_same_named_parameter_sets_of_base_and_variant_both_apply(tuned_workspace, tmp_path):
    run = run_pipeline(tuned_workspace, "mid_pkg/Mid.system.yaml", tmp_path, package="robot_pkg")
    assert _parameters(run.structure("default"), "/cam/sensor") == {"a": 1, "b": 2}


def test_mode_block_lists_the_parameter_set_its_base_lists(tuned_workspace, tmp_path):
    _write(
        tuned_workspace / "mid_pkg/Mid.system.yaml",
        _system(
            "Mid",
            "base: Base.system\noverride:\n  sim:\n    override:\n      parameter_sets:\n        - Tune.parameter_set\n",
        ),
    )
    run = run_pipeline(tuned_workspace, "mid_pkg/Mid.system.yaml", tmp_path, package="robot_pkg")
    assert _parameters(run.structure("default"), "/cam/sensor") == {"a": 1, "b": 0}
    assert _parameters(run.structure("sim"), "/cam/sensor") == {"a": 1, "b": 2}


def test_removed_and_relisted_parameter_set_is_the_one_of_the_variant(tuned_workspace, tmp_path):
    _write(
        tuned_workspace / "mid_pkg/Mid.system.yaml",
        _system(
            "Mid",
            "base: Base.system\nremove:\n  parameter_sets:\n    - Tune.parameter_set\n"
            "override:\n  parameter_sets:\n    - Tune.parameter_set\n",
        ),
    )
    run = run_pipeline(tuned_workspace, "mid_pkg/Mid.system.yaml", tmp_path, package="robot_pkg")
    assert _parameters(run.structure("default"), "/cam/sensor") == {"a": 0, "b": 2}


def test_component_subsystem_keeps_same_named_parameter_sets_apart(tuned_workspace, tmp_path):
    run = run_pipeline(tuned_workspace, "mid_pkg/Mid.system.yaml", tmp_path, package="robot_pkg")

    subsystem_dir = run.exports_dir / "subsystem" / "default"
    names = yaml.safe_load((subsystem_dir / "cam.subsystem.yaml").read_text())["instance"]["parameter_sets"]
    assert names == ["Tune_cam_default.parameter_set", "Tune_cam_default_2.parameter_set"]
    values = {}
    for name in names:
        (path,) = subsystem_dir.rglob(f"{name}.yaml")
        for entry in yaml.safe_load(path.read_text())["parameters"]:
            values.update({value["name"]: value["value"] for value in entry["param_values"]})
    assert values == {"a": 1, "b": 2}


def test_design_packages_hold_every_file_the_build_reads(tuned_workspace, tmp_path):
    """A parameter set reaching no node, and the global parameter and variable files of the system."""
    ws = tuned_workspace
    _write(ws / "idle_pkg/Idle.parameter_set.yaml", _parameter_set("Idle", ("/absent", "a", 1)))
    for package in ("global_pkg", "variable_pkg"):
        _write(ws / package / "config/values.param.yaml", "/**:\n  ros__parameters:\n    speed: 1.0\n")
    _write(
        ws / "robot_pkg/Robot.system.yaml",
        _system(
            "Robot",
            "base: Base.system\noverride:\n  parameter_sets:\n    - Idle.parameter_set\n"
            "  variable_files:\n    - name: vehicle\n"
            "      value: $(find-pkg-share variable_pkg)/config/values.param.yaml\n"
            "  global_parameters:\n    param_files:\n"
            "      - $(find-pkg-share global_pkg)/config/values.param.yaml\n",
        ),
    )
    run = run_pipeline(ws, "robot_pkg/Robot.system.yaml", tmp_path)
    export = json.loads((run.exports_dir / "unit_packages.json").read_text())
    for mode in ("default", "sim"):
        assert export["modes"][mode]["design"] == [
            "base_pkg",
            "global_pkg",
            "idle_pkg",
            "node_pkg",
            "robot_pkg",
            "variable_pkg",
        ]
