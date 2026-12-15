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

"""Observer nodes and the topic selections parameter sets give them."""

import shutil

import pytest
import yaml
from pipeline_harness import run_pipeline, stage_case

from autoware_system_designer.common.exceptions import SystemDesignerError
from autoware_system_designer.common.selectors import (
    SelectorError,
    TopicRecord,
    evaluate,
    glob_match,
    parse_selector,
)
from autoware_system_designer.linter import lint_files
from autoware_system_designer.selection_report import main as selection_main
from autoware_system_designer.selection_report import structure_file

SYSTEM = "observation_pkg/Observation.system.yaml"

# -------------------------------------------------------------------------
# Selector engine
# -------------------------------------------------------------------------

TABLE = [
    TopicRecord(
        topic="/perception/tracks",
        message_type="std_msgs/msg/String",
        node="/perception/tracker",
        port="tracks",
        entity="Tracker",
        package="perception_pkg",
        domain="main",
        compute_unit="main_ecu",
        subscribers=("/planner",),
        within=frozenset({"perception", "perception.tracker"}),
        outputs_of=frozenset({"perception", "perception.tracker"}),
    ),
    TopicRecord(
        topic="/perception/objects",
        message_type="std_msgs/msg/String",
        node="/perception/detector",
        port="objects",
        entity="Detector",
        domain="main",
        compute_unit="main_ecu",
        subscribers=("/perception/tracker",),
        within=frozenset({"perception", "perception.detector"}),
        outputs_of=frozenset({"perception.detector"}),
        inputs_of=frozenset({"perception.tracker"}),
    ),
    TopicRecord(
        topic="/perception/detector/image/cuda",
        message_type="sensor_msgs/msg/Image",
        node="/perception/detector",
        port="image",
        entity="Detector",
        domain="main",
    ),
    TopicRecord(
        topic="/lidar/points",
        message_type="sensor_msgs/msg/PointCloud2",
        node="/lidar",
        port="points",
        entity="Lidar",
        domain="sub",
        compute_unit="sub_ecu",
        subscribers=("/perception/detector",),
        within=frozenset({"lidar"}),
        outputs_of=frozenset({"lidar"}),
        inputs_of=frozenset({"perception", "perception.detector"}),
        names=(("main", "/sub/lidar/points"),),
    ),
]


def _topics(raw, domain="main"):
    return [record.name_in(domain) for record in evaluate(parse_selector(raw), TABLE, domain).records]


@pytest.mark.parametrize(
    "pattern, text, expected",
    [
        ("/perception/*", "/perception/tracks", True),
        ("/perception/*", "/perception/detector/image", False),
        ("/perception/**", "/perception/detector/image", True),
        ("**/cuda", "/perception/detector/image/cuda", True),
        ("/perception/**/cuda", "/perception/cuda", True),
        ("/perception/tr*", "/perception/tracks", True),
        ("sensor_msgs/msg/*", "sensor_msgs/msg/Image", True),
    ],
)
def test_glob(pattern, text, expected):
    assert glob_match(pattern, text) is expected


def test_combinators_and_atoms():
    assert _topics({"topic": "/perception/*"}) == ["/perception/tracks", "/perception/objects"]
    assert _topics([{"topic": "/perception/tracks"}, {"message_type": "sensor_msgs/**"}]) == [
        "/perception/tracks",
        "/perception/detector/image/cuda",
        "/sub/lidar/points",
    ]
    assert _topics({"all": [{"within": {"namespace": "/perception"}}, {"not": {"topic": "**/cuda"}}]}) == [
        "/perception/tracks",
        "/perception/objects",
    ]
    assert _topics({"signature": {"entity": "Detector.node", "port": "obj*"}}) == ["/perception/objects"]
    assert _topics({"publisher": "/perception/*"}) == [
        "/perception/tracks",
        "/perception/objects",
        "/perception/detector/image/cuda",
    ]
    assert _topics({"domain": "sub"}) == ["/sub/lidar/points"]
    assert _topics({"compute_unit": ["sub_ecu"]}) == ["/sub/lidar/points"]


