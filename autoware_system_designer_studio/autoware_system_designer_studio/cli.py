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

"""``autoware-system-designer-studio``: serve the studio over an install tree, or pack it for ``file://``."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import ipaddress
import json
import logging
import re
import signal
import ssl
import sys
from pathlib import Path
from typing import Mapping, Optional, Sequence

from .exports import discover_systems, resolve_install_root
from .pack import PackError, pack
from .serve import architecture, auth, peers, startup
from .serve.build import resolve_workspace
from .serve.launch import LaunchEnvError, capture_env
from .serve.server import BIND_HOST, HEARTBEAT_INTERVAL_S, ServeDaemon
from .serve.storage import Storage

logger = logging.getLogger("autoware_system_designer.studio")

PROG = "autoware-system-designer-studio"
DEFAULT_PORT = 8780
_UNIT_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


def _unit_name(value: str) -> str:
    if not _UNIT_NAME.match(value):
        raise argparse.ArgumentTypeError(f"invalid compute unit name {value!r} (expected {_UNIT_NAME.pattern})")
    return value


def _listen(value: str) -> tuple[str, Optional[int]]:
    """(address, port) of a --listen ADDRESS[:PORT]; the port is None when left to the daemon's."""
    host, port = value, None
    if value.startswith("["):
        host, _, rest = value[1:].partition("]")
        port = rest[1:] if rest.startswith(":") else None
    elif value.count(":") == 1:
        host, _, port = value.partition(":")
    try:
        address = ipaddress.ip_address(host)
        number = None if port is None else int(port)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid listen address {value!r} (expected ADDRESS[:PORT])") from None
    if address.is_unspecified:
        raise argparse.ArgumentTypeError("a network listener needs the address of one interface")
    if number is not None and not 0 <= number <= 65535:
        raise argparse.ArgumentTypeError("the port must be within 0..65535")
    return str(address), number


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--install-root",
        help="install tree holding the exports (default: first COLCON_PREFIX_PATH entry, "
        "else the tree holding this package)",
    )
    parser.add_argument(
        "--record-dir",
        type=Path,
        help="measurement record root (default: $AUTOWARE_SYSTEM_DESIGNER_RECORD_DIR, "
        "else records/ of the config root)",
    )
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])


