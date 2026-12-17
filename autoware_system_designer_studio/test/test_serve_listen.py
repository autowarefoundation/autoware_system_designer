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

"""Network listener of the serve daemon: monitoring for every client, operating for a signed-in user."""

import http.client
import json
import shutil
import ssl
import subprocess

import pytest

from autoware_system_designer_studio import cli
from autoware_system_designer_studio.serve import auth, events, server
from autoware_system_designer_studio.serve.http import CLIENT_HEADER

from .test_serve import PKG, SYSTEM, UNITS, _install_tree, _Running
from .test_serve_launch import _fake_launcher, _greeted, _launch_env, _start, _wait_session, run_dir  # noqa: F401

# A second loopback address stands in for an interface of the device.
ADDRESS = "127.0.0.2"


class _Monitor:
    """Requests to the network listener of a running daemon, keeping the session cookie it sets."""

    def __init__(self, running, certificate=None):
        self.address, self.port = running.daemon.listen_addresses[0]
        self.context = None if certificate is None else ssl.create_default_context(cafile=str(certificate))
        self.cookie = None

    def request(self, method, path, body=None, headers=None):
        if self.context is None:
            conn = http.client.HTTPConnection(self.address, self.port, timeout=5)
        else:
            conn = http.client.HTTPSConnection(self.address, self.port, timeout=5, context=self.context)
        headers = dict(headers or {})
        if self.cookie:
            headers.setdefault("Cookie", self.cookie)
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        payload = response.read()
        cookie = response.getheader("Set-Cookie")
        if cookie:
            self.cookie = cookie.split(";", 1)[0]
            self.cookie_attributes = cookie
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
    assert health["sign_in"] is False and health["user"] is None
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


# -- sign-in -----------------------------------------------------------------------

PASSWORD = "correct horse"


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    """A self-signed certificate of the listener's address, with its key in the same file."""
    if shutil.which("openssl") is None:
        pytest.skip("openssl is not installed")
    path = tmp_path_factory.mktemp("tls") / "listener.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=listener"]
        + ["-addext", f"subjectAltName=IP:{ADDRESS}", "-keyout", str(path), "-out", str(path)],
        check=True,
        capture_output=True,
    )
    return path


@pytest.fixture
def signed(tmp_path, run_dir, certificate, monkeypatch):  # noqa: F811
    monkeypatch.setattr(server, "LOGIN_FAILURE_DELAY_S", 0.0)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate)
    running = _Running(
        _install_tree(tmp_path, compute_units=UNITS),
        served_units=["main_ecu"],
        launch_env=_launch_env(_fake_launcher(tmp_path)),
        listen=[(ADDRESS, 0)],
        tls=context,
        users={"operator": auth.PasswordRecord.parse(auth.hash_password(PASSWORD))},
        heartbeat_s=60,
    )
    yield running, _Monitor(running, certificate)
    running.close()


def _health(monitor):
    return monitor.json("/api/health")[1]["result"]


def test_a_signed_in_user_launches_and_stops_what_a_monitoring_client_cannot(signed):
    running, client = signed
    health = _health(client)
    assert health["access"] == "monitor" and health["sign_in"] is True and "auth.login" in health["methods"]
    start = {"system": f"{PKG}:{SYSTEM}", "compute_unit": "main_ecu"}
    assert client.rpc("launch.start", start)[0] == 403

    status, body = client.rpc("auth.login", {"user": "operator", "password": PASSWORD})
    assert status == 200 and body["result"] == {"user": "operator"}
    for attribute in ("HttpOnly", "Secure", "SameSite=Strict"):
        assert attribute in client.cookie_attributes
    health = _health(client)
    assert health["access"] == "operate" and health["user"] == "operator"
    assert "launch.start" in health["methods"] and "auth.logout" in health["methods"]
    assert "build.start" not in health["methods"] and "settings.set" not in health["methods"]

    status, body = client.rpc("launch.start", {**start, "policy": "open"})
    assert status == 403 and "policy" in body["error"]["message"]
    status, body = client.rpc("launch.start", start)
    assert status == 200, body
    _wait_session(running, _greeted, "connection")
    assert client.rpc("build.start", start)[0] == 403
    assert client.rpc("fs.list")[0] == 403

    status, body = client.rpc("auth.logout")
    assert status == 200 and "Max-Age=0" in client.cookie_attributes
    client.cookie = None
    assert _health(client)["access"] == "monitor"
    assert client.rpc("launch.shutdown", {"compute_unit": "main_ecu"})[0] == 403