def test_topic_names_follow_the_domain_of_the_observer():
    assert _topics({"topic": "/sub/lidar/points"}) == ["/sub/lidar/points"]
    assert _topics({"topic": "/lidar/points"}, domain="sub") == ["/lidar/points"]
    assert _topics({"topic": "/lidar/points"}) == []


def test_topic_names_reach_no_domain_without_a_bridge():
    assert _topics({"topic": "/**"}, domain="other") == []
    assert len(_topics({"domain": "sub"}, domain="other")) == 1


def test_namespace_scopes_derive_from_the_graph():
    # Published inside and read outside; an unread output is no output.
    assert _topics({"outputs_of": {"namespace": "/perception"}}) == ["/perception/tracks"]
    assert _topics({"inputs_of": {"namespace": "/perception"}}) == ["/sub/lidar/points"]
    assert _topics({"inputs_of": {"namespace": "/perception/tracker"}}) == ["/perception/objects"]


def test_instance_scopes_follow_the_declared_ports():
    assert _topics({"outputs_of": {"instance": "perception"}}) == ["/perception/tracks"]
    assert _topics({"inputs_of": {"instance": "perception.*"}}) == ["/perception/objects", "/sub/lidar/points"]
    assert _topics({"within": {"instance": "perception.detector"}}) == ["/perception/objects"]


def test_unmatched_atoms_outside_not_are_reported():
    selection = evaluate(
        parse_selector({"all": [{"topic": "/nothing/*"}, {"not": {"topic": "/neither"}}, {"domain": "main"}]}),
        TABLE,
        "main",
    )
    assert selection.records == []
    assert [atom.describe() for atom in selection.unmatched] == ["topic: /nothing/*"]
    assert selection.unmatched[0].path == "/all/0"


@pytest.mark.parametrize(
    "raw, path",
    [
        ({"topic": "/a", "publisher": "/b"}, ""),
        ({"topics": "/a"}, "/topics"),
        ({"all": [{"within": {"namespace": "perception"}}]}, "/all/0/within/namespace"),
        ({"any": []}, "/any"),
        ({"signature": {"name": "x"}}, "/signature"),
        ([], ""),
    ],
)
def test_selector_faults_carry_their_path(raw, path):
    with pytest.raises(SelectorError) as error:
        parse_selector(raw)
    assert error.value.path == path


# -------------------------------------------------------------------------
# Build
# -------------------------------------------------------------------------


def _run(workspace, tmp_path, **kwargs):
    return run_pipeline(workspace, SYSTEM, tmp_path, workspace_yaml=str(workspace / "workspace.yaml"), **kwargs)


def _observations(run, mode):
    return {entry["node"]: entry for entry in run.structure(mode)["metadata"]["observations"]}


def _nodes(data, found=None):
    found = {} if found is None else found
    if data.get("entity_type") == "node":
        found[data["path"]] = data
    for child in data.get("children", []):
        _nodes(child, found)
    return found


def _values(node):
    return {p["name"]: p["value"] for p in node["launcher"]["param_values"]}


def _edit(path, old, new):
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("observation")
    return _run(stage_case("observation", tmp_path), tmp_path, strict=True)


def test_multiple_observer_receives_the_selected_topics_and_their_types(run):
    recorder = _observations(run, "default")["/logging/recorder"]
    assert recorder["parameter_set"] == "Logging.parameter_set"
    assert recorder["parameter_type"] == "OVERRIDE"
    # The objects stay inside perception, and the debug image is no output: no node outside reads it.
    assert recorder["topics"] == [
        {
            "topic": "/perception/tracks",
            "message_type": "std_msgs/msg/String",
            "publishers": ["/perception/tracker/output/tracks"],
        }
    ]
    node = _nodes(run.structure("default")["data"])["/logging/recorder"]
    assert _values(node)["record.topics"] == ["/perception/tracks"]
    assert _values(node)["record.types"] == ["std_msgs/msg/String"]


