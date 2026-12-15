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

"""Domain bridges of a system: the generated bridge processes and the connections each one carries."""

import logging
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Iterator, List, Optional, Tuple

import yaml

from autoware_system_designer.builder.config.launch_manager import LaunchManager
from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.source_location import format_source, source_from_config
from autoware_system_designer.model.config import DomainBridge, SystemConfig
from autoware_system_designer.model.execution import LaunchConfig, LaunchState

if TYPE_CHECKING:
    from autoware_system_designer.builder.instances.instances import Instance

logger = logging.getLogger(__name__)

DOMAIN_BRIDGE_TYPES_FILE = Path(__file__).resolve().parents[1] / "config" / "domain_bridge_types.yaml"

# Port roles of a topic connection; a connection of a server and a client is a service.
_TOPIC_ROLES = (None, "publisher", "subscriber")
_SERVICE_ROLES = {"server", "client"}
# Keys of a domain bridge type: its process and the far-side naming rule of topics and services.
_TYPE_KEYS = ("package", "executable", "topic_name", "service_name")


@dataclass
class DomainBridgeCarriage:
    """What the declared bridges of a built tree carry: export records, and the defects of a strict build."""

    records: List[Dict[str, Any]] = field(default_factory=list)
    issues: List[str] = field(default_factory=list)


@lru_cache(maxsize=None)
def domain_bridge_types() -> Dict[str, Dict[str, Any]]:
    """Bridge process spec of each domain bridge type, as declared in the domain bridge types file."""
    with open(DOMAIN_BRIDGE_TYPES_FILE) as f:
        types = yaml.safe_load(f) or {}
    for type_name, spec in types.items():
        if not isinstance(spec, dict) or not all(spec.get(key) for key in _TYPE_KEYS):
            raise ValidationError(
                f"Domain bridge type '{type_name}' in {DOMAIN_BRIDGE_TYPES_FILE} needs {', '.join(_TYPE_KEYS)}"
            )
    return types


def domain_bridge_config_file(bridge_name: str) -> str:
    """File name of a bridge's generated configuration, inside the mode's bridge configuration directory."""
    return f"{bridge_name}.yaml"


def _unit_domains(system_config: SystemConfig) -> Dict[str, Optional[str]]:
    return {unit.name: unit.communication_domain for unit in system_config.compute_units or []}


def _domain_ids(system_config: SystemConfig) -> Dict[str, Optional[int]]:
    return {domain.name: domain.id for domain in system_config.communication_domains or []}


def _domain_prefixes(system_config: SystemConfig) -> Dict[str, Optional[str]]:
    return {domain.name: domain.prefix for domain in system_config.communication_domains or []}


def far_side_name(bridge: DomainBridge, name: str, origin_prefix: str, is_service: bool) -> str:
    """Name a topic or service of one domain takes in another, by the naming rule of the bridge's type."""
    spec = domain_bridge_types()[bridge.type]
    template = spec["service_name"] if is_service else spec["topic_name"]
    return template.format(prefix=origin_prefix, prefix_name=origin_prefix.lstrip("/"), name=name)


def scope_instances_by_domain(instance: "Instance") -> None:
    """Place every instance in the communication domain of its compute unit."""
    unit_domains = _unit_domains(instance.configuration)
    for inst in instance.iter_tree():
        inst.set_communication_domain(unit_domains.get(inst.compute_unit) or "")


