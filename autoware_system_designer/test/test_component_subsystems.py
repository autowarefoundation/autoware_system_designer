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

"""Components of a system as subsystems: interface launchers, records and subsystem files."""

import json
import shutil
import xml.etree.ElementTree as ET

import pytest
import yaml
from pipeline_harness import run_pipeline, stage_case

SYSTEM = "tuned_pkg/Tuned.system.yaml"

SHARED_SET = {
    "autoware_system_design_format": "0.4.0",
    "name": "Shared.parameter_set",
    "local_variables": [{"name": "rate", "value": 30.0}],
    "parameters": [
        {"node": "/feeder", "param_values": [{"name": "rate_hz", "type": "double", "value": 30.0}]},
        {"node": "/app/duo/worker_a", "param_values": [{"name": "enabled", "type": "bool", "value": True}]},
    ],
}


def _stage(tmp_path):
    """The parameter set case with a parameter set and global parameters of the system."""
    workspace = stage_case("parameter_sets", tmp_path)
    package = workspace / "tuned_pkg"
    (package / "Shared.parameter_set.yaml").write_text(yaml.safe_dump(SHARED_SET, sort_keys=False))
    system_path = workspace / SYSTEM
    system = yaml.safe_load(system_path.read_text())
    system["autoware_system_design_format"] = "0.5.0"
    system["parameter_sets"] = ["Shared.parameter_set"]
    system["global_parameters"] = {"param_values": [{"name": "use_sim_time", "type": "bool", "value": True}]}
    system_path.write_text(yaml.safe_dump(system, sort_keys=False))
    return workspace


def _nodes(data, found=None):
    """Launched nodes of a structure by path."""
    found = {} if found is None else found
    if data.get("entity_type") == "node" and data.get("launcher"):
        found[data["path"]] = data
    for child in data.get("children", []):
        _nodes(child, found)
    return found


def test_component_launcher_is_a_subsystem(tmp_path):
    run = run_pipeline(_stage(tmp_path), SYSTEM, tmp_path)
    unit_dir = run.launcher_dir("default") / "main_ecu"

    duo = ET.parse(unit_dir / "duo" / "duo.launch.xml").getroot()
    assert {a.get("name"): a.get("default") for a in duo.findall("arg")} == {"input/input": "/feeder/output"}
    remaps = {r.get("to") for r in duo.iter("remap")}
    assert remaps == {"$(var input/input)"}

    feeder = ET.parse(unit_dir / "feeder" / "feeder.launch.xml").getroot()
    assert {a.get("name"): a.get("default") for a in feeder.findall("arg")} == {"output/output": "/feeder/output"}

    # The unit launcher combines the component launchers and names no topic.
    unit = ET.parse(unit_dir / "main_ecu.launch.xml").getroot()
    includes = [include.get("file") for include in unit.iter("include")]
    assert includes == ["$(var root_dir)/feeder/feeder.launch.xml", "$(var root_dir)/duo/duo.launch.xml"]
    assert all(not arg.get("name").startswith(("input/", "output/")) for arg in unit.iter("arg"))


def test_manifest_records_the_component_subsystems(tmp_path):
    run = run_pipeline(_stage(tmp_path), SYSTEM, tmp_path)
    manifest = json.loads((run.exports_dir / "deployment.json").read_text())
    records = manifest["component_subsystems"]["default"]
    assert list(records) == ["feeder", "duo"]
    assert records["duo"] == {
        "compute_unit": "main_ecu",
        "launch_file": "exports/Tuned/launcher/default/main_ecu/duo/duo.launch.xml",
        "arguments": [],
        "subscribers": [{"name": "input", "topic": "/feeder/output"}],
        "clients": [],
        "publishers": [],
        "servers": [],
        "subsystem_file": "exports/Tuned/subsystem/default/duo.subsystem.yaml",
    }
    assert (run.out_root / records["duo"]["launch_file"]).is_file()
    assert (run.out_root / records["duo"]["subsystem_file"]).is_file()


