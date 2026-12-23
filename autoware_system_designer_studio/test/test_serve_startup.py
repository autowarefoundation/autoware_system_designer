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

"""Startup launch of the serve daemon: its configuration and its run over a fake runtime."""

import asyncio
import json
import logging
import time

import pytest

from autoware_system_designer_studio import cli
from autoware_system_designer_studio.serve import startup

from .test_pages import SUBSYSTEM, _subsystem
from .test_serve import PKG, SYSTEM, UNITS, _install_tree, _Running
from .test_serve_launch import _fake_launcher, _launch_env, run_dir  # noqa: F401

SYSTEM_ID = f"{PKG}:{SYSTEM}"


def _wait_startup(running):
    deadline = time.time() + 10
    while time.time() < deadline:
        _, body = running.json("GET", "/api/health")
        view = body["result"]["startup"]
        if view["done"]:
            return view
        time.sleep(0.05)
    pytest.fail(f"startup launch did not end: {view}")


def _sessions(running):
    _, body = running.json("GET", "/api/launch")
    return {session["compute_unit"]: session for session in body["result"]["sessions"]}


# -- configuration ---------------------------------------------------------------


def test_the_site_file_names_the_startup_launch_and_flags_replace_its_fields(tmp_path):
    site = tmp_path / "bench.site.yaml"
    site.write_text(
        "startup:\n"
        f"  system: {SYSTEM_ID}\n"
        "  mode: Runtime\n"
        "  deploy: vehicle_a\n"
        "  args: {map_path: /maps/a, level: 4, redundant: true}\n"
        "  compute_units: [main_ecu]\n"
        "  policy: open\n"
    )
    spec = cli._parse_args(["serve", "--site-file", str(site)]).startup_spec
    assert spec == startup.StartupSpec(
        system=SYSTEM_ID,
        mode="Runtime",
        deploy="vehicle_a",
        args={"map_path": "/maps/a", "level": "4", "redundant": "true"},
        compute_units=("main_ecu",),
        policy="open",
    )
    assert spec.respawn is True
    flagged = cli._parse_args(
        [
            "serve",
            "--site-file",
            str(site),
            "--startup-deploy",
            "vehicle_b",
            "--startup-arg",
            "map_path=/maps/b",
            "--no-startup-respawn",
        ]
    ).startup_spec
    assert flagged.deploy == "vehicle_b" and flagged.respawn is False and flagged.policy == "open"
    assert flagged.args == {"map_path": "/maps/b", "level": "4", "redundant": "true"}


def test_flags_alone_name_a_startup_launch_by_its_system():
    assert cli._parse_args(["serve"]).startup_spec is None
    spec = cli._parse_args(["serve", "--startup-system", SYSTEM_ID, "--startup-mode", "Runtime"]).startup_spec
    assert spec == startup.StartupSpec(system=SYSTEM_ID, mode="Runtime")
    with pytest.raises(SystemExit):
        cli._parse_args(["serve", "--startup-deploy", "vehicle_a"])
    with pytest.raises(SystemExit):
        cli._parse_args(["serve", "--startup-system", SYSTEM_ID, "--startup-arg", "novalue"])


@pytest.mark.parametrize(
    "block",
    [
        "[1]",
        "{mode: Runtime}",
        f"{{system: '{SYSTEM_ID}', units: [main_ecu]}}",
        f"{{system: '{SYSTEM_ID}', compute_units: main_ecu}}",
        f"{{system: '{SYSTEM_ID}', policy: careless}}",
        f"{{system: '{SYSTEM_ID}', respawn: 1}}",
        f"{{system: '{SYSTEM_ID}', agnocast: 'on'}}",
        f"{{system: '{SYSTEM_ID}', rclcpp_nodes: [talker]}}",
        f"{{system: '{SYSTEM_ID}', args: {{'bad name': 1}}}}",
    ],
)
def test_a_malformed_startup_block_is_refused(tmp_path, block):
    site = tmp_path / "bench.site.yaml"
    site.write_text(f"startup: {block}\n")
    with pytest.raises(SystemExit):
        cli._parse_args(["serve", "--site-file", str(site)])


# -- run -------------------------------------------------------------------------


def _daemon(tmp_path, spec, **kwargs):
    install = _install_tree(tmp_path, compute_units=UNITS)
    return _Running(
        install, launch_env=_launch_env(_fake_launcher(tmp_path)), startup_spec=spec, heartbeat_s=60, **kwargs
    )


