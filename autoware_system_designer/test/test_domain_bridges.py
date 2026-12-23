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

"""Domain bridges: declaration checks, the connections a bridge carries, and its generated process."""

import itertools

import pytest
import yaml
from pipeline_harness import run_pipeline, stage_case

from autoware_system_designer.builder.compute_units import check_communication_domains, default_communication_domain
from autoware_system_designer.builder.domain_bridges import (
    DomainTopology,
    bridged_qos,
    check_domain_bridges,
    far_side_name,
)
from autoware_system_designer.builder.instances.instances import Instance
from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.naming import generate_unique_id
from autoware_system_designer.model.config import BridgeRename, DomainBridge
from autoware_system_designer.model.namespace import Namespace
from autoware_system_designer.parser.data_parser import ConfigParser
from autoware_system_designer.schema.yaml_schema import get_semantic_checks

BRIDGE_SYSTEM = """\
autoware_system_design_format: 0.5.0

name: Probe.system

communication_domains:
  - name: main
    id: 1
    prefix: /main
  - name: mrm
    id: 3
    prefix: /mrm
  - name: free

compute_units:
  - name: main_ecu
    communication_domain: main
  - name: mrm_ecu
    communication_domain: mrm
  - name: remote_ecu
    kind: offboard
    communication_domain: main

domain_bridges:
  - name: mrm_bridge
    type: ros2_domain_bridge
    compute_unit: main_ecu
    domains: [main, mrm]

components:
  - name: a
    entity: A.node
    compute_unit: main_ecu

connections: []
"""


_parse_count = itertools.count()


def _parse(tmp_path, text=BRIDGE_SYSTEM):
    # One file per parse: the YAML cache keys a file on its size and modification time.
    path = tmp_path / f"parse{next(_parse_count)}" / "Probe.system.yaml"
    path.parent.mkdir()
    path.write_text(text)
    return ConfigParser().parse_entity_file(str(path))


def _system_issues(text: str):
    config = yaml.safe_load(text)
    issues = []
    for check in get_semantic_checks("system"):
        issues.extend(check(config))
    return [issue for issue in issues if issue.yaml_path != "/autoware_system_design_format"]


def test_parser_builds_typed_domain_bridges(tmp_path):
    config = _parse(tmp_path)
    assert config.domain_bridges == [
        DomainBridge(name="mrm_bridge", type="ros2_domain_bridge", compute_unit="main_ecu", domains=["main", "mrm"])
    ]
    check_domain_bridges(config)
    assert _system_issues(BRIDGE_SYSTEM) == []


@pytest.mark.parametrize(
    "old, new, path",
    [
        ("domains: [main, mrm]", "domains: [main]", "/domain_bridges/0/domains"),
        ("domains: [main, mrm]", "domains: [main, main]", "/domain_bridges/0/domains"),
        ("    compute_unit: main_ecu\n    domains", "    domains", "/domain_bridges/0"),
        ("name: mrm_bridge", "name: MrmBridge", "/domain_bridges/0/name"),
    ],
)
def test_malformed_bridge_is_rejected_by_schema(tmp_path, old, new, path):
    with pytest.raises(ValidationError) as excinfo:
        _parse(tmp_path, BRIDGE_SYSTEM.replace(old, new))
    assert path in str(excinfo.value)


