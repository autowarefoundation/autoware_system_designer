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


"""E/E architecture: checks of the description against a system, variants, and its export."""

import logging
from contextlib import contextmanager
from pathlib import Path
from typing import List

import pytest
from pipeline_harness import FIXTURES_DIR, run_pipeline, stage_case

from autoware_system_designer.artifacts import load_build_artifacts
from autoware_system_designer.builder.ee_architecture import (
    cross_unit_pairs,
    parse_bitrate,
    peripheral_arguments,
    resolve_ee_architecture,
    system_units,
    topic_flows,
)
from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.parser.data_parser import ConfigParser
from autoware_system_designer.registry.config_registry import ConfigRegistry

SYSTEM = FIXTURES_DIR / "compute_units" / "units_pkg" / "Multi.system.yaml"

HEAD = """\
autoware_system_design_format: 0.5.0

name: Bench.ee_architecture
"""

TWO_DEVICES = HEAD + """
networks:
  - name: control
    subnet: 10.0.1.0/24
  - name: data
    subnet: 10.0.2.0/24

devices:
  - name: ecu_a
    interfaces:
      - {name: eth0, network: control, address: 10.0.1.1}
    environments:
      - {name: host, daemon_port: 8781}
  - name: ecu_b
    interfaces:
      - {name: eth0, network: data, address: 10.0.2.2}
      - {name: eth1, network: control, address: 10.0.1.2}
    environments:
      - {name: host, daemon_port: 8782}

main_environment: ecu_a/host

bindings:
  - {compute_unit: main_ecu, environment: ecu_a/host}
  - {compute_unit: sub_ecu, environment: ecu_b/host}
"""

ONE_DEVICE = HEAD + """
devices:
  - name: ecu
    environments:
      - {name: main, kind: container, shared_memory: %(main)s, daemon_port: 8781}
      - {name: sub, kind: container, shared_memory: %(sub)s, daemon_port: 8782}

main_environment: ecu/main

bindings:
  - {compute_unit: main_ecu, environment: ecu/main}
  - {compute_unit: sub_ecu, environment: ecu/sub}
"""


def _system():
    return ConfigParser().parse_entity_file(str(SYSTEM))


def _architecture(tmp_path: Path, text: str, name: str = "Bench"):
    path = tmp_path / f"{name}.ee_architecture.yaml"
    path.write_text(text)
    return ConfigParser().parse_entity_file(str(path))


def _resolve(tmp_path: Path, text: str) -> dict:
    return resolve_ee_architecture(_architecture(tmp_path, text), _system())


def _rejected(tmp_path: Path, text: str) -> str:
    with pytest.raises(ValidationError) as excinfo:
        _resolve(tmp_path, text)
    return str(excinfo.value)


def test_environments_carry_units_namespace_and_reach_address(tmp_path):
    record = _resolve(tmp_path, TWO_DEVICES)
    assert record["name"] == "Bench"
    assert record["main_environment"] == "ecu_a/host"
    environments = {environment["id"]: environment for environment in record["environments"]}
    assert environments["ecu_a/host"]["compute_units"] == ["main_ecu"]
    assert environments["ecu_b/host"]["compute_units"] == ["sub_ecu"]
    assert environments["ecu_b/host"]["network_namespace"] == "ecu_b"
    # The address on the network the main environment's device is on, not the first interface's.
    assert environments["ecu_b/host"]["address"] == "10.0.1.2"
    assert environments["ecu_b/host"]["kind"] == "host"
    assert environments["ecu_b/host"]["shared_memory"] is False


def test_environment_with_its_own_network_is_its_own_namespace(tmp_path):
    text = TWO_DEVICES.replace(
        "      - {name: host, daemon_port: 8782}",
        "      - {name: host, daemon_port: 8782}\n"
        "      - {name: box, kind: container, network: own, address: 10.0.1.3, daemon_port: 8783}",
    ).replace("environment: ecu_b/host", "environment: ecu_b/box")
    environments = {environment["id"]: environment for environment in _resolve(tmp_path, text)["environments"]}
    assert environments["ecu_b/box"]["network_namespace"] == "ecu_b/box"
    assert environments["ecu_b/box"]["address"] == "10.0.1.3"
    assert environments["ecu_b/box"]["compute_units"] == ["sub_ecu"]
    assert environments["ecu_b/host"]["compute_units"] == []


@pytest.mark.parametrize(
    "old, new, expected",
    [
        ("  - {compute_unit: sub_ecu, environment: ecu_b/host}\n", "", "['sub_ecu']"),
        ("compute_unit: sub_ecu", "compute_unit: remote_ecu", "offboard"),
        ("compute_unit: sub_ecu", "compute_unit: ghost_ecu", "no compute unit"),
        ("compute_unit: sub_ecu", "compute_unit: main_ecu", "bound more than once"),
        ("environment: ecu_b/host", "environment: ecu_b/guest", "undeclared environment"),
        ("main_environment: ecu_a/host\n", "", "main_environment"),
        ("main_environment: ecu_a/host", "main_environment: ecu_c/host", "not declared"),
        ("daemon_port: 8782", "kind: host", "daemon_port"),
        ("daemon_port: 8782", "daemon_port: 8781", "more than one environment"),
        ("network: data", "network: backbone", "undeclared network"),
        ("address: 10.0.2.2", "address: 10.0.3.2", "outside"),
        ("address: 10.0.1.2", "address: 10.0.1.1", "more than once"),
        ("{name: host, daemon_port: 8782}", "{name: host, network: own, daemon_port: 8782}", "needs an address"),
        ("{name: host, daemon_port: 8782}", "{name: host, address: 10.0.1.9, daemon_port: 8782}", "takes no address"),
        ("  - name: ecu_b\n", "  - name: ecu_a\n", "duplicate device"),
        ("  - name: ecu_b\n", "  - name: ecu_b\n    role: swich\n", "device 'ecu_b' has unknown role 'swich'"),
        ("daemon_port: 8782", "daemon_port: '8782'", "invalid daemon_port"),
        ("daemon_port: 8782", "daemon_port: 8782.5", "invalid daemon_port"),
        ("{name: host, daemon_port: 8782}", "{name: host, network: bridge, daemon_port: 8782}", "invalid network"),
    ],
)
def test_rejected_descriptions(tmp_path, old, new, expected):
    assert old in TWO_DEVICES
    assert expected in _rejected(tmp_path, TWO_DEVICES.replace(old, new))


def test_an_address_may_repeat_on_another_network(tmp_path):
    text = TWO_DEVICES.replace("subnet: 10.0.2.0/24", "subnet: 10.0.1.0/24").replace(
        "address: 10.0.2.2", "address: 10.0.1.1"
    )
    devices = {device["id"]: device for device in _resolve(tmp_path, text)["wiring"]["devices"]}
    assert devices["ecu_b"]["interfaces"][0]["attachments"] == [{"network": "data", "address": "10.0.1.1"}]

    own = ", network: own, address: 10.0.1.1, daemon_port: 8782}"
    assert "more than once" in _rejected(tmp_path, TWO_DEVICES.replace(", daemon_port: 8782}", own))


def test_fields_outside_the_resolver_pass_unchecked(tmp_path):
    text = TWO_DEVICES.replace(
        "      - {name: host, daemon_port: 8782}", "      - {name: host, daemon_port: 8782, cpus: 8}"
    )
    assert "cpus: 8" in text
    assert _resolve(tmp_path, text + "notes: draft\n")["name"] == "Bench"


def test_remote_environment_needs_an_address(tmp_path):
    text = TWO_DEVICES.replace(", address: 10.0.2.2", "").replace(", address: 10.0.1.2", "")
    assert "no address" in _rejected(tmp_path, text)


def test_one_environment_needs_no_daemon_port_or_main(tmp_path):
    text = HEAD + """
devices:
  - name: pc
    environments:
      - name: host

bindings:
  - {compute_unit: main_ecu, environment: pc/host}
  - {compute_unit: sub_ecu, environment: pc/host}
"""
    record = _resolve(tmp_path, text)
    assert record["main_environment"] is None
    assert record["environments"][0]["compute_units"] == ["main_ecu", "sub_ecu"]


def _shared_memory_warnings(tmp_path: Path, text: str) -> list:
    """Shared memory warnings of a resolution, read off the module's logger."""
    records = []
    handler = logging.Handler(logging.WARNING)
    handler.emit = records.append
    logger = logging.getLogger("autoware_system_designer.builder.ee_architecture")
    logger.addHandler(handler)
    try:
        _resolve(tmp_path, text)
    finally:
        logger.removeHandler(handler)
    return [record.getMessage() for record in records if "shared memory" in record.getMessage()]


