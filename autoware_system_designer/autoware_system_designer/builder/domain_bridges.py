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

# Port roles a bridge carries; the remaining roles are request/response.
_TOPIC_ROLES = (None, "publisher", "subscriber")


@lru_cache(maxsize=None)
def domain_bridge_types() -> Dict[str, Dict[str, Any]]:
    """Bridge process spec of each domain bridge type, as declared in the domain bridge types file."""
    with open(DOMAIN_BRIDGE_TYPES_FILE) as f:
        types = yaml.safe_load(f) or {}
    for type_name, spec in types.items():
        if not isinstance(spec, dict) or not all(
            spec.get(key) for key in ("package", "executable", "domain_id_variable")
        ):
            raise ValidationError(
                f"Domain bridge type '{type_name}' in {DOMAIN_BRIDGE_TYPES_FILE} needs 'package', 'executable' "
                "and 'domain_id_variable'"
            )
    return types


def domain_bridge_config_file(bridge_name: str) -> str:
    """File name of a bridge's generated configuration, inside the mode's bridge configuration directory."""
    return f"{bridge_name}.yaml"


def _unit_domains(system_config: SystemConfig) -> Dict[str, Optional[str]]:
    return {unit.name: unit.communication_domain for unit in system_config.compute_units or []}


def _domain_ids(system_config: SystemConfig) -> Dict[str, Optional[int]]:
    return {domain.name: domain.id for domain in system_config.communication_domains or []}


def check_domain_bridges(system_config: SystemConfig) -> None:
    """Each declared bridge is of a known type, runs on an onboard unit and joins two declared domains alone.

    A domain without an identifier is the one of the environment its units are launched in, which a bridge
    reaches only from a unit of that domain; a bridge joins at most one such domain.
    Runs on the resolved config, like the communication domain check.
    """
    bridges = system_config.domain_bridges or []
    if not bridges:
        return
    types = domain_bridge_types()
    ids = _domain_ids(system_config)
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
        if len(without_id) > 1:
            raise error(f"joins {without_id}, both declared without an identifier", "domains")
        if without_id and unit.communication_domain != without_id[0]:
            raise error(
                f"reaches '{without_id[0]}', declared without an identifier, only from a compute unit of that "
                f"domain; '{unit.name}' is in '{unit.communication_domain}'",
                "compute_unit",
            )


def _bridge_arguments(bridge: DomainBridge, system_config: SystemConfig, config_dir: str) -> str:
    """Command line of the bridge process: the environment's identifier for a domain without one, then the file."""
    ids = _domain_ids(system_config)
    variable = domain_bridge_types()[bridge.type]["domain_id_variable"]
    arguments = [
        f"{option} $(env {variable} 0)"
        for option, domain in zip(("--from", "--to"), bridge.domains)
        if ids[domain] is None
    ]
    arguments.append(f"{config_dir.rstrip('/')}/{domain_bridge_config_file(bridge.name)}")
    return " ".join(arguments)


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
        bridge_instance.launch_manager = LaunchManager(
            launch_config=LaunchConfig(
                package_name=spec["package"],
                node_output="both",
                executable=spec["executable"],
                args=_bridge_arguments(bridge, system_config, config_dir),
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


def _cross_domain_connections(instance: "Instance") -> Iterator[Tuple[Any, "Instance", Any, "Instance"]]:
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


def domain_bridge_records(instance: "Instance") -> List[Dict[str, Any]]:
    """Export records of the declared bridges, each with the topics it carries and their direction.

    A bridge carries a connection whose publisher and subscriber run in its two domains. A connection
    crossing domains no bridge joins is reported, as is one a bridge cannot carry.
    """
    system_config = instance.configuration
    bridges = getattr(system_config, "domain_bridges", None) or []
    unit_domains = _unit_domains(system_config) if getattr(system_config, "compute_units", None) else {}
    if not any(unit_domains.values()):
        return []
    ids = _domain_ids(system_config)
    by_domains = {frozenset(bridge.domains): bridge for bridge in bridges}
    topics: Dict[str, Dict[str, Dict[str, Any]]] = {bridge.name: {} for bridge in bridges}

    for out_port, publisher, in_port, subscriber in _cross_domain_connections(instance):
        source = unit_domains.get(publisher.compute_unit)
        target = unit_domains.get(subscriber.compute_unit)
        if source is None or target is None or source == target:
            continue
        connection = f"'{out_port.port_path}' -> '{in_port.port_path}'"
        crossing = f"crosses the communication domains '{source}' -> '{target}'"
        bridge = by_domains.get(frozenset((source, target)))
        if bridge is None:
            logger.warning(f"Connection {connection} {crossing}, which no domain bridge joins")
            continue
        if out_port.role not in _TOPIC_ROLES or in_port.role not in _TOPIC_ROLES:
            logger.warning(f"Connection {connection} {crossing}; domain bridge '{bridge.name}' carries topics only")
            continue
        topic = in_port.get_topic()
        if in_port.is_global or topic != out_port.get_topic():
            logger.warning(
                f"Connection {connection} {crossing} on a topic of the subscriber's own; "
                f"domain bridge '{bridge.name}' carries a topic under the publisher's name"
            )
            continue
        entry = {"topic": topic, "message_type": out_port.msg_type, "from": source, "to": target}
        known = topics[bridge.name].setdefault(topic, entry)
        if known["from"] != source:
            raise ValidationError(
                f"Topic '{topic}' crosses the communication domains '{source}' and '{known['from']}' in both "
                f"directions; domain bridge '{bridge.name}' would return each message to its origin"
            )

    records = []
    for bridge in bridges:
        record: Dict[str, Any] = {
            "name": bridge.name,
            "type": bridge.type,
            "compute_unit": bridge.compute_unit,
            "domains": [
                {"name": domain, **({} if ids[domain] is None else {"id": ids[domain]})} for domain in bridge.domains
            ],
            "node": instance.children[bridge.name].path,
            "config_file": domain_bridge_config_file(bridge.name),
            "topics": sorted(topics[bridge.name].values(), key=lambda entry: entry["topic"]),
        }
        records.append(record)
    return records