def test_undeclared_references_of_a_bridge_are_issues():
    text = BRIDGE_SYSTEM.replace("domains: [main, mrm]", "domains: [main, ghost]").replace(
        "    compute_unit: main_ecu\n    domains", "    compute_unit: lost_ecu\n    domains"
    )
    issues = _system_issues(text)
    assert [issue.yaml_path for issue in issues] == ["/domain_bridges/0/domains", "/domain_bridges/0/compute_unit"]
    assert "ghost" in issues[0].message and "lost_ecu" in issues[1].message


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda bridge: setattr(bridge, "type", "pipe"), "unsupported type 'pipe'"),
        (lambda bridge: setattr(bridge, "compute_unit", "lost_ecu"), "undeclared compute unit 'lost_ecu'"),
        (lambda bridge: setattr(bridge, "compute_unit", "remote_ecu"), "offboard compute unit 'remote_ecu'"),
        (lambda bridge: setattr(bridge, "domains", ["main", "ghost"]), "undeclared communication domain(s) ['ghost']"),
        (lambda bridge: setattr(bridge, "domains", ["main", "free"]), "['free'], declared without an identifier"),
    ],
)
def test_resolved_check_rejects_a_bridge_that_cannot_run(tmp_path, change, message):
    config = _parse(tmp_path)
    change(config.domain_bridges[0])
    with pytest.raises(ValidationError) as excinfo:
        check_domain_bridges(config)
    assert "mrm_bridge" in str(excinfo.value) and message in str(excinfo.value)


def test_resolved_check_rejects_two_bridges_of_one_domain_pair(tmp_path):
    config = _parse(tmp_path)
    config.domain_bridges.append(
        DomainBridge(name="second", type="ros2_domain_bridge", compute_unit="main_ecu", domains=["mrm", "main"])
    )
    with pytest.raises(ValidationError) as excinfo:
        check_domain_bridges(config)
    assert "'second'" in str(excinfo.value) and "'mrm_bridge' joins already" in str(excinfo.value)


def _stage_multi_with_bridge(tmp_path, bridge=True):
    """Multi with the talker in ``main``, the listener in ``sub`` and the offboard monitor in ``far``."""
    workspace = stage_case("compute_units", tmp_path)
    system = workspace / "units_pkg" / "Multi.system.yaml"
    text = system.read_text()
    bridges = (
        "domain_bridges:\n  - name: sub_bridge\n    type: ros2_domain_bridge\n    compute_unit: main_ecu\n"
        "    domains: [sub, main]\n\n"
    )
    text = text.replace(
        "compute_units:\n",
        "communication_domains:\n  - name: main\n    id: 1\n    prefix: /main\n  - name: sub\n    id: 2\n    prefix: /sub\n"
        "  - name: far\n    id: 9\n\n" + (bridges if bridge else "") + "compute_units:\n",
    )
    text = text.replace("  - name: main_ecu\n", "  - name: main_ecu\n    communication_domain: main\n")
    text = text.replace("  - name: sub_ecu\n", "  - name: sub_ecu\n    communication_domain: sub\n")
    text = text.replace("  - name: remote_ecu\n", "  - name: remote_ecu\n    communication_domain: far\n")
    system.write_text(text)
    return workspace


def test_bridge_carries_the_connections_between_its_domains(tmp_path, capfd):
    workspace = _stage_multi_with_bridge(tmp_path)
    run = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path)

    (record,) = run.structure("default")["metadata"]["domain_bridges"]
    assert record["name"] == "sub_bridge" and record["compute_unit"] == "main_ecu"
    assert record["domains"] == [{"name": "sub", "id": 2}, {"name": "main", "id": 1}]
    assert record["node"] == "/sub_bridge"
    (topic,) = record["topics"]
    assert (topic["from"], topic["to"]) == ("main", "sub")
    assert topic["message_type"] == "std_msgs/msg/String"

    # The first domain of the bridge is the origin of its file; the talker's topic runs the other way.
    config_path = run.exports_dir / "domain_bridge" / "default" / "sub_bridge.yaml"
    config = yaml.safe_load(config_path.read_text())
    assert config == {
        "name": "sub_bridge",
        "from_domain": 2,
        "to_domain": 1,
        "topics": {topic["topic"]: {"type": "std_msgs/msg/String", "remap": topic["far_name"], "reversed": True}},
    }
    # The listener reads the topic under the prefix of the talker's domain.
    assert topic["far_name"] == "/main" + topic["topic"]
    listener = (run.launcher_dir("default") / "sub_ecu").rglob("*.launch.xml")
    assert any(f'default="{topic["far_name"]}"' in path.read_text() for path in listener)

    # The bridge is a member of its unit, started on its configuration in the installed deployment package.
    node = next(child for child in run.structure("default")["data"]["children"] if child["name"] == "sub_bridge")
    assert node["compute_unit"] == "main_ecu" and node["package"] == "domain_bridge"
    args = "$(find-pkg-share units_pkg)/exports/Multi/domain_bridge/default/sub_bridge.yaml"
    assert node["launcher"]["args"] == args
    launcher = (run.launcher_dir("default") / "main_ecu" / "sub_bridge" / "sub_bridge.launch.xml").read_text()
    assert 'exec="domain_bridge" name="sub_bridge"' in launcher
    assert f'args="{args}"' in launcher

    # No bridge joins the domain of the offboard monitor.
    unbridged = [line for line in capfd.readouterr().err.splitlines() if "no domain bridge joins" in line]
    assert unbridged and all("'main' -> 'far'" in line for line in unbridged)

    # Without the listener the bridge stays and carries nothing.
    (solo,) = run.structure("solo")["metadata"]["domain_bridges"]
    assert solo["topics"] == []
    assert yaml.safe_load((run.exports_dir / "domain_bridge" / "solo" / "sub_bridge.yaml").read_text())["topics"] == {}


