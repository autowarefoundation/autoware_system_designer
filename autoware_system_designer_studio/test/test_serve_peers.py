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

"""Several daemons in one process, one per compute unit: the main one serves the others' units through them."""

import asyncio
import http.client
import json
import logging
import shutil
import socket
import ssl
import subprocess
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from autoware_system_designer_studio import cli
from autoware_system_designer_studio.serve import api, jobs, launch, peers, runs, server
from autoware_system_designer_studio.serve.http import CLIENT_HEADER
from autoware_system_designer_studio.serve.server import ServeDaemon

from .test_serve import PKG, SYSTEM, UNITS, _await_job_output, _install_tree, _Running
from .test_serve_launch import (  # noqa: F401 - fixture
    SHEBANG,
    _fake_launcher,
    _greeted,
    _launch_env,
    _Recording,
    _run_tree,
    run_dir,
)

SYSTEM_ID = f"{PKG}:{SYSTEM}"


class _Daemon(_Running):
    """A daemon on its own event loop thread, on a chosen port."""

    def __init__(self, install, port=0, **kwargs):
        self.loop = asyncio.new_event_loop()
        self.daemon = ServeDaemon(install, port=port, **kwargs)
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.port = asyncio.run_coroutine_threadsafe(self.daemon.start(), self.loop).result(5)
        self.events = _Recording(self.daemon.hub)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def call(self, method, **params):
        status, body = self.rpc({"id": 1, "method": method, "params": params})
        assert status == 200, body
        return body["result"]

    def error(self, method, **params):
        status, body = self.rpc({"id": 1, "method": method, "params": params})
        assert status != 200, body
        return body["error"]["code"]

    def launch(self, **params):
        """Starts a launch of a unit of this daemon; returns once its runtime handles signals."""
        session = self.call("launch.start", system=SYSTEM_ID, **params)
        _await_job_output(self, session["job"])
        return session

    def unit(self, name):
        (system,) = self.call("systems.list")["systems"]
        return next(unit for unit in system["compute_units"] if unit["name"] == name)

    def peer(self):
        (view,) = self.call("health")["peers"]
        return view


def _until(condition, what, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.02)
    pytest.fail(f"{what} did not come")


def _freeze(running):
    """Blocks the daemon's loop, as a frozen process; setting the returned event lets it run again."""
    release = threading.Event()
    running.loop.call_soon_threadsafe(release.wait, 60)
    return release


@pytest.fixture(autouse=True)
def quick_reconnects(monkeypatch):
    monkeypatch.setattr(peers, "RECONNECT_MIN_S", 0.05)
    monkeypatch.setattr(peers, "RECONNECT_MAX_S", 0.2)


class _Units:
    """A main daemon serving ``main_ecu`` and a peer serving ``sub_ecu``, over one install tree."""

    # Whether the main daemon reaches the peer: construction waits for the link.
    connects = True

    def __init__(self, tmp_path, *, sub_heartbeat_s=60):
        self.install = _install_tree(tmp_path, compute_units=UNITS)
        structures = self.install / PKG / "share" / PKG / "exports" / SYSTEM / "system_structure"
        (structures / "Simulation.json").write_text((structures / "Runtime.json").read_text())
        self.env = _launch_env(_fake_launcher(tmp_path))
        self.tmp_path = tmp_path
        self.sub_heartbeat_s = sub_heartbeat_s
        self.sub = self.start_sub()
        self.main = _Daemon(
            self.install,
            served_units=["main_ecu"],
            launch_env=self.env,
            heartbeat_s=60,
            log_root=tmp_path / "logs_main",
            **self.main_options(),
        )
        try:
            self.wait_peer(peers.PEER_CONNECTED if self.connects else peers.PEER_UNREACHABLE)
        except BaseException:
            self.close()
            raise

    def main_options(self):
        return {"peer_specs": [peers.PeerSpec("sub_ecu", self.sub.url)]}

    def start_sub(self, port=0, **kwargs):
        options = {"served_units": ["sub_ecu"], "launch_env": self.env, "heartbeat_s": self.sub_heartbeat_s}
        return _Daemon(self.install, port, log_root=self.tmp_path / "logs_sub", **{**options, **kwargs})

    def wait_peer(self, state):
        return _until(lambda: self.main.peer()["state"] == state and self.main.peer(), f"peer {state}")

    def launch_sub(self, **params):
        session = self.main.call("launch.start", system=SYSTEM_ID, compute_unit="sub_ecu", **params)
        _await_job_output(self.sub, session["job"].partition("/")[2])
        return session

    def close(self):
        self.main.close()
        if self.sub is not None:
            self.sub.close()


@pytest.fixture
def units(tmp_path, run_dir):  # noqa: F811 - the fixture of the same name
    running = _Units(tmp_path)
    yield running
    running.close()


# -- bindings ------------------------------------------------------------------


def test_a_peer_binding_names_a_unit_and_an_http_address():
    assert peers.parse_peer("sub_ecu=http://127.0.0.1:8782/") == peers.PeerSpec("sub_ecu", "http://127.0.0.1:8782")
    assert peers.parse_peer("sub_ecu=http://[::1]:8782").url == "http://[::1]:8782"
    assert peers.parse_peer("sub_ecu=https://192.0.2.21:8784").url == "https://192.0.2.21:8784"
    for text in (
        "sub_ecu",
        "=http://127.0.0.1:1",
        "sub_ecu=ftp://127.0.0.1:1",
        "sub_ecu=http://127.0.0.1",
        "sub_ecu=http://127.0.0.1:1/api",
        "sub_ecu=http://user@127.0.0.1:1",
        "sub_ecu=http://127.0.0.1:port",
    ):
        with pytest.raises(peers.PeerConfigError):
            peers.parse_peer(text)


def test_the_site_file_binds_units_and_flags_replace_its_bindings(tmp_path, monkeypatch):
    site = tmp_path / "bench.site.yaml"
    site.write_text("peers:\n  sub_ecu: http://127.0.0.1:8782\n  sub_ecu_2: {url: 'http://127.0.0.1:8783'}\n")
    assert peers.load_site_file(site) == [
        peers.PeerSpec("sub_ecu", "http://127.0.0.1:8782"),
        peers.PeerSpec("sub_ecu_2", "http://127.0.0.1:8783"),
    ]
    monkeypatch.setenv(peers.SITE_FILE_ENV, str(site))
    args = cli._parse_args(["serve", "--peer", "sub_ecu=http://127.0.0.1:9000"])
    assert args.peer_specs == [
        peers.PeerSpec("sub_ecu", "http://127.0.0.1:9000"),
        peers.PeerSpec("sub_ecu_2", "http://127.0.0.1:8783"),
    ]
    other = tmp_path / "other.site.yaml"
    other.write_text("")
    assert cli._parse_args(["serve", "--site-file", str(other)]).peer_specs == []

    for content in ("- a\n", "peers: [a]\n", "peers:\n  sub_ecu: 8782\n", "peers:\n  sub_ecu: ftp://h:1\n", "peers: {"):
        other.write_text(content)
        with pytest.raises(peers.PeerConfigError):
            peers.load_site_file(other)
    with pytest.raises(peers.PeerConfigError):
        peers.load_site_file(tmp_path / "absent.site.yaml")