def apply_bridge_names(instance: "Instance") -> None:
    """Give each subscriber and client fed across a bridge the name its bridge exposes in its domain.

    A name the bridge shares keeps the publisher's; a renamed one takes its declared name; a global port
    keeps its own. A module input then names what its node inputs receive, in the module's domain.
    Every publisher of a port reaches it under one name, whichever domain it runs in.
    """
    system_config = instance.configuration
    bridges = system_config.domain_bridges or []
    if not bridges:
        return
    unit_domains = _unit_domains(system_config)
    prefixes = _domain_prefixes(system_config)
    by_domains = {frozenset(bridge.domains): bridge for bridge in bridges}
    far_names = {bridge.name: bridge.far_names() for bridge in bridges}
    arrivals: Dict[int, Tuple[Any, Dict[str, Tuple[Any, Optional[str]]]]] = {}
    for out_port, publisher, in_port, subscriber in _node_connections(instance):
        source = unit_domains.get(publisher.compute_unit)
        target = unit_domains.get(subscriber.compute_unit)
        if in_port.is_global or not _bridged_at_debug_level(instance, out_port, in_port):
            continue
        name = out_port.get_topic()
        bridge = by_domains.get(frozenset((source, target))) if source != target else None
        if bridge is not None and name not in bridge.shared_names:
            is_service = {out_port.role, in_port.role} == _SERVICE_ROLES
            name = far_names[bridge.name].get((source, name)) or far_side_name(
                bridge, name, prefixes[source], is_service
            )
            in_port.bridged_topic = name.lstrip("/").split("/")
        arrivals.setdefault(id(in_port), (in_port, {}))[1].setdefault(name, (out_port, source))
    for in_port, names in arrivals.values():
        if len(names) > 1 and len({domain for _, domain in names.values()}) > 1:
            listed = "".join(
                f"\n  {port.port_path} in '{domain}' as '{name}'" for name, (port, domain) in sorted(names.items())
            )
            raise ValidationError(
                f"[E_TOPIC_CONFLICT] {in_port.role or 'input'} '{in_port.port_path}' is reached under "
                f"{len(names)} names across communication domains, and a port takes one topic:{listed}\n"
                "Share the name on the bridge, or connect publishers of one domain."
            )
    _bridge_interface_inputs(instance)


def _bridge_interface_inputs(instance: "Instance") -> None:
    """Give a module input the topic its node inputs receive when a bridge renames it for all of them."""
    for inst in instance.iter_tree():
        if inst is instance or inst.entity_type == "node":
            continue
        for in_port in inst.link_manager.get_all_in_ports():
            if not in_port.is_interface or not in_port.servers:
                continue
            leaves = in_port.get_reference_list()
            if not any(leaf.bridged_topic for leaf in leaves):
                continue
            topics = {tuple(leaf.topic) for leaf in leaves}
            if len(topics) == 1:
                in_port.bridged_topic = list(topics.pop())


def check_domain_bridges(system_config: SystemConfig) -> None:
    """Each declared bridge is of a known type, runs on an onboard unit and joins two declared domains alone.

    Both domains carry an identifier: the bridge process enters them by it, whatever environment it runs in.
    Runs on the resolved config, like the communication domain check.
    """
    bridges = system_config.domain_bridges or []
    if not bridges:
        return
    types = domain_bridge_types()
    ids = _domain_ids(system_config)
    prefixes = _domain_prefixes(system_config)
    units = {unit.name: unit for unit in system_config.compute_units or []}
    names = [bridge.name for bridge in bridges]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        src = source_from_config(system_config, "/domain_bridges")
        raise ValidationError(f"Duplicate domain bridge declaration(s): {duplicates}{format_source(src)}")

    joined: Dict[frozenset, str] = {}
    for idx, bridge in enumerate(bridges):

        def error(message: str, field: str) -> ValidationError:
            src = source_from_config(system_config, f"/domain_bridges/{idx}/{field}")
            return ValidationError(f"Domain bridge '{bridge.name}' {message}{format_source(src)}")

        if bridge.type not in types:
            raise error(f"uses unsupported type '{bridge.type}'. Supported types: {', '.join(sorted(types))}", "type")
        unit = units.get(bridge.compute_unit)
        if unit is None:
            raise error(
                f"references undeclared compute unit '{bridge.compute_unit}'; declared compute units: {list(units)}",
                "compute_unit",
            )
        if unit.kind != "onboard":
            raise error(f"runs on the {unit.kind} compute unit '{unit.name}', which gets no launcher", "compute_unit")
        if len(bridge.domains) != 2 or bridge.domains[0] == bridge.domains[1]:
            raise error(f"joins {bridge.domains}; a bridge joins two different communication domains", "domains")
        undeclared = [domain for domain in bridge.domains if domain not in ids]
        if undeclared:
            raise error(
                f"references undeclared communication domain(s) {undeclared}; "
                f"declared communication domains: {list(ids)}",
                "domains",
            )
        other = joined.setdefault(frozenset(bridge.domains), bridge.name)
        if other != bridge.name:
            raise error(f"joins {bridge.domains}, which domain bridge '{other}' joins already", "domains")
        without_id = [domain for domain in bridge.domains if ids[domain] is None]
        if without_id:
            raise error(
                f"joins {without_id}, declared without an identifier; a bridged communication domain needs an 'id'",
                "domains",
            )
        without_prefix = [domain for domain in bridge.domains if not prefixes[domain]]
        if without_prefix:
            raise error(
                f"joins {without_prefix}, declared without a prefix; "
                "a bridged communication domain needs a 'prefix' for its names in the other domain",
                "domains",
            )
        seen = set()
        for rename_idx, rename in enumerate(bridge.renames):
            field = f"renames/{rename_idx}"
            if rename.origin not in bridge.domains:
                raise error(f"renames '{rename.name}' from '{rename.origin}', which it does not join", field)
            if (rename.origin, rename.name) in seen:
                raise error(f"renames '{rename.name}' from '{rename.origin}' twice", field)
            seen.add((rename.origin, rename.name))
            if rename.name in bridge.shared_names:
                raise error(f"renames '{rename.name}', which it also shares under one name", field)