def test_subsystem_file_narrows_the_shared_parameter_sets(tmp_path):
    run = run_pipeline(_stage(tmp_path), SYSTEM, tmp_path)
    subsystem_dir = run.exports_dir / "subsystem" / "default"

    duo = yaml.safe_load((subsystem_dir / "duo.subsystem.yaml").read_text())
    assert duo["instance"] == {
        "name": "duo",
        "entity": "Duo.module",
        "path": "/app/duo",
        # A set of this component alone is named as it is; the set of the system is narrowed.
        "parameter_sets": ["Tuning.parameter_set", "Shared_duo_default.parameter_set"],
    }
    assert duo["subscribers"] == [{"name": "input", "topic": "/feeder/output"}]
    assert duo["global_parameters"] == {"param_values": [{"name": "use_sim_time", "type": "bool", "value": True}]}

    narrowed = yaml.safe_load((subsystem_dir / "parameter_set" / "Shared_duo_default.parameter_set.yaml").read_text())
    assert narrowed["name"] == "Shared_duo_default.parameter_set"
    assert narrowed["local_variables"] == SHARED_SET["local_variables"]
    assert [entry["node"] for entry in narrowed["parameters"]] == ["/app/duo/worker_a"]

    feeder = yaml.safe_load((subsystem_dir / "feeder.subsystem.yaml").read_text())
    assert feeder["instance"]["parameter_sets"] == ["Feed.parameter_set", "Shared_feeder_default.parameter_set"]
    assert sorted(p.name for p in (subsystem_dir / "parameter_set").iterdir()) == [
        "Shared_duo_default.parameter_set.yaml",
        "Shared_feeder_default.parameter_set.yaml",
    ]


def test_subsystem_file_narrows_the_parameter_set_of_the_named_package(tmp_path):
    workspace = _stage(tmp_path)
    other = {**SHARED_SET, "parameters": [{"node": "/app/duo/worker_b", "param_values": []}, {"node": "/feeder"}]}
    (workspace / "other_pkg").mkdir()
    (workspace / "other_pkg" / "Shared.parameter_set.yaml").write_text(yaml.safe_dump(other, sort_keys=False))
    system_path = workspace / SYSTEM
    system = yaml.safe_load(system_path.read_text())
    system["parameter_sets"] = ["tuned_pkg/Shared.parameter_set"]
    system_path.write_text(yaml.safe_dump(system, sort_keys=False))
    run = run_pipeline(workspace, SYSTEM, tmp_path, strict=True)

    narrowed_dir = run.exports_dir / "subsystem" / "default" / "parameter_set"
    narrowed = yaml.safe_load((narrowed_dir / "Shared_duo_default.parameter_set.yaml").read_text())
    assert [entry["node"] for entry in narrowed["parameters"]] == ["/app/duo/worker_a"]


def test_subsystem_file_names_the_containers_and_valued_variables_of_the_system(tmp_path):
    workspace = _stage(tmp_path)
    system_path = workspace / SYSTEM
    system = yaml.safe_load(system_path.read_text())
    system["node_groups"] = [{"name": "duo_container", "type": "ros2_component_container", "nodes": ["/app/duo/*"]}]
    system["variables"] = [{"name": "unset"}, {"name": "rate", "value": 10.0}]
    system_path.write_text(yaml.safe_dump(system, sort_keys=False))
    run = run_pipeline(workspace, SYSTEM, tmp_path)

    duo = yaml.safe_load((run.exports_dir / "subsystem" / "default" / "duo.subsystem.yaml").read_text())
    worker = _nodes(run.structure("default")["data"])["/app/duo/worker_a"]
    assert [group["name"] for group in duo["node_groups"]] == [worker["launcher"]["container_target"]]
    assert duo["node_groups"][0]["name"] == "/app/duo/duo_container"
    assert duo["variables"] == [{"name": "rate", "value": 10.0}]


