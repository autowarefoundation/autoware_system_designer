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

from autoware_system_designer.common.exceptions import ValidationError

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