def apply_domain_bridges(instance: "Instance", config_dir: str) -> None:
    """Add the process of each declared bridge to the system as a node of the bridge's compute unit.

    *config_dir* is where the launched bridge finds its generated configuration.
    """
    from autoware_system_designer.builder.instances.instances import Instance

    system_config = instance.configuration
    for bridge in system_config.domain_bridges or []:
        if bridge.name in instance.children:
            raise ValidationError(f"Domain bridge name '{bridge.name}' conflicts with existing system component name")
        spec = domain_bridge_types()[bridge.type]
        bridge_instance = Instance(
            name=bridge.name, compute_unit=bridge.compute_unit, namespace=[], layer=instance.layer
        )
        bridge_instance.parent = instance
        bridge_instance.entity_type = "node"
        bridge_instance.domain_bridge = bridge.name
        bridge_instance.launch_manager = LaunchManager(
            launch_config=LaunchConfig(
                package_name=spec["package"],
                node_output="both",
                executable=spec["executable"],
                args=f"{config_dir.rstrip('/')}/{domain_bridge_config_file(bridge.name)}",
                launch_time_args=True,
                launch_state=LaunchState.SINGLE_NODE,
            )
        )
        instance.children[bridge.name] = bridge_instance
        logger.info(
            "Created domain bridge '%s' (type=%s, compute_unit=%s, domains=%s)",
            bridge.name,
            bridge.type,
            bridge.compute_unit,
            bridge.domains,
        )


