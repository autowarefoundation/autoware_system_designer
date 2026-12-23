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

from autoware_system_designer.builder.compute_units import declared_records, raise_first_issue
from autoware_system_designer.builder.config.launch_manager import LaunchManager
from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.model.config import DomainBridge, SystemConfig
from autoware_system_designer.model.domain import SERVICE_ROLES
from autoware_system_designer.model.execution import LaunchConfig, LaunchState
from autoware_system_designer.schema.system_checks import domain_bridge_issues

if TYPE_CHECKING:
    from autoware_system_designer.builder.instances.instances import Instance

logger = logging.getLogger(__name__)

DOMAIN_BRIDGE_TYPES_FILE = Path(__file__).resolve().parents[1] / "config" / "domain_bridge_types.yaml"

# QoS policies a bridge needs to take a topic without its publisher, their values from the weakest on.
_QOS_POLICIES = {"reliability": ("best_effort", "reliable"), "durability": ("volatile", "transient_local")}

# History depth a bridge keeps of a topic whose qos names none.
_BRIDGE_DEPTH = 10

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


@dataclass
class DomainTopology:
    """Communication domains of a resolved system: where each compute unit runs and which bridge joins which domains."""

    # Communication domain of each compute unit; None for a unit in no domain.
    unit_domains: Dict[str, Optional[str]] = field(default_factory=dict)
    ids: Dict[str, Optional[int]] = field(default_factory=dict)
    prefixes: Dict[str, Optional[str]] = field(default_factory=dict)
    bridges: List[DomainBridge] = field(default_factory=list)

    @classmethod
    def of(cls, system_config: SystemConfig) -> "DomainTopology":
        domains = system_config.communication_domains or []
        return cls(
            unit_domains={unit.name: unit.communication_domain for unit in system_config.compute_units or []},
            ids={domain.name: domain.id for domain in domains},
            prefixes={domain.name: domain.prefix for domain in domains},
            bridges=list(system_config.domain_bridges or []),
        )

    def domain_of(self, instance: "Instance") -> Optional[str]:
        """Communication domain an instance runs in, by its compute unit."""
        return self.unit_domains.get(instance.compute_unit)

    def bridge_between(self, source: Optional[str], target: Optional[str]) -> Optional[DomainBridge]:
        """Bridge joining two different domains; None for one domain or an unbridged pair."""
        if source == target:
            return None
        return next((bridge for bridge in self.bridges if set(bridge.domains) == {source, target}), None)

    def far_name(self, bridge: DomainBridge, origin: str, name: str) -> Optional[str]:
        """Name a bridge declares for a topic or service of *origin* on its far side."""
        return bridge.far_names().get((origin, name))


def far_side_name(bridge: DomainBridge, name: str, origin_prefix: str, is_service: bool) -> str:
    """Name a topic or service of one domain takes in another, by the naming rule of the bridge's type."""
    spec = domain_bridge_types()[bridge.type]
    template = spec["service_name"] if is_service else spec["topic_name"]
    return template.format(prefix=origin_prefix, prefix_name=origin_prefix.lstrip("/"), name=name)


def scope_instances_by_domain(instance: "Instance") -> None:
    """Place every instance in the communication domain of its compute unit."""
    topology = DomainTopology.of(instance.configuration)
    for inst in instance.iter_tree():
        inst.set_communication_domain(topology.domain_of(inst) or "")


# Names a bridged input is reached under: per name, one publishing port and its domain.
_Arrivals = Dict[int, Tuple[Any, Dict[str, Tuple[Any, Optional[str]]]]]


def apply_bridge_names(instance: "Instance") -> None:
    """Give each subscriber and client fed across a bridge the name its bridge exposes in its domain.

    The stages run in order: the node inputs take their names, each is checked to be reached under one
    name, and a module input then names what its node inputs receive, in the module's domain.
    """
    topology = DomainTopology.of(instance.configuration)
    if not topology.bridges:
        return
    arrivals = _name_bridged_node_inputs(instance, topology)
    _check_one_name_per_input(arrivals)
    _bridge_interface_inputs(instance)


def _name_bridged_node_inputs(instance: "Instance", topology: DomainTopology) -> _Arrivals:
    """Name each node input by the bridge its publisher crosses, and return the names every input is reached under.

    A name the bridge shares keeps the publisher's; a renamed one takes its declared name; a global port
    keeps its own.
    """
    arrivals: _Arrivals = {}
    for out_port, publisher, in_port, subscriber in _node_connections(instance):
        source = topology.domain_of(publisher)
        target = topology.domain_of(subscriber)
        if in_port.is_global or not _bridged_at_debug_level(instance, out_port, in_port):
            continue
        name = out_port.get_topic()
        bridge = topology.bridge_between(source, target)
        if bridge is not None and name not in bridge.shared_names:
            is_service = {out_port.role, in_port.role} == set(SERVICE_ROLES)
            name = topology.far_name(bridge, source, name) or far_side_name(
                bridge, name, topology.prefixes[source], is_service
            )
            in_port.bridged_topic = name.lstrip("/").split("/")
        arrivals.setdefault(id(in_port), (in_port, {}))[1].setdefault(name, (out_port, source))
    return arrivals