def test_observation_inputs_are_linked_and_take_no_remap(run):
    nodes = _nodes(run.structure("default")["data"])
    (port,) = nodes["/logging/recorder"]["in_ports"]
    assert port["observed"] is True
    assert port["topic"] == "/perception/tracks"
    assert nodes["/logging/recorder"]["launcher"]["ports"] == []
    tracks = next(p for p in nodes["/perception/tracker"]["out_ports"] if p["name"] == "tracks")
    assert port["unique_id"] in tracks["connected_ids"]


def test_single_observer_receives_the_topic_and_its_type(run):
    monitor = _observations(run, "default")["/logging/monitor"]
    assert monitor["parameters"] == [
        {"name": "topic", "value": "/planner/trajectory"},
        {"name": "topic_type", "value": "std_msgs/msg/String"},
        {"name": "diag_name", "value": "topic_rate/planner/trajectory"},
    ]


def test_observer_across_a_bridge_takes_the_far_side_name(run):
    monitor = _observations(run, "default")["/trajectory_monitor"]
    assert [topic["topic"] for topic in monitor["topics"]] == ["/main/planner/trajectory"]
    (record,) = run.structure("default")["metadata"]["domain_bridges"]
    carried = {topic["topic"]: topic for topic in record["topics"]}
    assert carried["/planner/trajectory"]["from"] == "main"
    assert carried["/planner/trajectory"]["far_name"] == "/main/planner/trajectory"


def test_mode_set_replaces_the_selection_of_a_component_set(run):
    recorder = _observations(run, "replay")["/logging/recorder"]
    assert recorder["parameter_set"] == "Replay.parameter_set"
    assert recorder["parameter_type"] == "MODE"
    assert [topic["topic"] for topic in recorder["topics"]] == ["/sub/lidar/points"]
    node = _nodes(run.structure("replay")["data"])["/logging/recorder"]
    assert _values(node)["record.topics"] == ["/sub/lidar/points"]


def test_value_of_a_higher_set_drops_the_selection(run):
    recorder = _observations(run, "fixed")["/logging/recorder"]
    assert recorder["dropped"] is True
    # The observer subscribes the topics the value names.
    assert [topic["topic"] for topic in recorder["topics"]] == ["/planner/trajectory"]
    nodes = _nodes(run.structure("fixed")["data"])
    assert [port["observed"] for port in nodes["/logging/recorder"]["in_ports"]] == [True]
    assert _values(nodes["/logging/recorder"])["record.topics"] == ["/planner/trajectory"]


def test_component_subsystem_takes_the_delivered_values(run, tmp_path):
    subsystem_dir = run.exports_dir / "subsystem" / "default"
    narrowed = yaml.safe_load(
        (subsystem_dir / "parameter_set" / "Logging_logging_default.parameter_set.yaml").read_text()
    )
    assert "observations" not in narrowed
    assert {entry["node"]: entry["param_values"] for entry in narrowed["parameters"]} == {
        "/logging/recorder": [
            {"name": "record.topics", "type": "string_array", "value": ["/perception/tracks"]},
            {"name": "record.types", "type": "string_array", "value": ["std_msgs/msg/String"]},
        ],
        "/logging/monitor": [
            {"name": "topic", "type": "string", "value": "/planner/trajectory"},
            {"name": "topic_type", "type": "string", "value": "std_msgs/msg/String"},
            {"name": "diag_name", "type": "string", "value": "topic_rate/planner/trajectory"},
        ],
    }

    workspace = run.workspace
    design_dir = workspace / "observation_pkg" / "design"
    design_dir.mkdir(exist_ok=True)
    for path in [subsystem_dir / "logging.subsystem.yaml", *(subsystem_dir / "parameter_set").iterdir()]:
        shutil.copy(path, design_dir / path.name)
    (workspace / "observation_pkg" / "package.xml").write_text("<package><name>observation_pkg</name></package>")
    alone = run_pipeline(
        workspace,
        "observation_pkg/design/logging.subsystem.yaml",
        tmp_path,
        workspace_yaml=str(workspace / "workspace.yaml"),
        out_root=tmp_path / "out",
    )
    expected = _nodes(run.structure("default")["data"])
    for path, node in _nodes(alone.structure("default")["data"]).items():
        assert _values(node) == _values(expected[path])