def carry_domain_bridges(instance: "Instance") -> DomainBridgeCarriage:
    """The topics and services each declared bridge carries, and their direction, once the tree is linked.

    A bridge carries a connection whose two ends run in its two domains: a topic from the publisher's
    domain to the subscriber's, a service from the server's domain to the client's. A name a bridge
    writes into a domain is never one it carries out of that domain. The defects leave a connection or
    a bridge dead at runtime: a connection crossing domains no bridge joins, and a bridge joining a
    domain where no node runs. Defects and the connections a bridge cannot carry are logged.
    """
    system_config = instance.configuration
    carriage = DomainBridgeCarriage()
    bridges = system_config.domain_bridges or []
    unit_domains = _unit_domains(system_config)
    if not any(unit_domains.values()):
        return carriage
    ids = _domain_ids(system_config)
    by_domains = {frozenset(bridge.domains): bridge for bridge in bridges}
    far_names = {bridge.name: bridge.far_names() for bridge in bridges}
    topics: Dict[str, Dict[Tuple[str, str], Dict[str, Any]]] = {bridge.name: {} for bridge in bridges}
    services: Dict[str, Dict[str, Dict[str, Any]]] = {bridge.name: {} for bridge in bridges}
    issues = carriage.issues

    left_local = []
    held: set = set()
    for out_port, publisher, in_port, subscriber in _node_connections(instance):
        source = unit_domains.get(publisher.compute_unit)
        target = unit_domains.get(subscriber.compute_unit)
        if source is None or target is None or source == target:
            continue
        connection = f"'{out_port.port_path}' -> '{in_port.port_path}'"
        if not _bridged_at_debug_level(instance, out_port, in_port):
            left_local.append(connection)
            held.add((frozenset((source, target)), out_port.get_topic(), source))
            continue
        crossing = f"crosses the communication domains '{source}' -> '{target}'"
        bridge = by_domains.get(frozenset((source, target)))
        if bridge is None:
            issues.append(f"Connection {connection} {crossing}, which no domain bridge joins")
            continue
        if {out_port.role, in_port.role} == _SERVICE_ROLES:
            service = out_port.get_topic()
            entry = {"service": service, "message_type": out_port.msg_type, "from": source, "to": target}
            if in_port.get_topic() != service:
                entry["far_name"] = in_port.get_topic()
            known = services[bridge.name].setdefault(service, entry)
            _mark_debug(known, out_port, in_port)
            if known["from"] != source:
                raise ValidationError(
                    f"Service '{service}' has servers in the communication domains '{source}' and "
                    f"'{known['from']}'; domain bridge '{bridge.name}' carries a service from one domain"
                )
            continue
        if out_port.role not in _TOPIC_ROLES or in_port.role not in _TOPIC_ROLES:
            logger.warning(
                f"Connection {connection} {crossing}; domain bridge '{bridge.name}' carries topics and services only"
            )
            continue
        topic = out_port.get_topic()
        shared = topic in bridge.shared_names
        declared = far_names[bridge.name].get((source, topic))
        if in_port.is_global and in_port.get_topic() != (topic if shared else declared):
            logger.warning(
                f"Connection {connection} {crossing} on a topic of the subscriber's own; domain bridge "
                f"'{bridge.name}' carries it only as a shared name or a rename to the subscriber's topic"
            )
            continue
        entry = {"topic": topic, "message_type": out_port.msg_type, "from": source, "to": target}
        if not shared:
            entry["far_name"] = in_port.get_topic()
        _mark_debug(topics[bridge.name].setdefault((topic, source), entry), out_port, in_port)

    _carry_declared_renames(instance, bridges, unit_domains, topics, services, held, issues)
    for entry in [
        *(e for t in topics.values() for e in t.values()),
        *(e for v in services.values() for e in v.values()),
    ]:
        if entry.get("debug") is False:
            del entry["debug"]
    for bridge in bridges:
        _check_one_way(bridge, list(topics[bridge.name].values()))

    populated = _populated_domains(instance, unit_domains)
    for bridge in bridges:
        for domain in bridge.domains:
            if domain not in populated:
                issues.append(
                    f"Domain bridge '{bridge.name}' joins the communication domain '{domain}', where no node runs"
                )
        carriage.records.append(
            {
                "name": bridge.name,
                "type": bridge.type,
                "compute_unit": bridge.compute_unit,
                "domains": [{"name": domain, "id": ids[domain]} for domain in bridge.domains],
                "node": instance.children[bridge.name].path,
                "config_file": domain_bridge_config_file(bridge.name),
                "topics": sorted(topics[bridge.name].values(), key=lambda entry: (entry["topic"], entry["from"])),
                "services": sorted(services[bridge.name].values(), key=lambda entry: entry["service"]),
            }
        )
    for issue in issues:
        logger.warning(issue)
    if left_local:
        logger.info(
            f"Debug level '{instance.debug_level}': no domain bridge carries {len(left_local)} debug "
            f"connection(s):" + "".join(f"\n  {connection}" for connection in left_local)
        )
    return carriage


def _mark_debug(entry: Dict[str, Any], out_port: Any, in_port: Any) -> None:
    """A bridge entry is debug when every connection it carries is a debug connection."""
    entry["debug"] = entry.get("debug", True) and (out_port.is_debug or in_port.is_debug)


def _bridged_at_debug_level(instance: "Instance", out_port: Any, in_port: Any) -> bool:
    """Whether a bridge may carry a connection: one into debug inputs crosses domains at debug level full only."""
    return instance.debug_level == "full" or not (out_port.is_debug or in_port.is_debug)