def test_topic_of_declared_qos_is_bridged_at_startup(tmp_path):
    workspace = _stage_multi_with_bridge(tmp_path)
    talker = workspace / "units_pkg" / "Talker.node.yaml"
    port = "    message_type: std_msgs/msg/String\n"
    talker.write_text(
        talker.read_text().replace(port, port + "    qos:\n      reliability: reliable\n      durability: volatile\n")
    )
    run = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path)

    qos = {"reliability": "reliable", "durability": "volatile"}
    (topic,) = run.structure("default")["metadata"]["domain_bridges"][0]["topics"]
    assert topic["qos"] == qos
    config = yaml.safe_load((run.exports_dir / "domain_bridge" / "default" / "sub_bridge.yaml").read_text())
    entry = config["topics"][topic["topic"]]
    assert entry["wait_for_publisher"] is False and entry["qos"] == qos


@pytest.mark.parametrize("depth", ["-1", "0", "true", "'1'"])
def test_depth_of_a_bridged_publisher_is_a_positive_integer(tmp_path, depth):
    workspace = _stage_multi_with_bridge(tmp_path)
    talker = workspace / "units_pkg" / "Talker.node.yaml"
    port = "    message_type: std_msgs/msg/String\n"
    talker.write_text(talker.read_text().replace(port, port + f"    qos:\n      depth: {depth}\n"))
    with pytest.raises(ValidationError, match="a depth is a positive integer"):
        run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path)


LATCHED_WITHOUT_DEPTH = {"reliability": "reliable", "durability": "transient_local"}
RELIABLE_LATCHED = {**LATCHED_WITHOUT_DEPTH, "depth": 1}


@pytest.mark.parametrize(
    "declared, expected",
    [
        ([RELIABLE_LATCHED], RELIABLE_LATCHED),
        (
            [RELIABLE_LATCHED, {"reliability": "best_effort", "durability": "volatile", "depth": 5}],
            {"reliability": "best_effort", "durability": "volatile", "depth": 10},
        ),
        ([RELIABLE_LATCHED] * 3, {**RELIABLE_LATCHED, "depth": 10}),
        ([RELIABLE_LATCHED] * 12, {**RELIABLE_LATCHED, "depth": 12}),
        (
            [RELIABLE_LATCHED, LATCHED_WITHOUT_DEPTH],
            {**RELIABLE_LATCHED, "depth": 11},
        ),
        ([LATCHED_WITHOUT_DEPTH], LATCHED_WITHOUT_DEPTH),
        ([LATCHED_WITHOUT_DEPTH] * 12, {**RELIABLE_LATCHED, "depth": 120}),
        ([{**RELIABLE_LATCHED, "durability": "volatile"}], {**RELIABLE_LATCHED, "durability": "volatile", "depth": 10}),
        ([RELIABLE_LATCHED, None], None),
        ([{"reliability": "reliable"}], None),
        ([{"reliability": "system_default", "durability": "volatile"}], None),
        ([], None),
    ],
)
def test_bridge_takes_the_weakest_qos_and_the_history_of_the_publishers(declared, expected):
    assert bridged_qos(declared) == expected