def test_a_unit_is_local_or_bound_to_a_peer_not_both(tmp_path, capsys):
    with pytest.raises(SystemExit):
        cli._parse_args(["serve", "--compute-unit", "sub_ecu", "--peer", "sub_ecu=http://127.0.0.1:1"])
    assert "both local and bound to a peer" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli._parse_args(["serve", "--peer", "sub_ecu=127.0.0.1:1"])
    with pytest.raises(peers.PeerConfigError):
        ServeDaemon(tmp_path, port=0, served_units=["a"], peer_specs=[peers.PeerSpec("a", "http://127.0.0.1:1")])


def test_a_peer_answers_on_this_loopback_at_another_port(tmp_path, capsys):
    with pytest.raises(peers.PeerConfigError, match="127.0.0.1"):
        peers.validate_specs([peers.PeerSpec("a", "http://10.0.0.2:8782")])
    # A peer on another device answers on its peer listener, directly.
    peers.validate_specs([peers.PeerSpec("a", "https://10.0.0.2:8782")])
    with pytest.raises(peers.PeerConfigError, match="directly"):
        peers.validate_specs([peers.PeerSpec("a", "https://10.0.0.2:8782", "ecu-a")])
    with pytest.raises(SystemExit):
        cli._parse_args(["serve", "--port", "8781", "--peer", "a=http://localhost:8781"])
    assert "own port 8781" in capsys.readouterr().err
    with pytest.raises(peers.PeerConfigError, match="own port"):
        ServeDaemon(tmp_path, port=8781, peer_specs=[peers.PeerSpec("a", "http://127.0.0.1:8781", "ecu-a")])
    peers.validate_specs([peers.PeerSpec("a", "http://127.0.0.1:8782")], port=8781)
    # Plain peers: a peer on another device answers HTTP on its peer listener, directly.
    peers.validate_specs([peers.PeerSpec("a", "http://10.0.0.2:8781")], port=8781, plain=True)
    with pytest.raises(peers.PeerConfigError, match="directly"):
        peers.validate_specs([peers.PeerSpec("a", "http://10.0.0.2:8782", "ecu-a")], plain=True)


def test_units_naming_one_address_share_a_link(tmp_path):
    spec = [peers.PeerSpec("b", "http://127.0.0.1:1"), peers.PeerSpec("a", "http://127.0.0.1:1")]
    daemon = ServeDaemon(tmp_path, port=0, peer_specs=[*spec, peers.PeerSpec("c", "http://127.0.0.1:2")])
    assert [link.units for link in daemon.peers.links] == [["a", "b"], ["c"]]
    assert daemon.peers.link_of("b") is daemon.peers.links[0]
    assert daemon.peers.link_of_id("b/launch-3") == (daemon.peers.links[0], "launch-3")
    assert daemon.peers.link_of_id("launch-3") is None
    assert daemon.peers.link_of_id("z/launch-3") is None


def test_an_ssh_destination_binds_a_peer_on_this_loopback(tmp_path):
    site = tmp_path / "bench.site.yaml"
    site.write_text("peers:\n  a: {url: 'http://127.0.0.1:8782', ssh: ecu-a}\n  b: http://127.0.0.1:8783\n")
    args = cli._parse_args(["serve", "--site-file", str(site), "--peer-ssh", "b=asd@ecu-b"])
    assert args.peer_specs == [
        peers.PeerSpec("a", "http://127.0.0.1:8782", "ecu-a"),
        peers.PeerSpec("b", "http://127.0.0.1:8783", "asd@ecu-b"),
    ]
    for text in ("b", "=ecu", "b=", "b=-oProxyCommand=x", "b=ecu b"):
        with pytest.raises(peers.PeerConfigError):
            peers.parse_peer_ssh(text)
    with pytest.raises(peers.PeerConfigError, match="has no peer"):
        peers.with_ssh([], [("a", "ecu-a")])
    with pytest.raises(peers.PeerConfigError, match="127.0.0.1"):
        peers.validate_specs([peers.PeerSpec("a", "http://10.0.0.2:8782", "ecu-a")])
    with pytest.raises(peers.PeerConfigError, match="different SSH destinations"):
        peers.validate_specs(
            [peers.PeerSpec("a", "http://127.0.0.1:1", "ecu-a"), peers.PeerSpec("b", "http://127.0.0.1:1")]
        )
    site.write_text("peers:\n  a: {url: 'http://127.0.0.1:8782', ssh: 5}\n")
    with pytest.raises(peers.PeerConfigError):
        peers.load_site_file(site)


FAKE_SSH = """\
import signal, sys, time
signal.signal(signal.SIGINT, lambda *_: sys.exit(0))
print("argv: " + " ".join(sys.argv[1:]), flush=True)
while True:
    time.sleep(0.1)
"""


def test_a_forwarded_peer_keeps_an_ssh_tunnel_job_running(tmp_path, monkeypatch):
    ssh = tmp_path / "ssh"
    ssh.write_text(SHEBANG + FAKE_SSH)
    ssh.chmod(0o755)
    monkeypatch.setattr(peers, "SSH", str(ssh))
    monkeypatch.setattr(peers, "TUNNEL_RESTART_MIN_S", 0.05)
    install = _install_tree(tmp_path, compute_units=UNITS)
    sub = _Daemon(install, served_units=["sub_ecu"], heartbeat_s=60)
    spec = peers.PeerSpec("sub_ecu", sub.url, "ecu-sub")
    main = _Daemon(install, served_units=["main_ecu"], heartbeat_s=60, peer_specs=[spec])
    try:
        view = _until(lambda: main.peer()["tunnel"] and main.peer(), "tunnel job")
        assert view["ssh"] == "ecu-sub" and view["tunnel"] == "tunnel-1"
        _until(lambda: main.call("jobs.get", job="tunnel-1")["log"]["lines"], "tunnel output")
        got = main.call("jobs.get", job="tunnel-1")
        forward = f"127.0.0.1:{sub.port}:127.0.0.1:{sub.port}"
        assert got["log"]["lines"] == [
            "argv: -N -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=5 "
            f"-o ServerAliveCountMax=3 -L {forward} -- ecu-sub"
        ]
        assert got["job"]["kind"] == peers.TUNNEL_JOB_KIND and got["job"]["state"] == jobs.STATE_RUNNING
        assert got["job"]["params"] == {"destination": "ecu-sub", "port": sub.port}

        # A tunnel that ends is started again, and only the running one stays listed.
        main.call("jobs.cancel", job="tunnel-1")
        _until(lambda: main.peer()["tunnel"] == "tunnel-2", "tunnel restarted")
        assert [job["id"] for job in main.call("jobs.list")["jobs"]] == ["tunnel-2"]
        _await_job_output(main, "tunnel-2")
        process = main.daemon.jobs.get("tunnel-2").process
    finally:
        main.close()
        sub.close()
    assert process.returncode is not None