def test_component_outside_the_launch_units_has_no_launch_file(tmp_path):
    from types import SimpleNamespace

    from autoware_system_designer.structure.component_interface import component_subsystem_records

    run = run_pipeline(_stage(tmp_path), SYSTEM, tmp_path)
    components = [SimpleNamespace(name="feeder"), SimpleNamespace(name="duo")]
    config = SimpleNamespace(components=components, file_path=SYSTEM)
    records = component_subsystem_records(run.structure("default")["data"], config, [], "launcher/default", [])
    assert list(records) == ["feeder", "duo"]
    assert all("launch_file" not in record for record in records.values())


def test_subsystem_file_builds_the_component_as_the_system_does(tmp_path):
    workspace = _stage(tmp_path)
    system_run = run_pipeline(workspace, SYSTEM, tmp_path)
    subsystem_dir = system_run.exports_dir / "subsystem" / "default"

    design_dir = workspace / "tuned_pkg" / "design"
    design_dir.mkdir()
    for path in [subsystem_dir / "duo.subsystem.yaml", *(subsystem_dir / "parameter_set").iterdir()]:
        shutil.copy(path, design_dir / path.name)
    (workspace / "tuned_pkg" / "package.xml").write_text("<package><name>tuned_pkg</name></package>")
    subsystem_run = run_pipeline(
        workspace, "tuned_pkg/design/duo.subsystem.yaml", tmp_path / "alone", out_root=tmp_path / "alone" / "out"
    )

    expected = {path: node for path, node in _nodes(system_run.structure("default")["data"]).items() if "/duo/" in path}
    actual = _nodes(subsystem_run.structure("default")["data"])
    assert sorted(actual) == sorted(expected) == ["/app/duo/worker_a", "/app/duo/worker_b"]
    for path, node in expected.items():
        assert actual[path]["launcher"]["ports"] == node["launcher"]["ports"]
        values = lambda n: {p["name"]: p["value"] for p in n["launcher"]["param_values"]}  # noqa: E731
        assert values(actual[path]) == values(node)


def test_unconnected_node_is_no_subsystem(tmp_path):
    workspace = _stage(tmp_path)
    system_path = workspace / SYSTEM
    system = yaml.safe_load(system_path.read_text())
    system["components"].append({"name": "spare", "entity": "Feeder.node", "compute_unit": "main_ecu"})
    system_path.write_text(yaml.safe_dump(system, sort_keys=False))
    run = run_pipeline(workspace, SYSTEM, tmp_path)

    manifest = json.loads((run.exports_dir / "deployment.json").read_text())
    assert list(manifest["component_subsystems"]["default"]) == ["feeder", "duo"]
    assert not (run.exports_dir / "subsystem" / "default" / "spare.subsystem.yaml").exists()
    # It is launched with its compute unit all the same.
    assert (run.launcher_dir("default") / "main_ecu" / "spare" / "spare.launch.xml").is_file()


def _resolved_remaps(launch_file):
    """Remaps of each node a launch file launches, by base node name, with every substitution performed."""
    from launch import LaunchContext, LaunchDescription
    from launch.actions import IncludeLaunchDescription
    from launch.launch_description_sources import AnyLaunchDescriptionSource
    from launch_ros.actions import Node

    context = LaunchContext()
    remaps = {}

    def visit(entity):
        if isinstance(entity, Node):
            entity._perform_substitutions(context)
            remaps[entity.node_name.rsplit("/", 1)[-1]] = dict(entity.expanded_remapping_rules)
            return
        for sub_entity in entity.visit(context) or []:
            visit(sub_entity)

    visit(LaunchDescription([IncludeLaunchDescription(AnyLaunchDescriptionSource(str(launch_file)))]))
    return remaps