def test_system_without_bridges_exports_none(tmp_path, capfd):
    workspace = _stage_multi_with_bridge(tmp_path, bridge=False)
    run = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path)
    assert "domain_bridges" not in run.structure("default")["metadata"]
    assert not list((run.exports_dir / "domain_bridge").rglob("*.yaml"))
    assert "'main' -> 'sub', which no domain bridge joins" in capfd.readouterr().err


def test_unit_without_a_domain_runs_in_the_default_domain(tmp_path, capfd):
    workspace = _stage_multi_with_bridge(tmp_path)
    system = workspace / "units_pkg" / "Multi.system.yaml"
    system.write_text(
        system.read_text().replace("  - name: sub_ecu\n    communication_domain: sub\n", "  - name: sub_ecu\n")
    )
    run = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path)

    defaulted = [line for line in capfd.readouterr().err.splitlines() if "declares no communication domain" in line]
    # One warning for the build, whatever the count of modes.
    assert len(defaulted) == 1 and "'sub_ecu'" in defaulted[0] and "'main'" in defaulted[0]
    metadata = run.structure("default")["metadata"]
    units = {unit["name"]: unit for unit in metadata["compute_units"]}
    domains = {domain["name"]: domain.get("id") for domain in metadata["communication_domains"]}
    assert (units["sub_ecu"]["communication_domain"], domains["main"]) == ("main", 1)
    # Talker and listener share the default domain; the bridge carries nothing.
    assert run.structure("default")["metadata"]["domain_bridges"][0]["topics"] == []


def test_default_domain_is_the_one_of_the_lowest_identifier(tmp_path):
    assert default_communication_domain(_parse(tmp_path)) == "main"
    assert default_communication_domain(_parse(tmp_path, BRIDGE_SYSTEM.replace("    id: 1\n", "    id: 5\n"))) == "mrm"


def test_domains_of_one_prefix_are_rejected(tmp_path):
    with pytest.raises(ValidationError, match=r"'main' and 'mrm' share the prefix '/main'"):
        _parse(tmp_path, BRIDGE_SYSTEM.replace("    prefix: /mrm\n", "    prefix: /main\n"))
    config = _parse(tmp_path)
    config.communication_domains[1].prefix = "/main"
    with pytest.raises(ValidationError, match=r"'main' and 'mrm' share the prefix '/main'"):
        check_communication_domains(config)


def _add_components(workspace, components: str, connections: str) -> None:
    system = workspace / "units_pkg" / "Multi.system.yaml"
    system.write_text(system.read_text().replace("connections:\n", f"{components}\nconnections:\n{connections}"))


def test_topic_crossing_a_bridge_both_ways_is_rejected(tmp_path):
    workspace = _stage_multi_with_bridge(tmp_path)
    _add_components(
        workspace,
        "  - name: talker_back\n    entity: Talker.node\n    path: /talker\n    compute_unit: sub_ecu\n"
        "  - name: listener_back\n    entity: Listener.node\n    compute_unit: main_ecu\n",
        "  - - talker_back.publisher.chatter\n    - listener_back.subscriber.chatter\n",
    )
    with pytest.raises(Exception, match=r"crosses domain bridge 'sub_bridge' from both .* carries a topic one way"):
        run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path)