# -- status ----------------------------------------------------------------------


def test_a_peer_unit_reports_the_status_its_daemon_gives(units):
    health = units.main.call("health")
    assert health["peers"] == [
        {
            "units": ["sub_ecu"],
            "url": units.sub.url,
            "state": peers.PEER_CONNECTED,
            "error": None,
            "version": health["version"],
            "mismatch": [],
            "ssh": None,
            "tunnel": None,
        }
    ]
    assert health["heartbeat_s"] == 60
    unit = units.main.unit("sub_ecu")
    assert unit["status"] == "available" and unit["daemon"] == health["peers"][0]
    assert units.main.unit("main_ecu") == {
        "name": "main_ecu",
        "kind": "onboard",
        "description": "main",
        "status": "available",
    }
    assert units.main.unit("infra")["status"] == "offboard"
    # A daemon without the peer still names the unit as another daemon's.
    assert units.sub.unit("main_ecu")["status"] == "remote_unsupported"
    assert units.sub.call("health")["peers"] == []


def test_a_peer_differing_from_this_daemon_is_flagged(tmp_path, run_dir):  # noqa: F811
    install = _install_tree(tmp_path / "main", compute_units=UNITS)
    other = _install_tree(tmp_path / "other", compute_units=UNITS)
    manifest = other / PKG / "share" / PKG / "exports" / SYSTEM / "deployment.json"
    content = json.loads(manifest.read_text())
    content["mode_keys"] = ["Runtime"]
    content["deploy_variants"] = []
    manifest.write_text(json.dumps(content))
    # The peer serves another unit than the one bound to it.
    sub = _Daemon(other, served_units=["main_ecu"], heartbeat_s=60)
    main = _Daemon(install, served_units=["main_ecu"], heartbeat_s=60, peer_specs=[peers.PeerSpec("sub_ecu", sub.url)])
    try:
        _until(lambda: main.peer()["state"] == peers.PEER_CONNECTED, "peer connected")
        assert main.peer()["mismatch"] == [
            "does not serve compute unit sub_ecu",
            f"{SYSTEM_ID}: modes differ",
            f"{SYSTEM_ID}: deploy variants differ",
        ]
        assert main.unit("sub_ecu")["status"] == "remote_unsupported"
        # A rebuilt export on the peer is compared again.
        content["mode_keys"] = ["Runtime", "Simulation"]
        manifest.write_text(json.dumps(content))
        sub.loop.call_soon_threadsafe(sub.daemon.hub.publish, "systems.changed", {"package": PKG})
        _until(lambda: len(main.peer()["mismatch"]) == 2, "second comparison")
    finally:
        main.close()
        sub.close()


# -- routing ---------------------------------------------------------------------


@pytest.mark.timing
def test_a_peer_unit_is_launched_followed_and_shut_down_through_this_daemon(units):
    main, sub = units.main, units.sub
    session = units.launch_sub(mode="Runtime", deploy="car_a", measure=True)
    assert session["compute_unit"] == "sub_ecu" and session["job"] == "sub_ecu/launch-1"
    assert sub.daemon.launch.session("sub_ecu").job.id == "launch-1"
    assert main.daemon.launch.sessions == {}
    assert main.error("launch.start", system=SYSTEM_ID, compute_unit="sub_ecu") == api.CONFLICT

    def connected():
        (listed,) = main.call("launch.status")["sessions"]
        return _greeted(listed) and listed

    listed = _until(connected, "connection")
    assert listed["job"] == "sub_ecu/launch-1" and listed["control"]["measure_armed"] is True
    assert {m["path"]: m["state"] for m in listed["members"]} == {
        "/demo/talker": "running",
        "/demo/listener": "pending",
    }
    assert main.call("launch.status", compute_unit="sub_ecu")["sessions"] == [listed]
    assert main.unit("sub_ecu")["status"] == "running"
    assert main.unit("main_ecu")["status"] == "available"

    # Events of the peer's unit arrive on this daemon's stream, job ids named as this daemon names them.
    _until(lambda: main.events.of(launch.TOPIC_MEMBER_ACTIVITY), "relayed member.activity")
    assert main.events.of(launch.TOPIC_MEMBER)[0] == sub.events.of(launch.TOPIC_MEMBER)[0]
    assert main.events.of(launch.TOPIC_MEMBER)[0]["compute_unit"] == "sub_ecu"
    assert {view["job"] for view in main.events.of(launch.TOPIC_LAUNCH)} == {"sub_ecu/launch-1"}
    assert main.events.of(launch.TOPIC_LAUNCH)[-1]["state"] == launch.SESSION_RUNNING
    assert {job["id"] for job in main.events.of(jobs.TOPIC_JOB)} == {"sub_ecu/launch-1"}
    _until(lambda: main.events.of(jobs.TOPIC_JOB_LOG), "relayed job.log")
    assert main.events.of(jobs.TOPIC_JOB_LOG)[0]["job"] == "sub_ecu/launch-1"

    # Jobs of the peer are listed and read by their prefixed id.
    assert [job["id"] for job in main.call("jobs.list")["jobs"]] == ["sub_ecu/launch-1"]
    got = main.call("jobs.get", job="sub_ecu/launch-1")
    assert got["job"]["id"] == "sub_ecu/launch-1" and got["job"]["params"]["compute_unit"] == "sub_ecu"
    assert any(line.startswith("argv: ") for line in got["log"]["lines"])
    assert main.error("jobs.get", job="sub_ecu/launch-9") == api.NOT_FOUND
    assert main.error("jobs.get", job="nope/launch-1") == api.NOT_FOUND
    assert main.error("jobs.get", job="launch-1") == api.NOT_FOUND

    # Unit-scoped methods act on the peer's runtime.
    assert main.call("launch.stop", compute_unit="sub_ecu", pattern="/demo/talker", exact=True) == {
        "members": ["/demo/talker"],
        "exact": True,
    }
    assert main.error("launch.stop", compute_unit="sub_ecu", pattern="/guarded") == api.REFUSED
    assert main.call("measure.status", compute_unit="sub_ecu") == {"state": "idle", "message": "measure idle"}
    assert main.call("monitor.sample", compute_unit="sub_ecu", interval=0.5)["nodes"][0]["node"] == "/demo/talker"
    assert main.error("launch.stop", compute_unit="main_ecu", pattern="/demo/talker") == api.NOT_FOUND

    # Follows made through this daemon end with its last event stream.
    assert main.call("launch.follow", compute_unit="sub_ecu", path="/demo/talker")["out"] == ["hello 1"]
    _until(lambda: main.events.of(launch.TOPIC_MEMBER_LOG), "relayed member.log")
    assert main.events.of(launch.TOPIC_MEMBER_LOG) == [
        {"compute_unit": "sub_ecu", "path": "/demo/talker", "stream": "out", "lines": ["hello 2"]}
    ]
    assert main.call("monitor.follow", compute_unit="sub_ecu", client="page-1") == {"interval_s": 2.0}
    _until(lambda: main.events.of(launch.TOPIC_MONITOR), "relayed monitor")
    peer_session = sub.daemon.launch.session("sub_ecu")
    assert peer_session.follows == {"/demo/talker"} and peer_session.feeds["monitor"] == {"page-1"}
    main.loop.call_soon_threadsafe(main.daemon.peers.release_follows)
    _until(lambda: not peer_session.follows and not peer_session.feeds["monitor"], "released follows")

    assert main.call("launch.shutdown", compute_unit="sub_ecu") == {"shutting_down": True}
    _until(lambda: main.unit("sub_ecu")["status"] == "available", "exit of the peer's launch")
    (exited,) = main.call("launch.status")["sessions"]
    assert exited["state"] == launch.SESSION_EXITED
    assert main.events.of(jobs.TOPIC_JOB)[-1]["state"] == jobs.STATE_SUCCEEDED

    # The peer's past run is listed and read through this daemon.
    (run,) = main.call("launch.runs", system=SYSTEM_ID)["runs"]
    (peer_run,) = sub.call("launch.runs")["runs"]
    assert run == {**peer_run, "run": f"sub_ecu/{peer_run['run']}"}
    members = main.call("launch.run", run=run["run"])
    assert members["run"] == run["run"] and members["members"] == [{"path": "/demo/talker", "slug": "demo_talker"}]
    tail = main.call("launch.run_tail", run=run["run"], member="demo_talker")
    assert tail == {"run": run["run"], "member": "demo_talker", "out": ["hello 1", "hello 2"], "err": ["bye"]}
    assert main.error("launch.run", run="sub_ecu/absent") == api.NOT_FOUND
    assert main.error("launch.run", run=peer_run["run"]) == api.NOT_FOUND