def test_observer_without_selection_observes_nothing(tmp_path):
    workspace = stage_case("observation", tmp_path)
    path = workspace / "observation_pkg" / "Logging.parameter_set.yaml"
    _edit(path, "  - node: /logging/recorder", "  - node: /none")
    run = _run(workspace, tmp_path)
    recorder = _observations(run, "default")["/logging/recorder"]
    assert recorder["topics"] == [] and "parameter_set" not in recorder
    assert "Observer node '/logging/recorder' has no selection" in recorder["warnings"][0]


@pytest.mark.parametrize(
    "old, new, code",
    [
        ("      topic: /planner/trajectory", "      topic: /p*/*", "E_OBSERVATION_SINGLE"),
        ("      topic: /planner/trajectory", "      topic: /nothing", "E_OBSERVATION_EMPTY"),
        ("  - node: /logging/monitor", "  - node: /planner", "E_OBSERVER_NODE"),
        ("      topic: /planner/trajectory", "      topics: /planner/trajectory", "topics"),
    ],
)
def test_selection_faults(tmp_path, old, new, code):
    workspace = stage_case("observation", tmp_path)
    path = workspace / "observation_pkg" / "Logging.parameter_set.yaml"
    _edit(path, old, new)
    if new.endswith("/planner"):
        # The planner is no component of the logging set's scope: the system set names it.
        system = workspace / "observation_pkg" / "Observation.system.yaml"
        _edit(system, "    parameter_set: Logging.parameter_set\n", "")
        _edit(system, "description: Lidar", "parameter_sets:\n  - Logging.parameter_set\n\ndescription: Lidar")
        _edit(system, "replay:\n  override:\n    parameter_sets:\n      - Replay.parameter_set", "replay: {}")
        _edit(system, "fixed:\n  override:\n    parameter_sets:\n      - FixedTopics.parameter_set", "fixed: {}")
    with pytest.raises(SystemDesignerError, match=code):
        _run(workspace, tmp_path)


def test_optional_selection_matching_nothing_warns(tmp_path):
    workspace = stage_case("observation", tmp_path)
    path = workspace / "observation_pkg" / "Logging.parameter_set.yaml"
    _edit(
        path,
        "            message_type: sensor_msgs/msg/Image\n",
        "            message_type: sensor_msgs/msg/Image\n        - topic: /nothing/**\n    expect: optional\n",
    )
    run = _run(workspace, tmp_path)
    recorder = _observations(run, "default")["/logging/recorder"]
    assert recorder["topics"] == []
    assert "'topic: /nothing/**' matches no topic" in recorder["warnings"][0]
    assert "E_OBSERVATION_EMPTY" in recorder["warnings"][1]


def test_selection_faults_of_an_observer_turned_off_are_warnings(tmp_path):
    workspace = stage_case("observation", tmp_path)
    package = workspace / "observation_pkg"
    _edit(package / "Logging.parameter_set.yaml", "      topic: /planner/trajectory", "      topic: /nothing")
    _edit(
        package / "Logging.module.yaml",
        "    entity: TopicMonitor.node\n",
        "    entity: TopicMonitor.node\n    debug: true\n",
    )
    _edit(package / "Observation.system.yaml", "modes:\n", "debug_level: off\n\nmodes:\n")
    run = _run(workspace, tmp_path)
    monitor = _observations(run, "default")["/logging/monitor"]
    assert monitor["topics"] == []
    assert "E_OBSERVATION_EMPTY" in monitor["warnings"][0]
    parameters = {
        p["name"]: p["value"] for p in _nodes(run.structure("default")["data"])["/logging/monitor"]["parameters"]
    }
    assert parameters["topic"] == ""