def _parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=PROG, description="Autoware System Designer studio.")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help=f"serve the studio and the control API on http://{BIND_HOST}")
    _add_common(serve)
    serve.add_argument(
        "--workspace",
        help="colcon workspace builds run in (default: parent of the install tree when it holds src/; "
        "without one, builds are unavailable)",
    )
    serve.add_argument(
        "--port",
        type=int,
        help=f"TCP port, 0 picks a free one (default: the environment's daemon port, else {DEFAULT_PORT})",
    )
    _add_environment(serve)
    serve.add_argument(
        "--compute-unit",
        dest="compute_units",
        action="append",
        type=_unit_name,
        help="compute unit local to this daemon (repeatable; default: the units bound to the environment, "
        "else every onboard unit)",
    )
    serve.add_argument(
        "--peer",
        dest="peers",
        action="append",
        default=[],
        metavar="UNIT=URL",
        help="daemon serving another compute unit, as <unit>=http://127.0.0.1:<port>, or "
        "<unit>=https://<address>:<port> for the peer listener of a daemon on another device "
        "(repeatable; replaces the site file's binding of the unit)",
    )
    serve.add_argument(
        "--peer-ssh",
        dest="peer_ssh",
        action="append",
        default=[],
        metavar="UNIT=DESTINATION",
        help="SSH destination the unit's peer on 127.0.0.1 is forwarded from (repeatable)",
    )
    serve.add_argument(
        "--ssh-config",
        type=Path,
        help="SSH configuration file of the forwards to peers on other devices (default: the user's)",
    )
    serve.add_argument(
        "--site-file",
        type=Path,
        help="YAML file naming 'ee_architecture' and 'environment' of this daemon, binding compute units to "
        f"peer daemons under 'peers' and naming its startup launch under 'startup' (default: ${peers.SITE_FILE_ENV})",
    )
    serve.add_argument(
        "--listen",
        action="append",
        default=[],
        type=_listen,
        metavar="ADDRESS[:PORT]",
        help="address of this device the studio is also served on, for monitoring by the units of its network "
        "(repeatable; default port: the daemon's)",
    )
    serve.add_argument(
        "--peer-listen",
        action="append",
        default=[],
        type=_listen,
        metavar="ADDRESS[:PORT]",
        help="address of this device the main daemon reaches this one at, served to the daemons holding a "
        "certificate of --peer-ca (repeatable; default port: the daemon's; default: the environment's address "
        "when the main daemon is in another network namespace)",
    )
    serve.add_argument(
        "--peer-cert",
        type=Path,
        help="certificate chain of this daemon towards its peers, on its peer listeners and its links to them",
    )
    serve.add_argument("--peer-key", type=Path, help="private key of --peer-cert (default: held by the same file)")
    serve.add_argument(
        "--peer-ca", type=Path, help="certificate authority whose certificates identify the daemons to each other"
    )
    serve.add_argument("--tls-cert", type=Path, help="certificate chain the network listeners are encrypted with")
    serve.add_argument("--tls-key", type=Path, help="private key of --tls-cert (default: held by the same file)")
    serve.add_argument(
        "--users-file",
        type=Path,
        help="YAML file of the users who sign in on a network listener to launch and stop compute units, "
        "as 'users: {<name>: <password record>}' (see the password command); needs --tls-cert",
    )
    serve.add_argument(
        "--startup-system",
        metavar="PACKAGE:SYSTEM",
        help="system launched on this daemon's compute units once it serves (default: the site file's startup launch)",
    )
    serve.add_argument("--startup-mode", metavar="MODE", help="mode of the startup launch (default: the system's)")
    serve.add_argument("--startup-deploy", metavar="VARIANT", help="deploy variant of the startup launch")
    serve.add_argument(
        "--startup-arg",
        dest="startup_args",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="system argument of the startup launch (repeatable)",
    )
    serve.add_argument(
        "--startup-respawn",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="restart the processes of the startup launch that exit non-cleanly (default: the site file's, else on)",
    )
    serve.add_argument(
        "--env-script",
        type=Path,
        help="setup script sourced once into the environment launch jobs run in "
        "(default: this process's environment; start serve from a sourced shell)",
    )
    serve.add_argument(
        "--rviz-config",
        type=Path,
        help="RViz configuration opened by rviz.start (default: autoware_launch's autoware.rviz "
        "under the launch environment's ament prefixes, else none)",
    )
    serve.add_argument(
        "--bag-dir",
        dest="bag_dirs",
        action="append",
        default=[],
        type=Path,
        help="directory the bag of a dropped file is searched under, for a replay (repeatable)",
    )
    serve.add_argument(
        "--log-root",
        type=Path,
        help="directory of the run logs, launch/ and replay/ under it "
        "(default: the settings file's, else /tmp/autoware_system_designer_logs)",
    )
    serve.add_argument(
        "--config-root",
        type=Path,
        help="directory of the kept files, records/ and replay_setups/ under it "
        "(default: the settings file's, else ~/.autoware/system_designer)",
    )
    serve.add_argument(
        "--heartbeat-interval",
        type=float,
        default=HEARTBEAT_INTERVAL_S,
        help=f"seconds between event-stream heartbeats (default {HEARTBEAT_INTERVAL_S:g})",
    )

    pack_cmd = commands.add_parser("pack", help="write the studio pages of the exports to a directory for file://")
    _add_common(pack_cmd)
    pack_cmd.add_argument("-o", "--output", type=Path, required=True, help="directory to write (created)")
    pack_cmd.add_argument(
        "--system",
        dest="systems",
        action="append",
        help="system to include, by name or package:name (repeatable; default: every exported system)",
    )

    environment = commands.add_parser(
        "environment",
        help="print what an E/E architecture gives the daemon of an environment, or its environments, as JSON",
    )
    _add_common(environment)
    _add_environment(environment)

    commands.add_parser(
        "password",
        help="print the record of a password for a users file; the password is asked for, or read from a piped input",
    )

    args = parser.parse_args(argv)
    if args.command == "serve" and (args.ee_architecture is None) != (args.environment is None):
        parser.error("--ee-architecture and --environment go together")
    if args.command == "environment" and args.ee_architecture is None:
        parser.error("--ee-architecture is required")
    if args.command == "serve":
        if args.port is not None and not 0 <= args.port <= 65535:
            serve.error("--port must be within 0..65535")
        if args.rviz_config is not None and not args.rviz_config.is_file():
            serve.error(f"--rviz-config {args.rviz_config} is not a file")
        if args.ssh_config is not None and not args.ssh_config.is_file():
            serve.error(f"--ssh-config {args.ssh_config} is not a file")
        if args.heartbeat_interval <= 0:
            serve.error("--heartbeat-interval must be positive")
        if args.tls_key is not None and args.tls_cert is None:
            serve.error("--tls-key goes with --tls-cert")
        if (args.tls_cert is not None or args.users_file is not None) and not args.listen:
            serve.error("--tls-cert and --users-file are for the listeners of --listen")
        if args.users_file is not None and args.tls_cert is None:
            serve.error("--users-file needs --tls-cert: users sign in on encrypted listeners only")
        if args.peer_key is not None and args.peer_cert is None:
            serve.error("--peer-key goes with --peer-cert")
        if (args.peer_cert is None) != (args.peer_ca is None):
            serve.error("--peer-cert and --peer-ca go together")
        if args.peer_listen and args.peer_cert is None:
            serve.error("--peer-listen needs --peer-cert and --peer-ca: peers connect with mutual TLS only")
        try:
            site_file = peers.site_file_path(args.site_file)
            args.site_peers = [] if site_file is None else peers.load_site_file(site_file)
            args.flag_peers = [peers.parse_peer(text) for text in args.peers]
            args.flag_peer_ssh = [peers.parse_peer_ssh(text) for text in args.peer_ssh]
            if site_file is not None and args.ee_architecture is None:
                args.ee_architecture, args.environment = peers.load_site_environment(site_file)
                if (args.ee_architecture is None) != (args.environment is None):
                    serve.error(f"site file {site_file}: ee_architecture and environment go together")
            # With an architecture the bindings are complete once the exports are read.
            if args.ee_architecture is None:
                args.peer_specs = _peer_specs(args, (), args.compute_units or (), _port(args, None))
            args.startup_spec = _startup_spec(args, site_file)
        except (peers.PeerConfigError, startup.StartupConfigError) as exc:
            serve.error(str(exc))
    return args