def test_a_build_names_no_peer_unit(tmp_path):
    install = _install_tree(tmp_path, compute_units=UNITS)
    daemon = ServeDaemon(
        install, port=0, workspace=tmp_path, peer_specs=[peers.PeerSpec("sub_ecu", "http://127.0.0.1:1")]
    )
    with pytest.raises(api.ApiError) as info:
        asyncio.run(daemon._build_start({"system": SYSTEM_ID, "target": "workspace", "compute_unit": "sub_ecu"}))
    assert info.value.code == api.INVALID_PARAMS and "its own daemon" in info.value.message


def test_a_system_runs_one_mode_at_a_time_across_daemons(units):
    main = units.main
    nosocket = {"behaviour": "nosocket"}
    main.launch(compute_unit="main_ecu", mode="Runtime", args=nosocket)
    assert main.error("launch.start", system=SYSTEM_ID, compute_unit="sub_ecu", mode="Simulation") == api.CONFLICT
    assert units.sub.daemon.launch.sessions == {}
    units.launch_sub(args=nosocket)
    assert {s["compute_unit"]: s["mode"] for s in main.call("launch.status")["sessions"]} == {
        "main_ecu": "Runtime",
        "sub_ecu": "Runtime",
    }
    assert [job["id"] for job in main.call("jobs.list")["jobs"]] == ["sub_ecu/launch-1", "launch-1"]

    main.call("launch.shutdown", compute_unit="main_ecu")
    _until(lambda: main.unit("main_ecu")["status"] == "available", "exit of the local launch")
    # The peer's unit still runs the mode.
    assert main.error("launch.start", system=SYSTEM_ID, compute_unit="main_ecu", mode="Simulation") == api.CONFLICT
    assert main.call("launch.shutdown", compute_unit="sub_ecu") == {"shutting_down": True, "cancelled": True}
    _until(lambda: main.unit("sub_ecu")["status"] == "available", "exit of the peer's launch")
    main.launch(compute_unit="main_ecu", mode="Simulation", args=nosocket)
    assert main.error("launch.start", system=SYSTEM_ID, compute_unit="sub_ecu", mode="Runtime") == api.CONFLICT
    main.call("launch.shutdown", compute_unit="main_ecu")


def test_a_mode_shutting_down_on_one_unit_is_not_launched_on_another(units):
    main = units.main
    nosocket = {"behaviour": "nosocket"}
    main.launch(compute_unit="main_ecu", args=nosocket)
    units.launch_sub(args=nosocket)

    local = main.daemon.launch.session("main_ecu")
    local.shutting_down = True
    main.call("launch.shutdown", compute_unit="sub_ecu")
    _until(lambda: main.unit("sub_ecu")["status"] == "available", "exit of the peer's launch")
    assert main.error("launch.start", system=SYSTEM_ID, compute_unit="sub_ecu") == api.CONFLICT
    assert not units.sub.daemon.launch.session("sub_ecu").active
    local.shutting_down = False
    units.launch_sub(args=nosocket)

    reported = main.daemon.peers.link_of("sub_ecu").sessions
    (key,) = (key for key, session in reported.items() if session["state"] != "exited")
    reported[key] = {**reported[key], "shutting_down": True}
    main.call("launch.shutdown", compute_unit="main_ecu")
    _until(lambda: main.unit("main_ecu")["status"] == "available", "exit of the local launch")
    assert main.error("launch.start", system=SYSTEM_ID, compute_unit="main_ecu") == api.CONFLICT
    reported[key] = {**reported[key], "shutting_down": False}
    main.launch(compute_unit="main_ecu", args=nosocket)

    for unit in ("main_ecu", "sub_ecu"):
        main.call("launch.shutdown", compute_unit=unit)


def test_a_mode_is_refused_while_another_mode_of_the_system_starts(units):
    main = units.main
    nosocket = {"behaviour": "nosocket"}
    starting = main.daemon._starting
    starting[(SYSTEM_ID, "Runtime")] = ["launch-a", 1]
    assert main.error("launch.start", system=SYSTEM_ID, compute_unit="main_ecu", mode="Simulation") == api.CONFLICT
    assert main.error("launch.start", system=SYSTEM_ID, compute_unit="sub_ecu", mode="Simulation") == api.CONFLICT
    assert units.launch_sub(mode="Runtime", args=nosocket)["launch"] == "launch-a"
    del starting[(SYSTEM_ID, "Runtime")]
    main.call("launch.shutdown", compute_unit="sub_ecu")


def test_the_runs_of_peer_units_do_not_crowd_out_local_runs(units, monkeypatch):
    monkeypatch.setattr(runs, "MAX_RUNS", 1)
    base = units.tmp_path / "logs_main" / "launch"
    _run_tree(base, "20260101_000000", {"system": SYSTEM, "compute_unit": "main_ecu", "started": 1.0})
    _run_tree(base, "20260102_000000", {"system": SYSTEM, "compute_unit": "sub_ecu", "started": 2.0})
    assert [run["run"] for run in units.main.call("launch.runs")["runs"]] == ["20260101_000000"]


