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

"""Observations: the topics an observer node subscribes, as a parameter set selects them.

A parameter set gives an observer node one selection; a higher-priority or later set replaces it.
Once the system is linked, the selection is evaluated on the frozen table of published topics, and
the observer gets one input per selected topic name, fed by every publisher of that name. The topics
reach the node through its delivery parameters, at the priority of the set holding the selection.
Observation inputs take no remap at launch and trigger no process.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, Iterator, List, Optional, Set, Tuple

from autoware_system_designer.builder.domain_bridges import apply_bridge_names, far_side_name
from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.selectors import (
    OBSERVED_PATTERN,
    Selector,
    SelectorError,
    TopicRecord,
    evaluate,
    parse_selector,
    topics_by_name,
)
from autoware_system_designer.common.source_location import SourceLocation, format_source, source_from_config
from autoware_system_designer.model.config import ParameterSetConfig
from autoware_system_designer.model.domain import ParameterType
from autoware_system_designer.model.parameters import next_setting_order
from autoware_system_designer.model.ports import InPort

if TYPE_CHECKING:
    from autoware_system_designer.builder.instances.instances import Instance

logger = logging.getLogger(__name__)

# Port roles a selector sees: topic publishers.
_PUBLISHER_ROLES = (None, "publisher")


@dataclass
class ObservationRecord:
    """Selection a parameter set gives an observer node, with the priority and order it was applied at."""

    selector: Selector
    expect: str
    priority: ParameterType
    order: int
    parameter_set: str
    config: ParameterSetConfig
    yaml_path: str
    description: str = ""

    @property
    def source(self) -> SourceLocation:
        return source_from_config(self.config, self.yaml_path)

    def source_of(self, path: str) -> SourceLocation:
        return source_from_config(self.config, f"{self.yaml_path}/select{path}")


@dataclass
class ObservationResult:
    """What an observer node subscribes and receives, as exported."""

    node: str
    mode: str
    topics: List[Dict[str, Any]] = field(default_factory=list)
    parameters: List[Dict[str, Any]] = field(default_factory=list)
    parameter_set: Optional[str] = None
    priority: Optional[str] = None
    source: Optional[str] = None
    warnings: List[str] = field(default_factory=list)
    dropped: bool = False

    def record(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {"node": self.node, "mode": self.mode}
        if self.parameter_set:
            data["parameter_set"] = self.parameter_set
            data["priority"] = self.priority
        if self.source:
            data["source"] = self.source
        data["topics"] = self.topics
        data["parameters"] = self.parameters
        if self.dropped:
            data["dropped"] = True
        if self.warnings:
            data["warnings"] = self.warnings
        return data


# -------------------------------------------------------------------------
# Selections given by parameter sets
# -------------------------------------------------------------------------


def _root(instance: "Instance") -> "Instance":
    while instance.parent is not None:
        instance = instance.parent
    return instance


def record_observations(
    target_instance: "Instance",
    cfg_param_set: ParameterSetConfig,
    param_set_name: str,
    priority: ParameterType,
    check_namespace: bool,
    in_scope,
) -> None:
    """Give each observer node a set names in the scope of *target_instance* the selection of the set.

    *in_scope* tells whether a node path lies in the scope of the instance the set is applied to.
    The selection replaces the one of an earlier set of equal or lower priority.
    """
    for idx, entry in enumerate(getattr(cfg_param_set, "observations", None) or []):
        if not isinstance(entry, dict):
            continue
        yaml_path = f"/observations/{idx}"
        node_path = entry.get("node")
        source = source_from_config(cfg_param_set, f"{yaml_path}/node")
        if check_namespace and not in_scope(node_path):
            continue
        nodes = target_instance.parameter_manager.find_matching_nodes(node_path)
        if not nodes:
            logger.debug(
                f"Parameter set '{param_set_name}' skip observation of '{node_path}' "
                f"(not in '{target_instance.name}' subtree)"
            )
            continue
        node = nodes[0]
        observer = getattr(node.configuration, "observer", None)
        if observer is None:
            raise ValidationError(
                f"[E_OBSERVER_NODE] Parameter set '{param_set_name}' gives node '{node.path}' a selection; "
                f"its design '{node.configuration.name}' declares no 'observer'{format_source(source)}",
                source=source,
            )
        try:
            selector = parse_selector(entry.get("select"))
        except SelectorError as exc:
            select_source = source_from_config(cfg_param_set, f"{yaml_path}/select{exc.path}")
            raise ValidationError(
                f"[E_OBSERVATION_SELECTOR] {exc.message}{format_source(select_source)}", source=select_source
            ) from exc
        _check_same_set_values(node, observer, cfg_param_set, param_set_name, source)

        record = ObservationRecord(
            selector=selector,
            expect=entry.get("expect", "required"),
            priority=priority,
            order=next_setting_order(),
            parameter_set=f"{param_set_name}.parameter_set",
            config=cfg_param_set,
            yaml_path=yaml_path,
            description=entry.get("description", ""),
        )
        current = node.observation
        if current is None or priority.value >= current.priority.value:
            if current is not None:
                logger.info(
                    f"Selection of '{node.path}' from '{current.parameter_set}' is replaced by '{param_set_name}'"
                )
            node.observation = record


def _check_same_set_values(node: "Instance", observer, cfg_param_set, param_set_name: str, source) -> None:
    """A set gives a delivery parameter by an observation or by a value, not both."""
    delivered = {param.name for param in observer.param_values}
    root = _root(node)
    for p_idx, entry in enumerate(cfg_param_set.parameters or []):
        if not isinstance(entry, dict) or not isinstance(entry.get("node"), str):
            continue
        names = [p.get("name") for p in entry.get("param_values") or [] if isinstance(p, dict)]
        clash = sorted(delivered.intersection(names))
        if clash and node in root.parameter_manager.find_matching_nodes(entry["node"]):
            raise ValidationError(
                f"[E_OBSERVATION_PARAMETER] Parameter set '{param_set_name}' gives node '{node.path}' a selection "
                f"and values of its delivery parameter(s) {clash} (/parameters/{p_idx}); the selection delivers "
                f"them{format_source(source)}",
                source=source,
            )


# -------------------------------------------------------------------------
# Topic table
# -------------------------------------------------------------------------


def _references(root: "Instance") -> Iterator[Tuple[str, "Instance"]]:
    """Dotted reference of each instance below the root: component name, then instance names."""
    stack: List[Tuple[str, "Instance"]] = [(key, child) for key, child in reversed(list(root.children.items()))]
    while stack:
        ref, instance = stack.pop()
        yield ref, instance
        stack.extend((f"{ref}.{key}", child) for key, child in reversed(list(instance.children.items())))


def _is_observer(instance: "Instance") -> bool:
    return instance.entity_type == "node" and getattr(instance.configuration, "observer", None) is not None


def build_topic_table(root: "Instance") -> Tuple[List[TopicRecord], Dict[int, Any]]:
    """Published topics of the linked system, one record per publisher, and the port of each record.

    Domain bridge processes and debug nodes the debug level turns off are left out, as publishers and
    as readers. An observer node publishes its declared outputs and is no reader.
    """
    system_config = root.configuration
    nodes = [inst for inst in root.iter_tree() if inst.entity_type == "node"]
    excluded = {id(node) for node in nodes if node.domain_bridge or node.debug_off}
    in_owners = {
        id(port): node
        for node in nodes
        if id(node) not in excluded and not _is_observer(node)
        for port in node.link_manager.in_ports.values()
    }

    within: Dict[int, Set[str]] = {}
    outputs_of: Dict[int, Set[str]] = {}
    inputs_of: Dict[int, Set[str]] = {}
    ancestors: Dict[int, List[str]] = {}
    for ref, instance in _references(root):
        if id(instance) in excluded:
            continue
        parent_refs = ancestors.get(id(instance.parent), [])
        ancestors[id(instance)] = parent_refs + [ref]
        if instance.entity_type == "node":
            for port in instance.link_manager.out_ports.values():
                within.setdefault(id(port), set()).update(ancestors[id(instance)])
        for port in instance.link_manager.out_ports.values():
            outputs_of.setdefault(id(port.get_reference_list()[0]), set()).add(ref)
        for port in instance.link_manager.in_ports.values():
            for server in port.servers:
                for leaf in server.get_reference_list():
                    inputs_of.setdefault(id(leaf), set()).add(ref)

    names = _bridge_names(system_config)
    unit_domains = {unit.name: unit.communication_domain or "" for unit in system_config.compute_units or []}
    records: List[TopicRecord] = []
    ports: Dict[int, Any] = {}
    for node in nodes:
        if id(node) in excluded:
            continue
        domain = unit_domains.get(node.compute_unit, "")
        configuration = node.configuration
        for port in node.link_manager.out_ports.values():
            if port.role not in _PUBLISHER_ROLES:
                continue
            topic = port.get_topic()
            readers = sorted({in_owners[id(user)].path for user in port.users if id(user) in in_owners})
            record = TopicRecord(
                topic=topic,
                message_type=port.msg_type,
                node=node.path,
                port=port.name,
                entity=getattr(configuration, "name", "") or "",
                package=getattr(configuration, "package_name", "") or "",
                domain=domain,
                compute_unit=node.compute_unit or "",
                subscribers=tuple(readers),
                within=frozenset(within.get(id(port), ())),
                outputs_of=frozenset(outputs_of.get(id(port), ())),
                inputs_of=frozenset(inputs_of.get(id(port), ())),
                names=tuple(sorted(names(domain, topic).items())),
            )
            records.append(record)
            ports[id(record)] = port
    return records, ports


def _bridge_names(system_config) -> Any:
    """Function giving the name a topic of one domain takes in each domain a bridge joins it to."""
    bridges = system_config.domain_bridges or []
    prefixes = {domain.name: domain.prefix for domain in system_config.communication_domains or []}
    far_names = {bridge.name: bridge.far_names() for bridge in bridges}

    def names(domain: str, topic: str) -> Dict[str, str]:
        result = {}
        for bridge in bridges:
            if domain not in bridge.domains:
                continue
            other = next(d for d in bridge.domains if d != domain)
            if topic in bridge.shared_names:
                result[other] = topic
            else:
                result[other] = far_names[bridge.name].get((domain, topic)) or far_side_name(
                    bridge, topic, prefixes.get(domain) or "", False
                )
        return result

    return names


# -------------------------------------------------------------------------
# Wiring and delivery
# -------------------------------------------------------------------------


def apply_observations(root: "Instance") -> List[Dict[str, Any]]:
    """Evaluate the selection of every observer node on the linked system, wire its inputs and deliver them.

    Returns the export record of each observer node.
    """
    observers = [inst for inst in root.iter_tree() if _is_observer(inst)]
    if not observers:
        return []
    records, ports = build_topic_table(root)
    system_config = root.configuration
    bridged = {frozenset(bridge.domains) for bridge in system_config.domain_bridges or []}
    unit_domains = {unit.name: unit.communication_domain or "" for unit in system_config.compute_units or []}

    results = []
    for node in observers:
        domain = unit_domains.get(node.compute_unit, "")
        # An observer never observes its own outputs.
        visible = [
            record
            for record in records
            if record.node != node.path and _visible(record, domain, bridged, root.debug_level, ports, node.debug)
        ]
        try:
            result = _observe(node, domain, visible, ports, bridged)
        except ValidationError as exc:
            if not node.debug_off:
                raise
            # A debug observer the debug level turns off is never launched: its selection faults are warnings.
            logger.warning(str(exc))
            result = ObservationResult(node=node.path, mode=node.configuration.observer.mode, warnings=[str(exc)])
        results.append(result.record())

    if system_config.domain_bridges:
        apply_bridge_names(root)
    return results


def _visible(
    record: TopicRecord, domain: str, bridged: Set[frozenset], level: str, ports: Dict[int, Any], debug: bool
) -> bool:
    """A topic of another domain is visible across a bridge; a debug output, or any to a debug observer,
    only at debug level full.

    A topic of a domain no bridge joins stays visible, so selecting it is reported.
    """
    if not record.domain or not domain or record.domain == domain:
        return True
    if frozenset((record.domain, domain)) not in bridged:
        return True
    return level == "full" or not (debug or ports[id(record)].is_debug)


def _observe(
    node: "Instance", domain: str, records: List[TopicRecord], ports: Dict[int, Any], bridged: Set[frozenset]
) -> "ObservationResult":
    observer = node.configuration.observer
    record = node.observation
    result = ObservationResult(node=node.path, mode=observer.mode)
    if record is None:
        source = source_from_config(node.configuration, "/observer")
        if _given_by_values(node, observer):
            # A subsystem of a built system takes the values its selection resolved to.
            logger.info(f"Observer node '{node.path}' has no selection; parameter sets give its delivery parameters")
            return result
        if observer.mode == "single":
            raise ValidationError(
                f"[E_OBSERVATION_MISSING] Observer node '{node.path}' observes a single topic and no parameter set "
                f"gives it a selection{format_source(source)}",
                source=source,
            )
        message = f"Observer node '{node.path}' has no selection; it observes no topic{format_source(source)}"
        logger.warning(message)
        result.warnings.append(message)
        _deliver(node, observer, [], None, None, ParameterType.DEFAULT, None, result)
        return result

    result.parameter_set = record.parameter_set
    result.priority = record.priority.name
    result.source = _location(record.source)
    selection = evaluate(record.selector, records, domain or None)
    for atom in selection.unmatched:
        message = (
            f"Selection of '{node.path}' in '{record.parameter_set}': '{atom.describe()}' matches no topic"
            f"{format_source(record.source_of(atom.path))}"
        )
        logger.warning(message)
        result.warnings.append(message)

    grouped = topics_by_name(selection.records, domain or None)
    if not grouped:
        message = (
            f"[E_OBSERVATION_EMPTY] Selection of '{node.path}' in '{record.parameter_set}' matches no topic"
            f"{format_source(record.source)}"
        )
        if record.expect != "optional":
            raise ValidationError(message, source=record.source)
        logger.warning(message)
        result.warnings.append(message)

    for matched in selection.records:
        if matched.domain and domain and matched.domain != domain:
            if frozenset((matched.domain, domain)) not in bridged:
                raise ValidationError(
                    f"[E_OBSERVATION_DOMAIN] Selection of '{node.path}' in '{record.parameter_set}' matches "
                    f"'{matched.topic}' of the communication domain '{matched.domain}'; the observer runs in "
                    f"'{domain}', and no domain bridge joins '{matched.domain}' and '{domain}'"
                    f"{format_source(record.source)}",
                    source=record.source,
                )

    if observer.mode == "single" and len(grouped) != 1:
        if len(grouped) > 1:
            raise ValidationError(
                f"[E_OBSERVATION_SINGLE] Selection of '{node.path}' in '{record.parameter_set}' matches "
                f"{len(grouped)} topics {list(grouped)}; a single observer takes one{format_source(record.source)}",
                source=record.source,
            )
        raise ValidationError(
            f"[E_OBSERVATION_SINGLE] Selection of '{node.path}' in '{record.parameter_set}' matches no topic; "
            f"a single observer takes one{format_source(record.source)}",
            source=record.source,
        )

    topics = []
    for name, publishers in grouped.items():
        types = sorted({p.message_type for p in publishers})
        if len(types) > 1:
            raise ValidationError(
                f"[E_OBSERVATION_TYPE] Topic '{name}' selected for '{node.path}' is published with the message "
                f"types {types}{format_source(record.source)}",
                source=record.source,
            )
        topics.append(
            {
                "topic": name,
                "message_type": types[0],
                "publishers": sorted(ports[id(p)].port_path for p in publishers),
            }
        )
    result.topics = topics

    if _deliver(node, observer, topics, record, record.order, record.priority, record.source, result):
        if not node.debug_off:
            _wire(node, grouped, ports)
    return result


def _given_by_values(node: "Instance", observer) -> bool:
    """Whether a parameter set gives every delivery parameter of the observer a value."""
    given = {
        p.name for p in node.parameter_manager.parameters.list if p.parameter_type.value > ParameterType.DEFAULT.value
    }
    return all(definition.name in given for definition in observer.param_values)


def _location(source: SourceLocation) -> Optional[str]:
    if source.file_path is None:
        return None
    return f"{source.file_path}:{source.line}" if source.line is not None else str(source.file_path)


def _wire(node: "Instance", grouped: Dict[str, List[TopicRecord]], ports: Dict[int, Any]) -> None:
    """One observation input per topic name, fed by every publisher of the name."""
    for name, publishers in grouped.items():
        port_name = "observed" + name.replace("/", ".")
        in_port = InPort(port_name, publishers[0].message_type, node.resolved_path, role="subscriber")
        in_port.observed = True
        out_ports = [ports[id(p)] for p in publishers]
        in_port.debug = node.debug or all(port.is_debug for port in out_ports)
        in_port.idle = node.debug_off
        in_port.set_servers(out_ports)
        for out_port in out_ports:
            for chained in out_port.get_chain_list():
                chained.set_users([in_port])
        node.link_manager.in_ports[port_name] = in_port


def _deliver(
    node: "Instance",
    observer,
    topics: List[Dict[str, Any]],
    record: Optional[ObservationRecord],
    order: Optional[int],
    priority: ParameterType,
    source: Optional[SourceLocation],
    result: ObservationResult,
) -> bool:
    """Set the delivery parameters of the observer at *priority*; False when a value of a set wins over one.

    A value set at a higher priority, or later at the same priority, wins, and the selection is dropped.
    """
    parameters = node.parameter_manager.parameters
    values = []
    for definition in observer.param_values:
        current = next((p for p in parameters.list if p.name == definition.name), None)
        if (
            record is not None
            and current is not None
            and (
                current.parameter_type.value > priority.value
                or (current.parameter_type == priority and current.order > order)
            )
        ):
            message = (
                f"Selection of '{node.path}' in '{record.parameter_set}' is dropped: parameter "
                f"'{definition.name}' takes the value {current.value!r} at priority {current.parameter_type.name}"
                f"{format_source(current.source)}"
            )
            logger.warning(message)
            result.warnings.append(message)
            result.dropped = True
            result.topics = []
            return False
        values.append((definition, _render(definition.value, topics)))

    delivered = []
    for definition, value in values:
        data_type = definition.type or ("string_array" if isinstance(value, list) else "string")
        parameters.set_parameter(definition.name, value, data_type=data_type, parameter_type=priority, source=source)
        result.parameters.append({"name": definition.name, "value": value})
        delivered.append({"name": definition.name, "type": data_type, "value": value})
    if record is not None:
        node.observation_delivery = {
            "parameter_set": record.parameter_set,
            "yaml_path": record.yaml_path,
            "param_values": delivered,
        }
    return True


def _render(template: Any, topics: List[Dict[str, Any]]) -> Any:
    """Value of a delivery parameter: `${observed topics}` the list, `${observed topic|message_type}` the one."""
    if not isinstance(template, str):
        return template
    if template.strip() == "${observed topics}":
        return [topic["topic"] for topic in topics]

    def substitute(match) -> str:
        key = match.group(1).strip()
        if not topics:
            return ""
        return topics[0]["topic"] if key == "topic" else topics[0]["message_type"]

    return OBSERVED_PATTERN.sub(substitute, template)
