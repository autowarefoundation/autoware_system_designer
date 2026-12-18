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

"""Network listener of the serve daemon: monitoring for every client, launching on the loopback listener only."""

import http.client
import json

import pytest

from autoware_system_designer_studio import cli
from autoware_system_designer_studio.serve import events, server
from autoware_system_designer_studio.serve.http import CLIENT_HEADER

from .test_serve import PKG, SYSTEM, UNITS, _install_tree, _Running
from .test_serve_launch import _fake_launcher, _greeted, _launch_env, _start, _wait_session, run_dir  # noqa: F401

# A second loopback address stands in for an interface of the device.
ADDRESS = "127.0.0.2"


class _Monitor:
    """Requests to the network listener of a running daemon."""

    def __init__(self, running):
        self.address, self.port = running.daemon.listen_addresses[0]

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection(self.address, self.port, timeout=5)
        conn.request(method, path, body=body, headers=dict(headers or {}))
        response = conn.getresponse()
        payload = response.read()
        conn.close()
        return response.status, payload

    def json(self, path):
        status, payload = self.request("GET", path)
        return status, json.loads(payload)

    def rpc(self, method, params=None, headers=None):
        base = {"Content-Type": "application/json", CLIENT_HEADER: "test"}
        body = json.dumps({"id": 1, "method": method, "params": params or {}})
        status, payload = self.request("POST", "/api/rpc", body, {**base, **(headers or {})})
        return status, json.loads(payload)


@pytest.fixture
def monitored(tmp_path, run_dir):  # noqa: F811
    install = _install_tree(tmp_path, compute_units=UNITS)
    running = _Running(
        install,
        served_units=["main_ecu"],
        launch_env=_launch_env(_fake_launcher(tmp_path)),
        listen=[(ADDRESS, 0)],
        heartbeat_s=60,
    )
    yield running, _Monitor(running)
    running.close()


def test_a_network_listener_serves_the_pages_and_names_its_access(monitored):
    running, monitor = monitored
    status, page = monitor.request("GET", "/")
    assert status == 200 and b"<html" in page.lower()
    status, body = monitor.json("/api/health")
    health = body["result"]
    assert status == 200 and health["access"] == "monitor"
    assert set(health["methods"]) <= server.MONITOR_METHODS and "launch.status" in health["methods"]
    assert health["listeners"] == [f"{ADDRESS}:{monitor.port}"]
    assert health["user"] is None
    _, local = running.json("GET", "/api/health")
    assert local["result"]["access"] == "control" and "launch.start" in local["result"]["methods"]


@pytest.mark.parametrize(
    "method",
    ["launch.start", "launch.shutdown", "launch.stop", "build.start", "settings.set", "fs.list", "rviz.start"],
)
def test_a_network_listener_refuses_what_changes_the_daemon(monitored, method):
    _, monitor = monitored
    status, body = monitor.rpc(method, {"system": f"{PKG}:{SYSTEM}", "compute_unit": "main_ecu"})
    assert status == 403 and body["error"]["code"] == "forbidden"


def test_a_network_listener_follows_a_launch_it_cannot_stop(monitored):
    running, monitor = monitored
    status, body = _start(running)
    assert status == 200, body
    _wait_session(running, _greeted, "connection")
    status, body = monitor.json("/api/launch")
    assert status == 200 and body["result"]["sessions"][0]["state"] == "running"
    status, body = monitor.rpc("launch.follow", {"compute_unit": "main_ecu", "path": "/demo/talker"})
    assert status == 200 and body["result"]["path"] == "/demo/talker" and "hello 1" in body["result"]["out"]
    status, body = monitor.rpc("launch.shutdown", {"compute_unit": "main_ecu"})
    assert status == 403
    assert _wait_session(running, _greeted)["state"] == "running"


def test_a_network_listener_is_named_by_its_own_address_only(monitored):
    running, monitor = monitored
    status, _ = monitor.request("GET", "/api/health", headers={"Host": f"127.0.0.1:{monitor.port}"})
    assert status == 403
    status, _ = monitor.request("GET", "/api/health", headers={"Host": "rebound.example"})
    assert status == 403
    status, body = monitor.rpc("health", headers={"Origin": f"http://127.0.0.1:{running.port}"})
    assert status == 403
    status, body = monitor.rpc("health", headers={"Origin": f"http://{ADDRESS}:{monitor.port}"})
    assert status == 200


def test_an_unknown_method_stays_unknown_on_a_network_listener(monitored):
    _, monitor = monitored
    status, body = monitor.rpc("no.such")
    assert status == 404 and body["error"]["code"] == "unknown_method"


def test_listen_takes_an_address_of_one_interface():
    args = cli._parse_args(["serve", "--listen", "192.0.2.11", "--listen", "[2001:db8::11]:8790"])
    assert args.listen == [("192.0.2.11", None), ("2001:db8::11", 8790)]
    assert cli._parse_args(["serve", "--listen", "192.0.2.11:8790"]).listen[0][1] == 8790
    for refused in ("0.0.0.0", "::", "main-ecu", "192.0.2.11:port", "192.0.2.11:70000"):
        with pytest.raises(SystemExit):
            cli._parse_args(["serve", "--listen", refused])


def test_a_network_listener_without_its_address_is_tried_again_and_the_daemon_serves(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "LISTEN_RETRY_S", 0.05)
    # An address of the documentation range, which no interface of the device holds.
    running = _Running(_install_tree(tmp_path, compute_units=UNITS), listen=[("192.0.2.1", 0)], heartbeat_s=60)
    try:
        status, body = running.json("GET", "/api/health")
        assert status == 200 and body["result"]["listeners"] == []
    finally:
        running.close()


def test_event_streams_of_one_listener_leave_room_for_the_others():
    hub = events.EventHub(max_subscribers=2, heartbeat_s=60.0)
    taken = [hub.subscribe(server.LISTENER_NETWORK) for _ in range(2)]
    assert all(taken) and hub.subscribe(server.LISTENER_NETWORK) is None
    assert hub.subscribe(server.LISTENER_LOOPBACK) is not None
    assert hub.subscribe(server.LISTENER_PEER) is not None
    hub.unsubscribe(taken[0])
    assert hub.subscribe(server.LISTENER_NETWORK) is not None
