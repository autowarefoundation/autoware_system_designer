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

"""Launch of a system structure on agnocast: the form each node runs in, the switch and the preflight."""

import json
import os
import subprocess

import pytest
import yaml

from autoware_system_designer_runtime import agnocast
from autoware_system_designer_runtime._impl.core.config import ActorConfig
from autoware_system_designer_runtime._impl.measure.node_graph import NodeGraph
from autoware_system_designer_runtime._impl.ros2.builder import populate_builder
from autoware_system_designer_runtime.agnocast import (
    AgnocastError,
    agnocast_config,
    apply_agnocast,
    apply_moved,
    check_pinned,
    preflight,
    set_switch,
)
from autoware_system_designer_runtime.structure import launched_nodes
from autoware_system_designer_runtime.system_runner import launch_from_json

HEAPHOOK = "/opt/ros/jazzy/lib/libagnocast_heaphook.so"
ENVIRONMENT = {"ENABLE_AGNOCAST": "1", "ROS_DISTRO": "jazzy", "LD_PRELOAD": "/lib/other.so:"}
ON = {"ENABLE_AGNOCAST": "1", "LD_PRELOAD": f"{HEAPHOOK}:/lib/other.so"}
OFF = {"ENABLE_AGNOCAST": "0"}

# Nodes of the packages by resource name, each with its component class and whether agnocast is built in.
REGISTERED = {
    "planner_pkg__planner_node": "planner::Planner;1",
    "control_pkg__gate_node": "control::Gate;1",
    "control_pkg__check_node": "control::Check;1",
    "old_pkg__old_node": "old::Old;0",
}

# Installed executables of the agnocast containers.
CONTAINERS = ("agnocast_component_container", "agnocast_component_container_mt", "agnocast_component_container_cie")


@pytest.fixture(autouse=True)
def index(tmp_path, monkeypatch):
    directory = tmp_path / "prefix" / "share" / "ament_index" / "resource_index" / "autoware_node_plugins"
    directory.mkdir(parents=True)
    for name, content in REGISTERED.items():
        (directory / name).write_text(content + "\n")
    packages = tmp_path / "prefix" / "share" / "ament_index" / "resource_index" / "packages"
    packages.mkdir()
    (packages / "agnocast_components").touch()
    library = tmp_path / "prefix" / "lib" / "agnocast_components"
    library.mkdir(parents=True)
    for executable in CONTAINERS:
        (library / executable).touch(mode=0o755)
    monkeypatch.setenv("AMENT_PREFIX_PATH", str(tmp_path / "prefix"))
    return directory


def _node(path, launcher, unit="main"):
    namespace, _, name = path.rpartition("/")
    return {
        "entity_type": "node",
        "name": name,
        "namespace": namespace or "/",
        "path": path,
        "compute_unit": unit,
        "launched": True,
        "launcher": launcher,
        "parameters": [],
        "parameter_files": [],
    }


def _single(path, package, executable, **kwargs):
    return _node(path, {"launch_state": "single_node", "package": package, "executable": executable}, **kwargs)


def _component(path, package, plugin, target):
    return _node(
        path,
        {
            "launch_state": "composable_node",
            "package": package,
            "plugin": plugin,
            "container_target": target,
            "use_intra_process_comms": True,
        },
    )


def _container(path, executable="component_container_mt"):
    return _node(path, {"launch_state": "node_container", "package": "rclcpp_components", "executable": executable})


@pytest.fixture
def data():
    return {
        "schema_version": "2.0",
        "metadata": {"mode": "Runtime", "system_name": "Demo"},
        "data": {
            "entity_type": "system",
            "children": [
                _single("/planner", "planner_pkg", "planner_node"),
                _single("/old", "old_pkg", "old_node"),
                _single("/other", "other_pkg", "other_node"),
                _container("/gates"),
                _component("/gate", "control_pkg", "control::Gate", "/gates"),
                _container("/mixed"),
                _component("/check", "control_pkg", "control::Check", "/mixed"),
                _component("/plain", "other_pkg", "other::Plain", "/mixed"),
                _container("/empty", "component_container"),
                _node("/can", {"launch_state": "ros2_launch_file", "package": "can", "ros2_launch_file": "can.xml"}),
                _single("/remote", "planner_pkg", "planner_node", unit="sub"),
            ],
        },
    }


def _launchers(data):
    return {node["path"]: node.get("launcher") for node in data["data"]["children"]}