def test_connections_cross_onboard_and_offboard_units():
    assert cross_unit_pairs(_system()) == {("main_ecu", "sub_ecu"), ("main_ecu", "remote_ecu")}


@pytest.mark.parametrize(
    "main, sub, warned", [("true", "true", False), ("true", "false", True), ("false", "false", True)]
)
def test_connection_within_a_device_without_shared_memory_warns(tmp_path, main, sub, warned):
    messages = _shared_memory_warnings(tmp_path, ONE_DEVICE % {"main": main, "sub": sub})
    assert bool(messages) == warned
    if warned:
        assert "'main_ecu' (ecu/main)" in messages[0] and "'sub_ecu' (ecu/sub)" in messages[0]


def test_connection_between_devices_does_not_warn(tmp_path):
    assert _shared_memory_warnings(tmp_path, TWO_DEVICES) == []


VARIANT = """\
autoware_system_design_format: 0.5.0

name: Bench_lite.ee_architecture

base: Bench.ee_architecture

remove:
  devices:
    - name: ecu_b

override:
  devices:
    - name: ecu_a
      interfaces:
        - {name: mgbe0, network: control, address: 10.0.1.1}
      environments:
        - {name: host, daemon_port: 8781}
        - {name: box, kind: container, daemon_port: 8782}
  bindings:
    - {compute_unit: sub_ecu, environment: ecu_a/box}
"""


def test_variant_replaces_devices_and_bindings_by_name(tmp_path):
    base = tmp_path / "Bench.ee_architecture.yaml"
    base.write_text(TWO_DEVICES)
    variant = tmp_path / "Bench_lite.ee_architecture.yaml"
    variant.write_text(VARIANT)
    registry = ConfigRegistry([str(base), str(variant)])

    architecture = registry.get_ee_architecture("Bench_lite.ee_architecture")
    assert [device["name"] for device in architecture.devices] == ["ecu_a"]
    assert architecture.main_environment == "ecu_a/host"
    record = resolve_ee_architecture(architecture, _system())
    assert record["name"] == "Bench_lite"
    assert {e["id"]: e["compute_units"] for e in record["environments"]} == {
        "ecu_a/host": ["main_ecu"],
        "ecu_a/box": ["sub_ecu"],
    }
    # The base is left as written.
    assert [device["name"] for device in registry.get_ee_architecture("Bench").devices] == ["ecu_a", "ecu_b"]


def test_variant_keeps_fields_under_override(tmp_path):
    text = VARIANT.replace("override:\n  devices:", "devices:").replace("\n  bindings:", "\noverride:\n  bindings:")
    path = tmp_path / "Bench_lite.ee_architecture.yaml"
    path.write_text(text)
    with pytest.raises(ValidationError) as excinfo:
        ConfigParser().parse_entity_file(str(path))
    assert "must be under 'override'" in str(excinfo.value) or "Schema validation failed" in str(excinfo.value)


def _stage_with_deployment(tmp_path: Path, architectures: str) -> Path:
    workspace = stage_case("compute_units", tmp_path)
    package = workspace / "units_pkg"
    (package / "Bench.ee_architecture.yaml").write_text(TWO_DEVICES)
    (package / "multi.deployments.yaml").write_text(
        "autoware_system_design_format: 0.5.0\n\nbase: Multi.system\n\n"
        f"ee_architectures: {architectures}\n\ndeploy_list:\n  - name: bench\n"
    )
    return workspace


def test_export_carries_the_architectures_of_the_deployment(tmp_path):
    workspace = _stage_with_deployment(tmp_path, "[Bench.ee_architecture]")
    run = run_pipeline(workspace, "units_pkg/multi.deployments.yaml", tmp_path)

    artifacts = load_build_artifacts(str(run.out_root), run.system_name)
    assert [record["name"] for record in artifacts.ee_architectures] == ["Bench"]
    assert [e["compute_units"] for e in artifacts.ee_architectures[0]["environments"]] == [["main_ecu"], ["sub_ecu"]]


def test_system_only_target_exports_no_architecture(tmp_path):
    workspace = _stage_with_deployment(tmp_path, "[Bench.ee_architecture]")
    run = run_pipeline(workspace, "units_pkg/Multi.system.yaml", tmp_path)
    assert load_build_artifacts(str(run.out_root), run.system_name).ee_architectures == []


@contextmanager
def _warnings():
    """Messages warned by the designer while the block runs."""
    records: List[logging.LogRecord] = []
    handler = logging.Handler(logging.WARNING)
    handler.emit = records.append
    # Module loggers do not propagate under ROS launch logging; each one gets the handler.
    names = ("deploy", "registry.config_registry", "builder.ee_architecture", "builder.instances.instance_tree")
    loggers = [logging.getLogger(f"autoware_system_designer.{name}") for name in names]
    for logger in loggers:
        logger.addHandler(handler)
    messages: List[str] = []
    try:
        yield messages
    finally:
        for logger in loggers:
            logger.removeHandler(handler)
        messages.extend(record.getMessage() for record in records)


def test_architecture_failing_to_resolve_warns_and_is_left_out(tmp_path):
    workspace = _stage_with_deployment(tmp_path, "[Ghost.ee_architecture, Bench.ee_architecture]")
    with _warnings() as messages:
        run = run_pipeline(workspace, "units_pkg/multi.deployments.yaml", tmp_path)
    assert any("E/E architecture 'Ghost' is left out of the build" in message for message in messages)
    artifacts = load_build_artifacts(str(run.out_root), run.system_name)
    assert [record["name"] for record in artifacts.ee_architectures] == ["Bench"]


def test_architectures_are_looked_up_in_the_package_of_the_deployments_table_only(tmp_path):
    workspace = _stage_with_deployment(tmp_path, "[Bench.ee_architecture, Remote.ee_architecture]")
    other = workspace / "other_pkg"
    other.mkdir()
    (other / "Remote.ee_architecture.yaml").write_text(TWO_DEVICES.replace("name: Bench", "name: Remote"))
    with _warnings() as messages:
        run = run_pipeline(workspace, "units_pkg/multi.deployments.yaml", tmp_path)
    assert any("E/E architecture 'Remote' is left out of the build" in message for message in messages)
    assert [r["name"] for r in load_build_artifacts(str(run.out_root), run.system_name).ee_architectures] == ["Bench"]


def test_broken_architecture_file_warns_and_is_skipped(tmp_path):
    workspace = _stage_with_deployment(tmp_path, "[Bench.ee_architecture]")
    (workspace / "units_pkg" / "Broken.ee_architecture.yaml").write_text("name: [unclosed\n")
    with _warnings() as messages:
        run = run_pipeline(workspace, "units_pkg/multi.deployments.yaml", tmp_path)
    assert any("Skipping E/E design file" in message for message in messages)
    assert [r["name"] for r in load_build_artifacts(str(run.out_root), run.system_name).ee_architectures] == ["Bench"]


def _system_requiring(tmp_path: Path, unit: str, capability: str):
    text = SYSTEM.read_text().replace(f"  - name: {unit}\n", f"  - name: {unit}\n    requires: [{capability}]\n", 1)
    assert capability in text
    path = tmp_path / SYSTEM.name
    path.write_text(text)
    return ConfigParser().parse_entity_file(str(path))


def test_binding_needs_an_environment_providing_what_the_unit_requires(tmp_path):
    system = _system_requiring(tmp_path, "sub_ecu", "gpu")
    with pytest.raises(ValidationError) as excinfo:
        resolve_ee_architecture(_architecture(tmp_path, TWO_DEVICES), system)
    assert "binds 'sub_ecu' to environment 'ecu_b/host', which does not provide ['gpu']" in str(excinfo.value)

    provided = TWO_DEVICES.replace(
        "{name: host, daemon_port: 8782}", "{name: host, daemon_port: 8782, provides: [gpu]}"
    )
    record = resolve_ee_architecture(_architecture(tmp_path, provided), system)
    assert {environment["id"]: environment["provides"] for environment in record["environments"]} == {
        "ecu_a/host": [],
        "ecu_b/host": ["gpu"],
    }


DEVICE_HEAD = "autoware_system_design_format: 0.5.0\n\nname: %s.device\n"

SWITCH_DEVICE = DEVICE_HEAD % "Switch" + """
role: switch
interfaces:
  - {name: p0, bitrate: 10G}
  - {name: p1, bitrate: 10G}
  - {name: p2, bitrate: 10G}
"""