def test_the_units_of_a_system_share_a_launch_until_all_ended(units):
    main, sub = units.main, units.sub
    nosocket = {"behaviour": "nosocket"}
    first = main.launch(compute_unit="main_ecu", args=nosocket)["launch"]
    assert units.launch_sub(args=nosocket)["launch"] == first
    assert sub.daemon.launch.session("sub_ecu").launch_id == first

    # A unit started again while another still runs stays in the launch.
    main.call("launch.shutdown", compute_unit="sub_ecu")
    _until(lambda: main.unit("sub_ecu")["status"] == "available", "exit of the peer's launch")
    assert units.launch_sub(args=nosocket)["launch"] == first
    main.call("launch.shutdown", compute_unit="main_ecu")
    _until(lambda: main.unit("main_ecu")["status"] == "available", "exit of the local launch")
    assert main.launch(compute_unit="main_ecu", args=nosocket)["launch"] == first

    for unit in ("main_ecu", "sub_ecu"):
        main.call("launch.shutdown", compute_unit=unit)
        _until(lambda: main.unit(unit)["status"] == "available", f"exit of {unit}")
    assert main.launch(compute_unit="main_ecu", args=nosocket)["launch"] != first
    main.call("launch.shutdown", compute_unit="main_ecu")


# -- faults ----------------------------------------------------------------------


@pytest.mark.timing
def test_a_peer_that_goes_away_is_unreachable_until_it_answers_again(units):
    main = units.main
    units.launch_sub(args={"behaviour": "nosocket"})
    port = units.sub.port
    units.sub.close()
    units.sub = None
    view = units.wait_peer(peers.PEER_UNREACHABLE)
    assert view["error"]
    unit = main.unit("sub_ecu")
    assert unit["status"] == "unreachable" and unit["daemon"]["state"] == peers.PEER_UNREACHABLE
    assert {"peer": view} in main.events.of(peers.TOPIC_DAEMON)
    assert main.events.of(peers.TOPIC_SYSTEMS_CHANGED)[-1] == {"peer": view["url"]}

    assert main.error("launch.start", system=SYSTEM_ID, compute_unit="sub_ecu") == api.UNAVAILABLE
    assert main.error("launch.shutdown", compute_unit="sub_ecu") == api.UNAVAILABLE
    assert main.error("jobs.get", job="sub_ecu/launch-1") == api.UNAVAILABLE
    # Lists leave the peer out, but for the session it last reported: the launch it ended while closing.
    stale = main.call("launch.status")["sessions"]
    assert [(s["compute_unit"], s["state"], s["stale"], s["members"]) for s in stale] == [
        ("sub_ecu", "exited", True, [])
    ]
    assert main.call("launch.status", compute_unit="sub_ecu")["sessions"] == stale
    assert main.call("jobs.list")["jobs"] == []
    assert main.call("launch.runs")["runs"] == []

    # A daemon answering again on the address is read anew; the stopped one ended its launch.
    units.sub = units.start_sub(port)
    assert units.wait_peer(peers.PEER_CONNECTED)["error"] is None
    assert main.unit("sub_ecu")["status"] == "available"
    assert units.launch_sub(mode="Simulation", args={"behaviour": "nosocket"})["job"] == "sub_ecu/launch-1"
    main.call("launch.shutdown", compute_unit="sub_ecu")


def test_a_connected_peer_that_gives_no_status_is_listed_as_last_reported(units, monkeypatch):
    main = units.main
    units.launch_sub(mode="Runtime", args={"behaviour": "nosocket"})
    rpc = peers.PeerClient.rpc

    async def no_status(self, method, params=None, *, timeout):
        if method == "launch.status":
            raise peers.PeerUnreachable("no answer")
        return await rpc(self, method, params, timeout=timeout)

    monkeypatch.setattr(peers.PeerClient, "rpc", no_status)
    for params in ({}, {"compute_unit": "sub_ecu"}):
        listed = main.call("launch.status", **params)["sessions"]
        assert [(s["compute_unit"], s["mode"], s["stale"]) for s in listed] == [("sub_ecu", "Runtime", True)]
    assert main.peer()["state"] == peers.PEER_CONNECTED
    monkeypatch.setattr(peers.PeerClient, "rpc", rpc)
    main.call("launch.shutdown", compute_unit="sub_ecu")


def test_a_change_of_the_peers_own_links_is_not_relayed(units):
    main, sub = units.main, units.sub
    before = len(main.events.of(peers.TOPIC_SYSTEMS_CHANGED))
    publish = sub.daemon.hub.publish
    sub.loop.call_soon_threadsafe(publish, peers.TOPIC_SYSTEMS_CHANGED, {"peer": main.url})
    sub.loop.call_soon_threadsafe(publish, peers.TOPIC_SYSTEMS_CHANGED, {"job": "build-1", "package": PKG})
    _until(lambda: len(main.events.of(peers.TOPIC_SYSTEMS_CHANGED)) > before, "relayed systems.changed")
    time.sleep(0.3)
    assert main.events.of(peers.TOPIC_SYSTEMS_CHANGED)[before:] == [{"peer": sub.url}]


def test_a_reconnected_peer_keeps_its_launch_and_the_rate_followers(units, monkeypatch):
    main, sub = units.main, units.sub
    units.launch_sub()
    _until(lambda: _greeted(main.call("launch.status")["sessions"][0]), "connection")
    main.call("monitor.follow", compute_unit="sub_ecu", client="page-1")
    main.call("launch.follow", compute_unit="sub_ecu", path="/demo/talker")
    peer_session = sub.daemon.launch.session("sub_ecu")
    assert peer_session.feeds["monitor"] == {"page-1"}

    # The peer loses the stream of this daemon and with it every follow.
    link = main.daemon.peers.links[0]
    main.loop.call_soon_threadsafe(lambda: link._stream.close())
    units.wait_peer(peers.PEER_UNREACHABLE)
    _until(lambda: not peer_session.follows, "follows dropped by the peer")
    units.wait_peer(peers.PEER_CONNECTED)
    _until(lambda: peer_session.feeds["monitor"] == {"page-1"}, "rate follow made again")
    assert peer_session.follows == set()
    assert main.unit("sub_ecu")["status"] == "running"
    assert main.call("launch.status")["sessions"][0]["job"] == "sub_ecu/launch-1"
    main.call("launch.shutdown", compute_unit="sub_ecu")
    _until(lambda: main.unit("sub_ecu")["status"] == "available", "exit of the peer's launch")


@pytest.mark.timing
def test_a_silent_peer_is_unreachable(tmp_path, monkeypatch):
    monkeypatch.setattr(peers, "AGGREGATE_TIMEOUT_S", 0.2)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    install = _install_tree(tmp_path, compute_units=UNITS)
    spec = peers.PeerSpec("sub_ecu", f"http://127.0.0.1:{listener.getsockname()[1]}")
    main = _Daemon(install, served_units=["main_ecu"], heartbeat_s=60, peer_specs=[spec])
    try:
        view = _until(lambda: main.peer()["state"] == peers.PEER_UNREACHABLE and main.peer(), "peer unreachable")
        assert "did not answer health" in view["error"]
        assert main.unit("sub_ecu")["status"] == "unreachable"
        assert main.error("launch.shutdown", compute_unit="sub_ecu") == api.UNAVAILABLE
    finally:
        main.close()
        listener.close()


