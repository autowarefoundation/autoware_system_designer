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

"""The Compose project derived from an exported E/E architecture, over records given in place of an export."""

from __future__ import annotations

import copy
import os

import pytest
import run


def _environment(device: str, port, units, **extra) -> dict:
    return {
        "id": f"{device}/host",
        "device": device,
        "name": "host",
        "kind": "host",
        "network": "host",
        "network_namespace": device,
        "address": extra.pop("address", None),
        "shared_memory": False,
        "daemon_port": port,
        "provides": [],
        "compute_units": units,
        **extra,
    }


def _device(name: str, address: str) -> dict:
    attachments = [{"network": "vehicle", "address": address}]
    return {
        "id": name,
        "interfaces": [{"name": "eth0", "attachments": attachments}],
        "environments": [f"{name}/host"],
    }


RECORD = {
    "name": "Pair",
    "main_environment": "ecu_a/host",
    "networks": [{"name": "vehicle", "subnet": "172.30.87.0/24", "carries": ["daemon", "dds"]}],
    "environments": [
        _environment("ecu_a", 8781, ["main_ecu"], address="172.30.87.11"),
        _environment("ecu_b", 8782, ["sub_ecu"], address="172.30.87.12"),
    ],
    "wiring": {"devices": [_device("ecu_a", "172.30.87.11"), _device("ecu_b", "172.30.87.12")], "connections": []},
}


def _record(**changes) -> dict:
    return {**copy.deepcopy(RECORD), **changes}


def test_each_device_is_a_service_on_the_network_of_its_address():
    architecture = run.Architecture("Pair", _record())
    config = architecture.compose_config()
    assert sorted(config["services"]) == ["ecu_a-host", "ecu_b-host"]
    assert config["services"]["ecu_b-host"]["networks"] == {"vehicle": {"ipv4_address": "172.30.87.12"}}
    assert config["networks"] == {"vehicle": {"ipam": {"config": [{"subnet": "172.30.87.0/24"}]}}}
    assert architecture.url == "http://127.0.0.1:8781/"
    assert [(unit.name, unit.service, unit.main) for unit in architecture.units] == [
        ("main_ecu", "ecu_a-host", True),
        ("sub_ecu", "ecu_b-host", False),
    ]


def test_network_of_the_units_without_a_subnet_is_rejected():
    architecture = run.Architecture("Pair", _record(networks=[{"name": "vehicle", "carries": ["daemon"]}]))
    with pytest.raises(run.ArchitectureError, match="has no subnet"):
        architecture.compose_config()


def test_lone_environment_without_a_daemon_port_takes_the_default():
    record = _record(main_environment=None)
    record["environments"] = [_environment("ecu_a", None, ["main_ecu", "sub_ecu"], kind="container")]
    record["wiring"]["devices"] = record["wiring"]["devices"][:1]
    architecture = run.Architecture("Pair", record)
    assert architecture.url == f"http://127.0.0.1:{run.DEFAULT_DAEMON_PORT}/"
    (service,) = architecture.compose_config()["services"].values()
    assert f":{run.DEFAULT_DAEMON_PORT}/" in service["healthcheck"]["test"][1]


def test_host_device_other_than_the_main_environments_is_rejected(monkeypatch):
    monkeypatch.setattr(run, "HOST_DEVICE", "ecu_b")
    with pytest.raises(run.ArchitectureError, match="ASD_HOST_DEVICE"):
        run.Architecture("Pair", _record())
    monkeypatch.setattr(run, "HOST_DEVICE", "ecu_a")
    assert run.Architecture("Pair", _record()).host_device == "ecu_a"


def test_export_older_than_a_description_is_stale(tmp_path, monkeypatch):
    design = tmp_path / "design"
    (design / "ee_architecture").mkdir(parents=True)
    (design / "device").mkdir()
    monkeypatch.setattr(run, "ARCHITECTURE_DIR", design / "ee_architecture")
    monkeypatch.setattr(run, "STATE_DIR", tmp_path / "state")
    assert run._stale("Pair")
    export = run._export_file("Pair")
    export.parent.mkdir(parents=True)
    export.write_text("{}")
    assert not run._stale("Pair")
    device = design / "device" / "Board.device.yaml"
    device.write_text("")
    newer = export.stat().st_mtime + 10
    os.utime(device, (newer, newer))
    assert run._stale("Pair")