BOARD_DEVICE = DEVICE_HEAD % "Board" + """
role: ecu
hardware: x86_64
interfaces:
  - {name: eth0, bitrate: 1G}
  - {name: can0, type: can}
environments:
  - {name: host, provides: [gpu]}
parts:
  - {name: switch, device: Switch.device}
connections:
  - link: [eth0, switch.p0]
"""

WIRED = HEAD + """
networks:
  - {name: control, subnet: 10.0.1.0/24, carries: [daemon]}
  - {name: sensor, subnet: 10.0.3.0/24}

devices:
  - name: ecu_a
    device: Board.device
    interfaces:
      - name: eth0
        networks:
          - {network: sensor, address: 10.0.3.1}
          - {network: control, address: 10.0.1.1}
    environments:
      - {name: host, daemon_port: 8781}
  - name: ecu_b
    interfaces:
      - {name: eth0, network: sensor, address: 10.0.3.2}
      - {name: eth1, network: control, address: 10.0.1.2}
      - {name: can0, type: can}
    environments:
      - {name: host, daemon_port: 8782}
  - name: lidar
    role: sensor
    interfaces:
      - {name: eth, network: sensor, address: 10.0.3.9}
  - name: vcu
    role: actuator
    interfaces:
      - {name: can, type: can}

connections:
  - link: [ecu_a.switch.p1, lidar.eth]
  - link: [ecu_a.switch.p2, ecu_b.eth0]
  - name: vehicle_can
    bus: [ecu_a.can0, ecu_b.can0, vcu.can]
    bitrate: 500k

time_sync:
  - name: ecus
    profile: ptpv2
    reference: ntp
    grandmaster: ecu_a.eth0
    members: [ecu_b.eth0, lidar.eth]

main_environment: ecu_a/host

bindings:
  - {compute_unit: main_ecu, environment: ecu_a/host}
  - {compute_unit: sub_ecu, environment: ecu_b/host}
  - {peripheral: lidar_front, device: lidar}
  - {peripheral: vcu, device: vcu}
"""

PERIPHERALS = """
peripherals:
  - {name: lidar_front, component: talker}
  - {name: vcu, component: listener}
"""


def _device_lookup(tmp_path: Path):
    devices = {}
    for name, text in (("Switch", SWITCH_DEVICE), ("Board", BOARD_DEVICE)):
        path = tmp_path / f"{name}.device.yaml"
        path.write_text(text)
        devices[f"{name}.device"] = ConfigParser().parse_entity_file(str(path))

    def lookup(name: str):
        if name not in devices:
            raise ValidationError(f"Device '{name}' not found")
        return devices[name]

    return lookup


def _system_with_peripherals(tmp_path: Path, peripherals: str = PERIPHERALS):
    path = tmp_path / SYSTEM.name
    path.write_text(SYSTEM.read_text().replace("\ncomponents:\n", f"{peripherals}\ncomponents:\n", 1))
    return ConfigParser().parse_entity_file(str(path))


def _resolve_wired(tmp_path: Path, text: str = WIRED, peripherals: str = PERIPHERALS) -> dict:
    system = _system_with_peripherals(tmp_path, peripherals)
    return resolve_ee_architecture(_architecture(tmp_path, text), system, _device_lookup(tmp_path))


def _wired_rejected(tmp_path: Path, text: str, peripherals: str = PERIPHERALS) -> str:
    with pytest.raises(ValidationError) as excinfo:
        _resolve_wired(tmp_path, text, peripherals)
    return str(excinfo.value)


def test_device_entity_expands_into_its_parts_and_internal_connections(tmp_path):
    wiring = _resolve_wired(tmp_path)["wiring"]
    devices = {device["id"]: device for device in wiring["devices"]}
    assert list(devices) == ["ecu_a", "ecu_a.switch", "ecu_b", "lidar", "vcu"]
    assert devices["ecu_a"]["definition"] == "Board.device"
    assert devices["ecu_a"]["hardware"] == "x86_64"
    assert devices["ecu_a"]["environments"] == ["ecu_a/host"]
    assert devices["ecu_a.switch"]["parent"] == "ecu_a"
    assert devices["ecu_a.switch"]["role"] == "switch"
    assert devices["ecu_b"]["role"] == "ecu"
    eth0 = devices["ecu_a"]["interfaces"][0]
    assert eth0["bitrate"] == 10**9
    assert eth0["attachments"] == [
        {"network": "sensor", "address": "10.0.3.1"},
        {"network": "control", "address": "10.0.1.1"},
    ]

    connections = wiring["connections"]
    assert [c["id"] for c in connections] == ["c0", "c1", "c2", "c3"]
    assert connections[0]["internal"] == "ecu_a"
    assert connections[0]["endpoints"] == [
        {"device": "ecu_a", "interface": "eth0"},
        {"device": "ecu_a.switch", "interface": "p0"},
    ]
    # The slower end of a link bounds it.
    assert connections[0]["bitrate"] == 10**9
    assert (connections[3]["kind"], connections[3]["type"], connections[3]["bitrate"]) == ("bus", "can", 500000)


def test_peripheral_is_reached_through_the_wiring_from_its_components_unit(tmp_path):
    peripherals = {p["name"]: p for p in _resolve_wired(tmp_path)["peripherals"]}
    lidar = peripherals["lidar_front"]
    assert lidar["device"] == "lidar"
    assert lidar["addresses"] == [{"interface": "eth", "network": "sensor", "address": "10.0.3.9"}]
    assert lidar["hosts"] == [
        {
            "compute_unit": "main_ecu",
            "environment": "ecu_a/host",
            "device": "ecu_a",
            "interface": "eth0",
            "peer_interface": "eth",
            "peer_address": "10.0.3.9",
            "network": "sensor",
            "address": "10.0.3.1",
            "data_rate": None,
            "path": ["c0", "c1"],
        }
    ]
    vcu = peripherals["vcu"]["hosts"][0]
    assert (vcu["compute_unit"], vcu["interface"], vcu["peer_interface"]) == ("sub_ecu", "can0", "can")
    assert (vcu["network"], vcu["address"], vcu["path"]) == (None, None, ["c3"])


def test_unwired_architecture_matches_a_peripheral_by_shared_network(tmp_path):
    text = WIRED[: WIRED.index("connections:")] + WIRED[WIRED.index("main_environment:") :]
    text = text.replace("    device: Board.device\n", "").replace(
        "      - name: eth0\n        networks:", "      - name: eth0\n        networks:"
    )
    record = _resolve_wired(
        tmp_path, text.replace("  - {peripheral: vcu, device: vcu}\n", ""), PERIPHERALS.split("  - {name: vcu")[0]
    )
    host = record["peripherals"][0]["hosts"][0]
    assert (host["interface"], host["address"], host["path"]) == ("eth0", "10.0.3.1", None)
    assert record["wiring"]["connections"] == []


def test_time_sync_members_carry_the_path_from_the_grandmaster(tmp_path):
    (domain,) = _resolve_wired(tmp_path)["time_sync"]
    assert domain["grandmaster"] == {"device": "ecu_a", "interface": "eth0"}
    assert domain["members"] == [
        {"device": "ecu_b", "interface": "eth0", "path": ["c0", "c2"]},
        {"device": "lidar", "interface": "eth", "path": ["c0", "c1"]},
    ]
    assert (domain["profile"], domain["reference"], domain["source"]) == ("ptpv2", "ntp", None)


def test_time_sync_grandmaster_on_a_switch_reaches_members_on_its_other_ports(tmp_path):
    text = WIRED.replace("grandmaster: ecu_a.eth0", "grandmaster: ecu_a.switch.p1").replace(
        "members: [ecu_b.eth0, lidar.eth]", "members: [ecu_b.eth0]"
    )
    (domain,) = _resolve_wired(tmp_path, text)["time_sync"]
    assert domain["members"] == [{"device": "ecu_b", "interface": "eth0", "path": ["c2"]}]


CHAINED = """
  - name: can_side
    source: ecus
    grandmaster: ecu_b.can0
    members: [vcu.can]
"""


