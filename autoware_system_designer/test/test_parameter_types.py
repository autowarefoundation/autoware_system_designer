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

"""Declared parameter types reach the launcher: a string stays a string, untyped text is read as YAML."""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml
from pipeline_harness import run_pipeline

from autoware_system_designer.common.parameter_types import (
    escape_launch_substitutions,
    is_launch_text,
    read_untyped_text,
    to_launch_arg_attr,
    to_launch_param_attr,
)
from autoware_system_designer.common.template_renderer import TemplateRenderer
from autoware_system_designer.model.parameters import Parameter

_YAML_MISREAD = ["123", "off", "1.10", "012", "1:30", "2026-01-02", "null", "", "[a, b]", "it's: x"]


@pytest.mark.parametrize("text", _YAML_MISREAD)
def test_string_misread_by_yaml_is_marked_as_text(text):
    assert is_launch_text(text, "string")
    assert to_launch_param_attr(text, "string") == text


def test_plain_string_needs_no_mark():
    assert not is_launch_text("base_link", "string")
    assert not is_launch_text("/map/pointcloud_map_loader", "string")


def test_string_with_substitution_is_marked_as_text():
    assert is_launch_text("$(var vehicle_id)", "string")


def test_other_types_are_never_text():
    assert not is_launch_text("$(var rate)", "double")
    assert not is_launch_text("$(var anything)", None)
    assert not is_launch_text(["123"], "string_array")


def test_native_value_of_string_type_is_emitted_as_text():
    assert to_launch_param_attr(123, "string") == "123"
    assert is_launch_text(123, "string")


def test_double_array_elements_are_all_floats():
    assert yaml.safe_load(to_launch_param_attr([1, 2.5], "double_array")) == [1.0, 2.5]
    assert all(isinstance(e, float) for e in yaml.safe_load(to_launch_param_attr([1, 2], "double_array")))


def test_string_array_elements_stay_strings():
    value = ["123", "off", "a, b"]
    assert yaml.safe_load(to_launch_param_attr(value, "string_array")) == value


def test_launch_arg_text():
    assert to_launch_arg_attr(True) == "true"
    assert to_launch_arg_attr(1e-05) == "0.00001"
    assert to_launch_arg_attr("off") == "off"
    assert yaml.safe_load(to_launch_arg_attr(["a", "b"])) == ["a", "b"]


@pytest.mark.parametrize(
    "text, value, data_type",
    [
        ("true", True, "bool"),
        ("off", False, "bool"),
        ("-1.1", -1.1, "double"),
        ("012", 10, "int"),
        ("base_link", "base_link", "string"),
        ("", "", "string"),
        ("null", "null", "string"),
        ("$(var x)", "$(var x)", None),
        ("${input a}", "${input a}", None),
        ("[a, b]", "[a, b]", None),
        ('{a: ""}', '{a: ""}', "string"),
        ("{a: $(var x)}", "{a: $(var x)}", "string"),
        ("a: ${input b}", "a: ${input b}", "string"),
        ("[a, $(var x)]", "[a, $(var x)]", None),
        ("$(eval \"{'a': 1}['$(var k)']\")", "$(eval \"{'a': 1}['$(var k)']\")", None),
        ("${input a: b}", "${input a: b}", None),
        ("{d: 2024-13-01, u: $(var u)}", "{d: 2024-13-01, u: $(var u)}", "string"),
        ("[2024-02-30, $(var x)]", "[2024-02-30, $(var x)]", None),
        ("2024-13-01", "2024-13-01", "string"),
    ],
)
def test_untyped_text_is_read_as_launch_reads_it(text, value, data_type):
    assert read_untyped_text(text) == (value, data_type)
    param = Parameter("p", text)
    assert (param.value, param.data_type) == (value, data_type)


def test_declared_string_is_not_rewritten():
    for text in _YAML_MISREAD + ["1e-3", "true"]:
        param = Parameter("p", text, "string")
        assert (param.value, param.data_type) == (text, "string")


