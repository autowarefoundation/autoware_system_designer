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

"""Measurement session: owns the window over an armed tracer and runs the analysis.

The tracer is armed at spawn (``TracerArming``); the session switches its event
recording, message-size sampling and stamp ages on when the window opens and off
when it closes (a switch fixed for the run stays on). Probe subscriptions are
attached when the window opens and removed when it closes.

A window opened at launch waits for the system to be stable: every member
started, then every design node with an output published once, or no further node
started publishing for ``stable_quiet`` seconds, at most ``stable_max`` seconds.

Lifecycle: ``armed`` → ``running`` → ``closed`` → ``analyzing`` → ``done`` | ``failed``.
Every transition is logged; while the window is open a heartbeat reports the phase,
the time left and the trace counters. A window closed by the shutdown is analyzed in a
process of its own (``analysis_job``); the session then stays ``analyzing`` and the
job's status file has the outcome. Listeners
get the session's ``view`` on every change of state or of what it waits for.
"""

from __future__ import annotations

import asyncio
import gc
import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from ... import records
from ...rates_record import NO_EXTRAS, Sample
from ...special_topics import special_topics
from ..core import events as ev
from ..core.aio import first_completed
from ..core.coordinator import Coordinator, CoordinatorBuilder
from . import analysis_job
from .chains import trace_chains
from .clock import CLOCK_AUTO, clock_for
from .monitor import RateMonitor
from .node_graph import NodeGraph
from .node_stats import NS_PER_S, ProcessExit, analyze
from .probe import ProbeResult, attach_probes, detach_probes, probe_topics
from .stamp_chains import trace_stamp_chains
from .timelines import trace_timelines
from .trace_reader import read_trace_dir, trace_dir_progress
from .tracer import (  # noqa: F401 - re-exported
    TRACE_CAPACITY_ENV,
    TRACE_DIR_ENV,
    TRACER_LIB_ENV,
    TRACER_PACKAGE,
    TracerArming,
    TracerSwitches,
    locate_tracer,
    tracer_env,
)
from .writer import build_latency_file, write_latency_file

logger = logging.getLogger(__name__)

TRACE_SUBDIR = "trace"
LATENCY_DIR_NAME = "latency"
DEFAULT_HEARTBEAT_S = 10.0
# The system is stable once no further node started publishing for this long.
STABLE_QUIET_S = 30.0
# A launch-opened window opens after this long whether or not the system is stable.
STABLE_MAX_S = 600.0
STABLE_POLL_S = 2.0
# Period of the counter readings inside the window, the span a peak load is taken over.
LOAD_READING_S = 1.0
# Tracer switches the window holds on while it is open.
WINDOW_SWITCHES = {"sizes": True, "ages": True}
# Longest analyzed window: the latest part of a recording that ran longer.
MAX_WINDOW_S = 1800.0


@dataclass
class MeasureOptions:
    duration: Optional[float] = None
    settle: float = 5.0
    probe: bool = True
    keep_running: bool = False
    latency_out: Optional[Path] = None
    heartbeat: float = DEFAULT_HEARTBEAT_S
    # Open the window once the launched system is stable; otherwise it opens on request.
    auto_open: bool = True
    stable_quiet: float = STABLE_QUIET_S
    stable_max: float = STABLE_MAX_S
    # auto: ROS time when the traced processes ran on /clock, else wall time.
    clock: str = CLOCK_AUTO


def default_latency_out(
    mode: str,
    json_path: Path,
    log_dir: Path,
    stamp: Optional[str] = None,
    *,
    launch: Optional[str] = None,
    unit: Optional[str] = None,
) -> Path:
    """A new system measurement of the export, else ``<Mode>_latency.json`` under the log dir.

    A unit of a launch writes its part of the launch's record.
    """
    identity = records.export_identity(json_path)
    if identity is None:
        return log_dir / LATENCY_DIR_NAME / f"{mode}_latency.json"
    package, system = identity
    directory = records.latency_record_dir(package, system, mode)
    if launch:
        return records.launch_record_part(directory, launch, unit)
    return directory / records.new_record_name(stamp)


@contextmanager
def _gc_paused() -> Iterator[None]:
    """Cyclic garbage collection off for the block: the analysis allocates millions of acyclic records,
    and each full collection rescans them all."""
    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