def test_a_session_ends_with_its_sign_out_and_when_unused(signed, monkeypatch):
    _, client = signed
    client.rpc("auth.login", {"user": "operator", "password": PASSWORD})
    kept = client.cookie
    client.rpc("auth.logout")
    client.cookie = kept
    assert _health(client)["access"] == "monitor"

    client.cookie = None
    client.rpc("auth.login", {"user": "operator", "password": PASSWORD})
    assert _health(client)["access"] == "operate"
    monkeypatch.setattr(auth, "SESSION_IDLE_S", 0.0)
    assert _health(client)["access"] == "monitor"


def test_refused_sign_ins_are_limited_per_client(signed):
    _, client = signed
    for attempt in (("operator", "wrong"), ("nobody", PASSWORD)):
        status, body = client.rpc("auth.login", {"user": attempt[0], "password": attempt[1]})
        assert status == 403 and body["error"]["message"] == "unknown user or wrong password"
    assert _health(client)["access"] == "monitor"
    for _ in range(auth.MAX_FAILURES - 2):
        assert client.rpc("auth.login", {"user": "operator", "password": "wrong"})[0] == 403
    status, body = client.rpc("auth.login", {"user": "operator", "password": PASSWORD})
    assert status == 503 and "too many" in body["error"]["message"]


def test_users_sign_in_on_a_network_listener_only(signed):
    running, _ = signed
    status, body = running.rpc({"method": "auth.login", "params": {"user": "operator", "password": PASSWORD}})
    assert status == 404 and body["error"]["code"] == "unknown_method"
    _, health = running.json("GET", "/api/health")
    assert health["result"]["sign_in"] is False and "auth.login" not in health["result"]["methods"]


def test_sign_in_needs_an_encrypted_listener(tmp_path, certificate):
    with pytest.raises(ValueError):
        _Running(
            _install_tree(tmp_path, compute_units=UNITS),
            listen=[(ADDRESS, 0)],
            users={"operator": auth.PasswordRecord.parse(auth.hash_password(PASSWORD))},
        )
    users = tmp_path / "users.yaml"
    users.write_text(f"users:\n  operator: {auth.hash_password(PASSWORD)}\n")
    assert set(auth.load_users(users)) == {"operator"}
    with pytest.raises(SystemExit):
        cli._parse_args(["serve", "--listen", "192.0.2.11", "--users-file", str(users)])
    with pytest.raises(SystemExit):
        cli._parse_args(["serve", "--tls-cert", str(certificate), "--users-file", str(users)])
    args = cli._parse_args(
        ["serve", "--listen", "192.0.2.11", "--tls-cert", str(certificate), "--users-file", str(users)]
    )
    assert args.users_file == users


@pytest.mark.parametrize(
    "content",
    ["users: {}", "users: {operator: plain}", "users: {operator: 'scrypt$3$8$1$c2FsdA==$a2V5'}", "- operator"],
)
def test_a_malformed_users_file_is_refused(tmp_path, content):
    users = tmp_path / "users.yaml"
    users.write_text(content + "\n")
    with pytest.raises(auth.AuthConfigError):
        auth.load_users(users)


def test_a_record_of_the_highest_accepted_cost_is_checked():
    salt, key = b"salt", b"0" * 32
    record = auth.PasswordRecord(auth.MAX_SCRYPT_N, auth.MAX_SCRYPT_R, 1, salt, key)
    assert record.matches("password") is False


def test_event_streams_of_one_listener_leave_room_for_the_others():
    hub = events.EventHub(max_subscribers=2, heartbeat_s=60.0)
    taken = [hub.subscribe(server.LISTENER_NETWORK) for _ in range(2)]
    assert all(taken) and hub.subscribe(server.LISTENER_NETWORK) is None
    assert hub.subscribe(server.LISTENER_LOOPBACK) is not None
    assert hub.subscribe(server.LISTENER_PEER) is not None
    hub.unsubscribe(taken[0])
    assert hub.subscribe(server.LISTENER_NETWORK) is not None