def test_capable_nodes_run_on_agnocast_and_the_others_do_not(data):
    launch = apply_agnocast(data, ENVIRONMENT, ecu="main")
    launchers = _launchers(data)
    assert launchers["/planner"]["environment"] == ON
    assert launchers["/old"]["environment"] == OFF
    assert launchers["/other"]["environment"] == OFF
    # The processes of a launch file inherit the switch and preload nothing.
    assert "environment" not in launchers["/can"]
    # A node of another compute unit is launched elsewhere.
    assert "environment" not in launchers["/remote"]
    assert launch.members == ["/planner", "/gate", "/check", "/mixed", "/empty"]


def test_a_capable_composable_node_becomes_a_process(data):
    launch = apply_agnocast(data, ENVIRONMENT, ecu="main")
    gate = _launchers(data)["/gate"]
    assert (gate["launch_state"], gate["package"], gate["executable"]) == ("single_node", "control_pkg", "gate_node")
    assert gate["environment"] == ON
    assert not {"plugin", "container_target", "use_intra_process_comms"} & set(gate)
    assert launch.moved == {"/gate": "/gates", "/check": "/mixed"}


def test_containers_are_replaced_or_left_out(data):
    apply_agnocast(data, ENVIRONMENT, ecu="main")
    launchers = _launchers(data)
    assert launchers["/gates"] is None
    assert launchers["/mixed"]["package"] == "agnocast_components"
    assert launchers["/mixed"]["executable"] == "agnocast_component_container_cie"
    assert launchers["/mixed"]["environment"] == ON
    assert launchers["/plain"]["container_target"] == "/mixed"
    # A container the design gives no member is launched as designed.
    assert launchers["/empty"]["executable"] == "agnocast_component_container"


def test_a_container_without_a_counterpart_stays_on_rclcpp(data):
    _launchers(data)["/mixed"]["executable"] = "my_container"
    apply_agnocast(data, ENVIRONMENT, ecu="main")
    mixed = _launchers(data)["/mixed"]
    assert (mixed["executable"], mixed["environment"]) == ("my_container", OFF)


def test_a_container_whose_counterpart_is_not_installed_stays_on_rclcpp(data, index):
    (index.parents[3] / "lib" / "agnocast_components" / "agnocast_component_container_cie").unlink()
    launch = apply_agnocast(data, ENVIRONMENT, ecu="main")
    mixed = _launchers(data)["/mixed"]
    assert (mixed["package"], mixed["executable"]) == ("rclcpp_components", "component_container_mt")
    assert mixed["environment"] == OFF
    assert "/mixed" not in launch.members and "/check" in launch.members


@pytest.mark.parametrize("pinned", ["/check", "/plain", "/mixed"])
def test_a_pinned_member_keeps_its_whole_container_on_rclcpp(data, pinned):
    launch = apply_agnocast(data, ENVIRONMENT, ecu="main", pinned=[pinned])
    launchers = _launchers(data)
    assert (launchers["/mixed"]["package"], launchers["/mixed"]["environment"]) == ("rclcpp_components", OFF)
    assert launchers["/check"]["launch_state"] == "composable_node"
    assert launch.moved == {"/gate": "/gates"}


def test_pinned_single_nodes(data):
    # A node of another compute unit is a valid pin: the units of a launch share their pins.
    launch = apply_agnocast(data, ENVIRONMENT, ecu="main", pinned=["/planner", "/remote"])
    assert _launchers(data)["/planner"]["environment"] == OFF
    assert "/planner" not in launch.members


@pytest.mark.parametrize("built", [True, False])
def test_a_pinned_launch_file_keeps_its_processes_on_rclcpp(data, index, tmp_path, monkeypatch, built):
    if not built:
        for path in index.iterdir():
            path.unlink()
    monkeypatch.setenv("ENABLE_AGNOCAST", "1")
    apply_agnocast(data, ENVIRONMENT, ecu="main", pinned=["/can"])
    builder, _ = populate_builder(data["data"], ecu="main", config=ActorConfig(output_dir=tmp_path))
    specs = {spec.name: spec for spec in builder.build().specs()}
    assert specs["/can"].env["ENABLE_AGNOCAST"] == "0"
    assert specs["/can"].env["AMENT_PREFIX_PATH"] == os.environ["AMENT_PREFIX_PATH"]


def test_a_pin_names_a_launched_node(data):
    check_pinned(data, ["/planner", "/remote"])
    with pytest.raises(AgnocastError, match="/planer"):
        check_pinned(data, ["/planer"])