def _startup_spec(args: argparse.Namespace, site_file: Optional[Path]) -> Optional[startup.StartupSpec]:
    """Startup launch of the daemon: the site file's, with the --startup-* flags over it."""
    site = None
    if site_file is not None:
        try:
            site = startup.parse_block(peers.read_site_file(site_file).get(startup.SITE_STARTUP_KEY))
        except startup.StartupConfigError as exc:
            raise startup.StartupConfigError(f"site file {site_file}: {startup.SITE_STARTUP_KEY}: {exc}") from exc
    return startup.with_flags(
        site,
        system=args.startup_system,
        mode=args.startup_mode,
        deploy=args.startup_deploy,
        args=[startup.parse_arg(text) for text in args.startup_args],
        respawn=args.startup_respawn,
    )


def _port(args: argparse.Namespace, binding: Optional[architecture.EnvironmentBinding]) -> int:
    if args.port is not None:
        return args.port
    return DEFAULT_PORT if binding is None or binding.port is None else binding.port


def _peer_specs(
    args: argparse.Namespace, derived: Sequence[peers.PeerSpec], local_units: Sequence[str], port: int
) -> list[peers.PeerSpec]:
    """Peer bindings of the daemon: the architecture's for units it does not serve itself, replaced unit by unit by
    the site file's and the flags'."""
    derived = [spec for spec in derived if spec.unit not in local_units]
    specs = peers.merge_specs(derived, args.site_peers, args.flag_peers)
    specs = peers.with_ssh(specs, args.flag_peer_ssh)
    peers.validate_specs(specs, local_units, port)
    return specs