def test_time_sync_domain_takes_its_time_from_a_domain_its_grandmaster_is_in(tmp_path):
    text = WIRED.replace("\nmain_environment:", CHAINED + "\nmain_environment:", 1)
    domains = {domain["name"]: domain for domain in _resolve_wired(tmp_path, text)["time_sync"]}
    assert domains["can_side"]["source"] == "ecus"
    assert domains["can_side"]["members"] == [{"device": "vcu", "interface": "can", "path": ["c3"]}]

    assert "has no member interface" in _wired_rejected(
        tmp_path, text.replace("members: [ecu_b.eth0, lidar.eth]", "members: [lidar.eth]")
    )
    assert "undeclared source domain" in _wired_rejected(tmp_path, text.replace("source: ecus", "source: ghost"))


@pytest.mark.parametrize(
    "old, new, expected",
    [
        ("  - {peripheral: vcu, device: vcu}\n", "", "peripheral(s) ['vcu']"),
        ("peripheral: vcu, device: vcu", "peripheral: horn, device: vcu", "no peripheral of system"),
        ("peripheral: vcu, device: vcu", "peripheral: vcu, device: ghost", "undeclared device 'ghost'"),
        ("peripheral: vcu, device: vcu", "peripheral: lidar_front, device: vcu", "bound more than once"),
        ("  - link: [ecu_a.switch.p1, lidar.eth]\n", "", "no connection path joins"),
        ("link: [ecu_a.switch.p1, lidar.eth]", "link: [ecu_a.switch.p1, vcu.can]", "different types"),
        ("link: [ecu_a.switch.p2, ecu_b.eth0]", "link: [ecu_a.switch.p1, ecu_b.eth0]", "connected already"),
        ("link: [ecu_a.switch.p2, ecu_b.eth0]", "link: [ecu_a.switch.p9, ecu_b.eth0]", "does not have"),
        ("link: [ecu_a.switch.p2, ecu_b.eth0]", "link: [ecu_a.switch.p2, ecu_b]", "no interface of it"),
        (
            "link: [ecu_a.switch.p2, ecu_b.eth0]",
            "link: [ecu_a.switch.p2, ghost.eth0]",
            "no interface of a declared device",
        ),
        ("    device: Board.device\n", "    device: Ghost.device\n", "Ghost.device"),
        (
            "      - {name: host, daemon_port: 8781}",
            "      - {name: guest, daemon_port: 8781}",
            "does not have ['host']",
        ),
        ("members: [ecu_b.eth0, lidar.eth]", "members: [ecu_b.eth1]", "no connection path joins grandmaster"),
        ("members: [ecu_b.eth0, lidar.eth]", "members: [ecu_a.eth0]", "as a member"),
        ("reference: ntp", "reference: ntp\n    source: ecus", "takes no reference"),
        (
            "    bus: [ecu_a.can0, ecu_b.can0, vcu.can]",
            "    buses: [ecu_a.can0, ecu_b.can0, vcu.can]",
            "neither or both",
        ),
        ("bitrate: 500k", "bitrate: 1Gbps", "invalid rate '1Gbps'"),
        ("bitrate: 500k", "bitrate: inf", "invalid rate 'inf'"),
        ("bitrate: 500k", "bitrate: -500k", "invalid rate '-500k'"),
        ("  - link: [ecu_a.switch.p1, lidar.eth]\n", "  - ecu_a.switch.p1\n", "neither or both"),
        ("{peripheral: vcu, device: vcu}", "{peripheral: vcu}", "binding of peripheral 'vcu' has no 'device'"),
        ("{name: can, type: can}", "{type: can}", "has no 'name'"),
    ],
)
def test_wiring_rules(tmp_path, old, new, expected):
    assert old in WIRED
    assert expected in _wired_rejected(tmp_path, WIRED.replace(old, new, 1))


def test_peripheral_of_an_unknown_component_is_rejected(tmp_path):
    peripherals = PERIPHERALS.replace("component: listener", "component: ghost")
    assert "no component of" in _wired_rejected(tmp_path, WIRED, peripherals)


def test_unknown_role_of_a_device_entity_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setitem(globals(), "SWITCH_DEVICE", SWITCH_DEVICE.replace("role: switch", "role: swich"))
    assert "unknown role 'swich'" in _wired_rejected(tmp_path, WIRED)


def test_any_port_of_a_switch_may_be_left_unnamed(tmp_path):
    text = WIRED.replace("  - name: vcu\n", "  - name: hub\n    role: switch\n  - name: vcu\n", 1).replace(
        "link: [ecu_a.switch.p2, ecu_b.eth0]", "link: [ecu_a.switch.p2, hub]\n  - link: [hub, ecu_b.eth0]"
    )
    record = _resolve_wired(tmp_path, text)
    assert record["wiring"]["connections"][2]["endpoints"][1] == {"device": "hub", "interface": None}
    assert record["time_sync"][0]["members"][0]["path"] == ["c0", "c2", "c3"]


def test_daemons_answer_on_the_network_that_carries_daemon_traffic(tmp_path):
    environments = {e["id"]: e for e in _resolve_wired(tmp_path)["environments"]}
    # eth0 on the sensor network comes first on both devices.
    assert environments["ecu_a/host"]["address"] == "10.0.1.1"
    assert environments["ecu_b/host"]["address"] == "10.0.1.2"

    text = WIRED.replace("      - {name: eth1, network: control, address: 10.0.1.2}\n", "")
    assert "has no address" in _wired_rejected(tmp_path, text)


def test_variant_rebinds_a_peripheral_by_its_name(tmp_path):
    packages = tmp_path / "designs"
    packages.mkdir()
    base = packages / "Bench.ee_architecture.yaml"
    base.write_text(
        WIRED.replace(
            "  - name: vcu\n",
            "  - name: spare\n    interfaces:\n      - {name: eth, network: sensor}\n  - name: vcu\n",
            1,
        )
    )
    variant = packages / "BenchSpare.ee_architecture.yaml"
    variant.write_text(
        "autoware_system_design_format: 0.5.0\n\nname: BenchSpare.ee_architecture\n\nbase: Bench.ee_architecture\n\n"
        "override:\n  connections:\n    - link: [ecu_a.switch.p1, spare.eth]\n      name: spare_link\n"
        "  bindings:\n    - {peripheral: lidar_front, device: spare}\n"
        "remove:\n  time_sync:\n    - name: ecus\n"
    )
    registry = ConfigRegistry([str(base), str(variant)])
    architecture = registry.get_ee_architecture("BenchSpare.ee_architecture")
    assert [b for b in architecture.bindings if "peripheral" in b] == [
        {"peripheral": "lidar_front", "device": "spare"},
        {"peripheral": "vcu", "device": "vcu"},
    ]
    assert architecture.time_sync == []


def test_export_resolves_device_entities_of_the_workspace(tmp_path):
    workspace = stage_case("compute_units", tmp_path)
    package = workspace / "units_pkg"
    (package / "Switch.device.yaml").write_text(SWITCH_DEVICE)
    (package / "Board.device.yaml").write_text(BOARD_DEVICE)
    (package / "Bench.ee_architecture.yaml").write_text(WIRED)
    system = package / "Multi.system.yaml"
    system.write_text(system.read_text().replace("\ncomponents:\n", f"{PERIPHERALS}\ncomponents:\n", 1))
    (package / "multi.deployments.yaml").write_text(
        "autoware_system_design_format: 0.5.0\n\nbase: Multi.system\n\n"
        "ee_architectures: [Bench.ee_architecture]\n\ndeploy_list:\n  - name: bench\n"
    )
    run = run_pipeline(workspace, "units_pkg/multi.deployments.yaml", tmp_path)

    (record,) = load_build_artifacts(str(run.out_root), run.system_name).ee_architectures
    assert [device["id"] for device in record["wiring"]["devices"]][:2] == ["ecu_a", "ecu_a.switch"]
    assert record["peripherals"][0]["hosts"][0]["path"] == ["c0", "c1"]
    assert record["time_sync"][0]["name"] == "ecus"


NODE_PERIPHERALS = """
peripherals:
  - name: lidar_front
    node: /talker
    parameters:
      - {name: sensor_ip, value: address}
      - {name: host_ip, value: host_address}
      - {name: interface, value: host_interface}
  - name: vcu
    node: /listener
    parameters:
      - {name: can_interface, value: host_interface}
"""


def test_peripheral_bound_by_node_gives_its_parameters(tmp_path):
    peripherals = {p["name"]: p for p in _resolve_wired(tmp_path, peripherals=NODE_PERIPHERALS)["peripherals"]}
    lidar = peripherals["lidar_front"]
    assert lidar["component"] == "talker"
    assert lidar["nodes"] == [{"node": "/talker", "component": "talker", "compute_units": ["main_ecu"]}]
    assert [(p["argument"], p["resolved"]) for p in lidar["parameters"]] == [
        ("lidar_front_sensor_ip", "10.0.3.9"),
        ("lidar_front_host_ip", "10.0.3.1"),
        ("lidar_front_interface", "eth0"),
    ]
    assert [(p["argument"], p["resolved"]) for p in peripherals["vcu"]["parameters"]] == [("vcu_can_interface", "can0")]


