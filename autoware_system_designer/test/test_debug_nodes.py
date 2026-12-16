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

"""Debug ports, debug nodes and the debug level of a system or mode."""

import json
import shutil

import pytest
import yaml
from pipeline_harness import run_pipeline, stage_case

from autoware_system_designer.common.exceptions import SystemDesignerError
from autoware_system_designer.linter import lint_files
from autoware_system_designer.subsystem.reader import parse_subsystem

SYSTEM = "debug_pkg/Debug.system.yaml"


def _run(workspace, tmp_path, **kwargs):
    return run_pipeline(workspace, SYSTEM, tmp_path, workspace_yaml=str(workspace / "workspace.yaml"), **kwargs)


def _entities(data, found=None):
    """Nodes and modules of a structure by path."""
    found = {} if found is None else found
    if data.get("entity_type") in ("node", "module"):
        found[data["path"]] = data
    for child in data.get("children", []):
        _entities(child, found)
    return found


def _ports(entity):
    return {port["name"]: port.get("debug", False) for port in entity["in_ports"] + entity["out_ports"]}


def _link_paths(structure, link):
    """Port paths of the two ends of a link."""
    paths = {
        port["unique_id"]: port["port_path"]
        for entity in _entities(structure["data"]).values()
        for port in entity["in_ports"] + entity["out_ports"]
    }
    return paths[link["from_port_id"]], paths[link["to_port_id"]]


def _bridge_topics(run, mode):
    (record,) = run.structure(mode)["metadata"]["domain_bridges"]
    return sorted(topic["topic"] for topic in record["topics"])


def _edit(path, old, new):
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("debug")
    return _run(stage_case("debug", tmp_path), tmp_path, strict=True)


def test_debug_flags_are_exported(run):
    structure = run.structure("default")
    entities = _entities(structure["data"])

    assert structure["metadata"]["debug_level"] == "full"
    # A port declared debug, and every port of a debug node.
    assert _ports(entities["/planner"]) == {"trajectory": False, "markers": True}
    assert entities["/viz"]["debug"] is True
    assert set(_ports(entities["/viz"]).values()) == {True}
    assert "debug" not in entities["/planner"] and "debug" not in entities["/follower"]
    # A module instance marked debug makes its node a debug node; the module ports follow their node ports.
    assert entities["/tools/evaluator"]["debug"] is True
    assert "debug" not in entities["/tools"]
    assert _ports(entities["/tools"]) == {"trajectory": True, "score": True}

    links = {_link_paths(structure, link): link for link in structure["data"]["links"]}
    assert "debug" not in links[("/planner/output/trajectory", "/follower/input/trajectory")]
    assert links[("/planner/output/trajectory", "/viz/input/trajectory")]["debug"] is True
    assert links[("/planner/output/markers", "/viz/input/markers")]["debug"] is True


def test_debug_level_full_bridges_debug_connections(run):
    assert _bridge_topics(run, "default") == ["/planner/markers", "/planner/trajectory"]
    assert all(
        entity.get("launcher")
        for entity in _entities(run.structure("default")["data"]).values()
        if entity["entity_type"] == "node"
    )


def test_debug_level_local_keeps_debug_connections_off_the_bridge(run):
    assert run.structure("local_debug")["metadata"]["debug_level"] == "local"
    # The trajectory crosses for the follower; the markers reach debug inputs only.
    assert _bridge_topics(run, "local_debug") == ["/planner/trajectory"]
    config = yaml.safe_load((run.exports_dir / "domain_bridge" / "local_debug" / "sub_bridge.yaml").read_text())
    assert list(config["topics"]) == ["/planner/trajectory"]
    # Debug nodes run.
    assert _entities(run.structure("local_debug")["data"])["/viz"]["launcher"]


def test_debug_level_off_launches_no_debug_node(run):
    structure = run.structure("no_debug")
    entities = _entities(structure["data"])

    assert structure["metadata"]["debug_level"] == "off"
    assert _bridge_topics(run, "no_debug") == ["/planner/trajectory"]
    # Debug nodes stay in the graph with their ports and get no launcher.
    assert "launcher" not in entities["/viz"] and "launcher" not in entities["/tools/evaluator"]
    assert _ports(entities["/viz"]) == {"trajectory": True, "markers": True, "image": True}
    assert entities["/planner"]["launcher"] and entities["/follower"]["launcher"]
    # No connection links a debug node that is not launched, through a module port neither.
    links = {_link_paths(structure, link) for link in structure["data"]["links"]}
    assert ("/planner/output/trajectory", "/follower/input/trajectory") in links
    assert not [pair for pair in links if pair[1].startswith(("/viz/", "/tools/"))]

    launch_files = sorted(
        str(p.relative_to(run.launcher_dir("no_debug"))) for p in run.launcher_dir("no_debug").rglob("*.xml")
    )
    assert launch_files == [
        "main_ecu/main_ecu.launch.xml",
        "main_ecu/planner/planner.launch.xml",
        "main_ecu/sub_bridge/sub_bridge.launch.xml",
        "sub_ecu/follower/follower.launch.xml",
        "sub_ecu/sub_ecu.launch.xml",
    ]
    # The node group of debug nodes only gets no container.
    assert "/tools/tools_container" not in entities
    assert "/tools/tools_container" in _entities(run.structure("default")["data"])