@pytest.mark.timing
def test_a_peer_whose_stream_falls_silent_is_dropped_and_found_again(tmp_path, run_dir, monkeypatch):  # noqa: F811
    monkeypatch.setattr(peers, "STREAM_IDLE_MIN_S", 1.0)
    running = _Units(tmp_path, sub_heartbeat_s=0.05)
    thawed = threading.Event()
    try:
        running.launch_sub(mode="Runtime", args={"behaviour": "nosocket"})
        # A frozen peer: its loop sends nothing for longer than the idle limit.
        thawed = _freeze(running.sub)
        view = running.wait_peer(peers.PEER_UNREACHABLE)
        assert "silent" in view["error"]
        # The mode it last reported still holds the system.
        start = {"system": SYSTEM_ID, "compute_unit": "main_ecu", "mode": "Simulation"}
        assert running.main.error("launch.start", **start) == api.CONFLICT
        assert running.main.error("launch.forget", compute_unit="main_ecu") == api.INVALID_PARAMS
        thawed.set()
        running.wait_peer(peers.PEER_CONNECTED)
        assert running.main.unit("sub_ecu")["status"] == "running"
        running.main.call("launch.shutdown", compute_unit="sub_ecu")
    finally:
        thawed.set()
        running.close()


def test_the_last_reported_session_of_an_unanswering_peer_is_forgotten(tmp_path, run_dir, monkeypatch):  # noqa: F811
    monkeypatch.setattr(peers, "STREAM_IDLE_MIN_S", 1.0)
    running = _Units(tmp_path, sub_heartbeat_s=0.05)
    main = running.main
    nosocket = {"behaviour": "nosocket"}
    thawed = threading.Event()
    try:
        running.launch_sub(mode="Runtime", args=nosocket)
        assert main.error("launch.forget", compute_unit="sub_ecu") == api.CONFLICT
        thawed = _freeze(running.sub)
        running.wait_peer(peers.PEER_UNREACHABLE)
        start = {"system": SYSTEM_ID, "compute_unit": "main_ecu", "mode": "Simulation", "args": nosocket}
        assert main.error("launch.start", **start) == api.CONFLICT
        stale = main.call("launch.status")["sessions"]
        assert [(s["compute_unit"], s["mode"], s["stale"], s["members"]) for s in stale] == [
            ("sub_ecu", "Runtime", True, [])
        ]

        forgotten = main.call("launch.forget", compute_unit="sub_ecu")["forgotten"]
        assert [(s["compute_unit"], s["mode"], s["stale"]) for s in forgotten] == [("sub_ecu", "Runtime", True)]
        dropped = main.events.of(launch.TOPIC_LAUNCH)[-1]
        assert dropped["forgotten"] and dropped["compute_unit"] == "sub_ecu" and "members" not in dropped
        assert main.call("launch.status")["sessions"] == []
        assert main.call("launch.forget", compute_unit="sub_ecu") == {"forgotten": []}
        main.launch(compute_unit="main_ecu", mode="Simulation", args=nosocket)
        main.call("launch.shutdown", compute_unit="main_ecu")
        # The peer answering again reports the session it still has.
        thawed.set()
        running.wait_peer(peers.PEER_CONNECTED)
        assert main.unit("sub_ecu")["status"] == "running"
        main.call("launch.shutdown", compute_unit="sub_ecu")
    finally:
        thawed.set()
        running.close()


def test_tunnel_reads_the_ssh_configuration_it_is_given(tmp_path):
    config = tmp_path / "ssh_config"
    argv = peers.PeerTunnel("http://127.0.0.1:8783", "sub-ecu", None, config).argv()
    assert argv[1:3] == ["-F", str(config)]
    assert argv[-2:] == ["--", "sub-ecu"]
    assert "-F" not in peers.PeerTunnel("http://127.0.0.1:8783", "sub-ecu", None).argv()


# -- peer listener ----------------------------------------------------------------

# A second loopback address stands in for the address of another device, a third for one its certificate does not name.
PEER_ADDRESS = "127.0.0.2"
OTHER_ADDRESS = "127.0.0.3"


def _openssl(*args, cwd):
    subprocess.run(["openssl", *args], check=True, capture_output=True, cwd=cwd)