@pytest.mark.parametrize(
    "peripherals, expected",
    [
        (
            "peripherals:\n  - name: vcu\n    node: /listener\n    parameters:\n      - {name: ip, value: address}\n",
            "gives parameter 'ip' its address, which device 'vcu' has none of",
        ),
        ("peripherals:\n  - {name: vcu, node: /nowhere/driver}\n", "names node '/nowhere/driver'"),
    ],
)
def test_peripheral_parameter_rules(tmp_path, peripherals, expected):
    text = WIRED.replace("  - {peripheral: lidar_front, device: lidar}\n", "")
    assert expected in _wired_rejected(tmp_path, text, peripherals)


def _structure(nodes=("/talker", "/listener")) -> dict:
    """System structure of one mode: the talker on main_ecu publishing to the listener on sub_ecu."""
    units = {"/talker": "main_ecu", "/listener": "sub_ecu"}
    output = {
        "unique_id": "out_chatter",
        "role": "publisher",
        "port_path": "/talker/output/chatter",
        "topic": "/chatter",
        "message_type": "std_msgs/msg/String",
        "event": {"frequency_hz": 10.0},
    }
    input_ = {"unique_id": "in_chatter", "role": "subscriber", "port_path": "/listener/input/chatter"}
    ports = {"/talker": {"out_ports": [output]}, "/listener": {"in_ports": [input_]}}
    return {
        "children": [
            {"path": path, "entity_type": "node", "compute_unit": units[path], **ports.get(path, {})} for path in nodes
        ],
        "links": [{"from_port_id": "out_chatter", "to_port_id": "in_chatter"}],
    }


def test_topic_flows_take_the_unit_of_the_component_holding_the_port_among_components_sharing_a_path():
    # Two camera modules under one path on different units; each port belongs to the module declaring it.
    def module(name, unit, camera):
        return {
            "name": name,
            "path": "/sensing/camera",
            "entity_type": "module",
            "compute_unit": unit,
            "out_ports": [
                {
                    "unique_id": f"out_{camera}",
                    "role": "publisher",
                    "port_path": f"/sensing/camera/output/{camera}/image",
                    "topic": f"/sensing/camera/{camera}/image",
                }
            ],
            "children": [{"path": f"/sensing/camera/{camera}_driver", "entity_type": "node", "compute_unit": unit}],
        }

    structure = {
        "children": [
            module("camera", "perception_ecu_1", "camera0"),
            module("camera_2", "perception_ecu_2", "camera4"),
            {
                "path": "/detection",
                "entity_type": "node",
                "compute_unit": "main_ecu",
                "in_ports": [{"unique_id": "in_image", "role": "subscriber", "port_path": "/detection/input/image"}],
            },
        ],
        "links": [{"from_port_id": f"out_{camera}", "to_port_id": "in_image"} for camera in ("camera0", "camera4")],
    }
    flows = topic_flows(structure)
    assert [t["topic"] for t in flows[("perception_ecu_1", "main_ecu")]] == ["/sensing/camera/camera0/image"]
    assert [t["topic"] for t in flows[("perception_ecu_2", "main_ecu")]] == ["/sensing/camera/camera4/image"]


def test_topic_flows_name_the_publishing_nodes_behind_a_module_port():
    # The link out of a module leaves by the module's port; the node inside publishes the topic.
    driver = {
        "path": "/sensing/lidar/driver",
        "entity_type": "node",
        "compute_unit": "sub_ecu",
        "out_ports": [{"port_path": "/sensing/lidar/driver/output/points", "topic": "/sensing/lidar/points"}],
    }
    relay = {
        "path": "/relay",
        "entity_type": "node",
        "compute_unit": "main_ecu",
        "in_ports": [{"unique_id": "in_points", "role": "subscriber", "port_path": "/relay/input/points"}],
        "out_ports": [{"port_path": "/relay/output/points", "topic": "/sensing/lidar/points"}],
    }
    structure = {
        "children": [
            {
                "path": "/sensing/lidar",
                "entity_type": "module",
                "compute_unit": "sub_ecu",
                "out_ports": [
                    {
                        "unique_id": "out_points",
                        "role": "publisher",
                        "port_path": "/sensing/lidar/output/points",
                        "topic": "/sensing/lidar/points",
                    }
                ],
                "children": [driver],
            },
            relay,
        ],
        "links": [{"from_port_id": "out_points", "to_port_id": "in_points"}],
    }
    [topic] = topic_flows(structure)[("sub_ecu", "main_ecu")]
    # A publisher of the topic on the receiving unit sends nothing over the wiring.
    assert topic["publishers"] == ["/sensing/lidar/driver"]


def test_topic_flows_count_the_outputs_an_observer_input_observes():
    # An observer input carries no link; its connected output feeds it across the units.
    detector = {
        "path": "/detector",
        "entity_type": "node",
        "compute_unit": "perception_ecu",
        "out_ports": [
            {
                "unique_id": "out_objects",
                "role": "publisher",
                "port_path": "/detector/output/objects",
                "topic": "/perception/objects",
                "message_type": "std_msgs/msg/String",
                "event": {"frequency_hz": 10.0},
            }
        ],
    }
    recorder = {
        "path": "/recorder",
        "entity_type": "node",
        "compute_unit": "logging_ecu",
        "in_ports": [
            {
                "unique_id": "in_objects",
                "role": "subscriber",
                "port_path": "/recorder/input/observed.perception.objects",
                "observed": True,
                "connected_ids": ["out_objects"],
            }
        ],
    }
    structure = {"children": [detector, recorder], "links": []}
    [topic] = topic_flows(structure)[("perception_ecu", "logging_ecu")]
    assert topic["topic"] == "/perception/objects"
    assert topic["message_type"] == "std_msgs/msg/String"
    assert topic["frequency"] == 10.0
    assert topic["publishers"] == ["/detector"]


def _analysed(tmp_path: Path, lidar_rate: str) -> dict:
    text = WIRED.replace(
        "{name: eth, network: sensor, address: 10.0.3.9}",
        f"{{name: eth, network: sensor, address: 10.0.3.9, data_rate: {lidar_rate}}}",
    )
    system = _system_with_peripherals(tmp_path)
    return resolve_ee_architecture(
        _architecture(tmp_path, text), system, _device_lookup(tmp_path), {"default": _structure()}
    )


def test_analysis_has_a_flow_per_peripheral_and_unit_pair_and_the_load_per_direction(tmp_path):
    record = _analysed(tmp_path, "100M")
    analysis = record["analysis"]["default"]
    flows = {(f["source"]["name"], f["target"]["name"]): f for f in analysis["flows"]}
    assert flows[("lidar_front", "main_ecu")]["bitrate"] == 10**8
    chatter = flows[("main_ecu", "sub_ecu")]
    # Topic data rates come from measurement; the design gives only the topics and their frequency.
    assert (chatter["kind"], chatter["bitrate"], chatter["unrated"], chatter["local"]) == ("topics", None, 1, False)
    assert [(t["topic"], t["frequency"]) for t in chatter["topics"]] == [("/chatter", 10.0)]
    assert chatter["topics"][0]["publishers"] == ["/talker"]
    # Each connection of the route is a hop with the device sending on it.
    assert sorted(hop["connection"] for hop in chatter["hops"]) == sorted(chatter["routes"][0])
    assert chatter["hops"][0]["from"] == "ecu_a"
    # The vcu sends no declared rate; its flow is listed without load.
    assert flows[("vcu", "sub_ecu")]["bitrate"] is None

    names = {c["id"]: c["endpoints"] for c in record["wiring"]["connections"]}
    loads = {c["connection"]: c for c in analysis["loads"]}
    lidar_link = next(i for i, e in names.items() if {"device": "lidar", "interface": "eth"} in e)
    ecu_link = next(i for i, e in names.items() if {"device": "ecu_b", "interface": "eth0"} in e)
    assert loads[lidar_link]["load"] == 10**8
    assert loads[lidar_link]["directions"] == [{"from": "lidar", "load": 10**8}]
    assert ecu_link not in loads