def test_param_value_filter_marks_text():
    render = TemplateRenderer().env.from_string("<param {{ p | launch_param_value }}/>", globals={}).render
    assert render(p={"value": "012", "type": "string"}) == '<param value="012" type="str"/>'
    assert render(p={"value": "base_link", "type": "string"}) == '<param value="base_link"/>'
    assert render(p={"value": "{a: 1}", "type": "string"}) == '<param value="{a: 1}" type="str"/>'
    assert render(p={"value": "$(var x)", "type": None}) == '<param value="$(var x)"/>'
    assert render(p={"value": "{a: $(var x)}", "type": "string"}) == '<param value="{a: $(var x)}" type="str"/>'
    assert render(p={"value": 0.5, "type": "double"}) == '<param value="0.5"/>'


_NODE = """\
autoware_system_design_format: 0.4.0
name: Probe.node
description: Node with typed and untyped parameters.
package:
  name: ty_pkg
  provider: dummy
launch:
  plugin: ty::Probe
  executable: probe_node
  node_output: screen
subscribers: []
publishers: []
param_files:
  - name: defaults_param_path
    default: config/defaults.param.yaml
param_values:
  - name: vehicle_id
    type: string
    default: $(var vehicle_id)
  - name: serial
    type: string
    default: "012"
  - name: frame
    type: string
    default: base_link
  - name: untyped_rate
    default: $(var rate)
  - name: untyped_arg
    default: $(var vehicle_id)
  - name: gain
    type: double
    default: 1.0e-5
processes: []
"""

_SYSTEM = """\
autoware_system_design_format: 0.4.0
name: Typed.system
description: Probe node with typed and untyped parameters.
arguments:
  - name: vehicle_id
variables:
  - name: rate
    value: 2.5
modes:
  - name: default
    description: Default mode
    default: true
components:
  - name: probe
    entity: Probe.node
    compute_unit: main_ecu
connections: []
"""

_DEFAULTS = """\
/**:
  ros__parameters:
    file_text: "1"
    file_number: 1
    file_small: 1e-8
    file_small_text: "1e-8"
    file_arg: $(var vehicle_id)
"""


def _stage(tmp_path: Path) -> Path:
    pkg = tmp_path / "ws" / "ty_pkg"
    (pkg / "config").mkdir(parents=True)
    (pkg / "Probe.node.yaml").write_text(_NODE)
    (pkg / "config" / "defaults.param.yaml").write_text(_DEFAULTS)
    (pkg / "Typed.system.yaml").write_text(_SYSTEM)
    return pkg.parent


def test_types_in_the_launcher_and_the_structure(tmp_path):
    run = run_pipeline(_stage(tmp_path), "ty_pkg/Typed.system.yaml", tmp_path)

    root = ET.parse(run.launcher_dir("default") / "main_ecu" / "probe" / "probe.launch.xml").getroot()
    params = {p.get("name"): (p.get("value"), p.get("type")) for p in root.find("node").findall("param")}
    assert params == {
        "file_text": ("1", "str"),
        "file_number": ("1", None),
        "file_small": ("0.00000001", None),
        "file_small_text": ("1e-8", None),
        "file_arg": ("$(var vehicle_id)", None),
        "vehicle_id": ("$(var vehicle_id)", "str"),
        "serial": ("012", "str"),
        "frame": ("base_link", None),
        "untyped_rate": ("2.5", None),
        "untyped_arg": ("$(var vehicle_id)", None),
        "gain": ("0.00001", None),
    }

    probe = next(child for child in run.structure("default")["data"]["children"] if child["name"] == "probe")
    stored = {p["name"]: (p["value"], p.get("type")) for p in probe["parameters"]}
    assert stored["serial"] == ("012", "string")
    assert stored["untyped_rate"] == (2.5, "double")
    assert stored["untyped_arg"] == ("$(var vehicle_id)", None)
    assert stored["gain"] == (1e-05, "double")
    assert stored["file_text"] == ("1", "string")
    assert stored["file_arg"] == ("$(var vehicle_id)", None)