def test_bridge_echoing_a_topic_back_is_rejected(tmp_path):
    workspace = _stage_multi_with_bridge(tmp_path)
    plain = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path / "plain")
    (topic,) = plain.structure("default")["metadata"]["domain_bridges"][0]["topics"]

    # A node of ``sub`` publishes, back to ``main``, the name the bridge writes into ``sub``.
    path = topic["far_name"].rsplit("/", 1)[0]
    _add_components(
        workspace,
        f"  - name: echo\n    entity: Talker.node\n    path: {path}\n    compute_unit: sub_ecu\n"
        "  - name: listener_back\n    entity: Listener.node\n    compute_unit: main_ecu\n",
        "  - - echo.publisher.chatter\n    - listener_back.subscriber.chatter\n",
    )
    with pytest.raises(Exception, match=r"carries '/main.*' out of 'sub' again; a bridge never echoes a topic"):
        run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path / "echo")


def test_bridge_writing_two_topics_under_one_name_is_rejected(tmp_path):
    workspace = _stage_multi_with_bridge(tmp_path)
    plain = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path / "plain")
    (topic,) = plain.structure("default")["metadata"]["domain_bridges"][0]["topics"]

    # A second publisher of ``main`` renamed to the name the bridge gives the first in ``sub``.
    _add_components(
        workspace,
        "  - name: talker_other\n    entity: Talker.node\n    path: /other\n    compute_unit: main_ecu\n",
        "",
    )
    _declare_bridge_field(
        workspace, f"    renames:\n      - {{from: main, name: /other/chatter, as: {topic['far_name']}}}\n"
    )
    with pytest.raises(Exception, match=r"writes both .* into 'sub' as '/main.*'; a name carries one topic"):
        run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path / "twice")


def test_subscriber_fed_from_two_domains_is_rejected(tmp_path):
    workspace = _stage_multi_with_bridge(tmp_path)
    _add_components(
        workspace,
        "  - name: talker_twin\n    entity: Talker.node\n    path: /talker\n    compute_unit: sub_ecu\n",
        "  - - talker_twin.publisher.chatter\n    - listener.subscriber.chatter\n",
    )
    with pytest.raises(Exception, match=r"E_TOPIC_CONFLICT.* reached under 2 names across communication domains"):
        run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path / "renamed")

    # A shared name reaches the subscriber from both domains under the publishers' name.
    plain = run_pipeline(_stage_multi_with_bridge(tmp_path / "plain"), "units_pkg/Multi.system.yaml", tmp_path / "p")
    (topic,) = plain.structure("default")["metadata"]["domain_bridges"][0]["topics"]
    _declare_bridge_field(workspace, f"    shared_names: [{topic['topic']}]\n")
    run = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path / "shared")
    listener = next(child for child in run.structure("default")["data"]["children"] if child["name"] == "listener")
    assert listener["in_ports"][0]["topic"] == topic["topic"]


_SERVICE_NODE = """\
autoware_system_design_format: 0.4.0
name: {name}.node
package:
  name: units_pkg
  provider: dummy
launch:
  plugin: units::{name}
  executable: {executable}
subscribers: []
publishers: []
{kind}:
  - name: reset
    message_type: std_srvs/srv/Trigger
param_files: []
param_values: []
processes: []
"""


def test_bridge_carries_a_service_from_the_domain_of_its_server(tmp_path, capfd):
    workspace = _stage_multi_with_bridge(tmp_path)
    package = workspace / "units_pkg"
    (package / "Resetter.node.yaml").write_text(
        _SERVICE_NODE.format(name="Resetter", executable="resetter_node", kind="servers")
    )
    (package / "Operator.node.yaml").write_text(
        _SERVICE_NODE.format(name="Operator", executable="operator_node", kind="clients")
    )
    system = package / "Multi.system.yaml"
    text = system.read_text().replace(
        "connections:\n",
        "  - name: resetter\n    entity: Resetter.node\n    compute_unit: sub_ecu\n"
        "  - name: operator\n    entity: Operator.node\n    compute_unit: main_ecu\n\n"
        "connections:\n  - - resetter.server.reset\n    - operator.client.reset\n",
    )
    system.write_text(text)
    run = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path)

    (record,) = run.structure("default")["metadata"]["domain_bridges"]
    (service,) = record["services"]
    assert (service["from"], service["to"]) == ("sub", "main")
    assert service["message_type"] == "std_srvs/srv/Trigger"

    # A service names both domains itself, whichever is the origin of the file.
    config = yaml.safe_load((run.exports_dir / "domain_bridge" / "default" / "sub_bridge.yaml").read_text())
    assert config["services"] == {
        service["service"]: {
            "type": "std_srvs/srv/Trigger",
            "remap": "/to_sub" + service["service"],
            "from_domain": 2,
            "to_domain": 1,
        }
    }
    assert service["far_name"] == "/to_sub" + service["service"]
    assert len(config["topics"]) == 1
    assert "carries topics and services only" not in capfd.readouterr().err