GATEWAY_PERIPHERALS = """
peripherals:
  - name: lidar_front
    node: /listener
  - name: vcu
    node: [/talker, /listener]
    parameters:
      - {name: can_interface, value: host_interface}
"""


def test_peripheral_with_several_gateway_nodes_is_reached_from_each_nodes_unit(tmp_path):
    peripherals = {p["name"]: p for p in _resolve_wired(tmp_path, peripherals=GATEWAY_PERIPHERALS)["peripherals"]}
    vcu = peripherals["vcu"]
    assert [(g["node"], g["compute_units"]) for g in vcu["nodes"]] == [
        ("/talker", ["main_ecu"]),
        ("/listener", ["sub_ecu"]),
    ]
    assert [(h["compute_unit"], h["interface"]) for h in vcu["hosts"]] == [("main_ecu", "can0"), ("sub_ecu", "can0")]
    assert [(p["argument"], p["resolved"]) for p in vcu["parameters"]] == [("vcu_can_interface", "can0")]
    # The gateway node's unit, not the declared component's, reaches the device.
    assert [h["compute_unit"] for h in peripherals["lidar_front"]["hosts"]] == ["sub_ecu"]


def test_peripheral_bound_to_one_interface_is_reached_by_that_interface_only(tmp_path):
    # The vcu gets a second CAN channel on a bus of ecu_b only.
    two_channels = (
        WIRED.replace(
            "      - {name: can, type: can}\n", "      - {name: can, type: can}\n      - {name: diag, type: can}\n"
        )
        .replace(
            "      - {name: can0, type: can}\n", "      - {name: can0, type: can}\n      - {name: can1, type: can}\n"
        )
        .replace("    bitrate: 500k\n", "    bitrate: 500k\n  - name: diag_can\n    bus: [ecu_b.can1, vcu.diag]\n")
    )
    whole = {p["name"]: p for p in _resolve_wired(tmp_path, two_channels, GATEWAY_PERIPHERALS)["peripherals"]}
    assert sorted(h["peer_interface"] for h in whole["vcu"]["hosts"]) == ["can", "can", "diag"]

    text = two_channels.replace("{peripheral: vcu, device: vcu}", "{peripheral: vcu, device: vcu, interface: can}")
    vcu = {p["name"]: p for p in _resolve_wired(tmp_path, text, GATEWAY_PERIPHERALS)["peripherals"]}["vcu"]
    assert vcu["interface"] == "can"
    assert [(h["compute_unit"], h["peer_interface"]) for h in vcu["hosts"]] == [("main_ecu", "can"), ("sub_ecu", "can")]
    ghost = text.replace("interface: can}", "interface: ghost}")
    assert "interface 'ghost', which device 'vcu' does not have" in _wired_rejected(
        tmp_path, ghost, GATEWAY_PERIPHERALS
    )

    # Each route of a flow carries the rate of the interface that sends on it.
    rated = two_channels.replace("{name: can, type: can}", "{name: can, type: can, data_rate: 100k}").replace(
        "{name: diag, type: can}", "{name: diag, type: can, data_rate: 300k}"
    )
    record = resolve_ee_architecture(
        _architecture(tmp_path, rated),
        _system_with_peripherals(tmp_path, GATEWAY_PERIPHERALS),
        _device_lookup(tmp_path),
        {"default": _structure()},
    )
    analysis = record["analysis"]["default"]
    flow = next(f for f in analysis["flows"] if (f["source"]["name"], f["target"]["name"]) == ("vcu", "sub_ecu"))
    names = {c["id"]: c["name"] for c in record["wiring"]["connections"]}
    assert flow["bitrate"] == 4 * 10**5
    assert sorted(zip(([names[c] for c in route] for route in flow["routes"]), flow["route_rates"])) == [
        (["diag_can"], 3 * 10**5),
        (["vehicle_can"], 10**5),
    ]


def test_bus_carries_the_rate_of_a_device_interface_once_for_all_its_units(tmp_path):
    text = WIRED.replace("      - {name: can, type: can}\n", "      - {name: can, type: can, data_rate: 100k}\n")
    assert text != WIRED
    record = resolve_ee_architecture(
        _architecture(tmp_path, text),
        _system_with_peripherals(tmp_path, GATEWAY_PERIPHERALS),
        _device_lookup(tmp_path),
        {"default": _structure()},
    )
    analysis = record["analysis"]["default"]
    flows = [f for f in analysis["flows"] if f["source"]["name"] == "vcu"]
    assert sorted((f["target"]["name"], f["bitrate"]) for f in flows) == [("main_ecu", 10**5), ("sub_ecu", 10**5)]
    bus = next(c["id"] for c in record["wiring"]["connections"] if c["kind"] == "bus")
    load = next(entry for entry in analysis["loads"] if entry["connection"] == bus)
    assert load["load"] == 10**5
    assert sorted(load["flows"]) == sorted(f["id"] for f in flows)


def test_peripheral_naming_a_node_twice_warns(tmp_path):
    peripherals = GATEWAY_PERIPHERALS.replace("[/talker, /listener]", "[/talker, /talker]")
    with _warnings() as messages:
        _resolve_wired(tmp_path, peripherals=peripherals)
    assert any("names node '/talker' more than once" in message for message in messages)


def test_analysis_ends_peripheral_flows_at_the_gateway_nodes_of_each_mode(tmp_path):
    system = _system_with_peripherals(tmp_path, GATEWAY_PERIPHERALS)
    structures = {"default": _structure(), "talker_only": _structure(("/talker",))}
    analysis = resolve_ee_architecture(_architecture(tmp_path, WIRED), system, _device_lookup(tmp_path), structures)[
        "analysis"
    ]
    flows = {
        (f["source"]["name"], f["target"]["name"]): f["nodes"]
        for f in analysis["default"]["flows"]
        if f["kind"] == "peripheral"
    }
    assert flows == {
        ("lidar_front", "sub_ecu"): ["/listener"],
        ("vcu", "main_ecu"): ["/talker"],
        ("vcu", "sub_ecu"): ["/listener"],
    }
    assert analysis["default"]["disconnected"] == []
    only = [(f["source"]["name"], f["target"]["name"]) for f in analysis["talker_only"]["flows"]]
    assert only == [("vcu", "main_ecu")]
    assert analysis["talker_only"]["disconnected"] == ["lidar_front"]


def test_gateway_unit_off_the_peripherals_time_base_warns(tmp_path):
    text = WIRED.replace("members: [ecu_b.eth0, lidar.eth]", "members: [lidar.eth]")
    with _warnings() as messages:
        _resolve_wired(tmp_path, text, GATEWAY_PERIPHERALS)
    found = [m for m in messages if "is synchronized" in m]
    assert len(found) == 1
    assert (
        "peripheral 'lidar_front' is synchronized by ['ecus'], which device 'ecu_b' of its compute unit(s) "
        "['sub_ecu'] is not" in found[0]
    )
    with _warnings() as messages:
        _resolve_wired(tmp_path, WIRED, GATEWAY_PERIPHERALS)
    assert not [m for m in messages if "is synchronized" in m]


@pytest.mark.parametrize(
    "address, warned",
    [("10.0.1.20", ["lidar_front", "vcu"]), ("10.0.3.20", ["vcu"])],
)
def test_gateway_in_an_own_network_namespace_warns_of_interfaces_outside_it(tmp_path, address, warned):
    text = WIRED.replace(
        "      - {name: host, daemon_port: 8782}",
        f"      - {{name: host, daemon_port: 8782, network: own, address: {address}}}",
    )
    with _warnings() as messages:
        _resolve_wired(tmp_path, text, GATEWAY_PERIPHERALS)
    found = sorted(m.split("peripheral '")[1].split("'")[0] for m in messages if "own network namespace" in m)
    assert found == warned


def test_load_over_capacity_warns(tmp_path):
    records = []
    handler = logging.Handler(logging.WARNING)
    handler.emit = records.append
    logger = logging.getLogger("autoware_system_designer.builder.ee_architecture")
    logger.addHandler(handler)
    try:
        _analysed(tmp_path, "2G")
    finally:
        logger.removeHandler(handler)
    assert any("over its capacity of 1000000000 bit/s" in record.getMessage() for record in records)