def test_unit_launcher_keeps_the_interface_of_each_component(tmp_path):
    pytest.importorskip("launch_ros")
    workspace = stage_case("single_node", tmp_path)
    system_path = workspace / "demo_pkg" / "Solo.system.yaml"
    system = yaml.safe_load(system_path.read_text())
    # Two components of one entity declare the same interface argument names.
    system["components"] = [
        {"name": name, "entity": "Talker.node", "compute_unit": "main_ecu"} for name in ("talker", "talker_b")
    ]
    system_path.write_text(yaml.safe_dump(system, sort_keys=False))
    run = run_pipeline(workspace, "demo_pkg/Solo.system.yaml", tmp_path)
    unit_dir = run.launcher_dir("default") / "main_ecu"

    for name in ("talker", "talker_b"):
        component = ET.parse(unit_dir / name / f"{name}.launch.xml").getroot()
        assert [a.get("default") for a in component.findall("arg")] == [f"/{name}/status"]
    remaps = _resolved_remaps(unit_dir / "main_ecu.launch.xml")
    assert {node: list(rules.values()) for node, rules in remaps.items()} == {
        "talker": ["/talker/status"],
        "talker_b": ["/talker_b/status"],
    }


def test_unit_launcher_scopes_every_component_but_the_global_parameter_loader(tmp_path):
    run = run_pipeline(stage_case("launch_wrapper_nested", tmp_path), "nested_wrapper_pkg/Nested.system.yaml", tmp_path)
    unit = ET.parse(run.launcher_dir("default") / "main_ecu" / "main_ecu.launch.xml").getroot()
    scoped = {group.find("include").get("file").split("/")[-2]: group.get("scoped") for group in unit.findall("group")}
    assert scoped == {"loader": "false", "can": None}
    assert unit.findall("include") == []


def test_interface_argument_left_set_by_an_unscoped_component_is_rejected(tmp_path):
    from autoware_system_designer.common.exceptions import ValidationError
    from autoware_system_designer.common.naming import GLOBAL_PARAMETER_LOADER_PACKAGE
    from autoware_system_designer.generator.ros2_launcher.generate_module_launcher import (
        _generate_compute_unit_launcher,
    )

    def component(name, packages):
        port = {"name": "status", "role": "publisher", "topic": f"/{name}/status"}
        nodes = [
            {
                "entity_type": "node",
                "name": f"n{i}",
                "launched": True,
                "launcher": {"package": package, "ports": [port]},
            }
            for i, package in enumerate(packages)
        ]
        return {"entity_type": "module", "name": name, "children": nodes, "out_ports": [port]}

    mixed = component("mixed", [GLOBAL_PARAMETER_LOADER_PACKAGE, "demo_pkg"])
    with pytest.raises(ValidationError, match="output/status"):
        _generate_compute_unit_launcher("main_ecu", [mixed, component("after", ["demo_pkg"])], str(tmp_path))
    _generate_compute_unit_launcher("main_ecu", [component("before", ["demo_pkg"]), mixed], str(tmp_path))


def test_launch_file_node_is_included_in_a_group_of_its_own(tmp_path):
    run = run_pipeline(stage_case("launch_wrapper_nested", tmp_path), "nested_wrapper_pkg/Nested.system.yaml", tmp_path)
    can = ET.parse(run.launcher_dir("default") / "main_ecu" / "can" / "can.launch.xml").getroot()
    parents = {child: parent for parent in can.iter() for child in parent}
    include = next(can.iter("include"))
    group = parents[include]
    assert group.tag == "group" and [child.tag for child in group] == ["include"]
    # The node beside it is outside the group and takes none of its arguments.
    assert all(node not in list(group) for node in can.iter("node"))


def test_global_parameter_loader_is_launched_first():
    from autoware_system_designer.common.naming import GLOBAL_PARAMETER_LOADER_PACKAGE
    from autoware_system_designer.generator.subsystem_launcher import _Group, _render_group

    root = _Group("")
    root.at("/app").entries.append({"name": "worker"})
    root.entries.append({"name": "container", "launch_state": "node_container"})
    root.entries.append({"name": "loader", "package": GLOBAL_PARAMETER_LOADER_PACKAGE})
    blocks = _render_group(root, lambda node: node["name"])
    assert blocks[:2] == ["loader", "container"]
    assert "worker" in blocks[2]