def test_debug_observer_sees_no_other_domain_below_debug_level_full(tmp_path):
    workspace = stage_case("observation", tmp_path)
    system = workspace / "observation_pkg" / "Observation.system.yaml"
    _edit(
        system,
        "    compute_unit: sub_ecu\n    parameter_set:",
        "    compute_unit: sub_ecu\n    debug: true\n    parameter_set:",
    )
    _edit(system, "modes:\n", "debug_level: local\n\nmodes:\n")
    with pytest.raises(SystemDesignerError, match="E_OBSERVATION_EMPTY.*at debug level 'full' only"):
        _run(workspace, tmp_path)


def test_debug_level_off_hides_switched_debug_outputs_from_a_selection(tmp_path):
    workspace = stage_case("observation", tmp_path)
    package = workspace / "observation_pkg"
    _edit(
        package / "Logging.parameter_set.yaml",
        "            message_type: sensor_msgs/msg/Image",
        "            topic: /none",
    )
    _edit(
        package / "Detector.node.yaml",
        "param_values: []",
        "param_values:\n  - name: publish_image\n    type: bool\n    default: ${debug image}",
    )
    _edit(package / "Observation.system.yaml", "modes:\n", "debug_level: off\n\nmodes:\n")
    recorder = _observations(_run(workspace, tmp_path), "default")["/logging/recorder"]
    assert [topic["topic"] for topic in recorder["topics"]] == ["/perception/tracks"]

    _edit(
        package / "Logging.parameter_set.yaml",
        "      all:\n        - outputs_of:\n            namespace: /perception\n        - not:\n            topic: /none\n",
        "      message_type: sensor_msgs/msg/Image\n",
    )
    run = _run(workspace, tmp_path)
    recorder = _observations(run, "default")["/logging/recorder"]
    # A multiple observer whose topics the debug level hides runs with none.
    assert recorder["topics"] == []
    assert any("parameters turn off the debug outputs" in warning for warning in recorder["warnings"])
    recorder_node = _nodes(run.structure("default")["data"])["/logging/recorder"]
    assert {p["name"]: p["value"] for p in recorder_node["parameters"]}["record.topics"] == []


def test_observer_inside_a_component_subsystem_keeps_its_debug_reads(tmp_path):
    workspace = stage_case("observation", tmp_path)
    package = workspace / "observation_pkg"
    _edit(
        package / "Perception.module.yaml",
        "    entity: Tracker.node\n",
        "    entity: Tracker.node\n  - name: recorder\n    entity: Recorder.node\n",
    )
    _edit(
        package / "Detector.node.yaml",
        "param_values: []",
        "param_values:\n  - name: publish_image\n    type: bool\n    default: ${debug image}",
    )
    _edit(package / "Observation.system.yaml", "modes:\n", "debug_level: full\n\nmodes:\n")
    _edit(
        package / "Observation.system.yaml",
        "    entity: Perception.module\n    compute_unit: main_ecu\n",
        "    entity: Perception.module\n    compute_unit: main_ecu\n    parameter_set: PerceptionRecorder.parameter_set\n",
    )
    (package / "PerceptionRecorder.parameter_set.yaml").write_text(
        "autoware_system_design_format: 0.5.0\n\nname: PerceptionRecorder.parameter_set\n\nparameters: []\n\n"
        "observations:\n  - node: /perception/recorder\n    select:\n      message_type: sensor_msgs/msg/Image\n"
    )
    run = _run(workspace, tmp_path / "system")
    detector = _values(_nodes(run.structure("default")["data"])["/perception/detector"])
    assert detector["publish_image"] is True

    subsystem_dir = run.exports_dir / "subsystem" / "default"
    design_dir = package / "design"
    design_dir.mkdir()
    for path in [subsystem_dir / "perception.subsystem.yaml", *(subsystem_dir / "parameter_set").iterdir()]:
        shutil.copy(path, design_dir / path.name)
    (package / "package.xml").write_text("<package><name>observation_pkg</name></package>")
    (tmp_path / "alone").mkdir()
    alone = run_pipeline(
        workspace,
        "observation_pkg/design/perception.subsystem.yaml",
        tmp_path / "alone",
        workspace_yaml=str(workspace / "workspace.yaml"),
        out_root=tmp_path / "alone" / "out",
    )
    nodes = _nodes(alone.structure("default")["data"])
    # The recorder subscribes the topics its delivered value names, so the debug image stays read.
    assert _values(nodes["/perception/detector"])["publish_image"] is True
    assert [port["observed"] for port in nodes["/perception/recorder"]["in_ports"]] == [True]


