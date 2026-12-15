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

import xml.etree.ElementTree as ET

from autoware_system_designer.common.template_renderer import TemplateRenderer


def test_launch_xml_attributes_are_escaped():
    value = "a\"<b>&c'd"
    xml = TemplateRenderer().render_template(
        "node_launcher.xml.jinja2",
        node_name="n",
        inputs=[{"name": "in<", "remap_from": "~/input/in<"}],
        outputs=[],
        param_files=[],
        param_values=[{"name": "p", "default_value": value}],
        launch_state="node",
        package_name="pkg",
        executable_name="exe",
        node_output="screen",
    )
    root = ET.fromstring(xml)
    args = {arg.get("name"): arg.get("default") for arg in root.findall("arg")}
    assert args["p"] == value
    assert "input/in<" in args
    assert root.find("node").find("remap").get("from") == "~/input/in<"


def test_parameter_set_values_read_back_as_their_type():
    import yaml

    from autoware_system_designer.common.template_renderer import TemplateRenderer

    values = [
        {"name": "flag_text", "type": "string", "value": "true"},
        {"name": "mapping_text", "type": "string", "value": "a: b # c"},
        {"name": "lines", "type": "string", "value": "l1\nl2"},
        {"name": "line_items", "type": "string_array", "value": ["a\nb", "c"]},
        {"name": "gain", "type": "double", "value": 1e-05},
        {"name": "scales", "type": "double_array", "value": [1, 2]},
        {"name": "untyped", "type": None, "value": "$(var map_path)/x"},
    ]
    text = TemplateRenderer().render_template(
        "parameter_set.yaml.jinja2",
        name="Probe",
        parameters=[{"node": "/probe", "parameter_files": {}, "parameters": values}],
    )
    read = yaml.safe_load(text)["parameters"][0]["param_values"]
    assert [(v["name"], v.get("type"), v["value"]) for v in read] == [
        ("flag_text", "string", "true"),
        ("mapping_text", "string", "a: b # c"),
        ("lines", "string", "l1\nl2"),
        ("line_items", "string_array", ["a\nb", "c"]),
        ("gain", "double", 1e-05),
        ("scales", "double_array", [1.0, 2.0]),
        ("untyped", None, "$(var map_path)/x"),
    ]
    value_lines = [line.strip() for line in text.splitlines() if line.strip().startswith("value:")]
    assert [yaml.safe_load(line)["value"] for line in value_lines] == [v["value"] for v in read]