def test_strict_build_rejects_a_connection_no_bridge_joins(tmp_path):
    workspace = _stage_multi_with_bridge(tmp_path)
    with pytest.raises(Exception, match=r"\[default\] Connection .* 'main' -> 'far', which no domain bridge joins"):
        run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path, strict=True)


def test_bridge_of_a_domain_emptied_by_a_mode_is_a_defect(tmp_path, capfd):
    workspace = _stage_multi_with_bridge(tmp_path)
    run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path)
    # The solo mode drops the listener, the only node of the bridged ``sub`` domain.
    empty = [line for line in capfd.readouterr().err.splitlines() if "where no node runs" in line]
    assert len(empty) == 1 and "'sub_bridge'" in empty[0] and "'sub'" in empty[0]

    with pytest.raises(Exception, match=r"\[solo\] Domain bridge 'sub_bridge' joins the communication domain 'sub'"):
        run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path / "strict", strict=True)


def test_shared_name_crosses_a_bridge_unchanged(tmp_path):
    workspace = _stage_multi_with_bridge(tmp_path)
    plain = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path / "plain")
    (topic,) = plain.structure("default")["metadata"]["domain_bridges"][0]["topics"]

    system = workspace / "units_pkg" / "Multi.system.yaml"
    system.write_text(
        system.read_text().replace(
            "    domains: [sub, main]\n", f"    domains: [sub, main]\n    shared_names: [{topic['topic']}]\n"
        )
    )
    run = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path / "shared")
    (shared,) = run.structure("default")["metadata"]["domain_bridges"][0]["topics"]
    assert "far_name" not in shared
    config = yaml.safe_load((run.exports_dir / "domain_bridge" / "default" / "sub_bridge.yaml").read_text())
    assert config["topics"] == {topic["topic"]: {"type": "std_msgs/msg/String", "reversed": True}}


def test_bridged_domain_needs_a_prefix(tmp_path):
    with pytest.raises(ValidationError, match=r"joins \['mrm'\], declared without a prefix"):
        _parse(tmp_path, BRIDGE_SYSTEM.replace("    prefix: /mrm\n", ""))
    config = _parse(tmp_path)
    config.communication_domains[1].prefix = None
    with pytest.raises(ValidationError, match=r"joins \['mrm'\], declared without a prefix"):
        check_domain_bridges(config)


def test_design_file_and_resolved_system_report_one_rule_alike(tmp_path):
    text = BRIDGE_SYSTEM.replace("    id: 3\n", "")
    (issue,) = _system_issues(text)
    assert issue.yaml_path == "/domain_bridges/0/domains"
    assert "joins ['mrm'], declared without an identifier" in issue.message
    config = _parse(tmp_path)
    config.communication_domains[1].id = None
    with pytest.raises(ValidationError) as excinfo:
        check_domain_bridges(config)
    assert issue.message in str(excinfo.value)