def test_value_in_the_set_of_the_selection_overrides_its_delivery_parameter(tmp_path):
    workspace = stage_case("observation", tmp_path)
    _edit(
        workspace / "observation_pkg" / "Logging.parameter_set.yaml",
        "parameters: []\n",
        "parameters:\n  - node: /logging/monitor\n    param_values:\n      - name: diag_name\n        value: trajectory\n",
    )
    run = _run(workspace, tmp_path)
    monitor = _observations(run, "default")["/logging/monitor"]
    assert "dropped" not in monitor
    assert monitor["parameters"] == [
        {"name": "topic", "value": "/planner/trajectory"},
        {"name": "topic_type", "value": "std_msgs/msg/String"},
        {"name": "diag_name", "value": "trajectory", "overridden": True},
    ]
    node = _nodes(run.structure("default")["data"])["/logging/monitor"]
    assert len(node["in_ports"]) == 1
    assert _values(node)["diag_name"] == "trajectory"


def test_value_of_the_topics_in_the_set_of_the_selection_drops_it(tmp_path):
    workspace = stage_case("observation", tmp_path)
    _edit(
        workspace / "observation_pkg" / "Logging.parameter_set.yaml",
        "parameters: []\n",
        "parameters:\n  - node: /logging/recorder\n    param_values:\n"
        "      - name: record.topics\n        type: string_array\n        value: [/a]\n",
    )
    run = _run(workspace, tmp_path)
    recorder = _observations(run, "default")["/logging/recorder"]
    assert recorder["dropped"] is True
    assert _nodes(run.structure("default")["data"])["/logging/recorder"]["in_ports"] == []


def test_outputs_of_an_observer_are_published_and_never_observed_by_itself(tmp_path):
    workspace = stage_case("observation", tmp_path)
    package = workspace / "observation_pkg"
    diagnostics = "  - name: diagnostics\n    message_type: std_msgs/msg/String\n    global: /diagnostics\n"
    _edit(package / "TopicMonitor.node.yaml", "publishers:\n", "publishers:\n" + diagnostics)
    _edit(package / "Planner.node.yaml", "publishers:\n", "publishers:\n" + diagnostics)
    _edit(
        package / "Logging.parameter_set.yaml",
        "      all:\n        - outputs_of:\n            namespace: /perception\n"
        "        - not:\n            message_type: sensor_msgs/msg/Image\n",
        "      topic: /diagnostics\n",
    )
    _edit(package / "Logging.parameter_set.yaml", "      topic: /planner/trajectory\n", "      topic: /diagnostics\n")
    observations = _observations(_run(workspace, tmp_path), "default")
    (recorded,) = observations["/logging/recorder"]["topics"]
    assert recorded["topic"] == "/diagnostics"
    assert sorted(p.rsplit("/output/", 1)[0] for p in recorded["publishers"]) == ["/logging/monitor", "/planner"]
    (monitored,) = observations["/logging/monitor"]["topics"]
    assert [p.rsplit("/output/", 1)[0] for p in monitored["publishers"]] == ["/planner"]


