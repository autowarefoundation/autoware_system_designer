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

"""Standalone launcher of one node design: parameter files, parameter values and the base of a variant."""

import importlib.util
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from autoware_system_designer.generator.ros2_launcher.generate_node_launcher import generate_node_launcher
from autoware_system_designer.registry.node_design import load_node_design

_NODE = """\
autoware_system_design_format: 0.4.0
name: Probe.node
description: Node with parameter files and typed values.
package:
  name: nl_pkg
  provider: dummy
launch:
  plugin: nl::Probe
  executable: probe_node
  node_output: screen
{launch_extra}subscribers: []
publishers: []
param_files:
  - name: probe_param_path
    default: config/probe.param.yaml
  - name: literal_param_path
    default: config/literal.param.yaml
    allow_substs: false
param_values:
  - name: enabled
    type: bool
    default: true
  - name: gain
    type: double
    default: 1.0e-5
  - name: serial
    type: string
    default: "012"
  - name: scales
    type: double_array
    default: [1.0, 2.5]
processes: []
"""


def _launcher(tmp_path, launch_extra: str = "") -> ET.Element:
    design = tmp_path / "Probe.node.yaml"
    design.write_text(_NODE.format(launch_extra=launch_extra))
    return ET.parse(generate_node_launcher(load_node_design(str(design)), str(tmp_path / "launch"))).getroot()


def test_node_loads_its_parameter_files(tmp_path):
    root = _launcher(tmp_path)
    args = {arg.get("name"): arg.get("default") for arg in root.findall("arg")}
    assert args["probe_param_path"] == "$(find-pkg-share nl_pkg)/config/probe.param.yaml"
    files = [(p.get("from"), p.get("allow_substs")) for p in root.find("node").findall("param") if p.get("from")]
    assert files == [("$(var probe_param_path)", "true"), ("$(var literal_param_path)", "false")]


def test_parameter_defaults_use_launch_value_text(tmp_path):
    root = _launcher(tmp_path)
    args = {arg.get("name"): arg.get("default") for arg in root.findall("arg")}
    assert args["enabled"] == "true"
    assert args["gain"] == "0.00001"
    assert args["serial"] == "012"
    assert args["scales"] == "[1.0, 2.5]"


def test_only_string_parameters_are_marked_as_text(tmp_path):
    root = _launcher(tmp_path)
    types = {p.get("name"): p.get("type") for p in root.find("node").findall("param") if p.get("name")}
    assert types == {"enabled": None, "gain": None, "serial": "str", "scales": None}


_VARIANT = """\
autoware_system_design_format: 0.4.0
name: Probe_fast.node
base: {base}
override:
  param_files:
    - name: fast_param_path
      default: config/fast.param.yaml
  param_values:
    - name: gain
      type: double
      default: 2.0
"""


