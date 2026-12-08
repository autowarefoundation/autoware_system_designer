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
    tmp_path = tmp_path_factory.mktemp("design_only")
    workspace = stage_case("design_only", tmp_path)
    return run_pipeline(
        workspace, "app_pkg/Tool.system.yaml", tmp_path, strict=True, workspace_yaml=str(workspace / "workspace.yaml")
    )


def test_design_only_node_exports_ports_and_nothing_to_launch(run):
    nodes = _nodes(run.structure("default")["data"])

    assert nodes["tool"]["design_only"] is True
    assert nodes["tool"]["launcher"] == {}
    assert {port["name"] for port in nodes["tool"]["out_ports"]} == {"goal"}
    assert "design_only" not in nodes["user"]


def test_design_only_node_is_neither_launched_nor_built(run):
    launch_text = "\n".join(p.read_text() for p in run.launcher_dir("default").rglob("*.xml"))
    build_script = (run.exports_dir / "build_scripts" / "default" / "build_main_ecu.sh").read_text()

    assert 'name="user"' in launch_text
    assert 'name="tool"' not in launch_text
    assert 'name="marker"' not in launch_text
    assert sorted(p.parent.name for p in run.launcher_dir("default").rglob("*.launch.xml")) == [
        "all_nodes",
        "main_ecu",
        "user",
    ]
    assert "tools_pkg" not in build_script
    assert "app_pkg" in build_script


def test_node_group_pattern_leaves_design_only_node_out(run):
    nodes = _nodes(run.structure("default")["data"])

    assert nodes["user"]["launcher"]["launch_state"] == "composable_node"
    assert nodes["tool"]["launcher"] == {}


def test_design_only_events_fire_once_and_end_at_inputs(run):
    nodes = _nodes(run.structure("default")["data"])
    events = {event["name"]: event for event in nodes["tool"]["events"]}

    assert events["design_only_output"]["type"] == "once"
    assert events["design_only_output"]["frequency"] == 0.0
    assert events["design_only_input_current_pose"]["action_ids"] == []


def _write(tmp_path, launch, package="  name: tools_pkg\n", version="0.5.0", processes="processes: []\n"):
    path = tmp_path / "Probe.node.yaml"
    path.write_text(
        f"autoware_system_design_format: {version}\n"
        "name: Probe.node\n"
        f"package:\n{package}"
        f"launch:\n{launch}"
        "subscribers: []\npublishers: []\nparam_files: []\nparam_values: []\n" + processes
    )
    return path


def _errors(path):
    (result,) = lint_files([path])
    return [error["message"] for error in result.errors]


def test_lint_accepts_design_only_without_provider_or_processes(tmp_path):
    assert _errors(_write(tmp_path, "  launch_state: design_only\n")) == []


def test_lint_rejects_a_launch_target_on_a_design_only_node(tmp_path):
    errors = _errors(_write(tmp_path, "  launch_state: design_only\n  executable: probe_node\n"))

    assert any("launches nothing" in message for message in errors)


def test_lint_requires_a_provider_for_a_built_node(tmp_path):
    errors = _errors(_write(tmp_path, "  executable: probe_node\n"))

    assert any("'provider' is required" in message for message in errors)


def test_lint_keeps_provider_in_the_schema_of_earlier_formats(tmp_path):
    errors = _errors(_write(tmp_path, "  executable: probe_node\n", version="0.4.1"))

    assert len([message for message in errors if "provider" in message]) == 1


def test_design_only_node_without_processes_is_not_warned(tmp_path, capfd):
    workspace = stage_case("design_only", tmp_path)
    capfd.readouterr()
    run_pipeline(workspace, "app_pkg/Tool.system.yaml", tmp_path, workspace_yaml=str(workspace / "workspace.yaml"))

    assert "No process found" not in capfd.readouterr().err