def _stage_with_peripheral(tmp_path: Path, deploy_architecture: str) -> Path:
    workspace = stage_case("compute_units", tmp_path)
    package = workspace / "units_pkg"
    system = package / "Multi.system.yaml"
    system.write_text(
        system.read_text().replace(
            "\ncomponents:\n",
            "\nperipherals:\n  - name: lidar\n    node: /talker\n    parameters:\n"
            "      - {name: sensor_ip, value: address}\n\ncomponents:\n",
            1,
        )
    )
    architecture = (
        TWO_DEVICES.replace(
            "\nmain_environment:",
            "  - name: lidar\n    role: sensor\n    interfaces:\n      - {name: eth, network: control, address: 10.0.1.9}\n"
            "\nmain_environment:",
        )
        + "  - {peripheral: lidar, device: lidar}\n"
    )
    (package / "Bench.ee_architecture.yaml").write_text(architecture)
    (package / "multi.deployments.yaml").write_text(
        "autoware_system_design_format: 0.5.0\n\nbase: Multi.system\n\n"
        "ee_architectures: [Bench.ee_architecture]\n\ndeploy_list:\n"
        f"  - name: bench\n    ee_architecture: {deploy_architecture}\n  - name: spare\n"
    )
    return workspace


def test_deploy_takes_peripheral_arguments_from_its_architecture(tmp_path):
    workspace = _stage_with_peripheral(tmp_path, "Bench.ee_architecture")
    run = run_pipeline(workspace, "units_pkg/multi.deployments.yaml", tmp_path)

    artifacts = load_build_artifacts(str(run.out_root), run.system_name)
    deploys = {d["name"]: d for d in artifacts.deploy_variants}
    assert deploys["bench"]["ee_architecture"] == "Bench"
    assert deploys["bench"]["arguments"] == [{"name": "lidar_sensor_ip", "value": "10.0.1.9"}]
    assert deploys["spare"]["arguments"] == []
    talker = next(c for c in run.structure("default")["data"]["children"] if c["name"] == "talker")
    assert {"name": "sensor_ip", "value": "$(var lidar_sensor_ip)"}.items() <= next(
        p for p in talker["parameters"] if p["name"] == "sensor_ip"
    ).items()


def test_deploy_naming_an_unlisted_architecture_warns_and_binds_by_hand(tmp_path):
    workspace = _stage_with_peripheral(tmp_path, "Ghost.ee_architecture")
    with _warnings() as messages:
        run = run_pipeline(workspace, "units_pkg/multi.deployments.yaml", tmp_path)
    assert any("names E/E architecture 'Ghost'" in message for message in messages)
    bench = next(
        d for d in load_build_artifacts(str(run.out_root), run.system_name).deploy_variants if d["name"] == "bench"
    )
    assert "ee_architecture" not in bench and bench["arguments"] == []


def test_part_takes_the_description_its_instance_gives(tmp_path):
    text = WIRED.replace(
        "    device: Board.device\n",
        "    device: Board.device\n    parts:\n      - {name: switch, description: backbone switch}\n",
    )
    devices = {device["id"]: device for device in _resolve_wired(tmp_path, text)["wiring"]["devices"]}
    assert devices["ecu_a.switch"]["description"] == "backbone switch"


def test_peripheral_parameters_sharing_an_argument_are_rejected():
    peripherals = [
        {"name": "cam", "node": "/a", "parameters": [{"name": "front_address", "value": "address"}]},
        {"name": "cam_front", "node": "/b", "parameters": [{"name": "address", "value": "address"}]},
    ]
    with pytest.raises(ValidationError, match="both bound by argument 'cam_front_address'"):
        peripheral_arguments(peripherals)


def test_units_of_a_system_declaring_none_include_those_a_mode_adds(tmp_path):
    text = SYSTEM.read_text()
    start, end = text.index("compute_units:"), text.index("components:")
    text = text[:start] + text[end:]
    text += "  override:\n    components:\n      - {name: recorder, entity: Listener.node, compute_unit: logging}\n"
    path = tmp_path / SYSTEM.name
    path.write_text(text)
    units = system_units(ConfigParser().parse_entity_file(str(path)))
    assert units == {"main_ecu": "onboard", "sub_ecu": "onboard", "remote_ecu": "onboard", "logging": "onboard"}


def test_gateway_node_on_no_compute_unit_carries_no_flow(tmp_path):
    system = _system_with_peripherals(tmp_path, GATEWAY_PERIPHERALS)
    structure = _structure()
    structure["children"][0]["compute_unit"] = None
    analysis = resolve_ee_architecture(
        _architecture(tmp_path, WIRED), system, _device_lookup(tmp_path), {"default": structure}
    )["analysis"]["default"]
    assert all(flow["target"]["name"] is not None for flow in analysis["flows"])
    assert analysis["disconnected"] == []


def test_time_sync_source_of_a_later_domain_is_checked_before_any_chain_is_followed(tmp_path):
    # can_side is checked first; its chain runs through tail, whose source is undeclared.
    text = WIRED.replace("\nmain_environment:", CHAINED + "\nmain_environment:", 1).replace(
        "    reference: ntp\n", "    source: tail\n"
    )
    text = text.replace(
        "\nmain_environment:", "  - {name: tail, source: ghost, grandmaster: lidar.eth}\n\nmain_environment:"
    )
    text = text.replace("members: [ecu_b.eth0, lidar.eth]", "members: [ecu_b.eth0]")
    assert "undeclared source domain 'ghost'" in _wired_rejected(tmp_path, text)
    assert "undeclared source domain" in _wired_rejected(tmp_path, WIRED.replace("reference: ntp", "source: [ecus]"))


def test_peripheral_parameter_value_that_is_no_name_is_rejected(tmp_path):
    peripherals = NODE_PERIPHERALS.replace("value: address}", "value: [address]}")
    assert "unknown value" in _wired_rejected(tmp_path, WIRED, peripherals)


@pytest.mark.parametrize("requires, provides", [("gpu", "gpu"), ("[gpu]", "gpu"), ("gpu", "[gpu]")])
def test_one_capability_may_be_written_without_a_list(tmp_path, requires, provides):
    text = SYSTEM.read_text().replace("  - name: sub_ecu\n", f"  - name: sub_ecu\n    requires: {requires}\n", 1)
    path = tmp_path / SYSTEM.name
    path.write_text(text)
    system = ConfigParser().parse_entity_file(str(path))
    provided = TWO_DEVICES.replace(
        "{name: host, daemon_port: 8782}", f"{{name: host, daemon_port: 8782, provides: {provides}}}"
    )
    record = resolve_ee_architecture(_architecture(tmp_path, provided), system)
    assert {e["id"]: e["provides"] for e in record["environments"]}["ecu_b/host"] == ["gpu"]


def test_capabilities_that_are_no_names_are_rejected(tmp_path):
    text = TWO_DEVICES.replace("{name: host, daemon_port: 8782}", "{name: host, daemon_port: 8782, provides: {a: 1}}")
    assert "invalid 'provides'" in _rejected(tmp_path, text)
    system = _system_requiring(tmp_path, "sub_ecu", "[gpu]")
    with pytest.raises(ValidationError) as excinfo:
        resolve_ee_architecture(_architecture(tmp_path, TWO_DEVICES), system)
    assert "invalid 'requires'" in str(excinfo.value)


def test_variant_removes_and_replaces_unnamed_connections_by_their_endpoints(tmp_path):
    base = tmp_path / "Bench.ee_architecture.yaml"
    base.write_text(WIRED)
    variant = tmp_path / "BenchSlow.ee_architecture.yaml"
    variant.write_text(
        "autoware_system_design_format: 0.5.0\n\nname: BenchSlow.ee_architecture\n\nbase: Bench.ee_architecture\n\n"
        "override:\n  connections:\n    - {link: [ecu_b.eth0, ecu_a.switch.p2], bitrate: 100M}\n"
        "remove:\n  connections:\n    - {link: [lidar.eth, ecu_a.switch.p1]}\n"
    )
    architecture = ConfigRegistry([str(base), str(variant)]).get_ee_architecture("BenchSlow.ee_architecture")
    assert architecture.connections[0] == {"link": ["ecu_b.eth0", "ecu_a.switch.p2"], "bitrate": "100M"}
    assert [c.get("name") for c in architecture.connections] == [None, "vehicle_can"]


def test_variant_keeps_a_binding_that_is_no_mapping_for_the_resolver_to_reject(tmp_path):
    base = tmp_path / "Bench.ee_architecture.yaml"
    base.write_text(TWO_DEVICES)
    variant = tmp_path / "BenchOdd.ee_architecture.yaml"
    variant.write_text(
        "autoware_system_design_format: 0.5.0\n\nname: BenchOdd.ee_architecture\n\nbase: Bench.ee_architecture\n\n"
        "override:\n  bindings:\n    - sub_ecu\n"
    )
    architecture = ConfigRegistry([str(base), str(variant)]).get_ee_architecture("BenchOdd.ee_architecture")
    with pytest.raises(ValidationError) as excinfo:
        resolve_ee_architecture(architecture, _system())
    assert "binds neither or both" in str(excinfo.value)