_LITERAL_NODE = """\
autoware_system_design_format: 0.4.0
name: Probe.node
description: Node with a parameter file whose substitutions are text.
package:
  name: ty_pkg
  provider: dummy
launch:
  plugin: ty::Probe
  executable: probe_node
  node_output: screen
subscribers: []
publishers: []
param_files:
  - name: defaults_param_path
    default: config/defaults.param.yaml
    allow_substs: {allow_substs}
  - name: vehicle_param_path
    default: $(var vehicle_id)/vehicle.param.yaml
    allow_substs: {allow_substs}
param_values: []
processes: []
"""

_OVERRIDE_SET = """\
autoware_system_design_format: 0.4.0
name: Tune.parameter_set
description: Launch-time file given for a name of the node.
parameters:
  - node: /probe
    param_files:
      - vehicle_param_path: $(var vehicle_id)/override.param.yaml
    param_values: []
"""


def _stage_literal(tmp_path: Path, allow_substs: str) -> Path:
    workspace = _stage(tmp_path)
    pkg = workspace / "ty_pkg"
    (pkg / "Probe.node.yaml").write_text(_LITERAL_NODE.format(allow_substs=allow_substs))
    (pkg / "Tune.parameter_set.yaml").write_text(_OVERRIDE_SET)
    system = pkg / "Typed.system.yaml"
    system.write_text(
        system.read_text().replace(
            "    compute_unit: main_ecu\n", "    compute_unit: main_ecu\n    parameter_set: [Tune.parameter_set]\n"
        )
    )
    return workspace


def _probe_params(run) -> list:
    root = ET.parse(run.launcher_dir("default") / "main_ecu" / "probe" / "probe.launch.xml").getroot()
    return root.find("node").findall("param")


def test_allow_substs_false_keeps_file_substitutions_as_text(tmp_path):
    run = run_pipeline(_stage_literal(tmp_path, "false"), "ty_pkg/Typed.system.yaml", tmp_path)
    params = _probe_params(run)
    values = {p.get("name"): (p.get("value"), p.get("type")) for p in params if p.get("name")}
    assert values["file_arg"] == ("\\$(var vehicle_id)", "str")
    assert values["file_text"] == ("1", "str")
    files = {p.get("from"): p.get("allow_substs") for p in params if p.get("from")}
    assert files == {
        "$(var vehicle_id)/vehicle.param.yaml": "false",
        "$(var vehicle_id)/override.param.yaml": "false",
    }


def test_escaped_text_keeps_its_backslashes():
    assert escape_launch_substitutions(r"^\d+$(var a)") == r"^\\d+\$(var a)"


def test_allow_substs_defaults_to_true(tmp_path):
    workspace = _stage_literal(tmp_path, "true")
    node = workspace / "ty_pkg" / "Probe.node.yaml"
    node.write_text(node.read_text().replace("    allow_substs: true\n", ""))
    run = run_pipeline(workspace, "ty_pkg/Typed.system.yaml", tmp_path)
    params = _probe_params(run)
    values = {p.get("name"): (p.get("value"), p.get("type")) for p in params if p.get("name")}
    assert values["file_arg"] == ("$(var vehicle_id)", None)
    assert {p.get("allow_substs") for p in params if p.get("from")} == {"true"}


def test_plain_exponent_notation_is_a_float_and_quoted_is_text():
    from autoware_system_designer.parser.yaml_parser import yaml_parser

    data = yaml_parser.load_config_from_string(
        'plain: 1e-8\nno_sign: 1.5e3\nupper: -2E+3\nquoted: "1e-8"\nword: v1e5\nlisted: [1e-3, 2.0]\n'
    )
    assert data == {
        "plain": 1e-08,
        "no_sign": 1500.0,
        "upper": -2000.0,
        "quoted": "1e-8",
        "word": "v1e5",
        "listed": [0.001, 2.0],
    }


def test_untyped_exponent_text_is_a_float():
    assert read_untyped_text("1e-3") == (0.001, "double")
    assert read_untyped_text("1.5e3") == (1500.0, "double")
    assert read_untyped_text("v1e5") == ("v1e5", "string")
    param = Parameter("p", "1e-3", "string")
    assert (param.value, param.data_type) == ("1e-3", "string")