def analyze_traces(
    trace_dir: Path,
    graph: NodeGraph,
    *,
    window_start_ns: Optional[int],
    window_end_ns: Optional[int],
    mode: Optional[str],
    probe: Optional[bool],
    latency_out: Path,
    started_ns: Optional[int] = None,
    clock: str = CLOCK_AUTO,
    exits: Optional[dict[int, ProcessExit]] = None,
    settle_ns: int = 0,
    labels: Optional[dict[str, str]] = None,
    sizes: Optional[dict[tuple[str, str], dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Blocking: read the trace directory, analyze, write the latency file.

    ``settle_ns`` is skipped after the window start, whether given or the first record. The window
    is the latest ``MAX_WINDOW_S`` of the recording at most, and starts where every process still
    holds its records. ``labels`` (launch id, compute unit) go into the file's run, ``sizes`` (by
    node path and output topic) into the outputs as ``size``.
    """
    with _gc_paused():
        trace_set = read_trace_dir(trace_dir)
        span_start, span_end = trace_set.time_span()
        t0 = (window_start_ns if window_start_ns is not None else span_start) + settle_ns
        t1 = window_end_ns if window_end_ns is not None else span_end
        latest = t1 - int(MAX_WINDOW_S * NS_PER_S)
        if t0 < latest:
            logger.info("measure: the window is the last %g s of the recording", MAX_WINDOW_S)
            t0 = latest
        retained = trace_set.retained_from()
        if retained is not None and retained > t0:
            logger.warning(
                "measure: an event ring wrapped inside the window; the window is the last %.1f s it holds",
                (t1 - retained) / NS_PER_S,
            )
            t0 = retained
        time_base = clock_for(trace_set, clock)
        logger.info("measure: durations in %s", time_base.describe())
        analysis = analyze(trace_set, graph, t0, t1, clock=time_base, exits=exits)
        chains = trace_chains(analysis)
        data, _diffs = build_latency_file(
            graph,
            analysis,
            chains,
            mode=mode,
            probe=bool(probe),
            started_ns=started_ns,
            stamp_chains=trace_stamp_chains(analysis),
            timelines=trace_timelines(analysis, graph),
        )
        if probe is None:
            data["run"]["probe"] = None
        data["run"].update(labels or {})
        for node in data.get("nodes") or []:
            for output in node.get("outputs") or []:
                size = (sizes or {}).get((node["node_path"], output["topic"]))
                if size is not None:
                    output["size"] = size
        write_latency_file(data, latency_out)
        return data


def describe_result(result: dict[str, Any], latency_out: Path, elapsed_s: float) -> str:
    run = result["run"]
    summary = result["summary"]
    return (
        f"analysis done in {elapsed_s:.1f} s: {run['window_s']} s window "
        f"({run['clock']['base']} time), "
        f"{summary['observed_nodes']}/{summary['design_nodes']} design nodes observed, "
        f"{len(result['links'])} links, {len(result['chains'])} chains -> {latency_out}"
    )


def interval_loads(before: Sample, after: Sample) -> dict[tuple[str, str], float]:
    """Per (node, output topic) published between two readings, its load in bytes per second: the
    publishes of the span at the mean size of those measured in it, at the mean of the run for a
    span with none measured."""
    loads: dict[tuple[str, str], float] = {}
    span_ns = max(after.t_ns - before.t_ns, 1)
    for key, extras in after.extras.items():
        node, kind, topic = key
        totals = after.totals.get(key)
        if kind != "out" or totals is None or extras[1] <= 0:
            continue
        published = totals[0] - before.totals.get(key, (0, 0, 0, 0))[0]
        if published <= 0:
            continue
        held = before.extras.get(key, NO_EXTRAS)
        count = extras[1] - held[1]
        mean = (extras[0] - held[0]) / count if count > 0 else extras[0] / extras[1]
        loads[(node, topic)] = mean * published * NS_PER_S / span_ns
    return loads


def window_sizes(before: Sample, after: Sample) -> dict[tuple[str, str], dict[str, Any]]:
    """Per (node, output topic), the publishes measured between two readings, their mean bytes and
    ``bytes_per_s``, that mean times the rate of all publishes in the span."""
    sizes: dict[tuple[str, str], dict[str, Any]] = {}
    span_ns = max(after.t_ns - before.t_ns, 1)
    for key, extras in after.extras.items():
        node, kind, topic = key
        if kind != "out":
            continue
        held = before.extras.get(key, NO_EXTRAS)
        count = extras[1] - held[1]
        if count <= 0:
            continue
        mean = (extras[0] - held[0]) / count
        size: dict[str, Any] = {"count": count, "mean_bytes": round(mean, 1)}
        totals = after.totals.get(key)
        if totals is not None:
            published = max(totals[0] - before.totals.get(key, (0, 0, 0, 0))[0], 0)
            size["bytes_per_s"] = round(mean * published * NS_PER_S / span_ns, 1)
        sizes[(node, topic)] = size
    return sizes


def _clock(t_s: float) -> str:
    return datetime.fromtimestamp(t_s).strftime("%H:%M:%S")


class MeasureSession:
    """One measurement of one launched system."""

    def __init__(
        self,
        graph: NodeGraph,
        worker,
        options: MeasureOptions,
        *,
        arming: TracerArming,
        latency_out: Path,
        mode: Optional[str],
        labels: Optional[dict[str, str]] = None,
        monitor: Optional[RateMonitor] = None,
        switches: Optional[TracerSwitches] = None,
    ) -> None:
        self._graph = graph
        self._worker = worker
        self._options = options
        if options.duration is not None and options.duration > MAX_WINDOW_S:
            logger.warning("measure: duration %g s is over the maximum; recording %g s", options.duration, MAX_WINDOW_S)
            options.duration = MAX_WINDOW_S
        self._arming = arming
        self._trace_dir = arming.trace_dir
        self._latency_out = latency_out
        self._mode = mode
        self._labels = labels or {}
        self._monitor = monitor
        self._switches = switches
        # What the system is waiting for before a launch-opened window opens; None outside that wait.
        self._settling: Optional[str] = None
        # Counter readings at the window's open and latest, for the sizes the counters measured.
        self._opening: Optional[Sample] = None
        self._latest: Optional[Sample] = None
        # Highest load of each output over one span between readings, and the spans read.
        self._peaks: dict[tuple[str, str], float] = {}
        self._spans = 0
        self._reader: Optional[asyncio.Future] = None
        self._state = "armed"
        self._started_ns: Optional[int] = None
        self._stopped_ns: Optional[int] = None
        self._probe_result: Optional[ProbeResult] = None
        self._lock = asyncio.Lock()
        self._result: Optional[dict[str, Any]] = None
        # Actor lifecycle by pid, so a process that ends inside the window reaches the latency file.
        self._pids: dict[str, int] = {}
        self._exits: dict[int, ProcessExit] = {}
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        # Status file of the analysis handed to a process of its own.
        self._analysis_status: Optional[Path] = None

    # ---- wiring -------------------------------------------------------------

    def install(self, builder: CoordinatorBuilder) -> None:
        if self._options.auto_open:
            builder.add_post_start_hook(self._post_start)
        builder.add_shutdown_hook(self._on_shutdown)
        builder.add_state_hook(self.on_state_event)

    async def _post_start(self, coord: Coordinator) -> None:
        coord.schedule_task(self._auto(coord))

    async def _auto(self, coord: Coordinator) -> None:
        """Opens the window once the system is stable, heartbeats, closes it on the deadline or at shutdown."""
        self._set_settling("waiting for every member to start")
        await first_completed(
            asyncio.ensure_future(coord.launch_ready.wait()), asyncio.ensure_future(coord.shutdown_event.wait())
        )
        if not coord.shutdown_event.is_set():
            reason = await self._wait_stable(coord)
        self._set_settling(None)
        if coord.shutdown_event.is_set():
            logger.info("measure: shutdown before the system was stable, the window never opened")
            return
        if self._state != "armed":
            return  # opened on request while waiting
        logger.info("measure: system stable: %s", reason)
        logger.info("measure: %s", await self.start())
        while self._state == "running":
            timeout = self._options.heartbeat
            remaining = self._remaining_s()
            if remaining is not None:
                timeout = min(timeout, max(remaining, 0.0))
            try:
                await asyncio.wait_for(coord.shutdown_event.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                pass
            else:
                logger.info("measure: %s", await self.close("shutdown requested"))
                return  # the shutdown hook hands the analysis off once the actors are down
            if self._state != "running":
                return  # closed from the console
            if remaining is not None and self._remaining_s() <= 0:
                break
            logger.info("measure: %s", self.status())
        logger.info("measure: %s", await self.close("duration elapsed"))
        if self._options.keep_running:
            logger.info("measure: %s", await self.analyze())
            return
        logger.info(
            "measure: --measure-duration elapsed, shutting the system down; "
            "the analysis starts once the actors have terminated (--measure-keep-running keeps it up)"
        )
        coord.request_shutdown()

    async def _wait_stable(self, coord: Coordinator) -> str:
        """Waits until the design nodes publish, or no further node starts publishing; returns why it ended."""
        if self._monitor is None:
            return "no counters to judge by"
        process = special_topics().process
        expected = {
            path for path, node in self._graph.nodes.items() if any(topic not in process for topic in node.outputs)
        }
        publishing: set[str] = set()
        begin = last_growth = time.monotonic()
        polls = 0
        quiet, limit = self._options.stable_quiet, self._options.stable_max
        while self._state == "armed":
            try:
                sample = self._monitor.read()
            except Exception:  # noqa: BLE001 - the wait falls back to its time limits
                logger.exception("measure: reading the counters failed")
                sample = Sample(t_ns=time.time_ns())
            now = time.monotonic()
            seen = {
                key[0]
                for key, counts in sample.totals.items()
                if key[1] == "out" and key[2] not in process and counts[0] > 0
            }
            if seen - publishing:
                publishing |= seen
                last_growth = now
            polls += 1
            silent = expected - publishing
            self._set_settling(
                f"waiting for the nodes to publish: {len(expected) - len(silent)}/{len(expected)} design nodes "
                f"with outputs published, {now - last_growth:.0f}/{quiet:g} s without a new one",
                notify=polls == 1 or last_growth == now,
            )
            if not silent:
                return f"all {len(expected)} design nodes with outputs published"
            if now - last_growth >= quiet:
                return f"{len(silent)} of {len(expected)} design nodes silent, none started publishing for {quiet:g} s"
            if now - begin >= limit:
                return f"{len(silent)} of {len(expected)} design nodes still silent after {limit:g} s"
            try:
                await asyncio.wait_for(coord.shutdown_event.wait(), timeout=STABLE_POLL_S)
            except asyncio.TimeoutError:
                pass
            else:
                break
        return "the wait ended"

    def on_state_event(self, event) -> None:
        if isinstance(event, ev.Started):
            self._pids[event.name] = event.pid
        elif isinstance(event, ev.Exited):
            pid = self._pids.pop(event.name, None)
            if pid is None:
                return
            self._exits[pid] = ProcessExit(pid=pid, t_ns=time.time_ns(), exit_code=event.exit_code, actor=event.name)
            if self._state == "running":
                logger.warning("measure: [%s] exited code=%s inside the window", event.name, event.exit_code)

    @property
    def exits(self) -> dict[int, ProcessExit]:
        return dict(self._exits)

    async def _on_shutdown(self, coord: Coordinator) -> None:
        if self._state == "running":
            logger.info("measure: %s", await self.close("shutdown"))
        if self._state == "closed":
            logger.info("measure: %s", await self.hand_off())

    # ---- control ------------------------------------------------------------

    async def start(self) -> str:
        async with self._lock:
            if self._state == "running":
                return "measurement already running"
            if self._state != "armed":
                return f"measurement {self._state}; one window per launch"
            if self._switches is not None:
                self._switches.want(self, WINDOW_SWITCHES)
            self._arming.control.set_events(True)
            self._started_ns = time.time_ns()
            self._read_counters()
            self._state = "running"
            self._reader = asyncio.ensure_future(self._read_periodically())
            self._notify()
            if self._options.probe:
                topics = probe_topics(self._graph)
                self._probe_result = await attach_probes(self._worker, topics)
                probe_note = f", {len(self._probe_result.attached)}/{len(topics)} probe subscriptions"
            else:
                probe_note = ", probes off"
            duration = self._options.duration
            if duration is None:
                plan = f"closes at shutdown or on 'measure stop', the last {MAX_WINDOW_S:g} s are analyzed"
            else:
                plan = f"record {duration:g} s, closes at {_clock(self._deadline_s())}"
            return f"window open: settle {self._options.settle:g} s, {plan}{probe_note}"

    async def close(self, reason: str) -> str:
        """Ends the recording window; the analysis is a separate step."""
        async with self._lock:
            if self._state != "running":
                return f"measurement is {self._state}, nothing to close"
            self._stopped_ns = time.time_ns()
            self._arming.control.set_events(False)
            if self._reader is not None:
                self._reader.cancel()
                self._reader = None
            self._read_counters(closing=True)
            if self._switches is not None:
                self._switches.release(self)
            self._state = "closed"
            self._notify()
            if self._options.probe:
                await detach_probes(self._worker)
            window_s = (self._stopped_ns - (self._window_start_ns() or self._stopped_ns)) / NS_PER_S
            progress = trace_dir_progress(self._trace_dir)
            return f"window closed ({reason}): {window_s:.1f} s recorded, {progress.describe()}"

    async def analyze(self) -> str:
        """Analyzes the closed window in this process."""
        async with self._lock:
            if self._state != "closed":
                return f"measurement is {self._state}, nothing to analyze"
            self._state = "analyzing"
            self._notify()
            progress = trace_dir_progress(self._trace_dir)
            logger.info("measure: analyzing %s from %s", progress.describe(), self._trace_dir)
            t_begin = time.monotonic()
            loop = asyncio.get_running_loop()
            inputs = self._analysis_inputs()
            try:
                self._result = await loop.run_in_executor(None, lambda: analyze_traces(**inputs))
            except Exception as exc:  # noqa: BLE001
                self._state = "failed"
                self._notify()
                logger.exception("measure: analysis failed")
                return f"analysis failed: {exc}; traces kept in {self._trace_dir}"
            self._state = "done"
            self._notify()
            return describe_result(self._result, self._latency_out, time.monotonic() - t_begin)

    async def hand_off(self) -> str:
        """Starts the analysis of the closed window in a process of its own; analyzes here if it cannot start."""
        async with self._lock:
            if self._state != "closed":
                return f"measurement is {self._state}, nothing to analyze"
            try:
                process = analysis_job.start(self._trace_dir, self._analysis_inputs())
            except Exception:  # noqa: BLE001
                logger.exception("measure: cannot start the analysis process, analyzing here")
            else:
                self._state = "analyzing"
                self._analysis_status = self._trace_dir / analysis_job.STATUS_FILE
                self._notify()
                return (
                    f"analysis continues in process {process.pid}: {trace_dir_progress(self._trace_dir).describe()}, "
                    f"status in {self._analysis_status}, log in {self._trace_dir / analysis_job.LOG_FILE}, "
                    f"result -> {self._latency_out}"
                )
        return await self.analyze()

    def _analysis_inputs(self) -> dict[str, Any]:
        """Keyword arguments of ``analyze_traces`` for the closed window."""
        return {
            "trace_dir": self._trace_dir,
            "graph": self._graph,
            "window_start_ns": self._window_start_ns(),
            "window_end_ns": self._stopped_ns,
            "mode": self._mode,
            "probe": self._options.probe,
            "latency_out": self._latency_out,
            "started_ns": self._started_ns,
            "clock": self._options.clock,
            "exits": self.exits,
            "labels": self._labels,
            "sizes": self._window_sizes(),
        }

    def status(self) -> str:
        if self._state == "armed":
            waiting = self._settling or (
                "opens once the system is stable" if self._options.auto_open else "opens on 'measure start'"
            )
            return f"armed, {waiting}; traces in {self._trace_dir}"
        if self._state == "running":
            elapsed = (time.time_ns() - self._started_ns) / NS_PER_S
            settle = self._options.settle
            if elapsed < settle:
                phase = f"settling {elapsed:.1f}/{settle:g} s"
            elif self._options.duration is None:
                phase = f"recording {elapsed - settle:.1f} s, open until shutdown or 'measure stop'"
            else:
                phase = f"recording {elapsed - settle:.1f}/{self._options.duration:g} s"
            parts = [phase, trace_dir_progress(self._trace_dir).describe()]
            if self._probe_result is not None and self._probe_result.failed:
                parts.append(f"{len(self._probe_result.failed)} probe subscriptions failed")
            return ", ".join(parts)
        if self._state == "done":
            return f"done -> {self._latency_out}"
        if self._state == "analyzing" and self._analysis_status is not None:
            return f"analyzing in a process of its own, status in {self._analysis_status}"
        return f"{self._state}; traces in {self._trace_dir}"

    def view(self) -> dict[str, Any]:
        """State, status line and window times (epoch seconds) of the measurement."""
        view: dict[str, Any] = {
            "state": self._state,
            "message": self.status(),
            "auto_open": self._options.auto_open,
            "records_from": None,
            "closes_at": self._deadline_s(),
            "closed_at": None if self._stopped_ns is None else self._stopped_ns / NS_PER_S,
            "latency_out": str(self._latency_out),
            "analysis_status": None if self._analysis_status is None else str(self._analysis_status),
        }
        start = self._window_start_ns()
        if start is not None:
            view["records_from"] = start / NS_PER_S
        return view

    def subscribe(self, listener: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        """Calls ``listener`` with the view on every change; returns the unsubscribe."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener) if listener in self._listeners else None

    def _notify(self) -> None:
        view = self.view()
        for listener in list(self._listeners):
            try:
                listener(view)
            except Exception:  # noqa: BLE001
                logger.exception("measure listener failed")

    def _set_settling(self, text: Optional[str], *, notify: bool = True) -> None:
        """Sets what the window waits for; listeners hear of it when ``notify``."""
        if text != self._settling:
            self._settling = text
            if notify:
                self._notify()

    @property
    def state(self) -> str:
        return self._state

    @property
    def trace_dir(self) -> Path:
        return self._trace_dir

    @property
    def latency_out(self) -> Path:
        return self._latency_out

    # ---- sizes ------------------------------------------------------------------

    def _read_counters(self, closing: bool = False) -> None:
        """Takes a counter reading; the closing one ends a span shorter than ``LOAD_READING_S``, which
        sets no peak."""
        if self._monitor is None:
            return
        try:
            sample = self._monitor.read()
        except Exception:  # noqa: BLE001 - sizes are optional to the measurement
            logger.exception("measure: reading the counters failed")
            return
        if self._opening is None:
            self._opening = sample
        elif not closing:
            for key, load in interval_loads(self._latest, sample).items():
                if load > self._peaks.get(key, 0.0):
                    self._peaks[key] = load
            self._spans += 1
        self._latest = sample

    async def _read_periodically(self) -> None:
        """Reads the counters every ``LOAD_READING_S`` while the window is open."""
        while self._state == "running":
            await asyncio.sleep(LOAD_READING_S)
            if self._state == "running":
                self._read_counters()

    def _window_sizes(self) -> dict[tuple[str, str], dict[str, Any]]:
        """Mean message size and load per output over the window, sized from the publishes whose size
        was measured, with the peak load of a window of several whole spans."""
        if self._opening is None or self._latest is self._opening:
            return {}
        sizes = window_sizes(self._opening, self._latest)
        if self._spans > 1:
            for key, size in sizes.items():
                if "bytes_per_s" in size and key in self._peaks:
                    size["peak_bytes_per_s"] = round(max(self._peaks[key], size["bytes_per_s"]), 1)
        return sizes

    # ---- window arithmetic ----------------------------------------------------

    def _window_start_ns(self) -> Optional[int]:
        """Start of the analyzed window; a window shorter than the settle time keeps everything."""
        if self._started_ns is None:
            return None
        start = self._started_ns + int(self._options.settle * NS_PER_S)
        if self._stopped_ns is not None and start >= self._stopped_ns:
            return self._started_ns
        return start

    def _deadline_s(self) -> Optional[float]:
        if self._started_ns is None or self._options.duration is None:
            return None
        return self._started_ns / NS_PER_S + self._options.settle + self._options.duration

    def _remaining_s(self) -> Optional[float]:
        deadline = self._deadline_s()
        return None if deadline is None else deadline - time.time()