def test_two_domains_hold_a_node_of_one_path(tmp_path):
    workspace = _stage_multi_with_bridge(tmp_path)
    system = workspace / "units_pkg" / "Multi.system.yaml"
    text = system.read_text()
    assert "  - name: talker\n" in text
    component = text[text.index("  - name: talker\n") :].split("\n  - name:")[0]
    twin = component.replace("  - name: talker\n", "  - name: talker_twin\n").replace("main_ecu", "sub_ecu")
    twin += "\n    path: /talker" if "path:" not in twin else ""
    system.write_text(text.replace(component, component + "\n" + twin.rstrip("\n")))
    run = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path)

    twins = [child for child in run.structure("default")["data"]["children"] if child["path"] == "/talker"]
    assert sorted(child["compute_unit"] for child in twins) == ["main_ecu", "sub_ecu"]
    ports = [port["unique_id"] for child in twins for port in child["out_ports"]]
    assert len(ports) == len(set(ports))


def _declare_bridge_field(workspace, text: str) -> None:
    system = workspace / "units_pkg" / "Multi.system.yaml"
    system.write_text(system.read_text().replace("    domains: [sub, main]\n", f"    domains: [sub, main]\n{text}"))


def test_renamed_topic_takes_its_declared_name(tmp_path):
    workspace = _stage_multi_with_bridge(tmp_path)
    plain = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path / "plain")
    (topic,) = plain.structure("default")["metadata"]["domain_bridges"][0]["topics"]

    _declare_bridge_field(
        workspace, f"    renames:\n      - {{from: main, name: {topic['topic']}, as: /custom/talk}}\n"
    )
    run = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path / "renamed")
    (renamed,) = run.structure("default")["metadata"]["domain_bridges"][0]["topics"]
    assert renamed["far_name"] == "/custom/talk"
    config = yaml.safe_load((run.exports_dir / "domain_bridge" / "default" / "sub_bridge.yaml").read_text())
    assert config["topics"][topic["topic"]]["remap"] == "/custom/talk"
    listener = (run.launcher_dir("default") / "sub_ecu").rglob("*.launch.xml")
    assert any('default="/custom/talk"' in path.read_text() for path in listener)


def test_rename_without_a_connection_carries_the_publisher_topic(tmp_path, capfd):
    workspace = _stage_multi_with_bridge(tmp_path)
    plain = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path / "plain")
    (topic,) = plain.structure("default")["metadata"]["domain_bridges"][0]["topics"]

    # In solo the talker has no subscriber; the declared rename still crosses the bridge.
    _declare_bridge_field(
        workspace,
        f"    renames:\n      - {{from: main, name: {topic['topic']}, as: /custom/talk}}\n"
        "      - {from: sub, name: /nobody, as: /custom/nobody}\n",
    )
    run = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path / "renamed")
    (solo,) = run.structure("solo")["metadata"]["domain_bridges"][0]["topics"]
    assert solo == {
        "topic": topic["topic"],
        "message_type": "std_msgs/msg/String",
        "from": "main",
        "to": "sub",
        "far_name": "/custom/talk",
    }
    dead = [line for line in capfd.readouterr().err.splitlines() if "where no node publishes or serves it" in line]
    assert dead and all("'/nobody' from 'sub'" in line for line in dead)


@pytest.mark.parametrize(
    "renames, message",
    [
        ([{"from": "free", "name": "/a", "as": "/b"}], "renames '/a' from 'free', which it does not join"),
        ([{"from": "main", "name": "/a", "as": "/b"}] * 2, "renames '/a' from 'main' twice"),
        ([{"from": "main", "name": "/shared", "as": "/b"}], "renames '/shared', which it also shares"),
    ],
)
def test_resolved_check_rejects_a_contradicting_rename(tmp_path, renames, message):
    text = BRIDGE_SYSTEM.replace(
        "    domains: [main, mrm]\n",
        "    domains: [main, mrm]\n    shared_names: [/shared]\n    renames: "
        + yaml.safe_dump(renames, default_flow_style=True),
    )
    with pytest.raises(ValidationError, match=message):
        _parse(tmp_path, text)
    config = _parse(tmp_path)
    config.domain_bridges[0].shared_names = ["/shared"]
    config.domain_bridges[0].renames = [BridgeRename.from_dict(rename) for rename in renames]
    with pytest.raises(ValidationError, match=message):
        check_domain_bridges(config)