def _parameter(run, mode, node, name):
    (parameter,) = [p for p in _entities(run.structure(mode)["data"])[node]["parameters"] if p["name"] == name]
    return parameter["value"], parameter["parameter_type"]


def test_debug_substitution_follows_the_debug_level(run):
    # full: the debug output is read across the bridge.
    assert _parameter(run, "default", "/planner", "publish_markers") == (True, "default")
    launch = (run.launcher_dir("default") / "main_ecu" / "planner" / "planner.launch.xml").read_text()
    assert '<param name="publish_markers" value="true"/>' in launch
    # local: the only reader runs in another domain.
    assert _parameter(run, "local_debug", "/planner", "publish_markers") == (False, "default")
    # off: switched off.
    assert _parameter(run, "no_debug", "/planner", "publish_markers") == (False, "default")


def test_launch_data_of_the_lower_debug_levels_is_exported(run):
    (parameter,) = [
        p
        for p in _entities(run.structure("default")["data"])["/planner"]["parameters"]
        if p["name"] == "publish_markers"
    ]
    assert parameter["debug_switch"] == {"off": False, "local": False, "full": True}
    (record,) = run.structure("default")["metadata"]["domain_bridges"]
    assert {topic["topic"]: topic.get("debug", False) for topic in record["topics"]} == {
        "/planner/markers": True,
        "/planner/trajectory": False,
    }
    manifest = json.loads((run.exports_dir / "deployment.json").read_text())
    assert manifest["debug_levels"] == {"default": "full", "local_debug": "local", "no_debug": "off"}


def test_debug_substitution_of_all_debug_outputs(tmp_path):
    workspace = stage_case("debug", tmp_path)
    _edit(workspace / "debug_pkg" / "Planner.node.yaml", "${debug markers}", "${debug}")
    run = _run(workspace, tmp_path)
    assert _parameter(run, "default", "/planner", "publish_markers") == (True, "default")


def test_debug_substitution_yields_to_a_parameter_set(tmp_path):
    workspace = stage_case("debug", tmp_path)
    (workspace / "debug_pkg" / "Markers.parameter_set.yaml").write_text(
        "autoware_system_design_format: 0.5.0\n\nname: Markers.parameter_set\n\nparameters:\n"
        "  - node: /planner\n    param_files: []\n    param_values:\n"
        "      - name: publish_markers\n        type: bool\n        value: true\n"
    )
    _edit(
        workspace / "debug_pkg" / "Debug.system.yaml",
        "    entity: Planner.node\n",
        "    entity: Planner.node\n    parameter_set: Markers.parameter_set\n",
    )
    run = _run(workspace, tmp_path)
    assert _parameter(run, "no_debug", "/planner", "publish_markers") == (True, "override")


@pytest.mark.parametrize(
    "edits, message",
    [
        ([("${debug markers}", "${debug trajectory}")], "which are no debug outputs of the node"),
        ([("${debug markers}", "${debug}"), ("    debug: true\n", "")], "switches no debug output"),
    ],
)
def test_debug_substitution_names_debug_outputs(tmp_path, edits, message):
    node = stage_case("debug", tmp_path) / "debug_pkg" / "Planner.node.yaml"
    for old, new in edits:
        _edit(node, old, new)

    (result,) = lint_files([node])
    assert any(message in error["message"] for error in result.errors)


def test_debug_substitution_of_a_variant_is_checked_at_build(tmp_path):
    workspace = stage_case("debug", tmp_path)
    (workspace / "debug_pkg" / "PlannerQuiet.node.yaml").write_text(
        "autoware_system_design_format: 0.5.0\n\nname: PlannerQuiet.node\n\nbase: Planner.node\n\n"
        "override:\n  param_values:\n    - name: publish_markers\n      type: bool\n"
        "      default: ${debug trajectory}\n"
    )
    _edit(
        workspace / "debug_pkg" / "Debug.system.yaml", "    entity: Planner.node\n", "    entity: PlannerQuiet.node\n"
    )
    with pytest.raises(SystemDesignerError) as excinfo:
        _run(workspace, tmp_path)
    assert "[E_DEBUG_SUBSTITUTION]" in str(excinfo.value)


