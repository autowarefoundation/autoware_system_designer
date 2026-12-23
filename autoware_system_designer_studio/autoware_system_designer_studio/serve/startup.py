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

"""Startup launch of a daemon: the launch it starts on its own compute units once it serves.

A daemon kept by a service manager launches its units without a client. The launch is named by
the ``startup`` block of the site file and by the ``--startup-*`` flags, which replace the block
field by field. Each unit is started as a ``launch.start`` request, so a startup launch is a
launch like any other to every client. A unit whose launch already runs, adopted from a previous
daemon, is kept as it is.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from typing import Any, Awaitable, Callable, Mapping, Optional, Sequence

from autoware_system_designer_runtime.control_protocol import DEFAULT_POLICY, POLICIES

from . import api
from .launch import parse_args_param

logger = logging.getLogger(__name__)

SITE_STARTUP_KEY = "startup"

STATE_PENDING = "pending"
STATE_STARTED = "started"
STATE_RUNNING = "running"
STATE_FAILED = "failed"
STATE_ENDED = "ended"

_FIELDS = (
    "system",
    "mode",
    "deploy",
    "args",
    "compute_units",
    "policy",
    "respawn",
    "debug_level",
    "agnocast",
    "rclcpp_nodes",
)


class StartupConfigError(Exception):
    pass


@dataclass(frozen=True)
class StartupSpec:
    """The launch a daemon starts by itself; ``compute_units`` None means every unit local to it.
    Its processes that exit non-cleanly are respawned unless ``respawn`` is false. ``agnocast`` None leaves
    agnocast to the environment of the daemon; ``rclcpp_nodes`` stay off it."""

    system: str
    mode: Optional[str] = None
    deploy: Optional[str] = None
    args: Mapping[str, str] = field(default_factory=dict)
    compute_units: Optional[tuple[str, ...]] = None
    policy: str = DEFAULT_POLICY
    respawn: bool = True
    debug_level: Optional[str] = None
    agnocast: Optional[bool] = None
    rclcpp_nodes: tuple[str, ...] = ()

    def to_view(self) -> dict[str, Any]:
        return {
            "system": self.system,
            "mode": self.mode,
            "deploy": self.deploy,
            "args": dict(self.args),
            "policy": self.policy,
            "respawn": self.respawn,
            "debug_level": self.debug_level,
            "agnocast": self.agnocast,
            "rclcpp_nodes": list(self.rclcpp_nodes),
        }


def _name(block: Mapping[str, Any], key: str) -> Optional[str]:
    value = block.get(key)
    if value is not None and not (isinstance(value, str) and value):
        raise StartupConfigError(f"{key} must be a name")
    return value


def parse_block(block: Any) -> Optional[StartupSpec]:
    """The startup launch of a site file's ``startup`` block; None for an absent block."""
    if block is None:
        return None
    if not isinstance(block, dict):
        raise StartupConfigError("must be a mapping")
    unknown = sorted(str(key) for key in block if key not in _FIELDS)
    if unknown:
        raise StartupConfigError(f"unknown key(s) {', '.join(unknown)}")
    system = _name(block, "system")
    if system is None:
        raise StartupConfigError("system is required")
    units = block.get("compute_units")
    if units is not None and not (isinstance(units, list) and units and all(isinstance(u, str) for u in units)):
        raise StartupConfigError("compute_units must be a list of compute unit names")
    policy = _name(block, "policy") or DEFAULT_POLICY
    if policy not in POLICIES:
        raise StartupConfigError(f"policy must be one of {', '.join(POLICIES)}")
    respawn = block.get("respawn", True)
    if not isinstance(respawn, bool):
        raise StartupConfigError("respawn must be true or false")
    agnocast = block.get("agnocast")
    if agnocast is not None and not isinstance(agnocast, bool):
        raise StartupConfigError("agnocast must be true or false")
    try:
        args = parse_args_param(block.get("args"))
        rclcpp_nodes = api.paths_param(block, "rclcpp_nodes")
    except api.ApiError as exc:
        raise StartupConfigError(exc.message) from exc
    return StartupSpec(
        system=system,
        mode=_name(block, "mode"),
        deploy=_name(block, "deploy"),
        args=args,
        compute_units=None if units is None else tuple(units),
        policy=policy,
        respawn=respawn,
        debug_level=_name(block, "debug_level"),
        agnocast=agnocast,
        rclcpp_nodes=tuple(rclcpp_nodes),
    )


def parse_arg(text: str) -> tuple[str, str]:
    """(name, value) of a ``--startup-arg NAME=VALUE``."""
    name, sep, value = text.partition("=")
    if not sep:
        raise StartupConfigError(f"startup argument {text!r} must be NAME=VALUE")
    try:
        return next(iter(parse_args_param({name: value}).items()))
    except api.ApiError as exc:
        raise StartupConfigError(exc.message) from exc


