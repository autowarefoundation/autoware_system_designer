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

"""Port substitutions in the parameter values of a node design."""

from pipeline_harness import run_pipeline, stage_case


def test_port_substitutions_resolve_in_each_element_of_a_list_value(tmp_path):
    workspace = stage_case("compute_units", tmp_path)
    node = workspace / "units_pkg" / "Listener.node.yaml"
    node.write_text(
        node.read_text().replace(
            "param_values: []",
            "param_values:\n"
            "  - name: source\n    type: string\n    default: ${input chatter}\n"
            "  - name: sources\n    type: string_array\n    default:\n      - ${input chatter}\n      - fixed\n",
        )
    )
    run = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path)

    launcher = (run.launcher_dir("default") / "sub_ecu" / "listener" / "listener.launch.xml").read_text()
    topic = launcher.partition('<param name="source" value="')[2].partition('"')[0]
    assert topic.startswith("/") and "${" not in topic
    sources = launcher.partition('<param name="sources" value="')[2].partition('"')[0]
    assert topic in sources and "fixed" in sources and "${" not in sources