def test_selection_across_domains_without_a_bridge_is_rejected(tmp_path):
    workspace = stage_case("observation", tmp_path)
    system = workspace / "observation_pkg" / "Observation.system.yaml"
    _edit(
        system,
        "domain_bridges:\n  - name: sub_bridge\n    type: ros2_domain_bridge\n    compute_unit: main_ecu\n"
        "    domains: [main, sub]\n",
        "",
    )
    with pytest.raises(SystemDesignerError, match="E_OBSERVATION_DOMAIN"):
        _run(workspace, tmp_path)


def test_selection_explain_reads_the_default_mode_of_the_deployment(tmp_path):
    (tmp_path / "system_structure").mkdir()
    for mode in ("A", "B"):
        (tmp_path / "system_structure" / f"{mode}.json").write_text("{}")
    assert structure_file(str(tmp_path), None).name == "A.json"
    (tmp_path / "deployment.json").write_text('{"default_mode": "B"}')
    assert structure_file(str(tmp_path), None).name == "B.json"
    assert structure_file(str(tmp_path), "A").name == "A.json"


def test_selection_explain(run, capsys):
    assert selection_main(["explain", str(run.exports_dir), "/logging/recorder", "--mode", "replay"]) == 0
    out = capsys.readouterr().out
    assert "selection: Replay.parameter_set at priority MODE" in out
    assert "/sub/lidar/points [sensor_msgs/msg/PointCloud2]" in out
    assert "published by /lidar/output/points" in out
    assert selection_main(["explain", str(run.exports_dir)]) == 0
    assert "/trajectory_monitor (single): 1 topic(s) from SubMonitor.parameter_set" in capsys.readouterr().out
    assert selection_main(["explain", str(run.exports_dir), "/planner"]) == 1


# -------------------------------------------------------------------------
# Lint
# -------------------------------------------------------------------------


def _lint(tmp_path, name, text):
    # A directory per call: the parser cache keys a file by its mtime and size.
    directory = tmp_path / f"lint_{len(list(tmp_path.glob('lint_*')))}"
    directory.mkdir()
    path = directory / name
    path.write_text(text)
    (result,) = lint_files([path])
    return [issue["message"] for issue in result.errors + result.warnings]


def test_lint_checks_the_observed_substitutions(tmp_path):
    source = (stage_case("observation", tmp_path) / "observation_pkg" / "Recorder.node.yaml").read_text()
    messages = _lint(
        tmp_path,
        "Recorder.node.yaml",
        source.replace("default: ${observed message_type_list}", "default: ${observed message_type}"),
    )
    assert any("not both" in m for m in messages)
    messages = _lint(
        tmp_path,
        "Recorder.node.yaml",
        source.replace("default: ${observed topic_list}", "default: x${observed topic_list}"),
    )
    assert any("'${observed topic_list}' is a list" in m for m in messages)
    messages = _lint(
        tmp_path, "Recorder.node.yaml", source.replace("default: ${observed topic_list}", "default: ${observed topics}")
    )
    assert any("'${observed topics}' is unknown" in m for m in messages)


def test_lint_checks_the_observations(tmp_path):
    source = (stage_case("observation", tmp_path) / "observation_pkg" / "Logging.parameter_set.yaml").read_text()
    messages = _lint(tmp_path, "Logging.parameter_set.yaml", source.replace("/logging/monitor", "/logging/*"))
    assert any("is a pattern" in m for m in messages)
    messages = _lint(tmp_path, "Logging.parameter_set.yaml", source.replace("/logging/monitor", "/logging/recorder"))
    assert any("has two observations" in m for m in messages)
    messages = _lint(tmp_path, "Logging.parameter_set.yaml", source.replace("namespace: /perception", "namespace: x"))
    assert any("no absolute path" in m for m in messages)