def with_flags(
    site: Optional[StartupSpec],
    *,
    system: Optional[str],
    mode: Optional[str],
    deploy: Optional[str],
    args: Sequence[tuple[str, str]],
    respawn: Optional[bool],
) -> Optional[StartupSpec]:
    """The site file's startup launch with the flags over it; the flags alone name one by their system."""
    if site is None and system is None:
        if mode is not None or deploy is not None or args or respawn is not None:
            raise StartupConfigError("a startup launch needs its system (--startup-system, or the site file's)")
        return None
    spec = StartupSpec(system=system) if site is None else site
    return replace(
        spec,
        system=system or spec.system,
        mode=mode or spec.mode,
        deploy=deploy or spec.deploy,
        args={**spec.args, **dict(args)},
        respawn=spec.respawn if respawn is None else respawn,
    )


class StartupLaunch:
    """One run of a startup launch. ``units`` gives the units of the system local to the daemon and the
    system's default mode, ``start`` handles a ``launch.start`` request, ``running`` gives the view of a
    unit's running launch, ``outcome`` what became of the last launch of a unit, system and mode (``job``,
    ``active``, ``exit_code``, ``failed_members``)."""

    def __init__(
        self,
        spec: StartupSpec,
        units: Callable[[str], Awaitable[tuple[list[str], Optional[str]]]],
        start: api.Handler,
        running: Callable[[str], Optional[dict[str, Any]]] = lambda unit: None,
        outcome: Callable[[str, str, str], Optional[dict[str, Any]]] = lambda unit, system, mode: None,
    ) -> None:
        self.spec = spec
        self._units = units
        self._start = start
        self._running = running
        self._outcome = outcome
        self.done = False
        self.error: Optional[str] = None
        self.units: list[dict[str, Any]] = []
        self._launched: dict[str, tuple[str, str]] = {}  # compute unit -> system id and mode it is launched with

    def to_view(self) -> dict[str, Any]:
        units = [self._unit_view(entry) for entry in self.units]
        return {**self.spec.to_view(), "done": self.done, "error": self.error, "compute_units": units}

    def _unit_view(self, entry: dict[str, Any]) -> dict[str, Any]:
        """The unit's entry with the present state of its launch, or of the one that took its place."""
        launched = self._launched.get(entry["compute_unit"])
        outcome = None if launched is None else self._outcome(entry["compute_unit"], *launched)
        if outcome is None:
            return {**entry, "exit_code": None, "failed_members": []}
        view = {**entry, **{key: outcome[key] for key in ("job", "exit_code", "failed_members")}}
        if outcome["job"] != entry["job"]:
            view.update(state=STATE_STARTED, error=None)
        if not outcome["active"]:
            view["state"] = STATE_ENDED
            code = outcome["exit_code"]
            if code is None:
                view["error"] = "the launch ended without an exit code"
            elif code != 0:
                view["error"] = f"the launch ended with exit code {code}"
        return view

    async def run(self) -> None:
        try:
            await self._run()
        except Exception as exc:  # noqa: BLE001 - reported in health.startup; the daemon keeps serving
            logger.exception("startup launch failed")
            self._fail(str(exc) or type(exc).__name__)

    async def _run(self) -> None:
        spec = self.spec
        try:
            local, default_mode = await self._units(spec.system)
        except api.ApiError as exc:
            self._fail(exc.message)
            return
        mode = spec.mode or default_mode
        wanted = list(spec.compute_units) if spec.compute_units is not None else local
        if not wanted:
            self._fail(f"{spec.system} has no compute unit on this daemon")
            return
        self.units = [{"compute_unit": unit, "state": STATE_PENDING, "job": None, "error": None} for unit in wanted]
        for entry in self.units:
            unit = entry["compute_unit"]
            if unit not in local:
                self._fail_unit(entry, f"{unit!r} is no compute unit of {spec.system} on this daemon")
                continue
            running = self._running(unit)
            if running is not None:
                entry.update(state=STATE_RUNNING, job=running.get("job"))
                self._launched[unit] = (running.get("system"), running.get("mode"))
                if (running.get("system"), running.get("mode"), running.get("deploy")) != (
                    spec.system,
                    mode,
                    spec.deploy,
                ):
                    logger.warning(
                        "startup launch: kept %s running %s %s (deploy %s), not the startup launch",
                        unit,
                        running.get("system"),
                        running.get("mode"),
                        running.get("deploy"),
                    )
                else:
                    logger.info("startup launch: kept the running launch of %s (job %s)", unit, entry["job"])
                continue
            params = {**spec.to_view(), "compute_unit": unit}
            # The daemon gives a launch of this system the nodes the mode launches.
            del params["rclcpp_nodes"]
            self._launched[unit] = (spec.system, mode)
            try:
                session = await self._start({key: value for key, value in params.items() if value is not None})
            except api.ApiError as exc:
                self._fail_unit(entry, exc.message)
                continue
            except Exception as exc:  # noqa: BLE001 - one unit failing leaves the others to start
                logger.exception("startup launch of %s failed", unit)
                self._fail_unit(entry, str(exc) or type(exc).__name__)
                continue
            entry.update(state=STATE_STARTED, job=session.get("job"))
            logger.info("startup launch: started %s of %s (job %s)", unit, spec.system, entry["job"])
        self.done = True

    def _fail(self, message: str) -> None:
        self.error = message
        self.done = True
        logger.error("startup launch: %s", message)

    def _fail_unit(self, entry: dict[str, Any], message: str) -> None:
        entry.update(state=STATE_FAILED, error=message)
        logger.error("startup launch: %s", message)