def _authority(directory, name):
    _openssl(
        *("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "1"),
        *("-subj", f"/CN={name}", "-keyout", f"{name}.key", "-out", f"{name}.pem"),
        *("-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign"),
        cwd=directory,
    )
    return directory / f"{name}.pem"


def _issued(directory, authority, name, address):
    """Certificate of a daemon named ``name`` at ``address``, signed by ``authority``; its key beside it."""
    (directory / f"{name}.ext").write_text(
        f"subjectAltName=IP:{address}\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
        "extendedKeyUsage=serverAuth,clientAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n"
    )
    _openssl(
        *("req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"),
        *("-subj", f"/CN={name}", "-keyout", f"{name}.key", "-out", f"{name}.csr"),
        cwd=directory,
    )
    _openssl(
        *("x509", "-req", "-in", f"{name}.csr", "-CA", authority.name, "-CAkey", authority.with_suffix(".key").name),
        *("-CAcreateserial", "-days", "1", "-extfile", f"{name}.ext", "-out", f"{name}.pem"),
        cwd=directory,
    )
    return directory / f"{name}.pem", directory / f"{name}.key"


@pytest.fixture(scope="module")
def identities(tmp_path_factory):
    """Peer certificates of one authority, for the main daemon and a peer at PEER_ADDRESS, and a stranger's of another."""
    if shutil.which("openssl") is None:
        pytest.skip("openssl is not installed")
    directory = tmp_path_factory.mktemp("peer_tls")
    authority = _authority(directory, "peer-ca")
    other = _authority(directory, "other-ca")
    return SimpleNamespace(
        authority=authority,
        main=_issued(directory, authority, "main", "127.0.0.1"),
        sub=_issued(directory, authority, "sub", PEER_ADDRESS),
        stranger=_issued(directory, other, "stranger", "127.0.0.1"),
    )


def _peer_tls(identities, name):
    cert, key = getattr(identities, name)
    return peers.PeerTls.load(cert, key, identities.authority)


class _RemoteUnits(_Units):
    """The main daemon reaching the peer at its peer listener on ``address``, with mutual TLS."""

    def __init__(self, tmp_path, identities, *, address=PEER_ADDRESS, main_tls=True):
        self.identities = identities
        self.address = address
        self.main_tls = main_tls
        self.connects = main_tls and address == PEER_ADDRESS
        super().__init__(tmp_path)

    def start_sub(self, port=0, **kwargs):
        tls = _peer_tls(self.identities, "sub")
        options = {"peer_listen": [(self.address, 0)], "peer_tls": tls, "peer_clients": ["127.0.0.1"]}
        return super().start_sub(port, **options, **kwargs)

    @property
    def sub_url(self):
        _, port = self.sub.daemon.peer_listen_addresses[0]
        return f"https://{self.address}:{port}"

    def main_options(self):
        tls = _peer_tls(self.identities, "main") if self.main_tls else None
        return {"peer_specs": [peers.PeerSpec("sub_ecu", self.sub_url)], "peer_tls": tls}


def test_a_peer_on_another_device_is_reached_at_its_peer_listener(tmp_path, run_dir, identities):  # noqa: F811
    units = _RemoteUnits(tmp_path, identities)
    try:
        assert units.main.peer()["url"] == units.sub_url and units.main.peer()["ssh"] is None
        # The peer answers with the methods of the peer access, which is all the link compares.
        assert units.main.peer()["mismatch"] == []
        session = units.launch_sub()
        assert session["compute_unit"] == "sub_ecu"
        _until(lambda: units.main.call("launch.status")["sessions"], "relayed session")
        units.main.call("launch.shutdown", compute_unit="sub_ecu")
        _until(
            lambda: all(view["state"] == "exited" for view in units.sub.call("launch.status")["sessions"]),
            "peer launch ended",
        )
        health = units.sub.call("health")
        assert health["peer_listeners"] == [f"{PEER_ADDRESS}:{units.sub.daemon.peer_listen_addresses[0][1]}"]
    finally:
        units.close()


def test_a_main_daemon_without_a_peer_certificate_leaves_a_peer_listener_unreachable(
    tmp_path, run_dir, identities  # noqa: F811
):
    units = _RemoteUnits(tmp_path, identities, main_tls=False)
    try:
        assert "needs a peer certificate" in units.main.peer()["error"]
    finally:
        units.close()


def test_a_peer_whose_certificate_names_another_address_is_refused(tmp_path, run_dir, identities):  # noqa: F811
    units = _RemoteUnits(tmp_path, identities, address=OTHER_ADDRESS)
    try:
        assert "certificate" in units.main.peer()["error"].lower()
    finally:
        units.close()


def _listener_call(port, context, method, params=None, source="127.0.0.1"):
    """Answer of a peer listener at PEER_ADDRESS to a request made with ``context`` from ``source``; None when the TLS
    handshake fails."""
    conn = http.client.HTTPSConnection(PEER_ADDRESS, port, timeout=5, context=context, source_address=(source, 0))
    body = json.dumps({"id": 1, "method": method, "params": params or {}})
    headers = {"Content-Type": "application/json", CLIENT_HEADER: "test"}
    try:
        conn.request("POST", "/api/rpc", body=body, headers=headers)
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    except (ssl.SSLError, ConnectionError):
        return None
    finally:
        conn.close()


def _client_context(identities, name=None):
    context = ssl.create_default_context(cafile=str(identities.authority))
    if name is not None:
        context.load_cert_chain(*getattr(identities, name))
    return context


def test_a_peer_listener_serves_the_main_daemon_what_it_passes_on(tmp_path, run_dir, identities):  # noqa: F811
    install = _install_tree(tmp_path, compute_units=UNITS)
    sub = _Daemon(
        install,
        served_units=["sub_ecu"],
        heartbeat_s=60,
        peer_listen=[(PEER_ADDRESS, 0)],
        peer_tls=_peer_tls(identities, "sub"),
        peer_clients=["127.0.0.1"],
    )
    try:
        _, port = sub.daemon.peer_listen_addresses[0]
        status, body = _listener_call(port, _client_context(identities, "main"), "health")
        assert status == 200 and body["result"]["access"] == "peer" and body["result"]["user"] == "main"
        assert "launch.start" in body["result"]["methods"] and "jobs.cancel" in body["result"]["methods"]
        assert set(body["result"]["methods"]) <= server.PEER_METHODS
        for method in ("build.start", "settings.set", "fs.list", "rviz.start"):
            status, body = _listener_call(port, _client_context(identities, "main"), method)
            assert status == 403, method
        # No certificate, or one of another authority: no TLS session at all.
        assert _listener_call(port, _client_context(identities), "health") is None
        assert _listener_call(port, _client_context(identities, "stranger"), "health") is None
        # Another daemon of the authority, at the main daemon's address or its own: refused, a monitoring method included.
        for source in ("127.0.0.1", PEER_ADDRESS):
            status, body = _listener_call(port, _client_context(identities, "sub"), "health", source=source)
            assert status == 403 and "main daemon" in body["error"]["message"], source
        # The main daemon's certificate from another address.
        status, body = _listener_call(port, _client_context(identities, "main"), "health", source=OTHER_ADDRESS)
        assert status == 403 and "main daemon" in body["error"]["message"]
    finally:
        sub.close()


def test_a_peer_listener_needs_the_peer_certificate(tmp_path, identities, capsys):
    with pytest.raises(ValueError, match="peer certificate"):
        ServeDaemon(tmp_path, port=0, peer_listen=[(PEER_ADDRESS, 0)])
    with pytest.raises(ValueError, match="address of the main daemon"):
        ServeDaemon(tmp_path, port=0, peer_listen=[(PEER_ADDRESS, 0)], peer_tls=_peer_tls(identities, "sub"))
    for argv in (
        ["--peer-listen", PEER_ADDRESS],
        ["--peer-cert", str(identities.sub[0])],
        ["--peer-key", str(identities.sub[1])],
    ):
        with pytest.raises(SystemExit):
            cli._parse_args(["serve", *argv])
    args = cli._parse_args(["serve", "--peer-cert", str(identities.sub[0]), "--peer-ca", str(identities.authority)])
    assert args.peer_listen == []


@contextmanager
def _logged(caplog, name):
    """Capture the records of one logger while the block runs."""
    # Module loggers do not propagate under ROS launch logging; the capture handler sits on the logger itself.
    logger = logging.getLogger(name)
    logger.addHandler(caplog.handler)
    try:
        yield
    finally:
        logger.removeHandler(caplog.handler)


def test_the_environment_gives_the_peer_listener_of_a_daemon_with_a_peer_certificate(identities, caplog):
    binding = SimpleNamespace(peer_listen="192.0.2.21", main_address="192.0.2.11")
    args = cli._parse_args(["serve"])
    tls = _peer_tls(identities, "sub")
    main = cli._peer_clients(args, binding)
    assert main == ["192.0.2.11"]
    assert cli._peer_listen(args, binding, tls, main) == [("192.0.2.21", None)]
    assert cli._peer_listen(args, SimpleNamespace(peer_listen=None), tls, main) == []
    with _logged(caplog, cli.logger.name):
        assert cli._peer_listen(args, binding, None, main) == []
        assert cli._peer_listen(args, binding, tls, []) == []
    assert "no peer listener on 192.0.2.21" in caplog.text
    assert "it needs the main daemon's address" in caplog.text
    args = cli._parse_args(
        ["serve", "--peer-listen", PEER_ADDRESS, "--peer-cert", str(identities.sub[0])]
        + ["--peer-ca", str(identities.authority), "--peer-main", "192.0.2.12"]
    )
    assert cli._peer_clients(args, binding) == ["192.0.2.12"]
    assert cli._peer_listen(args, binding, tls, ["192.0.2.12"]) == [(PEER_ADDRESS, None)]


def test_on_one_network_the_peer_listener_keeps_its_address_and_a_network_listener_takes_another_port(
    tmp_path, identities, caplog
):
    install = _install_tree(tmp_path, compute_units=UNITS)
    tls = _peer_tls(identities, "sub")
    with _logged(caplog, server.logger.name):
        clashing = _Daemon(
            install,
            served_units=["sub_ecu"],
            heartbeat_s=60,
            listen=[(PEER_ADDRESS, None)],
            peer_listen=[(PEER_ADDRESS, None)],
            peer_tls=tls,
            peer_clients=["127.0.0.1"],
        )
    try:
        assert clashing.daemon.peer_listen_addresses == [(PEER_ADDRESS, clashing.port)]
        assert clashing.daemon.listen_addresses == []
        assert f"no network listener on {PEER_ADDRESS}:{clashing.port}" in caplog.text
    finally:
        clashing.close()
    apart = _Daemon(
        install,
        served_units=["sub_ecu"],
        heartbeat_s=60,
        listen=[(PEER_ADDRESS, 0)],
        peer_listen=[(PEER_ADDRESS, None)],
        peer_tls=tls,
        peer_clients=["127.0.0.1"],
    )
    try:
        assert apart.daemon.peer_listen_addresses == [(PEER_ADDRESS, apart.port)]
        ((address, port),) = apart.daemon.listen_addresses
        assert address == PEER_ADDRESS and port != apart.port
    finally:
        apart.close()


# -- plain peers ----------------------------------------------------------------


class _PlainUnits(_Units):
    """The main daemon, connecting from 127.0.0.1, reaching the peer at its plain peer listener on PEER_ADDRESS."""

    def __init__(self, tmp_path, *, main_address="127.0.0.1"):
        self.main_address = main_address
        self.connects = main_address == "127.0.0.1"
        super().__init__(tmp_path)

    def start_sub(self, port=0, **kwargs):
        options = {"peer_listen": [(PEER_ADDRESS, 0)], "peer_plain": True, "peer_clients": [self.main_address]}
        return super().start_sub(port, **options, **kwargs)

    @property
    def sub_url(self):
        _, port = self.sub.daemon.peer_listen_addresses[0]
        return f"http://{PEER_ADDRESS}:{port}"

    def main_options(self):
        return {"peer_specs": [peers.PeerSpec("sub_ecu", self.sub_url)], "peer_plain": True}


def test_a_plain_peer_on_another_device_is_reached_at_its_peer_listener(tmp_path, run_dir):  # noqa: F811
    units = _PlainUnits(tmp_path)
    try:
        assert units.main.peer()["url"] == units.sub_url and units.main.peer()["mismatch"] == []
        session = units.launch_sub()
        assert session["compute_unit"] == "sub_ecu"
        _until(lambda: units.main.call("launch.status")["sessions"], "relayed session")
        units.main.call("launch.shutdown", compute_unit="sub_ecu")
        _until(
            lambda: all(view["state"] == "exited" for view in units.sub.call("launch.status")["sessions"]),
            "peer launch ended",
        )
    finally:
        units.close()


def test_a_plain_peer_listener_refuses_the_main_daemon_at_another_address(tmp_path, run_dir):  # noqa: F811
    units = _PlainUnits(tmp_path, main_address=OTHER_ADDRESS)
    try:
        assert "the peer listener serves the main daemon" in units.main.peer()["error"]
    finally:
        units.close()


def _plain_call(port, method, source="127.0.0.1"):
    conn = http.client.HTTPConnection(PEER_ADDRESS, port, timeout=5, source_address=(source, 0))
    body = json.dumps({"id": 1, "method": method, "params": {}})
    try:
        conn.request("POST", "/api/rpc", body=body, headers={"Content-Type": "application/json", CLIENT_HEADER: "test"})
        response = conn.getresponse()
        return response.status, json.loads(response.read())
    finally:
        conn.close()


def test_a_plain_peer_listener_serves_its_network_what_a_main_daemon_passes_on(tmp_path):
    install = _install_tree(tmp_path, compute_units=UNITS)
    sub = _Daemon(
        install,
        served_units=["sub_ecu"],
        heartbeat_s=60,
        peer_listen=[(PEER_ADDRESS, 0)],
        peer_plain=True,
        peer_clients=["127.0.0.1"],
    )
    try:
        _, port = sub.daemon.peer_listen_addresses[0]
        status, body = _plain_call(port, "health")
        assert status == 200 and body["result"]["access"] == "peer" and body["result"]["user"] is None
        assert "launch.start" in body["result"]["methods"]
        assert set(body["result"]["methods"]) <= server.PEER_METHODS
        for method in ("build.start", "settings.set", "fs.list", "rviz.start"):
            assert _plain_call(port, method)[0] == 403, method
        # Any other address of the network, a monitoring method included.
        status, body = _plain_call(port, "health", source=OTHER_ADDRESS)
        assert status == 403 and "main daemon" in body["error"]["message"]
    finally:
        sub.close()


def test_plain_peers_take_no_peer_certificate(tmp_path, identities, caplog):
    with pytest.raises(ValueError, match="plain peers"):
        ServeDaemon(tmp_path, port=0, peer_plain=True, peer_tls=_peer_tls(identities, "sub"))
    with pytest.raises(ValueError, match="address of the main daemon"):
        ServeDaemon(tmp_path, port=0, peer_listen=[(PEER_ADDRESS, 0)], peer_plain=True)
    with pytest.raises(SystemExit):
        cli._parse_args(["serve", "--peer-main", "192.0.2.11"])
    with pytest.raises(SystemExit):
        cli._parse_args(
            ["serve", "--peer-plain", "--peer-cert", str(identities.sub[0]), "--peer-ca", str(identities.authority)]
        )
    args = cli._parse_args(["serve", "--peer-plain", "--peer-listen", PEER_ADDRESS])
    assert args.peer_listen == [(PEER_ADDRESS, None)]
    args = cli._parse_args(["serve", "--peer-plain", "--peer", "sub_ecu=http://192.0.2.21:8782"])
    assert args.peer_specs == [peers.PeerSpec("sub_ecu", "http://192.0.2.21:8782")]
    # The main daemon's address: --peer-main's, else the main environment's; without one, no peer listener.
    binding = SimpleNamespace(peer_listen="192.0.2.21", main_address="192.0.2.11")
    args = cli._parse_args(["serve", "--peer-plain"])
    assert cli._peer_clients(args, binding) == ["192.0.2.11"]
    assert cli._peer_listen(args, binding, None, ["192.0.2.11"]) == [("192.0.2.21", None)]
    args = cli._parse_args(["serve", "--peer-plain", "--peer-main", "192.0.2.12"])
    assert cli._peer_clients(args, binding) == ["192.0.2.12"]
    with _logged(caplog, cli.logger.name):
        args = cli._parse_args(["serve", "--peer-plain"])
        assert cli._peer_listen(args, SimpleNamespace(peer_listen="192.0.2.21", main_address=None), None, []) == []
    assert "it needs the main daemon's address" in caplog.text
