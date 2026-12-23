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

"""Loopback daemon: the studio site drawn from the exported systems, the request API and the event stream.

Routes:
  GET  /                 -> systems index
  GET  /<site path>      -> page or data script rendered from the exports (see pages.render)
  GET  /assets/<file>    -> web bundle shipped with this package
  GET  /api/<alias>      -> registered method with empty params (health, systems, jobs, launch)
  GET  /api/events       -> Server-Sent Events stream
  POST /api/rpc          -> request envelope (see api)

Compute units bound to a peer daemon (see peers) are served through it: requests naming such a unit,
or a job or run id of it (``<unit>/<id>``), are forwarded, lists are merged with the peers' and the
peers' events are relayed, so a client talks to this daemon alone.

A network listener serves the same routes on an address of the device, to the units of its network:
the methods of MONITOR_METHODS, which watch the launches and change nothing. Launching, building,
replaying and the daemon's settings stay on the loopback listener, which a user reaches over SSH.

A peer listener serves the same routes on the address the main daemon reaches this one at, to the
main daemon alone: to connections from its address, which with mutual TLS also hold a certificate of
the peer certificate authority naming that address (see peers.PeerTls), and with plain peers come over
HTTP. It grants the methods of PEER_METHODS, which the main daemon passes on for the compute units of
this daemon.

Access rules: the listener is bound to 127.0.0.1; every request must name this listener in Host
(DNS rebinding); API requests flagged cross-site by the browser are refused; POST requires
``Content-Type: application/json`` and the ``X-System-Designer-Client`` header, which a cross-origin
page cannot send without a preflight this daemon never grants.
"""

from __future__ import annotations

import asyncio
import functools
import html
import ipaddress
import json
import logging
import mimetypes
import os
import time
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional
from urllib.parse import urlencode

from autoware_system_designer_runtime.control_protocol import DEFAULT_POLICY, MEASURE_VERBS, MEMBER_ACTIONS, POLICIES
from autoware_system_designer_runtime.structure import launched_nodes
from autoware_system_designer_runtime.system_runner import bind_launching_side

from .. import exports
from ..pages import assets
from ..pages.render import ICON_FILE, INDEX_PAGE, SYSTEMS_DIR, Site, system_pages
from . import (
    api,
    architecture,
    browse,
    build,
    events,
    jobs,
    launch,
    peers,
    record_watch,
    replay,
    runs,
    sources,
    startup,
    storage,
)
from .events import TOPIC_DAEMON, TOPIC_SYSTEMS_CHANGED
from .http import (
    CLIENT_HEADER,
    LOOPBACK_HOST_NAMES,
    MAX_HEADER_BYTES,
    HttpError,
    Request,
    Response,
    read_request,
    response_head,
    write_response,
)

logger = logging.getLogger(__name__)

BIND_HOST = "127.0.0.1"
RPC_PATH = "/api/rpc"
EVENTS_PATH = "/api/events"
API_PREFIX = "/api/"
BUNDLE_PREFIX = f"/{assets.BUNDLE_DIR}/"
# Packages whose code this daemon runs; rebuilding one inside the served install needs a restart.
OWN_PACKAGES = ("autoware_system_designer_studio", "autoware_system_designer_runtime")

# Seconds a status page waits before reloading while an export may be mid-rewrite.
RETRY_RELOAD_S = 2
INDEX_PATH = "/"
# Queries of the systems index naming the address that served nothing, and marking a running build.
MISSING_QUERY = "missing"
BUILDING_QUERY = "building"

# What a caller is granted: every method on the loopback listener, the monitoring ones on a network
# listener and the peer ones on a peer listener.
ACCESS_CONTROL = "control"
ACCESS_PEER = peers.PEER_ACCESS
ACCESS_MONITOR = "monitor"
# Methods that read the daemon's state or follow a launch's output, rates and resource use.
MONITOR_METHODS = frozenset(
    {
        "health",
        "systems.list",
        "systems.sources",
        "jobs.list",
        "jobs.get",
        "launch.status",
        "launch.follow",
        "launch.unfollow",
        "launch.runs",
        "launch.run",
        "launch.run_tail",
        "launch.run_rates",
        "measure.status",
        "monitor.follow",
        "monitor.unfollow",
        "monitor.sample",
        "resources.follow",
        "resources.unfollow",
        "resources.sample",
    }
)

# Methods of a peer daemon: the monitoring ones, and those that launch, stop and measure the compute units
# the main daemon passes on for this daemon, their jobs and runs, with any launch policy. A peer listener
# grants them to the main daemon alone.
PEER_METHODS = MONITOR_METHODS | {
    "jobs.cancel",
    "launch.start",
    "launch.stop",
    "launch.restart",
    "launch.kill",
    "launch.shutdown",
    "launch.forget",
    "measure.start",
    "measure.stop",
    "monitor.options",
}

# Kinds of listener a connection comes in on.
LISTENER_LOOPBACK = "loopback"
LISTENER_NETWORK = "network"
LISTENER_PEER = "peer"

# Seconds between the tries of a network listener whose address is not there.
LISTEN_RETRY_S = 5.0


@dataclass(frozen=True)
class Caller:
    """Who a request comes from: the listener it reached and its access there; a peer daemon is named
    by the subject of its certificate."""

    access: str = ACCESS_CONTROL
    hosts: frozenset[str] = frozenset()
    scheme: str = "http"
    network: bool = False
    client: str = ""
    user: Optional[str] = None
    # IP addresses the client certificate names.
    certified: frozenset[str] = frozenset()


MAX_CONNECTIONS = 64
MAX_EVENT_SUBSCRIBERS = 16
HEARTBEAT_INTERVAL_S = 15.0
SHUTDOWN_GRACE_S = 2.0

SVG_CONTENT_TYPE = "image/svg+xml"
# Policy of a served SVG: its own styles only, no script, a sandboxed origin.
SVG_CSP = "default-src 'none'; style-src 'unsafe-inline'; sandbox"

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": SVG_CONTENT_TYPE,
}


def _content_type(path: Path) -> str:
    return _CONTENT_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def _package_version() -> Optional[str]:
    try:
        from importlib.metadata import version

        return version("autoware_system_designer_studio")
    except Exception:  # noqa: BLE001 - metadata is informational only
        return None


def _status_page(status: HTTPStatus, title: str, message: str, *, reload_s: Optional[int] = None) -> Response:
    """HTML answer to a page navigation that has no page; it reloads itself when the cause is transient."""
    refresh = f'<meta http-equiv="refresh" content="{reload_s}">' if reload_s else ""
    links = "".join(
        f'<link rel="icon" type="image/svg+xml" href="/{assets.BUNDLE_DIR}/{path}" media="(prefers-color-scheme: {scheme})">'
        for scheme, path in assets.FAVICONS.items()
    ) + "".join(f'<link rel="stylesheet" href="/{assets.BUNDLE_DIR}/{css}">' for css in assets.PAGE_STYLESHEETS)
    body = (
        '<!DOCTYPE html><html><head><meta charset="UTF-8">'
        f"<title>{html.escape(title)}</title>{refresh}{links}"
        f'<script src="/{assets.BUNDLE_DIR}/{assets.PAGE_SCRIPTS[0]}"></script></head>'
        '<body class="simple-page"><div class="page-container">'
        f'<h1>{html.escape(title)}</h1><p class="description">{html.escape(message)}</p>'
        f'<div class="nav-links"><a href="{INDEX_PATH}">Systems</a></div>'
        "</div><script>SD.theme.init();</script></body></html>"
    )
    headers = [("Content-Type", "text/html; charset=utf-8"), ("Cache-Control", "no-store")]
    return Response(status, headers, body.encode())