def test_peripheral_parameters_of_a_node_on_no_bound_unit_are_rejected(tmp_path):
    peripherals = (
        "peripherals:\n  - name: vcu\n    node: /sim/monitor\n    parameters:\n"
        "      - {name: can_interface, value: host_interface}\n"
    )
    text = WIRED.replace("  - {peripheral: lidar_front, device: lidar}\n", "")
    assert "none of its compute unit(s) ['remote_ecu'] is bound" in _wired_rejected(tmp_path, text, peripherals)


def test_link_inside_a_device_entity_may_name_a_switch_part_without_a_port(tmp_path):
    lookup = _device_lookup(tmp_path)
    board = tmp_path / "unported" / "Board.device.yaml"
    board.parent.mkdir()
    board.write_text(BOARD_DEVICE.replace("  - link: [eth0, switch.p0]", "  - link: [eth0, switch]"))
    devices = {"Board.device": ConfigParser().parse_entity_file(str(board))}
    record = resolve_ee_architecture(
        _architecture(tmp_path, WIRED),
        _system_with_peripherals(tmp_path),
        lambda name: devices.get(name) or lookup(name),
    )
    (internal,) = [c for c in record["wiring"]["connections"] if c["internal"]]
    assert internal["endpoints"] == [
        {"device": "ecu_a", "interface": "eth0"},
        {"device": "ecu_a.switch", "interface": None},
    ]


def test_given_mode_configurations_resolve_as_the_modes_of_the_system(tmp_path):
    from autoware_system_designer.builder.modes import mode_configurations

    system = _system()
    architecture = _architecture(tmp_path, TWO_DEVICES)
    given = resolve_ee_architecture(architecture, system, mode_configs=mode_configurations(system))
    assert given == resolve_ee_architecture(architecture, system)
    assert cross_unit_pairs(system, mode_configurations(system)) == cross_unit_pairs(system)


def test_malformed_architecture_warns_and_is_left_out(tmp_path, monkeypatch):
    workspace = _stage_with_deployment(tmp_path, "[Bench.ee_architecture]")

    def broken(*args, **kwargs):
        raise KeyError("ghost")

    monkeypatch.setattr("autoware_system_designer.deploy.resolve_ee_architecture", broken)
    with _warnings() as messages:
        run = run_pipeline(workspace, "units_pkg/multi.deployments.yaml", tmp_path)
    assert any("'Bench' is left out of the build: malformed description (KeyError" in m for m in messages)
    assert load_build_artifacts(str(run.out_root), run.system_name).ee_architectures == []


def test_suffixed_rates_are_rounded_to_whole_bits():
    assert parse_bitrate("4.1G") == 4_100_000_000
    assert parse_bitrate("2.01k") == 2010


DESCRIBED = HEAD + """
networks:
  - {name: fast, subnet: 10.0.1.0/24, carries: [daemon]}
  - {name: slow, subnet: 10.0.2.0/24, vlan: 500, gateway: 10.0.2.254}

devices:
  - name: ecu_a
    compute: {processor: Core i9, cores: 24, memory: 128G, gpu: RTX, gpu_memory: 20G}
    interfaces:
      - {name: eth0, network: slow, address: 10.0.2.1, bitrate: 1G, priority: 0}
      - {name: eth1, network: fast, address: 10.0.1.1, bitrate: 10G, mtu: 9000, priority: 1}
    environments:
      - {name: host, daemon_port: 8781, os: Ubuntu 24.04}
  - name: ecu_b
    interfaces:
      - {name: eth0, network: slow, address: 10.0.2.2, bitrate: 1G, priority: 0}
      - {name: eth1, network: fast, address: 10.0.1.2, bitrate: 10G, mtu: 1500, priority: 1}
    environments:
      - {name: host, daemon_port: 8782}
  - {name: hub_slow, role: switch}
  - {name: hub_fast, role: switch}

connections:
  - link: [ecu_a.eth0, hub_slow]
  - link: [ecu_b.eth0, hub_slow]
  - link: [ecu_a.eth1, hub_fast]
  - link: [ecu_b.eth1, hub_fast]

main_environment: ecu_a/host

bindings:
  - {compute_unit: main_ecu, environment: ecu_a/host}
  - {compute_unit: sub_ecu, environment: ecu_b/host}
"""


def _described(tmp_path: Path, text: str = DESCRIBED) -> dict:
    return resolve_ee_architecture(_architecture(tmp_path, text), _system(), None, {"default": _structure()})


def test_devices_carry_their_computing_hardware_and_interfaces_their_frame_size(tmp_path):
    record = _described(tmp_path)
    devices = {d["id"]: d for d in record["wiring"]["devices"]}
    assert devices["ecu_a"]["compute"]["cores"] == 24
    assert devices["ecu_b"]["compute"] is None
    eth1 = next(i for i in devices["ecu_a"]["interfaces"] if i["name"] == "eth1")
    assert (eth1["mtu"], eth1["priority"]) == (9000, 1)
    environments = {e["id"]: e for e in record["environments"]}
    assert environments["ecu_a/host"]["os"] == "Ubuntu 24.04"
    # A connection passes the smallest frame of its interfaces.
    fast = [c for c in record["wiring"]["connections"] if any(e["interface"] == "eth1" for e in c["endpoints"])]
    assert sorted(c["mtu"] for c in fast) == [1500, 9000]
    assert record["networks"][1]["vlan"] == 500


def test_topic_flows_leave_by_the_preferred_interface(tmp_path):
    def route(text):
        record = _described(tmp_path, text)
        ends = {c["id"]: {e["device"] for e in c["endpoints"]} for c in record["wiring"]["connections"]}
        flow = next(f for f in record["analysis"]["default"]["flows"] if f["kind"] == "topics")
        return set().union(*(ends[c] for c in flow["routes"][0])) - {"ecu_a", "ecu_b"}

    assert route(DESCRIBED) == {"hub_fast"}
    # Without a preference the first connected interface is taken.
    assert route(DESCRIBED.replace(", priority: 0", "").replace(", priority: 1", "")) == {"hub_slow"}
    # The preferred interface of the sender reaching no interface of the receiver that carries topics.
    lone = DESCRIBED.replace("address: 10.0.1.2, bitrate: 10G, mtu: 1500, priority: 1", "address: 10.0.1.2")
    assert route(lone) == {"hub_slow"}


def test_topic_flows_have_no_route_by_interfaces_without_a_priority_on_a_device_that_sets_one(tmp_path):
    # ecu_a prefers an interface that is not wired; its other interfaces carry no topics.
    text = (
        DESCRIBED.replace(", priority: 0", "")
        .replace(", priority: 1", "")
        .replace(
            "      - {name: eth1, network: fast, address: 10.0.1.1, bitrate: 10G, mtu: 9000}\n",
            "      - {name: eth1, network: fast, address: 10.0.1.1, bitrate: 10G, mtu: 9000}\n"
            "      - {name: eth2, priority: 5}\n",
        )
    )
    assert "eth2" in text
    flow = next(f for f in _described(tmp_path, text)["analysis"]["default"]["flows"] if f["kind"] == "topics")
    assert (flow["routes"], flow["hops"], flow["local"]) == ([], [], False)


@pytest.mark.parametrize(
    "old, new, expected",
    [
        ("mtu: 9000", "mtu: big", "invalid mtu"),
        ("priority: 1}", "priority: high}", "invalid priority"),
        ("vlan: 500", "vlan: 5000", "invalid vlan"),
        ("gateway: 10.0.2.254", "gateway: 10.0.9.1", "outside"),
        ("subnet: 10.0.2.0/24, vlan: 500, gateway: 10.0.2.254", "gateway: not-an-address", "invalid address"),
        ("cores: 24", "cores: many", "invalid cores"),
        ("gpu: RTX", "graphics: RTX", "invalid compute"),
    ],
)
def test_rejected_hardware_descriptions(tmp_path, old, new, expected):
    assert DESCRIBED.count(old) >= 1
    with pytest.raises(ValidationError) as error:
        _described(tmp_path, DESCRIBED.replace(old, new, 1))
    assert expected in str(error.value)