def test_module_input_names_the_topic_in_its_domain(tmp_path):
    workspace = _stage_multi_with_bridge(tmp_path)
    (workspace / "units_pkg" / "ListenerBox.module.yaml").write_text(
        "autoware_system_design_format: 0.5.0\n\nname: ListenerBox.module\n\n"
        "instances:\n  - name: listener\n    entity: Listener.node\n\n"
        "subscribers:\n  - name: chatter\n\npublishers: []\n\n"
        "connections:\n  - - subscriber.chatter\n    - listener.subscriber.chatter\n"
    )
    system = workspace / "units_pkg" / "Multi.system.yaml"
    system.write_text(
        system.read_text().replace(
            "  - name: listener\n    entity: Listener.node\n", "  - name: listener\n    entity: ListenerBox.module\n"
        )
    )
    run = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path)
    children = run.structure("default")["data"]["children"]
    (topic,) = run.structure("default")["metadata"]["domain_bridges"][0]["topics"]
    box = next(child for child in children if child["name"] == "listener")
    assert box["communication_domain"] == "sub"
    assert box["in_ports"][0]["topic"] == topic["far_name"] == "/main" + topic["topic"]
    node = box["children"][0]
    assert node["in_ports"][0]["topic"] == topic["far_name"]


def test_copy_of_a_path_stays_in_its_domain():
    path = Namespace(["sensing", "lidar"], domain="mrm")
    assert Namespace(path).domain == "mrm" and Namespace.from_path(path).domain == "mrm"
    assert Namespace(["sensing", "lidar"]).domain == ""
    # Equal paths of two domains get distinct ids.
    other = Namespace(["sensing", "lidar"], domain="main")
    assert generate_unique_id(path, "port", "input") != generate_unique_id(other, "port", "input")

    instance = Instance("lidar", namespace=["sensing"])
    instance.set_communication_domain("mrm")
    instance.set_resolved_path(["sensing", "lidar_top"])
    assert instance.communication_domain == "mrm"


def test_far_side_name_follows_the_rule_of_the_bridge_type():
    bridge = DomainBridge(name="b", type="ros2_domain_bridge", compute_unit="u", domains=["main", "sub"])
    assert far_side_name(bridge, "/vehicle/status", "/sub", is_service=False) == "/sub/vehicle/status"
    assert far_side_name(bridge, "/control/reset", "/sub", is_service=True) == "/to_sub/control/reset"


def test_topology_finds_the_bridge_of_two_domains(tmp_path):
    topology = DomainTopology.of(_parse(tmp_path))
    (bridge,) = topology.bridges
    assert topology.bridge_between("main", "mrm") is bridge and topology.bridge_between("mrm", "main") is bridge
    assert topology.bridge_between("main", "main") is None
    assert topology.bridge_between("main", "ghost") is None
    assert topology.unit_domains["mrm_ecu"] == "mrm" and topology.prefixes["mrm"] == "/mrm"


def test_module_inputs_are_named_once_the_node_inputs_are(tmp_path, monkeypatch):
    from autoware_system_designer.builder import domain_bridges

    order = []
    for stage in ("_name_bridged_node_inputs", "_check_one_name_per_input", "_bridge_interface_inputs"):
        original = getattr(domain_bridges, stage)

        def recorded(*args, _stage=stage, _original=original):
            order.append(_stage)
            return _original(*args)

        monkeypatch.setattr(domain_bridges, stage, recorded)
    run_pipeline(_stage_multi_with_bridge(tmp_path), "units_pkg/Multi.system.yaml", tmp_path)
    assert order[:3] == ["_name_bridged_node_inputs", "_check_one_name_per_input", "_bridge_interface_inputs"]
    assert len(order) % 3 == 0
