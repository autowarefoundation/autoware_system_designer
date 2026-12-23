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

"""CLI entry: launch a system_structure JSON via the actor runtime.

Each member of the system runs as its own supervised subprocess, with composable nodes loaded
directly via the ``composition_interfaces/srv/LoadNode`` service.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from ._impl.core.aio import cancel_and_wait
from ._impl.core.commands import MemberStates, RuntimeCommands
from ._impl.core.config import ActorConfig
from ._impl.core.control_channel import ControlChannel
from ._impl.core.coordinator import ensure_output_dir
from ._impl.core.domain import apply_domain_id, launch_domain
from ._impl.core.stdin_console import COMMANDS as CONSOLE_COMMANDS
from ._impl.core.stdin_console import run_console
from ._impl.measure.clock import CLOCK_AUTO, CLOCK_CHOICES
from ._impl.measure.monitor import RateMonitor, RatesRecorder
from ._impl.measure.node_graph import NodeGraph
from ._impl.measure.session import TRACE_SUBDIR, MeasureOptions, MeasureSession, default_latency_out
from ._impl.measure.tracer import TracerArming, TracerSwitches, locate_tracer
from ._impl.replay.middleware import replay_middleware
from ._impl.ros2.builder import populate_builder
from ._impl.ros2.common.substitutions import bind_variables, resolve_argument_values, unresolved_var_names
from ._impl.ros2.launching_side import add_launching_side
from ._impl.ros2.operation_mode import OperationModeGuard
from .agnocast import AgnocastError, AgnocastLaunch, apply_agnocast, check_pinned, preflight, set_switch
from .control_protocol import DEFAULT_POLICY, GUARD_POLICY, POLICIES
from .debug_level import DEBUG_LEVELS, apply_debug_level
from .export_tree import manifest_path, read_manifest
from .rates_record import RATES_FILE
from .run_log import LAUNCH_LOGS, LOG_BASE, RUN_MANIFEST, write_run_exit, write_run_manifest
from .structure import is_launched, load_structure

logger = logging.getLogger("autoware_system_designer")


_NODE_PREFIX = re.compile(r"^\[([^\]]+)\] (.*)", re.DOTALL)


def _deploy_arguments(
    manifest: Mapping[str, Any],
    deploy: Optional[str],
    overrides: Mapping[str, str],
) -> dict[str, str]:
    """Argument bindings for one deploy variant, with ``--arg`` values layered on top.

    The launch arguments of a subsystem start from their defaults.
    """
    variants = {v.get("name"): v for v in manifest.get("deploy_variants", []) if isinstance(v, dict)}
    arguments: dict[str, str] = {
        item["name"]: str(item["default"])
        for item in subsystem_record(manifest).get("arguments", [])
        if isinstance(item, dict) and item.get("name") and item.get("default") is not None
    }
    if deploy is not None:
        variant = variants.get(deploy)
        if variant is None:
            known = ", ".join(sorted(n for n in variants if n)) or "none"
            raise RuntimeError(f"Unknown deploy variant {deploy!r}; available: {known}")
        for item in variant.get("arguments", variant.get("variables", [])):
            if isinstance(item, dict) and item.get("name"):
                arguments[item["name"]] = str(item.get("value", ""))
    arguments.update({k: str(v) for k, v in overrides.items()})
    return resolve_argument_values(arguments)


def subsystem_record(manifest: Mapping[str, Any]) -> Mapping[str, Any]:
    """Launch-file interface a subsystem manifest carries; empty for a system."""
    record = manifest.get("subsystem")
    return record if isinstance(record, dict) else {}


def deploy_arguments(json_path: str, *, deploy: Optional[str], overrides: Mapping[str, str]) -> dict[str, str]:
    """Argument bindings of the export holding *json_path*."""
    return _deploy_arguments(read_manifest(Path(json_path)) or {}, deploy, overrides)


def _referenced_argument_names(entity: Mapping[str, Any], ecu: Optional[str]) -> set[str]:
    """Arguments still unbound in *entity* and below, the launched nodes of other compute units left out."""
    if ecu is not None and is_launched(entity) and entity.get("compute_unit") != ecu:
        return set()
    names = unresolved_var_names({key: value for key, value in entity.items() if key != "children"})
    for child in entity.get("children", []):
        if isinstance(child, Mapping):
            names |= _referenced_argument_names(child, ecu)
    return names


def _binding_hint(manifest: Mapping[str, Any], missing: set[str]) -> str:
    """How to bind *missing*: the deploy variants binding all of them, else ``--arg``."""
    variants = []
    for variant in manifest.get("deploy_variants", []):
        if not isinstance(variant, dict) or not variant.get("name"):
            continue
        items = variant.get("arguments", variant.get("variables", []))
        bound = {item.get("name") for item in items if isinstance(item, dict)}
        if missing <= bound:
            variants.append(variant["name"])
    if variants:
        return f"--deploy <{'|'.join(variants)}>"
    return " ".join(f"--arg {name}=VALUE" for name in sorted(missing))


def bind_deploy_arguments(
    data: Any,
    json_path: str,
    *,
    deploy: Optional[str],
    overrides: Mapping[str, str],
    ecu: Optional[str] = None,
) -> Any:
    """Resolve the system arguments a structure leaves as ``$(var ...)``.

    Every argument the launched part references must be bound: the whole structure, or one compute unit
    when *ecu* is given.
    """
    manifest = read_manifest(Path(json_path))
    if deploy is not None and manifest is None:
        raise RuntimeError(f"--deploy {deploy!r} needs the export manifest {manifest_path(Path(json_path))}, not found")
    arguments = _deploy_arguments(manifest or {}, deploy, overrides)
    if arguments:
        logger.info("deploy arguments: %s", ", ".join(f"{k}={v}" for k, v in sorted(arguments.items())))
    resolved = bind_variables(data, arguments)
    tree = resolved.get("data") if isinstance(resolved, Mapping) else None
    if isinstance(tree, Mapping):
        rest = {key: value for key, value in resolved.items() if key != "data"}
        missing = unresolved_var_names(rest) | _referenced_argument_names(tree, ecu)
    else:
        missing = unresolved_var_names(resolved)
    if missing:
        scope = f"compute unit {ecu} of " if ecu is not None else ""
        raise RuntimeError(
            f"Unbound system argument(s) in {scope}{json_path}: {', '.join(sorted(missing))}; "
            f"bind them with {_binding_hint(manifest or {}, missing)}."
        )
    return resolved


def bind_launching_side(
    data: dict[str, Any],
    json_path: str,
    *,
    deploy: Optional[str],
    overrides: Mapping[str, str],
) -> None:
    """Adds the launching side of a subsystem to its structure *data*, the arguments bound; a system gets nothing."""
    manifest = read_manifest(Path(json_path)) or {}
    record = subsystem_record(manifest)
    if not record:
        return
    try:
        add_launching_side(data, record, _deploy_arguments(manifest, deploy, overrides))
    except ValueError as exc:
        raise RuntimeError(f"{json_path}: {exc}; bind them with --arg NAME=VALUE.") from exc


def parse_arg_overrides(items: Optional[Sequence[str]]) -> dict[str, str]:
    overrides: dict[str, str] = {}
    for item in items or []:
        name, sep, value = item.partition("=")
        if not sep or not name:
            raise SystemExit(f"--arg expects NAME=VALUE, got {item!r}")
        overrides[name] = value
    return overrides


class _ShortNameFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        m = _NODE_PREFIX.match(msg)
        if m:
            record.short_name = f"Autoware Runtime {m.group(1)}"
            record.msg = m.group(2)
            record.args = ()
        else:
            record.short_name = "Autoware Runtime"
        return True


def launch_from_json(
    json_path: str,
    *,
    ecu: Optional[str] = None,
    deploy: Optional[str] = None,
    arguments: Optional[Mapping[str, str]] = None,
    output_dir: Optional[Path] = None,
    respawn: bool = False,
    respawn_delay: float = 1.0,
    max_respawn_attempts: Optional[int] = None,
    graceful_shutdown_timeout: float = 5.0,
    interactive: bool = False,
    measure: Optional[MeasureOptions] = None,
    control: Optional[Path] = None,
    control_policy: str = DEFAULT_POLICY,
    tracer: bool = True,
    launch_id: Optional[str] = None,
    tracer_flags: Optional[dict[str, bool]] = None,
    debug_level: Optional[str] = None,
    agnocast: Optional[bool] = None,
    rclcpp_nodes: Sequence[str] = (),
) -> int:
    data = load_structure(json_path)
    data = bind_deploy_arguments(data, json_path, deploy=deploy, overrides=arguments or {}, ecu=ecu)
    bind_launching_side(data["data"], json_path, deploy=deploy, overrides=arguments or {})

    # The runtime's own endpoints read the process environment, the members inherit it.
    domain = launch_domain(data, ecu)
    domain_variable = replay_middleware().domain_id_variable
    replaced = apply_domain_id(domain, os.environ, domain_variable)
    if domain.name is not None:
        logger.info(
            "communication domain %s%s",
            domain.name,
            (
                ""
                if domain.id is None or not domain_variable
                else f": {domain_variable}={domain.id}" + (f" (the environment had {replaced})" if replaced else "")
            ),
        )

    out_dir = output_dir or ensure_output_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    logger.info("logs: %s", out_dir)
    try:
        # Before a lower debug level leaves out nodes a launch may pin.
        check_pinned(data, rclcpp_nodes)
    except AgnocastError as exc:
        logger.error("%s", exc)
        return 2
    if debug_level is not None:
        try:
            apply_debug_level(data, debug_level, json_path, out_dir)
        except ValueError as exc:
            logger.error("%s", exc)
            return 2
    on_agnocast: Optional[AgnocastLaunch] = None
    try:
        # Set on the runtime's environment, which the members inherit.
        if set_switch(os.environ, agnocast):
            on_agnocast = apply_agnocast(data, os.environ, ecu=ecu, pinned=rclcpp_nodes)
            if on_agnocast.members:
                preflight(os.environ)
    except AgnocastError as exc:
        logger.error("%s", exc)
        return 2
    agnocast_record = None if on_agnocast is None else on_agnocast.as_dict()

    # The tracer is armed on every launch: counters feed live rates, a measure window adds event records.
    arming: Optional[TracerArming] = None
    if tracer or measure is not None:
        try:
            arming = TracerArming(locate_tracer(), out_dir / TRACE_SUBDIR, flags=tracer_flags)
        except FileNotFoundError as exc:
            if measure is not None:
                raise
            logger.warning("tracer not armed, no live rates or measurement: %s", exc)
    graph: Optional[NodeGraph] = None
    latency_out: Optional[Path] = None
    if arming is not None:
        graph = NodeGraph.from_system_structure(data, ecu=ecu)
        mode = graph.mode or Path(json_path).stem
        options = measure or MeasureOptions(auto_open=False)
        latency_out = options.latency_out or default_latency_out(
            mode, Path(json_path), out_dir, launch=launch_id, unit=ecu
        )

    config = ActorConfig(
        respawn_enabled=respawn,
        respawn_delay=respawn_delay,
        max_respawn_attempts=max_respawn_attempts,
        output_dir=out_dir,
        graceful_shutdown_timeout=graceful_shutdown_timeout,
    )

    async def _run() -> int:
        builder, worker = populate_builder(data["data"], ecu=ecu, config=config)
        session: Optional[MeasureSession] = None
        monitor: Optional[RateMonitor] = None
        switches: Optional[TracerSwitches] = None
        # A unit without members has nothing to trace, measure or rate.
        traced = arming if builder.names() else None
        if arming is not None and traced is None:
            logger.info("no members on this unit: no tracer, measurement or rates")
        if traced is not None and graph is not None and latency_out is not None:
            arming.install(builder)
            monitor = RateMonitor(arming.trace_dir, graph)
            switches = TracerSwitches(arming.control, arming.fixed)
            session = MeasureSession(
                graph,
                worker,
                options,
                arming=arming,
                latency_out=latency_out,
                mode=graph.mode or Path(json_path).stem,
                labels={k: v for k, v in (("launch", launch_id), ("compute_unit", ecu)) if v},
                monitor=monitor,
                switches=switches,
            )
            session.install(builder)
        states = MemberStates()
        states.install(builder)
        coord = builder.build()
        try:
            write_run_manifest(
                out_dir,
                json_path=json_path,
                data=data,
                ecu=ecu,
                deploy=deploy,
                members=coord.names(),
                launch=launch_id,
                communication_domain=domain.name,
                domain_id=domain.id,
                agnocast=agnocast_record,
            )
        except OSError as exc:
            logger.warning("cannot write %s: %s", out_dir / RUN_MANIFEST, exc)
        console_task = None
        channel: Optional[ControlChannel] = None
        recorder: Optional[RatesRecorder] = None
        recorder_task = None
        try:
            if monitor is not None:
                recorder = RatesRecorder(monitor, out_dir / RATES_FILE)
                recorder_task = asyncio.ensure_future(recorder.run())
            await worker.start()
            guard = None
            if (interactive or control is not None) and control_policy == GUARD_POLICY:
                guard = OperationModeGuard(worker)
                await guard.install()
            commands = RuntimeCommands(coord, states, measure=session, monitor=monitor, guard=guard, switches=switches)
            if control is not None:
                channel = ControlChannel(
                    commands,
                    states,
                    socket_path=control,
                    log_dir=out_dir,
                    policy=control_policy,
                    agnocast=agnocast_record,
                )
                await channel.start()
            if interactive:
                console_task = asyncio.ensure_future(run_console(commands))
            return await coord.run()
        finally:
            if console_task is not None and not console_task.done():
                console_task.cancel()
                try:
                    await asyncio.wait_for(console_task, timeout=0.5)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    pass
            if channel is not None:
                await channel.close()
            await cancel_and_wait(recorder_task)
            if recorder is not None:
                recorder.close()
            if monitor is not None:
                monitor.close()
            await worker.stop()

    try:
        return asyncio.run(_run())
    except KeyboardInterrupt:
        logger.info("shutdown via KeyboardInterrupt (signal arrived before actor runtime was ready)")
        return 130


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Launch an Autoware system from a system_structure JSON file " "under per-process supervision."
    )
    parser.add_argument(
        "json_file",
        help="Path to system_structure JSON " "(e.g. .../system_structure/LoggingSimulation.json)",
    )
    parser.add_argument(
        "--compute-unit",
        default=None,
        help="Only launch nodes whose compute_unit matches this value "
        "(e.g. main_ecu, dummy_ecu). When omitted, all nodes are launched.",
    )
    parser.add_argument(
        "--deploy",
        default=None,
        help="Deploy variant from the export's deployment.json whose arguments bind "
        "the system arguments ($(var ...)).",
    )
    parser.add_argument(
        "--arg",
        action="append",
        metavar="NAME=VALUE",
        default=None,
        help="Bind one system argument directly; overrides the deploy variant's value. Repeatable.",
    )
    parser.add_argument(
        "--launch-id",
        metavar="ID",
        default=None,
        help="Launch this run belongs to, recorded in run.json. The runs of a system's compute units "
        "launched together carry one id.",
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=None,
        help="Directory of the run's per-node log output. Default: a fresh timestamped folder under "
        f"{LOG_BASE / LAUNCH_LOGS}.",
    )
    parser.add_argument(
        "--debug-level",
        choices=DEBUG_LEVELS,
        default=None,
        help="Launch at this debug level, at or below the one the system structure was built at: 'local' keeps "
        "debug topics off the domain bridges, 'off' also launches no debug node; parameters defaulting to "
        "${debug} follow. Default: the built level.",
    )
    parser.add_argument(
        "--agnocast",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Run the nodes built with agnocast on it, the composable ones as processes of their own. A launch that "
        "cannot start on agnocast ends. Default: as the ENABLE_AGNOCAST environment variable says.",
    )
    parser.add_argument(
        "--rclcpp-node",
        action="append",
        metavar="PATH",
        default=None,
        help="Keep the node, container or launch file of this path on rclcpp while agnocast is on; a composable node "
        "keeps its whole container there. Repeatable.",
    )
    parser.add_argument(
        "--respawn",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Restart processes that exit non-cleanly and retry failed component loads (default: on; "
        "--no-respawn leaves the processes exited and ends the run at a failed load).",
    )
    parser.add_argument(
        "--respawn-delay",
        type=float,
        default=1.0,
        help="Seconds to wait before respawning (default: 1.0).",
    )
    parser.add_argument(
        "--max-respawn-attempts",
        type=int,
        default=None,
        help="Cap on consecutive respawn attempts and on the retries of a component load (default: unlimited).",
    )
    parser.add_argument(
        "--graceful-shutdown-timeout",
        type=float,
        default=5.0,
        help="Seconds to wait after SIGINT before escalating to SIGKILL " "(default: 5.0).",
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Read commands from stdin while running: "
        + ", ".join(" ".join(usage.split()) for usage, _ in CONSOLE_COMMANDS if not usage.startswith("help"))
        + ".",
    )
    parser.add_argument(
        "--control",
        type=Path,
        default=None,
        metavar="SOCKET",
        help="Serve the control channel on this Unix socket: member states and logs out, "
        "the console command set in, as JSON lines.",
    )
    parser.add_argument(
        "--control-policy",
        default=DEFAULT_POLICY,
        choices=POLICIES,
        help="guard refuses stop, restart, kill and shutdown while the operation mode is autonomous "
        "(default); open does not interlock.",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
    )
    measure_group = parser.add_argument_group(
        "system measurement",
        "The rcl tracer is preloaded into every process: it counts publishes, takes and timer fires "
        "for live rates, and records events during a measurement window, which is analyzed into "
        "node process time, topic communication and event chains in a latency file.",
    )
    measure_group.add_argument(
        "--no-tracer",
        action="store_true",
        help="Do not preload the tracer: no live rates and no measurement window.",
    )
    measure_group.add_argument(
        "--trace-sizes",
        action="store_true",
        help="Sample the serialized size of one message per publisher and second for the whole run "
        "(computed from the message type inside the nodes, without serializing; off by default, "
        "switchable while running).",
    )
    measure_group.add_argument(
        "--trace-ages",
        action="store_true",
        help="Count message stamp ages (publish or take time minus header.stamp or stamp) for the whole run "
        "(inside the nodes; off by default, switchable while running).",
    )
    measure_group.add_argument(
        "--measure",
        action="store_true",
        help="Open the measurement window once the system is stable (every actor started, then every design "
        "node with an output published or no new publisher for 30 s; at most 600 s); without it the window "
        "opens on 'measure start'. The window also records message sizes and stamp ages.",
    )
    measure_group.add_argument(
        "--measure-duration",
        type=float,
        default=None,
        metavar="S",
        help="Close the window after S seconds (after the settle time, at most 1800) and shut the system "
        "down; the analysis runs in a process of its own once the actors have terminated.",
    )
    measure_group.add_argument(
        "--measure-settle",
        type=float,
        default=5.0,
        metavar="S",
        help="Seconds after the window opens excluded from the analysis (default: 5).",
    )
    measure_group.add_argument(
        "--measure-keep-running",
        action="store_true",
        help="With --measure-duration, keep the system running after the analysis.",
    )
    measure_group.add_argument(
        "--no-probe",
        action="store_true",
        help="Do not add probe subscriptions on intra-process-only topics.",
    )
    measure_group.add_argument(
        "--measure-clock",
        default=CLOCK_AUTO,
        choices=CLOCK_CHOICES,
        help="Time base of durations and rates: ros when the system runs on /clock (use_sim_time), "
        "wall otherwise; auto picks by the trace (default).",
    )
    measure_group.add_argument(
        "--latency-out",
        type=Path,
        default=None,
        metavar="FILE",
        help="Latency file to write, JSON. Default: a new record latency/<Mode>/<stamp>.json of the export "
        "under the record root ($AUTOWARE_SYSTEM_DESIGNER_RECORD_DIR, else ~/.autoware/system_designer/records), "
        "else <log-dir>/latency/<Mode>_latency.json.",
    )
    return parser


def setup_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.addFilter(_ShortNameFilter())
    handler.setFormatter(logging.Formatter("[%(asctime)s] %(short_name)s - %(message)s", datefmt="%H:%M:%S"))
    logging.root.setLevel(getattr(logging, level))
    logging.root.addHandler(handler)


def main() -> None:
    args = _build_parser().parse_args()

    measure: Optional[MeasureOptions] = None
    if args.measure or args.measure_duration is not None:
        measure = MeasureOptions(
            duration=args.measure_duration,
            settle=args.measure_settle,
            probe=not args.no_probe,
            keep_running=args.measure_keep_running,
            latency_out=args.latency_out,
            clock=args.measure_clock,
        )

    setup_logging(args.log_level)

    # A launch that raises ends as 1, the status of an uncaught exception.
    code = 1
    try:
        code = launch_from_json(
            args.json_file,
            ecu=args.compute_unit,
            deploy=args.deploy,
            arguments=parse_arg_overrides(args.arg),
            output_dir=args.log_dir,
            respawn=args.respawn,
            respawn_delay=args.respawn_delay,
            max_respawn_attempts=args.max_respawn_attempts,
            graceful_shutdown_timeout=args.graceful_shutdown_timeout,
            interactive=args.interactive,
            measure=measure,
            control=args.control,
            control_policy=args.control_policy,
            tracer=not args.no_tracer,
            launch_id=args.launch_id,
            tracer_flags={"sizes": args.trace_sizes, "ages": args.trace_ages},
            debug_level=args.debug_level,
            agnocast=args.agnocast,
            rclcpp_nodes=args.rclcpp_node or (),
        )
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else int(exc.code is not None)
        raise
    finally:
        if args.log_dir:
            try:
                write_run_exit(Path(args.log_dir), code)
            except OSError as exc:
                logger.warning("cannot record the exit code in %s: %s", args.log_dir, exc)
    sys.exit(code)