def test_a_daemon_launches_its_local_units_once_it_serves(tmp_path, run_dir):  # noqa: F811
    spec = startup.StartupSpec(system=SYSTEM_ID, args={"behaviour": "ready"}, respawn=False)
    running = _daemon(tmp_path, spec, served_units=["main_ecu"])
    try:
        view = _wait_startup(running)
        assert view["error"] is None and view["system"] == SYSTEM_ID
        assert [(unit["compute_unit"], unit["state"]) for unit in view["compute_units"]] == [("main_ecu", "started")]
        sessions = _sessions(running)
        assert list(sessions) == ["main_ecu"] and sessions["main_ecu"]["mode"] == "Runtime"
        job = running.daemon.jobs.get(view["compute_units"][0]["job"])
        assert job.spec.params["respawn"] is False and job.spec.params["args"] == {"behaviour": "ready"}
        assert "--no-respawn" in job.spec.argv
    finally:
        running.close()


def test_a_daemon_of_every_onboard_unit_launches_them_as_one_launch(tmp_path, run_dir):  # noqa: F811
    running = _daemon(tmp_path, startup.StartupSpec(system=SYSTEM_ID))
    try:
        view = _wait_startup(running)
        assert [unit["compute_unit"] for unit in view["compute_units"]] == ["main_ecu", "sub_ecu"]
        assert {unit["state"] for unit in view["compute_units"]} == {"started"}
        sessions = _sessions(running)
        assert sessions["main_ecu"]["launch"] == sessions["sub_ecu"]["launch"]
    finally:
        running.close()


def test_a_later_launch_takes_the_agnocast_settings_of_the_startup_launch(tmp_path, run_dir):  # noqa: F811
    spec = startup.StartupSpec(
        system=SYSTEM_ID, compute_units=("main_ecu",), agnocast=True, rclcpp_nodes=("/demo/talker", "/demo/other_mode")
    )
    running = _daemon(tmp_path, spec)
    node = {"entity_type": "node", "path": "/demo/talker", "launched": True}
    path = next(running.daemon.install_root.rglob("Runtime.json"))
    structure = json.loads(path.read_text())
    path.write_text(json.dumps({**structure, "data": {"path": "/", "children": [node]}}))

    def launched(**params):
        params = {"system": SYSTEM_ID, "mode": "Runtime", "compute_unit": "sub_ecu", **params}
        status, body = running.rpc({"method": "launch.start", "params": params})
        assert status == 200, body
        asked = running.daemon.jobs.get(body["result"]["job"]).spec.params
        running.rpc({"method": "launch.shutdown", "params": {"compute_unit": "sub_ecu"}})
        deadline = time.time() + 10
        while running.daemon.launch.session("sub_ecu").active and time.time() < deadline:
            time.sleep(0.05)
        return asked["agnocast"], asked["rclcpp_nodes"]

    try:
        _wait_startup(running)
        assert launched() == (True, ["/demo/talker"])
        assert launched(agnocast=False, rclcpp_nodes=[]) == (False, [])
    finally:
        running.close()


def test_a_startup_launch_pins_the_nodes_its_mode_launches(tmp_path, run_dir):  # noqa: F811
    install = _install_tree(tmp_path, compute_units=UNITS)
    path = next(install.rglob("Runtime.json"))
    node = {"entity_type": "node", "path": "/demo/talker", "launched": True}
    structure = json.loads(path.read_text())
    path.write_text(json.dumps({**structure, "data": {"path": "/", "children": [node]}}))
    site = startup.StartupSpec(
        system=SYSTEM_ID, mode="Other", agnocast=True, rclcpp_nodes=("/demo/talker", "/demo/other_mode")
    )
    spec = startup.with_flags(site, system=None, mode="Runtime", deploy=None, args=(), respawn=None)
    running = _Running(
        install,
        launch_env=_launch_env(_fake_launcher(tmp_path)),
        startup_spec=spec,
        heartbeat_s=60,
        served_units=["main_ecu"],
    )
    try:
        (unit,) = _wait_startup(running)["compute_units"]
        params = running.daemon.jobs.get(unit["job"]).spec.params
        assert (params["agnocast"], params["rclcpp_nodes"]) == (True, ["/demo/talker"])
    finally:
        running.close()