@pytest.fixture
def generate():
    """`run` of script/generate_node_launcher.py; the script dir is not a package."""
    path = Path(__file__).resolve().parents[1] / "script" / "generate_node_launcher.py"
    spec = importlib.util.spec_from_file_location("generate_node_launcher_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.run


def _package_design(package_dir: Path, name: str, text: str) -> Path:
    (package_dir / "design").mkdir(parents=True, exist_ok=True)
    (package_dir / "package.xml").write_text(f"<package><name>{package_dir.name}</name></package>")
    design = package_dir / "design" / f"{name}.node.yaml"
    design.write_text(text)
    return design


@pytest.mark.parametrize("base", ["Probe.node", "nl_pkg/Probe.node"])
@pytest.mark.parametrize("variant_package", ["nl_pkg", "variant_pkg"])
def test_variant_launches_the_node_of_its_base(tmp_path, generate, base, variant_package):
    src = tmp_path / "ws" / "src"
    designs = {"Probe": _package_design(src / "nl_pkg", "Probe", _NODE.format(launch_extra=""))}
    variant = _package_design(src / variant_package, "Probe_fast", _VARIANT.format(base=base))
    own = [str(path) for path in (*designs.values(), variant) if path.parents[1].name == variant_package]

    assert generate(own, str(tmp_path / "launch"), str(tmp_path / "ws")) == 0
    root = ET.parse(tmp_path / "launch" / "probe_fast.launch.xml").getroot()
    args = {arg.get("name"): arg.get("default") for arg in root.findall("arg")}
    node = root.find("node")
    assert (node.get("pkg"), node.get("exec")) == ("nl_pkg", "probe_node")
    assert args["probe_param_path"] == "$(find-pkg-share nl_pkg)/config/probe.param.yaml"
    assert args["fast_param_path"] == "$(find-pkg-share nl_pkg)/config/fast.param.yaml"
    assert (args["gain"], args["serial"]) == ("2.0", "012")


def test_variant_in_a_linked_package_finds_its_base_in_the_workspace(tmp_path, generate):
    src = tmp_path / "ws" / "src"
    _package_design(src / "nl_pkg", "Probe", _NODE.format(launch_extra=""))
    _package_design(tmp_path / "elsewhere/variant_pkg", "Probe_fast", _VARIANT.format(base="Probe.node"))
    (src / "variant_pkg").symlink_to(tmp_path / "elsewhere/variant_pkg")

    variant = src / "variant_pkg/design/Probe_fast.node.yaml"
    assert generate([str(variant)], str(tmp_path / "launch"), str(tmp_path / "ws")) == 0
    node = ET.parse(tmp_path / "launch" / "probe_fast.launch.xml").getroot().find("node")
    assert (node.get("pkg"), node.get("exec")) == ("nl_pkg", "probe_node")


def test_variant_without_a_known_base_is_skipped(tmp_path, generate, capfd):
    package_dir = tmp_path / "ws/src/variant_pkg"
    designs = [
        _package_design(package_dir, "Probe_fast", _VARIANT.format(base="Absent.node")),
        _package_design(package_dir, "Probe", _NODE.format(launch_extra="")),
    ]
    assert generate([str(path) for path in designs], str(tmp_path / "launch"), str(tmp_path / "ws")) == 0
    assert [path.name for path in (tmp_path / "launch").iterdir()] == ["probe.launch.xml"]
    assert "The base of Probe_fast.node is not found: Absent.node" in "".join(capfd.readouterr())


@pytest.mark.parametrize("original_in_workspace", [True, False])
def test_variant_of_a_name_its_package_also_extends_launches_the_original(tmp_path, generate, original_in_workspace):
    src = tmp_path / "ws" / "src"
    if original_in_workspace:
        _package_design(src / "nl_pkg", "Probe", _NODE.format(launch_extra=""))
    fast = _VARIANT.format(base="Probe.node")
    designs = [
        _package_design(src / "variant_pkg", "Probe_fast", fast),
        _package_design(src / "variant_pkg", "Probe", fast.replace("name: Probe_fast", "name: Probe")),
    ]

    assert generate([str(path) for path in designs], str(tmp_path / "launch"), str(tmp_path / "ws")) == 0
    nodes = {path.name: ET.parse(path).getroot().find("node") for path in (tmp_path / "launch").glob("*.xml")}
    launched = {name: (node.get("pkg"), node.get("exec")) for name, node in nodes.items()}
    names = ["probe.launch.xml", "probe_fast.launch.xml"] if original_in_workspace else []
    assert launched == dict.fromkeys(names, ("nl_pkg", "probe_node"))


def test_variant_of_a_variant_has_no_launcher_and_fails(tmp_path, generate, capfd):
    package_dir = tmp_path / "ws/src/nl_pkg"
    _package_design(package_dir, "Probe", _NODE.format(launch_extra=""))
    _package_design(package_dir, "Probe_fast", _VARIANT.format(base="Probe.node"))
    chained_text = _VARIANT.format(base="Probe_fast.node").replace("name: Probe_fast.node", "name: Probe_faster.node")
    chained = _package_design(package_dir, "Probe_faster", chained_text)
    assert generate([str(chained)], str(tmp_path / "launch"), str(tmp_path / "ws")) == 1
    assert "The base of Probe_faster.node is itself a variant: Probe_fast.node" in "".join(capfd.readouterr())