def _add_environment(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--ee-architecture",
        metavar="NAME",
        help="E/E architecture the exported systems are deployed on; with --environment it gives the daemon "
        "its compute units, its port and, in the main environment, its peers",
    )
    parser.add_argument(
        "--environment",
        metavar="DEVICE/ENVIRONMENT",
        help="execution environment of the E/E architecture this daemon runs in",
    )


def _environment_binding(args: argparse.Namespace, install_root: Path) -> Optional[architecture.EnvironmentBinding]:
    """The daemon's place in the E/E architecture it names; raises ArchitectureError when the exports give none."""
    if args.ee_architecture is None:
        return None
    systems, _ = discover_systems(install_root)
    return architecture.resolve(systems, args.ee_architecture, args.environment)


async def _serve(daemon: ServeDaemon) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    port = await daemon.start()
    print(f"serving {daemon.install_root} on http://{BIND_HOST}:{port}/", flush=True)
    try:
        await stop.wait()
    finally:
        await daemon.stop()


def _install_root(args: argparse.Namespace) -> Path:
    install_root: Optional[Path] = resolve_install_root(args.install_root)
    if install_root is None or not install_root.is_dir():
        sys.exit("no install tree; pass --install-root or source the workspace setup script")
    return install_root


def _serve_binding(args: argparse.Namespace, install_root: Path) -> Optional[architecture.EnvironmentBinding]:
    """The daemon's place in its E/E architecture; one the exports cannot give warns and the daemon runs without,
    serving only the units --compute-unit names."""
    try:
        return _environment_binding(args, install_root)
    except architecture.ArchitectureError as exc:
        logger.warning(f"serving without an E/E architecture, only compute unit(s) {args.compute_units or []}: {exc}")
        return None


def _served_units(args: argparse.Namespace, binding: Optional[architecture.EnvironmentBinding]) -> Optional[list[str]]:
    """Units the daemon serves: --compute-unit's, else its environment's; None for every onboard unit, which only a
    daemon naming no architecture serves."""
    if args.compute_units is not None:
        return list(args.compute_units)
    if binding is not None:
        return list(binding.units)
    return None if args.ee_architecture is None else []


def _run_serve(args: argparse.Namespace) -> None:
    install_root = _install_root(args)
    binding = _serve_binding(args, install_root)
    port = _port(args, binding)
    served_units = _served_units(args, binding)
    if binding is None:
        try:
            peer_specs = (
                args.peer_specs if args.ee_architecture is None else _peer_specs(args, (), served_units or (), port)
            )
        except peers.PeerConfigError as exc:
            sys.exit(str(exc))
    else:
        try:
            peer_specs = _peer_specs(args, binding.peers, served_units, port)
        except peers.PeerConfigError as exc:
            sys.exit(str(exc))
    try:
        launch_env = capture_env(args.env_script)
    except LaunchEnvError as exc:
        sys.exit(str(exc))
    try:
        tls = _tls_context(args)
        users = None if args.users_file is None else auth.load_users(args.users_file)
    except (OSError, ssl.SSLError, auth.AuthConfigError) as exc:
        sys.exit(f"network listener: {exc}")
    try:
        peer_tls = None if args.peer_cert is None else peers.PeerTls.load(args.peer_cert, args.peer_key, args.peer_ca)
    except peers.PeerConfigError as exc:
        sys.exit(str(exc))
    peer_listen = _peer_listen(args, binding, peer_tls)
    if peer_tls is None:
        direct = sorted({spec.url for spec in peer_specs if spec.url.startswith("https://")})
        if direct:
            logger.warning(f"peer(s) at {', '.join(direct)} stay unreachable: they need --peer-cert and --peer-ca")
    try:
        daemon = _daemon(
            args, install_root, launch_env, binding, port, served_units, peer_specs, tls, users, peer_listen, peer_tls
        )
    except ValueError as exc:
        sys.exit(f"studio settings: {exc}")
    try:
        asyncio.run(_serve(daemon))
    except OSError as exc:
        sys.exit(f"cannot serve on {BIND_HOST}:{port}: {exc}")