def test_a_startup_launch_pins_a_launch_file_the_subsystem_adds(tmp_path, run_dir):  # noqa: F811
    install = _install_tree(tmp_path, compute_units=UNITS)
    _subsystem(install)
    spec = startup.StartupSpec(system=f"{PKG}:{SUBSYSTEM}", agnocast=True, rclcpp_nodes=("/params", "/other"))
    running = _Running(install, launch_env=_launch_env(_fake_launcher(tmp_path)), startup_spec=spec, heartbeat_s=60)
    try:
        (unit,) = _wait_startup(running)["compute_units"]
        assert running.daemon.jobs.get(unit["job"]).spec.params["rclcpp_nodes"] == ["/params"]
    finally:
        running.close()


def test_a_startup_launch_reports_what_it_could_not_start(tmp_path, run_dir):  # noqa: F811
    spec = startup.StartupSpec(system=SYSTEM_ID, compute_units=("main_ecu", "sub_ecu"))
    running = _daemon(tmp_path, spec, served_units=["main_ecu"])
    try:
        view = _wait_startup(running)
        states = {unit["compute_unit"]: unit for unit in view["compute_units"]}
        assert states["main_ecu"]["state"] == "started"
        assert states["sub_ecu"]["state"] == "failed" and "sub_ecu" in states["sub_ecu"]["error"]
    finally:
        running.close()


@pytest.mark.parametrize(
    "spec, served, message",
    [
        (startup.StartupSpec(system=f"{PKG}:Absent"), ["main_ecu"], "Absent"),
        (startup.StartupSpec(system=SYSTEM_ID), [], "no compute unit"),
    ],
)
def test_a_startup_launch_without_a_system_or_a_unit_fails_and_the_daemon_serves(
    tmp_path, run_dir, spec, served, message  # noqa: F811
):
    running = _daemon(tmp_path, spec, served_units=served)
    try:
        view = _wait_startup(running)
        assert message in view["error"] and view["compute_units"] == []
        assert _sessions(running) == {}
    finally:
        running.close()


def test_a_unit_refused_by_the_launch_is_reported_as_failed(tmp_path, run_dir):  # noqa: F811
    running = _daemon(tmp_path, startup.StartupSpec(system=SYSTEM_ID, mode="Absent"), served_units=["main_ecu"])
    try:
        view = _wait_startup(running)
        assert view["compute_units"][0]["state"] == "failed" and "Absent" in view["compute_units"][0]["error"]
    finally:
        running.close()


def test_a_daemon_started_again_keeps_the_running_launch_of_its_startup_units(tmp_path, run_dir):  # noqa: F811
    spec = startup.StartupSpec(system=SYSTEM_ID, args={"behaviour": "ready"})
    first = _daemon(tmp_path, spec, served_units=["main_ecu"])
    assert _wait_startup(first)["compute_units"][0]["state"] == "started"
    pid = first.daemon.launch.active_session("main_ecu").job.pid
    first.abandon()
    second = _Running(
        first.daemon.install_root,
        port=first.port,
        launch_env=first.daemon.launch.env,
        startup_spec=spec,
        heartbeat_s=60,
        served_units=["main_ecu"],
    )
    try:
        view = _wait_startup(second)
        assert [(unit["compute_unit"], unit["state"]) for unit in view["compute_units"]] == [("main_ecu", "running")]
        job = second.daemon.jobs.get(view["compute_units"][0]["job"])
        assert job.adopted and job.pid == pid
        second.rpc({"method": "launch.shutdown", "params": {"compute_unit": "main_ecu"}})
    finally:
        second.close()
        first.discard()


def test_the_startup_view_follows_the_launch_of_each_unit():
    outcomes = {}
    key = ("main_ecu", SYSTEM_ID, "Runtime")

    async def units(system):
        return ["main_ecu"], "Runtime"

    async def start(params):
        return {"job": "launch-1"}

    launch = startup.StartupLaunch(
        startup.StartupSpec(system=SYSTEM_ID), units, start, outcome=lambda *of: outcomes.get(of)
    )
    asyncio.run(launch.run())

    def unit():
        view = launch.to_view()["compute_units"][0]
        return view["job"], view["state"], view["error"], view["exit_code"], view["failed_members"]

    failed = [{"path": "/demo/filter", "error": "no plugin"}]
    assert unit() == ("launch-1", "started", None, None, [])
    outcomes[key] = {"job": "launch-1", "active": True, "exit_code": None, "failed_members": failed}
    assert unit() == ("launch-1", "started", None, None, failed)
    outcomes[key] = {"job": "launch-1", "active": False, "exit_code": 1, "failed_members": failed}
    assert unit() == ("launch-1", "ended", "the launch ended with exit code 1", 1, failed)
    outcomes[key] = {"job": "launch-1", "active": False, "exit_code": 0, "failed_members": []}
    assert unit() == ("launch-1", "ended", None, 0, [])
    # Another launch of the unit took its place.
    outcomes[key] = {"job": "launch-2", "active": True, "exit_code": None, "failed_members": []}
    assert unit() == ("launch-2", "started", None, None, [])
    outcomes[key] = {"job": "launch-2", "active": False, "exit_code": 1, "failed_members": failed}
    assert unit() == ("launch-2", "ended", "the launch ended with exit code 1", 1, failed)