def test_component_subsystem_carries_the_debug_level(run):
    subsystem = yaml.safe_load((run.exports_dir / "subsystem" / "local_debug" / "viz.subsystem.yaml").read_text())
    assert subsystem["debug_level"] == "local"
    default = yaml.safe_load((run.exports_dir / "subsystem" / "default" / "viz.subsystem.yaml").read_text())
    assert "debug_level" not in default
    # A component with nothing to launch is no subsystem.
    assert not (run.exports_dir / "subsystem" / "no_debug" / "viz.subsystem.yaml").exists()


def test_debug_component_runs_at_its_debug_level(tmp_path):
    workspace = stage_case("debug", tmp_path)
    _edit(
        workspace / SYSTEM,
        "    entity: Follower.node\n    compute_unit: sub_ecu\n",
        "    entity: Follower.node\n    compute_unit: sub_ecu\n    debug: true\n",
    )
    run = _run(workspace, tmp_path)

    assert _entities(run.structure("default")["data"])["/follower"]["debug"] is True
    assert "launcher" not in _entities(run.structure("no_debug")["data"])["/follower"]
    # With the follower a debug node, no bridge carries the trajectory below debug level full.
    assert _bridge_topics(run, "local_debug") == []
    subsystem = yaml.safe_load((run.exports_dir / "subsystem" / "default" / "follower.subsystem.yaml").read_text())
    assert subsystem["instance"]["debug"] is True


def test_subsystem_file_builds_at_its_debug_level(run, tmp_path):
    workspace = stage_case("debug", tmp_path)
    design_dir = workspace / "debug_pkg" / "design"
    design_dir.mkdir()
    shutil.copy(run.exports_dir / "subsystem" / "local_debug" / "viz.subsystem.yaml", design_dir / "viz.subsystem.yaml")
    (workspace / "debug_pkg" / "package.xml").write_text("<package><name>debug_pkg</name></package>")
    alone = run_pipeline(
        workspace,
        "debug_pkg/design/viz.subsystem.yaml",
        tmp_path / "alone",
        out_root=tmp_path / "alone" / "out",
        workspace_yaml=str(workspace / "workspace.yaml"),
    )

    structure = alone.structure("default")
    assert structure["metadata"]["debug_level"] == "local"
    assert _entities(structure["data"])["/viz"]["launcher"]


def test_component_subsystem_marks_how_the_system_reads_its_debug_outputs(run):
    def publishers(mode):
        path = run.exports_dir / "subsystem" / mode / "planner.subsystem.yaml"
        return {p["name"]: p.get("debug_read") for p in yaml.safe_load(path.read_text())["publishers"]}

    # The visualizer reads the markers from the other domain; the trajectory is no debug output.
    assert publishers("default") == {"trajectory": None, "markers": "full"}
    # At off the visualizer takes no link.
    assert publishers("no_debug") == {"trajectory": None, "markers": None}


def test_design_only_debug_node_is_linked_and_read(tmp_path):
    workspace = stage_case("debug", tmp_path)
    _edit(
        workspace / "debug_pkg" / "Visualizer.node.yaml",
        "  plugin: debug::Visualizer\n  executable: visualizer_node\n",
        "  launch_state: design_only\n",
    )
    run = _run(workspace, tmp_path)

    # A design-only debug node runs outside the design; its links and reads follow the debug level.
    structure = run.structure("default")
    links = {_link_paths(structure, link) for link in structure["data"]["links"]}
    assert ("/planner/output/markers", "/viz/input/markers") in links
    assert _parameter(run, "default", "/planner", "publish_markers") == (True, "default")
    path = run.exports_dir / "subsystem" / "default" / "planner.subsystem.yaml"
    publishers = {p["name"]: p.get("debug_read") for p in yaml.safe_load(path.read_text())["publishers"]}
    assert publishers == {"trajectory": None, "markers": "full"}


def test_untyped_debug_substitution_switches_bools(tmp_path):
    workspace = stage_case("debug", tmp_path)
    _edit(workspace / "debug_pkg" / "Planner.node.yaml", "    type: bool\n", "")
    run = _run(workspace, tmp_path)

    (parameter,) = [
        p
        for p in _entities(run.structure("default")["data"])["/planner"]["parameters"]
        if p["name"] == "publish_markers"
    ]
    assert parameter["value"] is True
    assert parameter["debug_switch"] == {"off": False, "local": False, "full": True}


def test_debug_level_local_carries_no_rename_of_a_debug_connection(tmp_path):
    workspace = stage_case("debug", tmp_path)
    # Across the domains only the visualizer reads the trajectory, under a declared rename.
    _edit(workspace / SYSTEM, "  - - planner.publisher.trajectory\n    - follower.subscriber.trajectory\n", "")
    _edit(
        workspace / SYSTEM,
        "    domains: [main, sub]\n",
        "    domains: [main, sub]\n    renames:\n      - {from: main, name: /planner/trajectory, as: /sub/trajectory}\n",
    )
    run = _run(workspace, tmp_path)

    assert "/planner/trajectory" not in _bridge_topics(run, "local_debug")
    (record,) = run.structure("default")["metadata"]["domain_bridges"]
    (trajectory,) = [topic for topic in record["topics"] if topic["topic"] == "/planner/trajectory"]
    assert trajectory["debug"] is True