def _sample_interval(params: dict[str, Any]) -> float:
    """The ``interval`` of a ``*.sample`` request, seconds within the request timeout."""
    interval = params.get("interval", 1.0)
    if (
        not isinstance(interval, (int, float))
        or isinstance(interval, bool)
        or not 0.1 <= interval <= launch.MONITOR_SAMPLE_MAX_S
    ):
        raise api.ApiError(
            api.INVALID_PARAMS, f"interval must be a number of seconds in [0.1, {launch.MONITOR_SAMPLE_MAX_S:g}]"
        )
    return interval


def _is_page(site_path: str) -> bool:
    return site_path.endswith(".html")


def _endpoint(address: str, port: int) -> tuple[str, int]:
    """(address, port) of a listener, the address in its one written form."""
    try:
        return str(ipaddress.ip_address(address)), port
    except ValueError:
        return address, port


def _client_address(address: str) -> str:
    """``address`` in one spelling: an IPv4 address mapped into IPv6 as IPv4, without an IPv6 zone."""
    try:
        parsed = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return address
    mapped = getattr(parsed, "ipv4_mapped", None)
    return str(mapped or parsed)


def _certificate_subject(certificate: Optional[dict[str, Any]]) -> Optional[str]:
    """Common name of a verified client certificate, as ``ssl`` decodes it."""
    for rdn in (certificate or {}).get("subject", ()):
        for key, value in rdn:
            if key == "commonName":
                return value
    return None


def _certificate_addresses(certificate: Optional[dict[str, Any]]) -> frozenset[str]:
    """IP addresses in the subjectAltName of a verified client certificate, each in one spelling."""
    entries = (certificate or {}).get("subjectAltName", ())
    return frozenset(_client_address(value.strip()) for key, value in entries if key == "IP Address")


def _error_response(error: api.ApiError, request_id: Any = None, *, with_id: bool = False) -> Response:
    body = api.error_body(error, request_id) if with_id else api.error_body(error)
    headers = [("Allow", "GET, HEAD, POST")] if error.code == api.METHOD_NOT_ALLOWED else []
    return Response.json(error.status, body, headers)