def _node_connections(instance: "Instance") -> Iterator[Tuple[Any, "Instance", Any, "Instance"]]:
    """Connected node port pairs of the tree as (publishing port, its node, subscribing port, its node)."""
    nodes = [inst for inst in instance.iter_tree() if inst.entity_type == "node"]
    owners = {id(port): node for node in nodes for port in node.link_manager.get_all_out_ports()}
    for node in nodes:
        for in_port in node.link_manager.get_all_in_ports():
            for server in in_port.servers:
                for out_port in server.get_reference_list():
                    owner = owners.get(id(out_port))
                    if owner is not None:
                        yield out_port, owner, in_port, node


def _populated_domains(instance: "Instance", unit_domains: Dict[str, Optional[str]]) -> set:
    """Communication domains holding a node of the tree, the bridge processes aside."""
    return {
        unit_domains.get(node.compute_unit)
        for node in instance.iter_tree()
        if node.entity_type == "node" and not node.domain_bridge
    }


def _check_one_way(bridge: DomainBridge, entries: List[Dict[str, Any]]) -> None:
    """A bridge carries a topic in one direction, writes one topic under a name, and never out of a domain
    what it writes into it."""
    origins: Dict[str, str] = {}
    written: Dict[Tuple[str, str], str] = {}
    for entry in entries:
        origin = origins.setdefault(entry["topic"], entry["from"])
        if origin != entry["from"]:
            raise ValidationError(
                f"Topic '{entry['topic']}' crosses domain bridge '{bridge.name}' from both '{origin}' and "
                f"'{entry['from']}'; a bridge carries a topic one way"
            )
        far_name = entry.get("far_name") or entry["topic"]
        other = written.setdefault((entry["to"], far_name), entry["topic"])
        if other != entry["topic"]:
            raise ValidationError(
                f"Domain bridge '{bridge.name}' writes both '{other}' and '{entry['topic']}' into "
                f"'{entry['to']}' as '{far_name}'; a name carries one topic"
            )
    for entry in entries:
        echoed = written.get((entry["from"], entry["topic"]))
        if echoed is not None:
            raise ValidationError(
                f"Domain bridge '{bridge.name}' writes '{echoed}' into '{entry['from']}' as '{entry['topic']}' "
                f"and carries '{entry['topic']}' out of '{entry['from']}' again; a bridge never echoes a topic"
            )


def _carry_declared_renames(
    instance: "Instance",
    bridges: List[DomainBridge],
    unit_domains: Dict[str, Optional[str]],
    topics: Dict[str, Dict[Tuple[str, str], Dict[str, Any]]],
    services: Dict[str, Dict[str, Dict[str, Any]]],
    held: set,
    issues: List[str],
) -> None:
    """Carry each declared rename no connection carries: the topic of a publisher, or the service of a
    server, in its origin domain goes to the other domain under the declared name.

    *held* lists the (bridge domains, name, origin domain) of debug connections the debug level keeps
    in their domain; a rename of one of them is not carried."""
    sources: Dict[Tuple[str, str], Any] = {}
    for node in instance.iter_tree():
        if node.entity_type != "node":
            continue
        domain = unit_domains.get(node.compute_unit)
        for port in node.link_manager.get_all_out_ports():
            sources.setdefault((domain, port.get_topic()), port)
    for bridge in bridges:
        for rename in bridge.renames:
            target = next(domain for domain in bridge.domains if domain != rename.origin)
            if (rename.name, rename.origin) in topics[bridge.name] or rename.name in services[bridge.name]:
                continue
            if (frozenset(bridge.domains), rename.name, rename.origin) in held:
                continue
            port = sources.get((rename.origin, rename.name))
            if port is None:
                issues.append(
                    f"Domain bridge '{bridge.name}' renames '{rename.name}' from '{rename.origin}', "
                    "where no node publishes or serves it"
                )
                continue
            if not _bridged_at_debug_level(instance, port, port):
                continue
            entry = {"message_type": port.msg_type, "from": rename.origin, "to": target, "far_name": rename.far_name}
            if port.is_debug:
                entry["debug"] = True
            if port.role == "server":
                services[bridge.name][rename.name] = {"service": rename.name, **entry}
            else:
                topics[bridge.name][(rename.name, rename.origin)] = {"topic": rename.name, **entry}