def test_subsystem_build_switches_debug_outputs_as_the_system_does(run, tmp_path):
    workspace = stage_case("debug", tmp_path)
    design_dir = workspace / "debug_pkg" / "design"
    design_dir.mkdir()
    shutil.copy(run.exports_dir / "subsystem" / "default" / "planner.subsystem.yaml", design_dir)
    (workspace / "debug_pkg" / "package.xml").write_text("<package><name>debug_pkg</name></package>")
    alone = run_pipeline(
        workspace,
        "debug_pkg/design/planner.subsystem.yaml",
        tmp_path / "alone",
        out_root=tmp_path / "alone" / "out",
        workspace_yaml=str(workspace / "workspace.yaml"),
    )

    (parameter,) = [
        p
        for p in _entities(alone.structure("default")["data"])["/planner"]["parameters"]
        if p["name"] == "publish_markers"
    ]
    assert parameter["value"] is True
    assert parameter["debug_switch"] == {"off": False, "local": False, "full": True}


def test_subsystem_debug_read_is_a_publisher_level(tmp_path):
    workspace = stage_case("debug", tmp_path)
    path = workspace / "debug_pkg" / "planner.subsystem.yaml"
    path.write_text(
        "name: planner\ninstance:\n  name: planner\n  entity: Planner.node\n"
        "publishers:\n  - name: markers\n    topic: /planner/markers\n    debug_read: everywhere\n"
    )
    with pytest.raises(SystemDesignerError) as excinfo:
        parse_subsystem(str(path))
    assert "'debug_read' is one of ['local', 'full']" in str(excinfo.value)


def test_debug_output_into_a_functional_input_is_rejected(tmp_path):
    workspace = stage_case("debug", tmp_path)
    _edit(workspace / "debug_pkg" / "Visualizer.node.yaml", "debug: true\n", "")

    with pytest.raises(SystemDesignerError) as excinfo:
        _run(workspace, tmp_path)
    message = str(excinfo.value)
    assert "[E_DEBUG_LINK]" in message
    assert "/planner/output/markers" in message and "/viz/input/markers" in message


def test_debug_node_with_a_global_output_is_rejected(tmp_path):
    node = stage_case("debug", tmp_path) / "debug_pkg" / "Visualizer.node.yaml"
    _edit(
        node,
        "    message_type: std_msgs/msg/String\n\nparam_files",
        "    message_type: std_msgs/msg/String\n    global: /image\n\nparam_files",
    )

    (result,) = lint_files([node])
    assert any("A debug node publishes no global topic" in error["message"] for error in result.errors)


def test_debug_instance_with_a_global_output_is_rejected(tmp_path):
    workspace = stage_case("debug", tmp_path)
    _edit(
        workspace / "debug_pkg" / "Evaluator.node.yaml",
        "    message_type: std_msgs/msg/String\n\nparam_files",
        "    message_type: std_msgs/msg/String\n    global: /score\n\nparam_files",
    )

    with pytest.raises(SystemDesignerError) as excinfo:
        _run(workspace, tmp_path)
    message = str(excinfo.value)
    assert "[E_DEBUG_GLOBAL_OUTPUT]" in message and "'/tools/evaluator'" in message


def _lint_system(tmp_path, debug_level):
    path = tmp_path / "Probe.system.yaml"
    path.write_text(
        "autoware_system_design_format: 0.5.0\n"
        "name: Probe.system\n"
        f"debug_level: {debug_level}\n"
        "modes:\n  - name: lab\n"
        "components: []\nconnections: []\n"
        f"lab:\n  override:\n    debug_level: {debug_level}\n"
    )
    (result,) = lint_files([path])
    return [error["message"] for error in result.errors]


@pytest.mark.parametrize("debug_level", ["off", "local", "full", '"off"'])
def test_lint_accepts_the_debug_levels(tmp_path, debug_level):
    assert _lint_system(tmp_path, debug_level) == []


def test_lint_rejects_an_unknown_debug_level(tmp_path):
    assert _lint_system(tmp_path, "verbose")


def test_unknown_debug_level_fails_the_build(tmp_path):
    workspace = stage_case("debug", tmp_path)
    _edit(workspace / SYSTEM, "    debug_level: local\n", "    debug_level: verbose\n")

    with pytest.raises(SystemDesignerError) as excinfo:
        _run(workspace, tmp_path)
    assert "'verbose' is not one of" in str(excinfo.value)