class ServeDaemon:
    """One daemon instance; ``served_units`` None means every onboard unit is local to it.

    ``environment`` is the daemon's place in an E/E architecture, None when it was given none.
    ``workspace`` is the colcon workspace builds run in, None when this daemon does not build.
    ``launch_env`` is the environment launch jobs run in (this process's when None; see launch.capture_env).
    ``startup_spec`` is the launch started on the local units once the daemon serves (see startup).
    ``listen`` lists the (address, port) of the network listeners, a port None being the daemon's: each
    serves the pages, the event stream and MONITOR_METHODS to the clients of its network.
    ``peer_listen`` lists those of the peer listeners, serving PEER_METHODS to the main daemon: connections
    from the addresses of ``peer_clients``, which hold a certificate of the authority of ``peer_tls`` naming
    the address, or come over HTTP with ``peer_plain``. ``peer_tls`` also identifies this daemon to its own
    peers.
    ``log_root``, ``config_root`` and ``record_root`` override the roots of the settings file at
    ``settings_path`` (see storage.Storage).
    ``restart_required`` turns true once a build rebuilt this package inside the served install tree:
    the running daemon keeps the code it started with.
    """

    def __init__(
        self,
        install_root: Path,
        *,
        port: int,
        served_units: Optional[Iterable[str]] = None,
        environment: Optional[architecture.EnvironmentBinding] = None,
        ssh_config: Optional[Path] = None,
        workspace: Optional[Path] = None,
        record_root: Optional[Path] = None,
        log_root: Optional[Path] = None,
        config_root: Optional[Path] = None,
        settings_path: Optional[Path] = None,
        bag_dirs: Iterable[Path] = (),
        launch_env: Optional[Mapping[str, str]] = None,
        env_script: Optional[Path] = None,
        rviz_config: Optional[Path] = None,
        peer_specs: Iterable[peers.PeerSpec] = (),
        startup_spec: Optional[startup.StartupSpec] = None,
        listen: Iterable[tuple[str, Optional[int]]] = (),
        peer_listen: Iterable[tuple[str, Optional[int]]] = (),
        peer_tls: Optional[peers.PeerTls] = None,
        peer_plain: bool = False,
        peer_clients: Iterable[str] = (),
        heartbeat_s: float = HEARTBEAT_INTERVAL_S,
        max_connections: int = MAX_CONNECTIONS,
        max_event_subscribers: int = MAX_EVENT_SUBSCRIBERS,
    ) -> None:
        self.install_root = install_root
        self.served_units = None if served_units is None else sorted(set(served_units))
        self.environment = environment
        self.workspace = workspace
        self.storage = storage.Storage.load(
            settings_path, log_root=log_root, config_root=config_root, record_root=record_root
        )
        self.bag_dirs = [Path(directory).expanduser() for directory in bag_dirs]
        self.restart_required = False
        self.serves_own_install = exports.module_install_root() == install_root
        self._requested_port = port
        self._max_connections = max_connections
        self.heartbeat_s = heartbeat_s
        self.hub = events.EventHub(max_event_subscribers, heartbeat_s)
        self.jobs = jobs.JobRunner(self.hub)
        self.peers = peers.PeerRegistry(
            peer_specs,
            self.hub,
            self._describe,
            self.jobs,
            self.served_units or (),
            port,
            ssh_config,
            peer_tls,
            plain=peer_plain,
        )
        self.methods = api.MethodRegistry()
        self.methods.register("health", self._health, get_path="health")
        self.methods.register("systems.list", self._systems_list, get_path="systems")
        self.methods.register("systems.sources", self._systems_sources, get_path="system_sources")
        self.methods.register("jobs.list", self._jobs_list, get_path="jobs")
        self.methods.register("jobs.get", self._of_job("jobs.get", self._jobs_get))
        self.methods.register("jobs.cancel", self._of_job("jobs.cancel", self._jobs_cancel))
        self.methods.register("build.start", self._build_start)
        self.methods.register("launch.start", self._launch_start)
        self.methods.register("launch.status", self._launch_status, get_path="launch")
        for action in MEMBER_ACTIONS:
            self._register_of_unit(f"launch.{action}", self._member_action(action))
        self._register_of_unit("launch.follow", self._launch_follow)
        self._register_of_unit("launch.unfollow", self._launch_unfollow)
        self.methods.register("launch.runs", self._launch_runs)
        for name, handler in (
            ("launch.run", self._launch_run),
            ("launch.run_tail", self._launch_run_tail),
            ("launch.run_rates", self._launch_run_rates),
        ):
            self.methods.register(name, self._of_run(name, handler))
        self._register_of_unit("launch.shutdown", self._launch_shutdown)
        self.methods.register("launch.forget", self._launch_forget)
        for verb in MEASURE_VERBS:
            self._register_of_unit(f"measure.{verb}", self._measure(verb))
        self._register_of_unit("monitor.follow", self._feed_handler(launch.TOPIC_MONITOR, follow=True))
        self._register_of_unit("monitor.unfollow", self._feed_handler(launch.TOPIC_MONITOR, follow=False))
        self._register_of_unit("monitor.sample", self._monitor_sample)
        self._register_of_unit("monitor.options", self._monitor_options)
        self._register_of_unit("resources.follow", self._feed_handler(launch.TOPIC_RESOURCES, follow=True))
        self._register_of_unit("resources.unfollow", self._feed_handler(launch.TOPIC_RESOURCES, follow=False))
        self._register_of_unit("resources.sample", self._resources_sample)
        self.methods.register("rviz.start", self._rviz_start)
        self.methods.register("settings.set", self._settings_set)
        self.methods.register("fs.list", self._fs_list)
        replay.register(self)
        # Launch id and count of the starts under way, by (system id, mode).
        self._starting: dict[tuple[str, str], list[Any]] = {}
        self.launch_cwd = workspace or install_root.parent
        self.launch = launch.LaunchManager(
            self.hub,
            self.jobs,
            install_root=install_root,
            cwd=self.launch_cwd,
            env=launch_env,
            env_script=env_script,
            rviz_config=rviz_config,
            storage=self.storage,
        )
        self.records = record_watch.RecordWatcher(self.hub, self.storage.records)
        self.startup = (
            None
            if startup_spec is None
            else startup.StartupLaunch(
                startup_spec, self._startup_target, self._launch_start, self._running_launch, self._launch_outcome
            )
        )
        self._startup_task: Optional[asyncio.Task] = None
        self._listen_task: Optional[asyncio.Task] = None
        self._server: Optional[asyncio.AbstractServer] = None
        self._peer_listen = list(peer_listen)
        if peer_plain and peer_tls is not None:
            raise ValueError("plain peers take no peer certificate")
        if self._peer_listen and peer_tls is None and not peer_plain:
            raise ValueError("a peer listener needs the peer certificate of this daemon, or plain peers")
        # Addresses of the main daemon, the one client of a peer listener.
        self._peer_clients = frozenset(_client_address(address) for address in peer_clients)
        if self._peer_listen and not self._peer_clients:
            raise ValueError("a peer listener needs the address of the main daemon")
        self._refused_peer_clients: set[tuple[str, Optional[str]]] = set()
        self._listen = list(listen)
        self._peer_tls = peer_tls
        self._listen_servers: list[asyncio.AbstractServer] = []
        # (address, port) each network listener, and each peer listener, is bound to.
        self.listen_addresses: list[tuple[str, int]] = []
        self.peer_listen_addresses: list[tuple[str, int]] = []
        self._heartbeat: Optional[asyncio.Task] = None
        self._record_watch: Optional[asyncio.Task] = None
        # Open connections by the kind of listener they came in on, each kind within its own limit.
        self._connections: dict[str, set[asyncio.Task]] = {}
        self._started_at = time.time()
        self.port = 0

    # -- lifecycle ---------------------------------------------------------

    async def start(self) -> int:
        # The reader limit bounds the request head.
        self._server = await asyncio.start_server(
            self._on_connection, BIND_HOST, self._requested_port, limit=MAX_HEADER_BYTES, start_serving=False
        )
        self.port = self._server.sockets[0].getsockname()[1]
        # The launches of a previous daemon are adopted before any listener serves a request.
        self.launch.key = launch.daemon_key(self.port)
        await self.launch.adopt(self.find_system)
        await self._server.start_serving()
        network = [(address, self.port if port is None else port) for address, port in self._listen]
        peer = [(address, self.port if port is None else port) for address, port in self._peer_listen]
        # A network listener at a peer listener's address and port is left out: the peer listener carries the
        # control of this daemon's units by the main daemon.
        taken = {_endpoint(*target) for target in peer}
        for address, port in network:
            if _endpoint(address, port) in taken:
                logger.error(
                    "no network listener on %s:%s: it is the peer listener's; give --listen another port", address, port
                )
        waiting = [
            *((LISTENER_NETWORK, *target) for target in network if _endpoint(*target) not in taken),
            *((LISTENER_PEER, *target) for target in peer),
        ]
        waiting = await self._bind_listeners(waiting, warn=True)
        if waiting:
            self._listen_task = asyncio.ensure_future(self._retry_listeners(waiting))
        self._heartbeat = asyncio.ensure_future(self.hub.run_heartbeat())
        self._record_watch = asyncio.ensure_future(self.records.run())
        self.peers.start()
        self._started_at = time.time()
        if self.startup is not None:
            self._startup_task = asyncio.ensure_future(self.startup.run())
        return self.port

    async def _bind_listeners(self, targets: list[tuple[str, str, int]], *, warn: bool) -> list[tuple[str, str, int]]:
        """Binds the (kind, address, port) listeners of ``targets``; returns the ones whose address the
        device does not hold."""
        waiting = []
        for target in targets:
            kind, address, port = target
            peer = kind == LISTENER_PEER
            try:
                server = await asyncio.start_server(
                    functools.partial(self._on_connection, listener=kind),
                    address,
                    port,
                    limit=MAX_HEADER_BYTES,
                    ssl=self._peer_tls.server if peer and self._peer_tls is not None else None,
                )
            except OSError as exc:
                if warn:
                    logger.warning("%s listener %s:%s is not up, trying again: %s", kind, address, port, exc)
                waiting.append(target)
                continue
            self._listen_servers.append(server)
            bound = self.peer_listen_addresses if peer else self.listen_addresses
            bound.append(server.sockets[0].getsockname()[:2])
            logger.info("serving %s on %s:%s", "the peers" if peer else "the network", *bound[-1])
        return waiting

    async def _retry_listeners(self, waiting: list[tuple[str, str, int]]) -> None:
        while waiting:
            await asyncio.sleep(LISTEN_RETRY_S)
            waiting = await self._bind_listeners(waiting, warn=False)

    async def stop(self) -> None:
        for server in (self._server, *self._listen_servers):
            if server is not None:
                server.close()
        for task in (self._heartbeat, self._record_watch, self._startup_task, self._listen_task):
            if task is not None:
                task.cancel()
        await self.peers.stop()
        await self.launch.stop_all()
        await self.jobs.shutdown()
        await self.launch.close()
        self.hub.close()
        open_connections = set().union(*self._connections.values())
        if open_connections:
            _, pending = await asyncio.wait(open_connections, timeout=SHUTDOWN_GRACE_S)
            for task in pending:
                task.cancel()
        # From Python 3.12 on, wait_closed waits for the open connections.
        for server in (self._server, *self._listen_servers):
            if server is not None:
                await server.wait_closed()

    @property
    def allowed_hosts(self) -> frozenset[str]:
        return frozenset(f"{name}:{self.port}" for name in LOOPBACK_HOST_NAMES)

    def _caller(self, writer: asyncio.StreamWriter, request: Request, listener: str) -> Caller:
        """Caller of a request; a network or peer listener is named by its own address alone."""
        if listener == LISTENER_LOOPBACK:
            return Caller(hosts=self.allowed_hosts)
        address, port = writer.get_extra_info("sockname")[:2]
        host = f"{peers.url_host(address)}:{port}"
        peer = writer.get_extra_info("peername")
        if listener == LISTENER_PEER:
            certificate = writer.get_extra_info("peercert")
            return Caller(
                access=ACCESS_PEER,
                hosts=frozenset({host}),
                scheme="http" if self._peer_tls is None else "https",
                network=True,
                client=str(peer[0]) if peer else "",
                user=_certificate_subject(certificate),
                certified=_certificate_addresses(certificate),
            )
        return Caller(
            access=ACCESS_MONITOR,
            hosts=frozenset({host}),
            network=True,
            client=str(peer[0]) if peer else "",
        )

    def _granted(self, caller: Caller) -> frozenset[str]:
        """Methods the caller may call."""
        if caller.access == ACCESS_CONTROL:
            return frozenset(self.methods.names())
        if caller.access == ACCESS_PEER:
            return PEER_METHODS
        return MONITOR_METHODS

    # -- peers -------------------------------------------------------------

    def _register_of_unit(self, name: str, handler: api.Handler) -> None:
        """Registers a method scoped by ``compute_unit``: forwarded when a peer serves the unit."""

        async def routed(params: dict[str, Any]) -> Any:
            link = self.peers.link_of(params.get("compute_unit"))
            return await handler(params) if link is None else await link.forward(name, params)

        self.methods.register(name, routed)

    def _of_job(self, name: str, handler: api.Handler) -> api.Handler:
        """A method scoped by ``job``: forwarded when the id is a peer's."""

        async def routed(params: dict[str, Any]) -> Any:
            target = self.peers.link_of_id(params.get("job"))
            return await handler(params) if target is None else await target[0].job_call(name, target[1], params)

        return routed

    def _of_run(self, name: str, handler: api.Handler) -> api.Handler:
        """A method scoped by ``run``: forwarded when the id is a peer's."""

        async def routed(params: dict[str, Any]) -> Any:
            target = self.peers.link_of_id(params.get("run"))
            return await handler(params) if target is None else await target[0].run_call(name, target[1], params)

        return routed

    async def _describe(self) -> dict[str, Any]:
        """What a peer is compared with: this daemon's version, methods, those of the peer access, and exported
        systems."""
        systems, _ = await asyncio.to_thread(exports.discover_systems, self.install_root)
        views = await asyncio.to_thread(lambda: [system.to_view(self.served_units, {}) for system in systems])
        methods = self.methods.names()
        return {
            "version": _package_version(),
            "methods": methods,
            "peer_methods": sorted(PEER_METHODS.intersection(methods)),
            "systems": views,
        }

    def _mode_conflict(self, system_id: str, mode: str) -> None:
        """Refuses a launch while another system or another mode of the system starts, or while a peer's
        unit runs another system or mode or shuts ``mode`` down, as last reported."""
        for starting_id, starting_mode in self._starting:
            if starting_id != system_id:
                raise api.ApiError(api.CONFLICT, f"{starting_id} is starting")
            if starting_mode != mode:
                raise api.ApiError(api.CONFLICT, f"{system_id} is starting mode {starting_mode!r}")
        for link, session in self.peers.active_sessions():
            unit = session.get("compute_unit")
            if session.get("system") != system_id:
                message = f"{session.get('system')} runs on compute unit {unit!r}"
            elif session.get("mode") != mode:
                message = f"{system_id} runs mode {session.get('mode')!r} on compute unit {unit!r}"
            elif session.get("shutting_down") or session.get("state") == launch.SESSION_STOPPING:
                message = f"{system_id} is shutting down mode {mode!r} on compute unit {unit!r}"
            else:
                continue
            if link.state != peers.PEER_CONNECTED:
                message += f", as last reported by its {link.state} daemon; launch.forget drops the session"
            raise api.ApiError(api.CONFLICT, message)

    def _launch_of(self, system_id: str, mode: str) -> Optional[str]:
        """The launch of the system's units running ``mode``, a peer's units as last reported."""
        launch_id = self.launch.launch_of(system_id, mode)
        if launch_id is not None:
            return launch_id
        for _, session in self.peers.active_sessions(system_id):
            if session.get("mode") == mode and isinstance(session.get("launch"), str):
                return session["launch"]
        return None

    # -- methods -----------------------------------------------------------

    async def _health(self, params: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "ok",
            "version": _package_version(),
            "pid": os.getpid(),
            "started_at": self._started_at,
            "install_root": str(self.install_root),
            "served_units": self.served_units,
            "ee_architecture": None if self.environment is None else self.environment.to_view(),
            "workspace": None if self.workspace is None else str(self.workspace),
            "record_root": str(self.records.record_root),
            "bag_dirs": [str(directory) for directory in self.bag_dirs],
            "storage": self.storage.view(),
            "restart_required": self.restart_required,
            "heartbeat_s": self.heartbeat_s,
            "peers": self.peers.views(),
            "launch": self.launch.info(),
            "startup": None if self.startup is None else self.startup.to_view(),
            "listeners": [f"{address}:{port}" for address, port in self.listen_addresses],
            "peer_listeners": [f"{address}:{port}" for address, port in self.peer_listen_addresses],
            "event_subscribers": self.hub.subscriber_count,
            "methods": self.methods.names(),
        }

    async def _systems_list(self, params: dict[str, Any]) -> dict[str, Any]:
        systems, errors = await asyncio.to_thread(exports.discover_systems, self.install_root)
        views = await asyncio.to_thread(
            lambda: [system.to_view(self.served_units, self._page_urls(system)) for system in systems]
        )
        for view in views:
            running = self.launch.running_units(view["id"])
            for unit in view["compute_units"]:
                link = self.peers.link_of(unit["name"])
                if link is not None and unit["kind"] == exports.KIND_ONBOARD:
                    unit["status"] = link.unit_status(view["id"], unit["name"])
                    unit["daemon"] = link.view()
                elif unit["name"] in running:
                    unit["status"] = exports.UNIT_RUNNING
        return {
            "install_root": str(self.install_root),
            "systems": views,
            "errors": [{"path": e.path, "message": e.message} for e in errors],
        }

    async def _systems_sources(self, params: dict[str, Any]) -> dict[str, Any]:
        if self.workspace is None:
            return {"workspace": None, "packages": []}
        packages = await asyncio.to_thread(sources.system_packages, self.workspace)
        return {"workspace": str(self.workspace), "packages": packages}

    @staticmethod
    def _page_urls(system: exports.SystemExport) -> dict[str, str]:
        return {name: f"/{path}" for name, path in system_pages(system).items()}

    async def find_system(self, system_id: str) -> exports.SystemExport:
        systems, _ = await asyncio.to_thread(exports.discover_systems, self.install_root)
        for system in systems:
            if system.id == system_id:
                return system
        raise api.ApiError(api.NOT_FOUND, f"no exported system {system_id!r}")

    async def _jobs_list(self, params: dict[str, Any]) -> dict[str, Any]:
        views = [job.to_view() for job in self.jobs.list()]
        views += await self.peers.gather(lambda link: link.job_views())
        views.sort(key=lambda job: job.get("created_at") or 0, reverse=True)
        return {"jobs": views}

    async def _jobs_get(self, params: dict[str, Any]) -> dict[str, Any]:
        since = api.int_param(params, "since", 0, 0, 2**53)
        limit = api.int_param(params, "limit", jobs.LOG_RING_LINES, 1, jobs.LOG_RING_LINES)
        job = self.jobs.get(api.str_param(params, "job", required=True))
        first_seq, lines = job.log.since(since, limit)
        return {"job": job.to_view(), "log": {"first_seq": first_seq, "lines": lines}}

    async def _jobs_cancel(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.jobs.cancel(api.str_param(params, "job", required=True)).to_view()

    async def _build_start(self, params: dict[str, Any]) -> dict[str, Any]:
        if self.workspace is None:
            raise api.ApiError(api.UNAVAILABLE, "this daemon has no workspace to build in (see --workspace)")
        system = await self.find_system(api.str_param(params, "system", required=True))
        target = api.str_param(params, "target", required=True)
        compute_unit = api.str_param(params, "compute_unit")
        if self.peers.link_of(compute_unit) is not None:
            raise api.ApiError(api.INVALID_PARAMS, f"compute unit {compute_unit!r} is built by its own daemon")
        if compute_unit is not None:
            status = self._unit_status(system, compute_unit)
            if status not in (None, exports.UNIT_AVAILABLE):
                raise api.ApiError(api.INVALID_PARAMS, f"compute unit {compute_unit!r} is {status} on this daemon")
        plan = await asyncio.to_thread(
            build.plan_build,
            system,
            self.install_root,
            target,
            mode=api.str_param(params, "mode"),
            compute_unit=compute_unit,
        )

        def on_line(job: jobs.Job, line: str) -> None:
            package = build.started_package(line)
            if package is not None:
                job.detail["built_packages"].append(package)
            package = build.finished_package(line)
            if package is not None:
                job.detail["finished_packages"].append(package)

        def on_exit(job: jobs.Job) -> None:
            built = job.detail["built_packages"]
            own_rebuilt = any(package in built for package in OWN_PACKAGES)
            if self.serves_own_install and own_rebuilt and not self.restart_required:
                self.restart_required = True
                self.hub.publish(TOPIC_DAEMON, {"restart_required": True})
            if system.package in built:
                self.hub.publish(
                    TOPIC_SYSTEMS_CHANGED,
                    {
                        "job": job.id,
                        "package": system.package,
                        "finished": system.package in job.detail["finished_packages"],
                    },
                )

        spec = jobs.JobSpec(
            key=build.BUILD_JOB_KIND,
            kind=build.BUILD_JOB_KIND,
            title=plan.title,
            argv=list(plan.argv),
            cwd=self.workspace,
            params=plan.params,
            detail={"packages": list(plan.packages), "built_packages": [], "finished_packages": []},
            on_line=on_line,
            on_exit=on_exit,
        )
        return (await self.jobs.start(spec)).to_view()

    def _unit_status(self, system: exports.SystemExport, compute_unit: str) -> Optional[str]:
        view = system.to_view(self.served_units, {})
        return next((u["status"] for u in view["compute_units"] if u["name"] == compute_unit), None)

    async def _startup_target(self, system_id: str) -> tuple[list[str], Optional[str]]:
        """Compute units of the system this daemon launches itself, in declared order, and its default mode."""
        system = await self.find_system(system_id)
        units = [
            unit["name"]
            for unit in system.to_view(self.served_units, {})["compute_units"]
            if unit["status"] == exports.UNIT_AVAILABLE and self.peers.link_of(unit["name"]) is None
        ]
        default_mode = system.manifest.get("default_mode")
        return units, default_mode if isinstance(default_mode, str) else None

    def _running_launch(self, compute_unit: str) -> Optional[dict[str, Any]]:
        """View of the unit's running launch; None while none runs."""
        running = [session for session in self.launch.sessions.values() if session.active]
        session = next((s for s in running if s.compute_unit == compute_unit), None)
        return None if session is None else session.to_view()

    def _launch_outcome(self, compute_unit: str, system_id: str, mode: str) -> Optional[dict[str, Any]]:
        """The last launch of the mode on the unit: its job, whether it still runs, its exit code and its
        members that failed to start or load; None without one."""
        session = self.launch.sessions.get((compute_unit, system_id, mode))
        if session is None or session.job is None:
            return None
        failed = [record for record in session.members.values() if record.get("state") == "failed"]
        return {
            "job": session.job.id,
            "active": session.active,
            "exit_code": session.job.exit_code,
            "failed_members": [
                {"path": record["path"], "error": (record.get("detail") or {}).get("error")} for record in failed
            ],
        }

    async def _launch_start(self, params: dict[str, Any]) -> dict[str, Any]:
        system = await self.find_system(api.str_param(params, "system", required=True))
        compute_unit = api.str_param(params, "compute_unit", required=True)
        status = self._unit_status(system, compute_unit)
        if status is None:
            raise api.ApiError(api.INVALID_PARAMS, f"unknown compute unit {compute_unit!r} of {system.id}")
        mode = api.str_param(params, "mode") or system.manifest.get("default_mode")
        if not isinstance(mode, str) or mode not in system.mode_keys():
            raise api.ApiError(api.INVALID_PARAMS, f"unknown mode {mode!r} of {system.id}")
        self._mode_conflict(system.id, mode)
        self._check_deploy_architecture(system, api.str_param(params, "deploy"))
        launch_id = api.str_param(params, "launch")
        if launch_id is not None and not launch.valid_launch_id(launch_id):
            raise api.ApiError(api.INVALID_PARAMS, "launch must be an id of letters, digits, '_', '.' and '-'")
        # A unit joins the launch of the system's units running or starting the mode; the first opens one.
        key = (system.id, mode)
        if launch_id is None:
            starting = self._starting.get(key)
            launch_id = starting[0] if starting else self._launch_of(system.id, mode) or launch.new_launch_id()
        entry = self._starting.setdefault(key, [launch_id, 0])
        entry[1] += 1
        try:
            return await self._start_unit(system, compute_unit, mode, status, {**params, "launch": launch_id})
        finally:
            entry[1] -= 1
            if not entry[1] and self._starting.get(key) is entry:
                del self._starting[key]

    def _check_deploy_architecture(self, system: exports.SystemExport, deploy: Optional[str]) -> None:
        """Warns of a deploy built for another E/E architecture than the one this daemon runs in."""
        if deploy is None or self.environment is None:
            return
        variant = next((v for v in system.deploy_variants() if v.get("name") == deploy), None)
        wanted = (variant or {}).get("ee_architecture")
        if wanted is not None and wanted != self.environment.architecture:
            logger.warning(
                "deploy variant %r of %s is for E/E architecture %r; this daemon runs in %r",
                deploy,
                system.id,
                wanted,
                self.environment.architecture,
            )

    async def _start_unit(
        self, system: exports.SystemExport, compute_unit: str, mode: str, status: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        link = self.peers.link_of(compute_unit)
        if link is not None:
            self.launch.require_mode(system.id, mode)
            return await link.forward("launch.start", {**params, "mode": mode})
        if status != exports.UNIT_AVAILABLE:
            raise api.ApiError(api.INVALID_PARAMS, f"compute unit {compute_unit!r} is {status} on this daemon")
        if not system.structure_path(mode).is_file():
            raise api.ApiError(api.INVALID_PARAMS, f"mode {mode!r} of {system.id} has no system structure")
        deploy = api.str_param(params, "deploy")
        if deploy is not None and deploy not in {v["name"] for v in system.deploy_variants()}:
            raise api.ApiError(api.INVALID_PARAMS, f"unknown deploy variant {deploy!r} of {system.id}")
        policy = api.str_param(params, "policy") or DEFAULT_POLICY
        if policy not in POLICIES:
            raise api.ApiError(api.INVALID_PARAMS, f"policy must be one of {', '.join(POLICIES)}")
        debug_level = api.str_param(params, "debug_level")
        if debug_level is not None and debug_level not in system.launch_debug_levels(mode):
            raise api.ApiError(
                api.INVALID_PARAMS,
                f"debug level must be one of {', '.join(system.launch_debug_levels(mode))} for mode {mode!r}",
            )
        args = launch.parse_args_param(params.get("args"))
        agnocast, rclcpp_nodes = await self._agnocast_params(system, mode, params, deploy=deploy, args=args)
        session = await self.launch.start(
            system,
            compute_unit=compute_unit,
            mode=mode,
            deploy=deploy,
            args=args,
            policy=policy,
            measure=api.bool_param(params, "measure"),
            respawn=api.bool_param(params, "respawn", True),
            launch_id=params["launch"],
            debug_level=debug_level,
            agnocast=agnocast,
            rclcpp_nodes=rclcpp_nodes,
        )
        return session.to_view()

    async def _agnocast_params(
        self,
        system: exports.SystemExport,
        mode: str,
        params: dict[str, Any],
        *,
        deploy: Optional[str],
        args: Mapping[str, str],
    ) -> tuple[Optional[bool], list[str]]:
        """``agnocast`` and ``rclcpp_nodes`` of a launch, each from the startup launch of the same system when
        the request leaves it out; of the startup launch's nodes, those the mode launches, the launching side of
        a subsystem included."""

        def launched_paths() -> set[str]:
            data, _ = system.structure(mode)
            bind_launching_side(data, str(system.structure_path(mode)), deploy=deploy, overrides=args)
            return {node["path"] for node in launched_nodes(data)}

        agnocast = None if params.get("agnocast") is None else api.bool_param(params, "agnocast")
        rclcpp_nodes = api.paths_param(params, "rclcpp_nodes")
        site = None if self.startup is None else self.startup.spec
        if site is None or site.system != system.id:
            return agnocast, rclcpp_nodes
        if agnocast is None:
            agnocast = site.agnocast
        if params.get("rclcpp_nodes") is None and site.rclcpp_nodes:
            try:
                launched = await asyncio.to_thread(launched_paths)
            except (OSError, ValueError, RuntimeError) as exc:
                raise api.ApiError(api.INVALID_PARAMS, f"system structure of mode {mode!r}: {exc}") from exc
            rclcpp_nodes = [path for path in site.rclcpp_nodes if path in launched]
            if len(rclcpp_nodes) < len(site.rclcpp_nodes):
                logger.warning(
                    "rclcpp_nodes of the startup launch not launched by mode %s: %s",
                    mode,
                    ", ".join(path for path in site.rclcpp_nodes if path not in launched),
                )
        return agnocast, rclcpp_nodes

    async def _launch_status(self, params: dict[str, Any]) -> dict[str, Any]:
        compute_unit = api.str_param(params, "compute_unit")
        link = self.peers.link_of(compute_unit)
        if link is not None:
            return {"sessions": await link.status_views(compute_unit)}
        sessions = self.launch.views(compute_unit)
        if compute_unit is None:
            sessions += await self.peers.gather(lambda link: link.status_views())
        return {"sessions": sessions}

    async def _launch_forget(self, params: dict[str, Any]) -> dict[str, Any]:
        """Drops the sessions last reported for a unit whose peer does not answer."""
        compute_unit = api.str_param(params, "compute_unit", required=True)
        link = self.peers.link_of(compute_unit)
        if link is None:
            raise api.ApiError(api.INVALID_PARAMS, f"compute unit {compute_unit!r} is not served by a peer")
        return {"forgotten": link.forget(compute_unit)}

    def _member_action(self, action: str) -> api.Handler:
        async def handler(params: dict[str, Any]) -> Any:
            compute_unit = api.str_param(params, "compute_unit", required=True)
            pattern = api.str_param(params, "pattern", required=True)
            exact = api.bool_param(params, "exact")
            return await self.launch.call(compute_unit, action, {"pattern": pattern, "exact": exact})

        return handler

    async def _launch_follow(self, params: dict[str, Any]) -> dict[str, Any]:
        compute_unit = api.str_param(params, "compute_unit", required=True)
        return await self.launch.follow(
            compute_unit,
            api.str_param(params, "path", required=True),
            system_id=api.str_param(params, "system"),
            mode=api.str_param(params, "mode"),
        )

    async def _launch_unfollow(self, params: dict[str, Any]) -> dict[str, Any]:
        compute_unit = api.str_param(params, "compute_unit", required=True)
        return await self.launch.unfollow(
            compute_unit,
            api.str_param(params, "path"),
            system_id=api.str_param(params, "system"),
            mode=api.str_param(params, "mode"),
        )

    async def _launch_runs(self, params: dict[str, Any]) -> dict[str, Any]:
        system_id = api.str_param(params, "system")
        system = None if system_id is None else await self.find_system(system_id)
        # A log base shared with a peer holds the runs of its units too; the peer lists those.
        listed = await self.launch.archive.runs(system, exclude_units=self.peers.units)
        listed += await self.peers.gather(lambda link: link.run_views(params))
        listed.sort(key=lambda run: run.get("started") or 0, reverse=True)
        return {"runs": listed[: runs.MAX_RUNS]}

    async def _launch_run(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.launch.archive.run_members(api.str_param(params, "run", required=True))

    async def _launch_run_tail(self, params: dict[str, Any]) -> dict[str, Any]:
        run = api.str_param(params, "run", required=True)
        return self.launch.archive.run_tail(run, api.str_param(params, "member", required=True))

    async def _launch_run_rates(self, params: dict[str, Any]) -> dict[str, Any]:
        sample = params.get("sample")
        start = params.get("start")
        span_s = params.get("span_s")
        for name, number in (("sample", sample), ("start", start)):
            if number is not None and (not isinstance(number, int) or isinstance(number, bool) or number < 0):
                raise api.ApiError(api.INVALID_PARAMS, f"{name} must be a sample number")
        if span_s is not None and (not isinstance(span_s, (int, float)) or isinstance(span_s, bool) or span_s <= 0):
            raise api.ApiError(api.INVALID_PARAMS, "span_s must be a positive number of seconds")
        run = api.str_param(params, "run", required=True)
        return await self.launch.archive.run_rates(run, sample=sample, start=start, span_s=span_s)

    async def _launch_shutdown(self, params: dict[str, Any]) -> dict[str, Any]:
        return await self.launch.shutdown(api.str_param(params, "compute_unit", required=True))

    def _measure(self, verb: str) -> api.Handler:
        async def handler(params: dict[str, Any]) -> Any:
            compute_unit = api.str_param(params, "compute_unit", required=True)
            return await self.launch.call(compute_unit, f"measure.{verb}", {})

        return handler

    def _feed_handler(self, feed: str, *, follow: bool):
        """Handler that makes the calling client a follower of ``feed`` of a unit, or releases it."""

        async def handler(params: dict[str, Any]) -> dict[str, Any]:
            compute_unit = api.str_param(params, "compute_unit", required=True)
            client = api.str_param(params, "client") or ""
            call = self.launch.feed_follow if follow else self.launch.feed_unfollow
            return await call(feed, compute_unit, client)

        return handler

    async def _monitor_sample(self, params: dict[str, Any]) -> dict[str, Any]:
        compute_unit = api.str_param(params, "compute_unit", required=True)
        return await self.launch.call(compute_unit, "monitor.sample", {"interval": _sample_interval(params)})

    async def _monitor_options(self, params: dict[str, Any]) -> dict[str, Any]:
        compute_unit = api.str_param(params, "compute_unit", required=True)
        client = api.str_param(params, "client") or ""
        wants = {}
        for name in launch.TRACER_OPTIONS:
            if name in params:
                if not isinstance(params[name], bool):
                    raise api.ApiError(api.INVALID_PARAMS, f"{name} must be a boolean")
                wants[name] = params[name]
        return await self.launch.tracer_options(compute_unit, client, wants)

    async def _resources_sample(self, params: dict[str, Any]) -> dict[str, Any]:
        compute_unit = api.str_param(params, "compute_unit", required=True)
        return await self.launch.call(compute_unit, "resources.sample", {"interval": _sample_interval(params)})

    async def _rviz_start(self, params: dict[str, Any]) -> dict[str, Any]:
        return (await self.launch.start_rviz()).to_view()

    async def _fs_list(self, params: dict[str, Any]) -> dict[str, Any]:
        files = api.bool_param(params, "files")
        hidden = api.bool_param(params, "hidden")
        return await asyncio.to_thread(browse.list_directory, params.get("path"), files=files, hidden=hidden)

    async def _settings_set(self, params: dict[str, Any]) -> dict[str, Any]:
        await asyncio.to_thread(self.storage.set, params)
        self.records.record_root = self.storage.records
        return self.storage.view()

    # -- connection handling -----------------------------------------------

    async def _on_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, listener: str = LISTENER_LOOPBACK
    ) -> None:
        task = asyncio.current_task()
        connections = self._connections.setdefault(listener, set())
        connections.add(task)
        try:
            if len(connections) > self._max_connections:
                await write_response(
                    writer, _error_response(api.ApiError(api.UNAVAILABLE, "too many open connections"))
                )
                return
            await self._serve_one(reader, writer, listener)
        except (ConnectionError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            pass
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - one connection must not take the daemon down
            logger.exception("unhandled error while serving a connection")
        finally:
            connections.discard(task)
            writer.close()

    async def _serve_one(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, listener: str) -> None:
        try:
            request = await read_request(reader)
        except HttpError as exc:
            error = api.ApiError(api.code_for_status(exc.status), exc.message)
            await write_response(writer, Response.json(exc.status, api.error_body(error)))
            return
        logger.debug("%s %s", request.method, request.path)
        caller = self._caller(writer, request, listener)
        try:
            if listener == LISTENER_PEER and not self._peer_client_allowed(caller):
                raise api.ApiError(api.FORBIDDEN, "the peer listener serves the main daemon")
            self._check_host(request, caller)
            if request.path == EVENTS_PATH and request.method == "GET":
                self._check_api_fetch(request, caller)
                await self._stream_events(reader, writer, listener)
                return
            response = await self._route(request, caller)
        except api.ApiError as exc:
            response = _error_response(exc)
        await write_response(writer, response, head_only=request.method == "HEAD")

    def _peer_client_allowed(self, caller: Caller) -> bool:
        """Whether a request to a peer listener comes from the main daemon: from its address, with mutual TLS
        under a certificate naming that address; a refused client is logged once."""
        client = _client_address(caller.client)
        if client in self._peer_clients and (self._peer_tls is None or client in caller.certified):
            return True
        refused = (client, caller.user)
        if refused not in self._refused_peer_clients:
            self._refused_peer_clients.add(refused)
            logger.warning(
                "peer listener refused %s%s: it accepts the main daemon at %s",
                client,
                "" if caller.user is None else f" ({caller.user})",
                sorted(self._peer_clients),
            )
        return False

    @staticmethod
    def _check_host(request: Request, caller: Caller) -> None:
        if request.header("host") not in caller.hosts:
            raise api.ApiError(api.FORBIDDEN, "Host header does not name this daemon")

    @staticmethod
    def _check_api_fetch(request: Request, caller: Caller) -> None:
        if request.header("sec-fetch-site") in ("cross-site", "same-site"):
            raise api.ApiError(api.FORBIDDEN, "cross-site API requests are refused")
        origin = request.header("origin")
        if origin and origin not in {f"{caller.scheme}://{host}" for host in caller.hosts}:
            raise api.ApiError(api.FORBIDDEN, f"origin {origin!r} is not allowed")

    async def _route(self, request: Request, caller: Caller) -> Response:
        if request.path.startswith(API_PREFIX):
            self._check_api_fetch(request, caller)
            if request.path == RPC_PATH:
                if request.method != "POST":
                    raise api.ApiError(api.METHOD_NOT_ALLOWED, f"{RPC_PATH} accepts POST")
                return await self._rpc(request, caller)
            name = self.methods.method_for_get(request.path[len(API_PREFIX) :])
            if name is None:
                raise api.ApiError(api.NOT_FOUND, f"no API endpoint at {request.path}")
            if request.method not in ("GET", "HEAD"):
                raise api.ApiError(api.METHOD_NOT_ALLOWED, f"{request.path} accepts GET")
            return Response.json(HTTPStatus.OK, api.ok_body(await self._call(name, {}, caller)))

        if request.method not in ("GET", "HEAD"):
            raise api.ApiError(api.METHOD_NOT_ALLOWED, "static files accept GET")
        if request.path == "/favicon.ico":
            # Browsers ask here when a page names no icon; every page does, but not every client reads it.
            return await self._file_response(request, assets.web_file(assets.FAVICONS["light"]))
        if request.path.startswith(BUNDLE_PREFIX):
            relative = request.path[len(BUNDLE_PREFIX) :]
            path = assets.web_file(relative) if relative.split("/")[0] in assets.BUNDLE_SUBDIRS else None
            return await self._file_response(request, path)
        site_path = request.path[1:]
        if site_path == "" or site_path.endswith("/"):
            site_path += INDEX_PAGE
        elif "." not in site_path.rsplit("/", 1)[-1]:
            # A directory named without its slash; its pages link relative to the directory.
            return Response(HTTPStatus.FOUND, [("Location", f"{request.path}/")])
        try:
            text = await asyncio.to_thread(self._render, site_path)
        except (OSError, ValueError) as exc:
            # An export read while a build rewrites it; the next read sees the finished files.
            logger.info("export unreadable for %s: %s", request.path, exc)
            if _is_page(site_path):
                return _status_page(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    "Export is being rewritten",
                    "The system's exported files could not be read, as happens while a build rewrites them. "
                    "This page reloads until they are complete.",
                    reload_s=RETRY_RELOAD_S,
                )
            raise api.ApiError(api.UNAVAILABLE, f"export unreadable at {request.path}; retry") from exc
        if text is None:
            logger.info("nothing served at %s", request.path)
            if _is_page(site_path):
                # An address that serves nothing opens the systems index, which names it and, while a build
                # may still write it, retries it.
                query = {MISSING_QUERY: request.path}
                if self._build_running():
                    query[BUILDING_QUERY] = "1"
                location = f"{INDEX_PATH}?{urlencode(query)}"
                return Response(HTTPStatus.FOUND, [("Location", location), ("Cache-Control", "no-store")])
            raise api.ApiError(api.NOT_FOUND, f"nothing served at {request.path}")
        content_type = _content_type(Path(site_path))
        headers = [("Content-Type", content_type), ("Cache-Control", "no-cache")]
        if content_type.startswith(SVG_CONTENT_TYPE):
            # A system's icon is design content; opened on its own it runs no script on the daemon's origin.
            headers.append(("Content-Security-Policy", SVG_CSP))
        return Response(HTTPStatus.OK, headers, text.encode())

    def _build_running(self) -> bool:
        return any(job.spec.kind == build.BUILD_JOB_KIND and job.active for job in self.jobs.list())

    def _render(self, site_path: str) -> Optional[str]:
        """A site page drawn from the exports as they are now; each request sees the latest build.
        A system icon reads only its own system's export."""
        parts = site_path.split("/")
        if len(parts) == 4 and parts[0] == SYSTEMS_DIR and parts[3] == ICON_FILE:
            export = exports.find_system(self.install_root, parts[1], parts[2])
            systems = [export] if export is not None else []
        else:
            systems, _ = exports.discover_systems(self.install_root)
        return Site(systems, record_root=self.storage.records).render(site_path)

    async def _file_response(self, request: Request, path: Optional[Path]) -> Response:
        if path is None:
            raise api.ApiError(api.NOT_FOUND, f"nothing served at {request.path}")
        body = await asyncio.to_thread(path.read_bytes)
        return Response(HTTPStatus.OK, [("Content-Type", _content_type(path)), ("Cache-Control", "no-cache")], body)

    async def _rpc(self, request: Request, caller: Caller) -> Response:
        media_type = request.header("content-type").split(";", 1)[0].strip().lower()
        if media_type != "application/json":
            raise api.ApiError(api.UNSUPPORTED_MEDIA_TYPE, "requests must be application/json")
        if not request.header(CLIENT_HEADER):
            raise api.ApiError(api.FORBIDDEN, f"missing {CLIENT_HEADER} header")
        request_id: api.RequestId = None
        try:
            request_id, method, params = api.parse_rpc(request.body)
            result = await self._call(method, params, caller)
        except api.ApiError as exc:
            return _error_response(exc, request_id, with_id=True)
        return Response.json(HTTPStatus.OK, api.ok_body(result, request_id))

    async def _call(self, name: str, params: dict[str, Any], caller: Caller = Caller()) -> Any:
        """Result of a method for ``caller``; health names its access, its peer and the methods it is granted."""
        granted = self._granted(caller)
        if caller.network and name in self.methods.names() and name not in granted:
            raise api.ApiError(api.FORBIDDEN, f"{name} needs the loopback listener")
        if caller.access == ACCESS_PEER and name not in MONITOR_METHODS:
            logger.info("%s from %s calls %s", caller.user or "peer", caller.client, name)
        try:
            result = await self.methods.call(name, params)
            if name == "health":
                result = {
                    **result,
                    "access": caller.access,
                    "user": caller.user,
                    "methods": sorted(granted.intersection(result["methods"])),
                }
            return result
        except api.ApiError:
            raise
        except Exception as exc:  # noqa: BLE001 - reported to the caller as an internal error
            logger.exception("API method %s failed", name)
            raise api.ApiError(api.INTERNAL, f"{name} failed: {exc}") from exc

    async def _stream_events(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, listener: str = LISTENER_LOOPBACK
    ) -> None:
        subscriber = self.hub.subscribe(listener)
        if subscriber is None:
            await write_response(writer, _error_response(api.ApiError(api.UNAVAILABLE, "too many event streams")))
            return
        eof = asyncio.ensure_future(reader.read(1))
        try:
            writer.write(
                response_head(
                    HTTPStatus.OK,
                    [("Content-Type", "text/event-stream; charset=utf-8"), ("Cache-Control", "no-store")],
                )
            )
            hello = {"pid": os.getpid(), "started_at": self._started_at, "last_seq": self.hub.last_seq}
            writer.write(f"retry: {events.RECONNECT_DELAY_MS}\n\n".encode())
            writer.write(f"event: {events.TOPIC_HELLO}\ndata: {json.dumps(hello, separators=(',', ':'))}\n\n".encode())
            await writer.drain()
            while True:
                get = asyncio.ensure_future(subscriber.queue.get())
                done, _ = await asyncio.wait({get, eof}, return_when=asyncio.FIRST_COMPLETED)
                if get not in done:
                    get.cancel()
                    return
                event = get.result()
                if event is None:
                    return
                writer.write(event.encode())
                await writer.drain()
        finally:
            eof.cancel()
            self.hub.unsubscribe(subscriber)
            if self.hub.subscriber_count == 0:
                self.launch.release_follows()
                self.peers.release_follows()