def _check_one_name_per_input(arrivals: _Arrivals) -> None:
    """Every publisher of a port reaches it under one name, whichever domain it runs in."""
    for in_port, names in arrivals.values():
        if len(names) > 1 and len({domain for _, domain in names.values()}) > 1:
            listed = "".join(
                f"\n  {port.port_path} in '{domain}' as '{name}'" for name, (port, domain) in sorted(names.items())
            )
            raise ValidationError(
                f"[E_TOPIC_CONFLICT] {in_port.role} '{in_port.port_path}' is reached under "
                f"{len(names)} names across communication domains, and a port takes one topic:{listed}\n"
                "Share the name on the bridge, or connect publishers of one domain."
            )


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
    if not system_config.domain_bridges:
        return
    raise_first_issue(
        system_config,
        domain_bridge_issues(
            declared_records(system_config.domain_bridges),
            declared_records(system_config.communication_domains),
            declared_records(system_config.compute_units),
            domain_bridge_types(),
        ),
    )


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
    topology = DomainTopology.of(system_config)
    bridges = topology.bridges
    unit_domains = topology.unit_domains
    if not any(unit_domains.values()):
        return carriage
    ids = topology.ids
    topics: Dict[str, Dict[Tuple[str, str], Dict[str, Any]]] = {bridge.name: {} for bridge in bridges}
    services: Dict[str, Dict[str, Dict[str, Any]]] = {bridge.name: {} for bridge in bridges}
    issues = carriage.issues

    left_local = []
    held: set = set()
    for out_port, publisher, in_port, subscriber in _node_connections(instance):
        source = topology.domain_of(publisher)
        target = topology.domain_of(subscriber)
        if source is None or target is None or source == target:
            continue
        connection = f"'{out_port.port_path}' -> '{in_port.port_path}'"
        if not _bridged_at_debug_level(instance, out_port, in_port):
            left_local.append(connection)
            held.add((frozenset((source, target)), out_port.get_topic(), source))
            continue
        crossing = f"crosses the communication domains '{source}' -> '{target}'"
        bridge = topology.bridge_between(source, target)
        if bridge is None:
            issues.append(f"Connection {connection} {crossing}, which no domain bridge joins")
            continue
        if {out_port.role, in_port.role} == set(SERVICE_ROLES):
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
        topic = out_port.get_topic()
        shared = topic in bridge.shared_names
        declared = topology.far_name(bridge, source, topic)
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
    for bridge in bridges:
        _apply_declared_qos(instance, bridge, unit_domains, list(topics[bridge.name].values()))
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


def bridged_qos(declared: List[Optional[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    """QoS a bridge takes a topic with from the QoS its publishers declare: per policy the weakest one, which
    receives from every publisher, and a depth that holds the history of all of them, at least the bridge's
    default. A single latched publisher keeps its own depth, so a late subscriber gets no older message.

    None unless every publisher declares a reliability and a durability a bridge knows.
    """
    if not declared:
        return None
    qos: Dict[str, Any] = {}
    for policy, weakest_first in _QOS_POLICIES.items():
        values = [(entry or {}).get(policy) for entry in declared]
        if any(value not in weakest_first for value in values):
            return None
        qos[policy] = min(values, key=weakest_first.index)
    depths = [(entry or {}).get("depth") for entry in declared]
    if len(depths) > 1 or depths[0] is not None:
        depth = sum(_BRIDGE_DEPTH if depth is None else depth for depth in depths)
        latched = len(declared) == 1 and qos["durability"] == "transient_local"
        qos["depth"] = depth if latched else max(depth, _BRIDGE_DEPTH)
    return qos


def _check_declared_depth(port: Any) -> None:
    """The depth a publisher of a bridged topic declares is a positive integer, the only depth a bridge process reads."""
    depth = (port.qos or {}).get("depth")
    if depth is not None and (type(depth) is not int or depth < 1):
        raise ValidationError(
            f"Publisher '{port.port_path}' of the bridged topic '{port.get_topic()}' declares the qos depth "
            f"{depth!r}; a depth is a positive integer"
        )


def _apply_declared_qos(
    instance: "Instance", bridge: DomainBridge, unit_domains: Dict[str, Optional[str]], entries: List[Dict[str, Any]]
) -> None:
    """Give each bridged topic the QoS its publishers declare; the topics without one are logged."""
    publishers: Dict[Tuple[Optional[str], str], List[Any]] = {}
    for node in instance.iter_tree():
        if node.entity_type != "node":
            continue
        for port in node.link_manager.get_all_out_ports():
            if port.role == "publisher" and not port.idle:
                publishers.setdefault((unit_domains.get(node.compute_unit), port.get_topic()), []).append(port)
    undeclared = []
    for entry in entries:
        ports = publishers.get((entry["from"], entry["topic"]), [])
        for port in ports:
            _check_declared_depth(port)
        qos = bridged_qos([port.qos for port in ports])
        if qos is None:
            undeclared.append(entry["topic"])
        else:
            entry["qos"] = qos
    if undeclared:
        logger.info(
            f"Domain bridge '{bridge.name}' bridges {len(undeclared)} topic(s) once their publisher is found; not "
            "every publisher of them declares the reliability and durability of its qos:"
            + "".join(f"\n  {topic}" for topic in sorted(undeclared))
        )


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