def test_a_unit_that_could_not_be_started_reports_its_later_launch():
    outcomes = {}

    async def units(system):
        return ["main_ecu"], "Runtime"

    async def start(params):
        raise startup.api.ApiError(startup.api.UNAVAILABLE, "no launcher")

    launch = startup.StartupLaunch(
        startup.StartupSpec(system=SYSTEM_ID), units, start, outcome=lambda *of: outcomes.get(of)
    )
    asyncio.run(launch.run())

    def unit():
        view = launch.to_view()["compute_units"][0]
        return view["job"], view["state"], view["error"], view["exit_code"]

    assert unit() == (None, "failed", "no launcher", None)
    key = ("main_ecu", SYSTEM_ID, "Runtime")
    outcomes[key] = {"job": "launch-1", "active": True, "exit_code": None, "failed_members": []}
    assert unit() == ("launch-1", "started", None, None)
    outcomes[key] = {"job": "launch-1", "active": False, "exit_code": 0, "failed_members": []}
    assert unit() == ("launch-1", "ended", None, 0)


def test_health_reports_a_startup_launch_that_ended(tmp_path, run_dir):  # noqa: F811
    spec = startup.StartupSpec(system=SYSTEM_ID, args={"behaviour": "ready"})
    running = _daemon(tmp_path, spec, served_units=["main_ecu"])
    try:
        assert _wait_startup(running)["compute_units"][0]["state"] == "started"
        running.rpc({"method": "launch.shutdown", "params": {"compute_unit": "main_ecu"}})
        deadline = time.time() + 10
        while (unit := _wait_startup(running)["compute_units"][0])["state"] != "ended":
            assert time.time() < deadline, unit
            time.sleep(0.05)
        params = {"system": SYSTEM_ID, "compute_unit": "main_ecu", "args": {"behaviour": "ready"}}
        relaunched = running.rpc({"method": "launch.start", "params": params})
        now = _wait_startup(running)["compute_units"][0]
        assert (now["state"], now["error"]) == ("started", None) and now["job"] != unit["job"], relaunched
    finally:
        running.close()


def _run_startup(spec, units, start, running=lambda unit: None):
    launch = startup.StartupLaunch(spec, units, start, running)
    asyncio.run(launch.run())
    return launch


def test_an_unexpected_error_fails_the_startup_launch_or_its_unit_and_the_rest_starts():
    async def broken_units(system):
        raise RuntimeError("export unreadable")

    launch = _run_startup(startup.StartupSpec(system=SYSTEM_ID), broken_units, None)
    assert launch.done and launch.error == "export unreadable"

    async def units(system):
        return ["main_ecu", "sub_ecu"], "Runtime"

    async def start(params):
        if params["compute_unit"] == "main_ecu":
            raise OSError("no run directory")
        return {"job": "launch-1"}

    launch = _run_startup(startup.StartupSpec(system=SYSTEM_ID), units, start)
    assert launch.done and launch.error is None
    assert [(unit["state"], unit["error"]) for unit in launch.units] == [
        ("failed", "no run directory"),
        ("started", None),
    ]


@pytest.mark.parametrize("mode, kept_as_is", [("Runtime", True), ("Debug", False)])
def test_a_kept_launch_is_compared_with_the_default_mode_of_a_startup_launch_naming_none(mode, kept_as_is):
    async def units(system):
        return ["main_ecu"], "Runtime"

    def running(unit):
        return {"system": SYSTEM_ID, "mode": mode, "deploy": None, "job": "launch-1"}

    records = []
    handler = logging.Handler()
    handler.emit = records.append
    startup.logger.addHandler(handler)
    try:
        launch = _run_startup(startup.StartupSpec(system=SYSTEM_ID), units, None, running)
    finally:
        startup.logger.removeHandler(handler)
    assert launch.units[0]["state"] == "running"
    assert any(record.levelno == logging.WARNING for record in records) is not kept_as_is
