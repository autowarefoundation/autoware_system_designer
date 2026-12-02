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

"""Standalone launcher of one node design: parameter files, parameter values and the container name."""

import xml.etree.ElementTree as ET

from autoware_system_designer.generator.ros2_launcher.generate_node_launcher import generate_node_launcher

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
    return ET.parse(generate_node_launcher(str(design), str(tmp_path / "launch"))).getroot()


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


def test_composable_node_loads_its_parameter_files(tmp_path):
    root = _launcher(tmp_path, "  type: composable_node\n  container_target: /pointcloud_container\n")
    node = root.find("load_composable_node").find("composable_node")
    assert [p.get("from") for p in node.findall("param") if p.get("from")] == [
        "$(var probe_param_path)",
        "$(var literal_param_path)",
    ]


def test_node_container_is_named_after_the_node(tmp_path):
    root = _launcher(tmp_path, "  type: node_container\n")
    args = {arg.get("name"): arg.get("default") for arg in root.findall("arg")}
    assert args["container_name"] == "probe"
    assert root.find("node_container").get("name") == "$(var container_name)"