def _tls_context(args: argparse.Namespace) -> Optional[ssl.SSLContext]:
    """Server context of the network listeners; None without a certificate."""
    if args.tls_cert is None:
        return None
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(args.tls_cert, args.tls_key)
    return context


def _peer_listen(
    args: argparse.Namespace, binding: Optional[architecture.EnvironmentBinding], peer_tls: Optional[peers.PeerTls]
) -> list[tuple[str, Optional[int]]]:
    """Peer listeners of the daemon: --peer-listen's, else the one its environment takes, which a daemon without a
    peer certificate leaves out."""
    if args.peer_listen:
        return list(args.peer_listen)
    if binding is None or binding.peer_listen is None:
        return []
    if peer_tls is None:
        logger.warning(
            f"no peer listener on {binding.peer_listen}: it needs --peer-cert and --peer-ca, "
            "so the main daemon cannot reach this one"
        )
        return []
    return [(binding.peer_listen, None)]


def _run_password() -> None:
    if sys.stdin.isatty():
        password = getpass.getpass("Password: ")
        if getpass.getpass("Again: ") != password:
            sys.exit("the passwords differ")
    else:
        password = sys.stdin.readline().rstrip("\n")
    if not password:
        sys.exit("empty password")
    print(auth.hash_password(password), flush=True)


def _run_environment(args: argparse.Namespace) -> None:
    install_root = _install_root(args)
    try:
        if args.environment is not None:
            view = _environment_binding(args, install_root).to_view()
        else:
            systems, _ = discover_systems(install_root)
            view = architecture.describe(systems, args.ee_architecture)
    except architecture.ArchitectureError as exc:
        sys.exit(str(exc))
    print(json.dumps(view, indent=2), flush=True)


def _daemon(
    args: argparse.Namespace,
    install_root: Path,
    launch_env: Mapping[str, str],
    binding: Optional[architecture.EnvironmentBinding],
    port: int,
    served_units: Optional[Sequence[str]],
    peer_specs: Sequence[peers.PeerSpec],
    tls: Optional[ssl.SSLContext],
    users: Optional[Mapping[str, auth.PasswordRecord]],
    peer_listen: Sequence[tuple[str, Optional[int]]] = (),
    peer_tls: Optional[peers.PeerTls] = None,
) -> ServeDaemon:
    return ServeDaemon(
        install_root,
        port=port,
        served_units=served_units,
        environment=binding,
        ssh_config=args.ssh_config,
        workspace=resolve_workspace(install_root, args.workspace),
        record_root=args.record_dir,
        bag_dirs=args.bag_dirs,
        log_root=args.log_root,
        config_root=args.config_root,
        launch_env=launch_env,
        env_script=args.env_script,
        rviz_config=args.rviz_config,
        peer_specs=peer_specs,
        startup_spec=args.startup_spec,
        listen=args.listen,
        tls=tls,
        users=users,
        peer_listen=peer_listen,
        peer_tls=peer_tls,
        heartbeat_s=args.heartbeat_interval,
    )


def _run_pack(args: argparse.Namespace) -> None:
    install_root = _install_root(args)
    output = args.output.expanduser().resolve()
    try:
        record_root = args.record_dir or Storage.load().records
        written, errors = pack(install_root, output, systems=args.systems, record_root=record_root)
    except (PackError, ValueError) as exc:
        sys.exit(str(exc))
    for error in errors:
        logger.warning("skipped %s: %s", error.path, error.message)
    print(f"packed {len(written)} file(s); open file://{output / 'index.html'}", flush=True)


def main(argv: Optional[Sequence[str]] = None) -> None:
    args = _parse_args(argv)
    if args.command == "password":
        _run_password()
        return
    logging.basicConfig(level=args.log_level, format="[%(levelname)s] %(name)s: %(message)s")
    if args.command == "serve":
        _run_serve(args)
    elif args.command == "environment":
        _run_environment(args)
    else:
        _run_pack(args)


if __name__ == "__main__":
    main()