def test_a_workspace_built_without_agnocast_runs_as_designed_with_the_switch_off(data, index):
    for path in index.iterdir():
        path.write_text(path.read_text().replace(";1", ";0"))
    expected = json.loads(json.dumps(data))
    for node in launched_nodes(expected["data"], "main"):
        if node["launcher"]["launch_state"] in ("single_node", "node_container"):
            node["launcher"]["environment"] = OFF
    assert apply_agnocast(data, ENVIRONMENT, ecu="main").members == []
    assert data == expected


def test_builder_and_graph_see_the_launched_form(data, tmp_path, monkeypatch):
    monkeypatch.setenv("LD_PRELOAD", "")
    apply_agnocast(data, ENVIRONMENT, ecu="main")
    builder, _ = populate_builder(data["data"], ecu="main", config=ActorConfig(output_dir=tmp_path))
    assert "/gate" in builder.names() and "/gates" not in builder.names()
    graph = NodeGraph.from_system_structure(data, ecu="main")
    assert graph.nodes["/gate"].process_key == "/gate"
    assert graph.nodes["/plain"].process_key == "/mixed"
    specs = {spec.name: spec for spec in builder.build().specs()}
    assert specs["/gate"].env["LD_PRELOAD"] == ON["LD_PRELOAD"]
    assert specs["/gate"].env["AMENT_PREFIX_PATH"] == os.environ["AMENT_PREFIX_PATH"]
    assert specs["/can"].env is None


def test_a_recorded_launch_gives_the_graph_it_ran_with(data):
    exported = json.loads(json.dumps(data))
    moved = apply_agnocast(data, ENVIRONMENT, ecu="main").as_dict()["moved"]
    apply_moved(exported, moved)
    launched, recorded = (NodeGraph.from_system_structure(d, ecu="main").nodes for d in (data, exported))
    assert recorded == launched
    assert "/gates" not in recorded and "/mixed" in recorded


def test_switch_follows_the_environment_unless_the_launch_says_otherwise():
    assert set_switch({"ENABLE_AGNOCAST": "1"}, None)
    assert not set_switch({}, None)
    environment = {"ENABLE_AGNOCAST": "1", "LD_PRELOAD": f"/lib/a.so:{HEAPHOOK}:/lib/b.so"}
    assert not set_switch(environment, False)
    assert environment == {"ENABLE_AGNOCAST": "0", "LD_PRELOAD": "/lib/a.so:/lib/b.so"}
    assert set_switch(environment, True) and environment["ENABLE_AGNOCAST"] == "1"


@pytest.fixture
def heaphook(tmp_path):
    """A heaphook file the user's configuration names."""
    path = tmp_path / "libagnocast_heaphook.so"
    config = tmp_path / "user_home" / "config" / "agnocast.yaml"
    config.parent.mkdir(parents=True)
    config.write_text(yaml.safe_dump({"heaphook": str(path)}))
    return path


def test_preflight_needs_the_heaphook(heaphook):
    with pytest.raises(AgnocastError, match="does not exist"):
        preflight(ENVIRONMENT)


def test_preflight_reports_what_agnocast_says(heaphook, monkeypatch):
    heaphook.touch()
    seen = {}

    def run(argv, *, env, **_):
        seen.update(env)
        return subprocess.CompletedProcess(argv, 1, "", "[Agnocast]: Failed to open /dev/agnocast\n")

    monkeypatch.setattr(agnocast.subprocess, "run", run)
    with pytest.raises(AgnocastError, match="Failed to open /dev/agnocast"):
        preflight(ENVIRONMENT)
    assert seen["LD_PRELOAD"].split(":")[0] == str(heaphook)
    assert seen["AGNOCAST_BRIDGE_MODE"] == "off"


def test_a_failed_preflight_ends_the_launch(data, heaphook, tmp_path, monkeypatch):
    for name in ("ENABLE_AGNOCAST", "LD_PRELOAD"):
        monkeypatch.setenv(name, "")
    path = tmp_path / "Runtime.json"
    path.write_text(json.dumps(data))
    assert launch_from_json(str(path), ecu="main", output_dir=tmp_path / "log", agnocast=True) == 2
    assert not (tmp_path / "log" / "run.json").exists()


def test_configuration_errors_name_the_key(heaphook):
    config = heaphook.parent / "user_home" / "config" / "agnocast.yaml"
    config.write_text("containers: {component_container: other}\n")
    with pytest.raises(AgnocastError, match="<package>/<executable>"):
        agnocast_config()
