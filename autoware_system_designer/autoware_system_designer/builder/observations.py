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
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, Iterator, List, Optional, Set, Tuple

from autoware_system_designer.builder.domain_bridges import apply_bridge_names, far_side_name
from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.selectors import (
    OBSERVED_PATTERN,
    OBSERVED_TOPIC_KEYS,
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
from autoware_system_designer.model.ports import InPort

if TYPE_CHECKING:
    from autoware_system_designer.builder.instances.instances import Instance

logger = logging.getLogger(__name__)

# `${debug [output ...]}` substitution of a debug switch parameter.
_DEBUG_SWITCH = re.compile(r"\$\{debug(?:\s+([^}]*))?\}")

# Port roles a selector sees: topic publishers.
_PUBLISHER_ROLES = (None, "publisher")


@dataclass
class ObservationRecord:
    """Selection a parameter set gives an observer node, with the priority it was applied at."""

    selector: Selector
    expect: str
    priority: ParameterType
    parameter_set: str
    config: ParameterSetConfig
    yaml_path: str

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
    source: Optional[Dict[str, Any]] = None
    warnings: List[str] = field(default_factory=list)
    dropped: bool = False

    def record(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {"node": self.node, "observer_mode": self.mode}
        if self.parameter_set:
            data["parameter_set"] = self.parameter_set
            data["parameter_type"] = self.priority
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
                f"its design '{node.configuration.name}' holds no ${{observed ...}} parameter{format_source(source)}",
                source=source,
            )
        try:
            selector = parse_selector(entry.get("select"))
        except SelectorError as exc:
            select_source = source_from_config(cfg_param_set, f"{yaml_path}/select{exc.path}")
            raise ValidationError(
                f"[E_OBSERVATION_SELECTOR] {exc.message}{format_source(select_source)}", source=select_source
            ) from exc
        record = ObservationRecord(
            selector=selector,
            expect=entry.get("expect", "required"),
            priority=priority,
            parameter_set=f"{param_set_name}.parameter_set",
            config=cfg_param_set,
            yaml_path=yaml_path,
        )
        current = node.observation
        if current is None or priority.value >= current.priority.value:
            if current is not None:
                logger.info(
                    f"Selection of '{node.path}' from '{current.parameter_set}' is replaced by '{param_set_name}'"
                )
            node.observation = record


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
    silent = _silent_outputs(root) if root.debug_level == "off" else set()
    system_config = root.configuration
    bridged = {frozenset(bridge.domains) for bridge in system_config.domain_bridges or []}
    unit_domains = {unit.name: unit.communication_domain or "" for unit in system_config.compute_units or []}

    results = []
    for node in observers:
        domain = unit_domains.get(node.compute_unit, "")
        visible: List[TopicRecord] = []
        hidden: List[TopicRecord] = []
        # An observer never observes its own outputs.
        for record in records:
            if record.node == node.path:
                continue
            seen = _visible(record, domain, bridged, root.debug_level, ports, silent, node.debug)
            (visible if seen else hidden).append(record)
        try:
            result = _observe(node, domain, visible, hidden, ports, bridged)
        except ValidationError as exc:
            if not node.debug_off:
                raise
            # A debug observer the debug level turns off is never launched: its selection faults are warnings.
            logger.warning(str(exc))
            observer = node.configuration.observer
            result = ObservationResult(node=node.path, mode=observer.mode, warnings=[str(exc)])
            _deliver(node, observer, [], None, ParameterType.DEFAULT, None, result)
        results.append(result.record())

    if system_config.domain_bridges:
        apply_bridge_names(root)
    return results


def _silent_outputs(root: "Instance") -> Set[int]:
    """Debug outputs a `${debug [output ...]}` parameter of their node switches, which publish nothing at
    debug level off."""
    silent: Set[int] = set()
    for node in root.iter_tree():
        if node.entity_type != "node":
            continue
        outputs = node.link_manager.out_ports
        for parameter in node.parameter_manager.parameters.list:
            if not isinstance(parameter.value, str):
                continue
            for match in _DEBUG_SWITCH.finditer(parameter.value):
                names = (match.group(1) or "").split() or [name for name, port in outputs.items() if port.is_debug]
                silent.update(id(outputs[name]) for name in names if name in outputs)
    return silent


def _visible(
    record: TopicRecord,
    domain: str,
    bridged: Set[frozenset],
    level: str,
    ports: Dict[int, Any],
    silent: Set[int],
    debug: bool,
) -> bool:
    """A debug output a `${debug}` parameter switches is visible above debug level off. A topic of another
    domain is visible across a bridge; a debug output, or any to a debug observer, only at debug level full.

    A topic of a domain no bridge joins stays visible, so selecting it is reported.
    """
    port = ports[id(record)]
    is_debug = port.is_debug
    if id(port) in silent:
        return False
    if not record.domain or not domain or record.domain == domain:
        return True
    if frozenset((record.domain, domain)) not in bridged:
        return True
    return level == "full" or not (debug or is_debug)


def _hidden_reason(node: "Instance", hidden: List[TopicRecord]) -> str:
    """Why the debug level hides the topics *hidden* from *node*."""
    names = sorted({record.topic for record in hidden})
    if node.debug_level == "off":
        return f"; at debug level 'off', ${{debug}} parameters turn off the debug outputs {names}"
    return f"; {names} cross a domain bridge to it at debug level 'full' only"


def _observe(
    node: "Instance",
    domain: str,
    records: List[TopicRecord],
    hidden: List[TopicRecord],
    ports: Dict[int, Any],
    bridged: Set[frozenset],
) -> "ObservationResult":
    observer = node.configuration.observer
    record = node.observation
    result = ObservationResult(node=node.path, mode=observer.mode)
    if record is None:
        source = _delivery_source(node, observer)
        if _given_by_values(node, observer):
            # A subsystem of a built system takes the values its selection resolved to.
            logger.info(f"Observer node '{node.path}' has no selection; parameter sets give its delivery parameters")
            _wire_values(node, observer, domain, records, ports, result)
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
        _deliver(node, observer, [], None, ParameterType.DEFAULT, None, result)
        return result

    result.parameter_set = record.parameter_set
    result.priority = record.priority.name
    result.source = _location(record.source)
    selection = evaluate(record.selector, records, domain or None)
    whole = evaluate(record.selector, records + hidden, domain or None)
    for atom in whole.unmatched:
        message = (
            f"Selection of '{node.path}' in '{record.parameter_set}': '{atom.describe()}' matches no topic"
            f"{format_source(record.source_of(atom.path))}"
        )
        logger.warning(message)
        result.warnings.append(message)
    shown = {id(matched) for matched in selection.records}
    hidden_matches = [matched for matched in whole.records if id(matched) not in shown]
    reason = _hidden_reason(node, hidden_matches) if hidden_matches else ""
    if hidden_matches and selection.records:
        message = f"Selection of '{node.path}' in '{record.parameter_set}' leaves out topics{reason}"
        logger.warning(message)
        result.warnings.append(message)

    grouped = topics_by_name(selection.records, domain or None)
    if not grouped:
        message = (
            f"[E_OBSERVATION_EMPTY] Selection of '{node.path}' in '{record.parameter_set}' matches no topic"
            f"{reason}{format_source(record.source)}"
        )
        # A multiple observer whose topics the debug level hides runs with none.
        if record.expect != "optional" and not (hidden_matches and observer.mode == "multiple"):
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

    if _deliver(node, observer, topics, record, record.priority, record.source, result):
        if not node.debug_off:
            _wire(node, grouped, ports)
    else:
        _wire_values(node, observer, domain, records, ports, result)
    return result


def _given_by_values(node: "Instance", observer) -> bool:
    """Whether a parameter set gives every delivery parameter of the observer a value."""
    given = {
        p.name for p in node.parameter_manager.parameters.list if p.parameter_type.value > ParameterType.DEFAULT.value
    }
    return all(definition.name in given for definition in observer.param_values)


def _delivery_source(node: "Instance", observer) -> SourceLocation:
    """Location of the first delivery parameter in the node design."""
    definitions = node.configuration.param_values or []
    idx = next((i for i, d in enumerate(definitions) if d.name == observer.param_values[0].name), None)
    return source_from_config(node.configuration, f"/param_values/{idx}" if idx is not None else None)


def _location(source: SourceLocation) -> Optional[Dict[str, Any]]:
    if source.file_path is None:
        return None
    location: Dict[str, Any] = {"file_path": str(source.file_path)}
    if source.line is not None:
        location["line"] = source.line
    return location


def _wire(node: "Instance", grouped: Dict[str, List[TopicRecord]], ports: Dict[int, Any]) -> None:
    """One observation input per topic name, fed by every publisher of the name."""
    for name, publishers in grouped.items():
        port_name = "observed" + name.replace("/", ".")
        in_port = InPort(port_name, publishers[0].message_type, node.resolved_path, role="subscriber")
        in_port.observed = True
        out_ports = [ports[id(p)] for p in publishers]
        in_port.debug = node.debug or all(port.is_debug for port in out_ports)
        in_port.set_servers(out_ports)
        for out_port in out_ports:
            for chained in out_port.get_chain_list():
                chained.set_users([in_port])
        node.link_manager.in_ports[port_name] = in_port


def _wire_values(
    node: "Instance",
    observer,
    domain: str,
    records: List[TopicRecord],
    ports: Dict[int, Any],
    result: ObservationResult,
) -> None:
    """Wire the topics a parameter value names in place of a selection, those the build publishes."""
    definition = next((d for d in observer.param_values if _delivers_topics(d)), None)
    if definition is None or node.debug_off:
        return
    current = next((p for p in node.parameter_manager.parameters.list if p.name == definition.name), None)
    value = current.value if current is not None else None
    names = [value] if isinstance(value, str) else list(value) if isinstance(value, (list, tuple)) else []
    published = topics_by_name(records, domain or None)
    grouped = {}
    for name in names:
        publishers = published.get(name)
        if not publishers:
            continue
        types = sorted({p.message_type for p in publishers})
        if len(types) > 1:
            message = f"Topic '{name}' of '{node.path}' is published with the message types {types}; it is not wired"
            logger.warning(message)
            result.warnings.append(message)
            continue
        grouped[name] = publishers
        result.topics.append(
            {"topic": name, "message_type": types[0], "publishers": sorted(ports[id(p)].port_path for p in publishers)}
        )
    _wire(node, grouped, ports)


def _delivers_topics(definition) -> bool:
    """Whether a delivery parameter names the topics the node subscribes: its whole value is the topic name(s)."""
    value = definition.value.strip() if isinstance(definition.value, str) else ""
    return any(value == f"${{observed {key}}}" for key in OBSERVED_TOPIC_KEYS)


def _deliver(
    node: "Instance",
    observer,
    topics: List[Dict[str, Any]],
    record: Optional[ObservationRecord],
    priority: ParameterType,
    source: Optional[SourceLocation],
    result: ObservationResult,
) -> bool:
    """Set the delivery parameters of the observer at *priority*; False when the selection is dropped.

    A parameter set value at the priority of the selection or higher overrides its delivery parameter.
    A value overriding the parameter naming the subscribed topics drops the selection: the node reads the
    topics the value names.
    """
    parameters = node.parameter_manager.parameters
    overrides = {}
    if record is not None:
        for definition in observer.param_values:
            current = next((p for p in parameters.list if p.name == definition.name), None)
            if current is not None and current.parameter_type.value >= priority.value:
                overrides[definition.name] = current
    topic_overrides = [d.name for d in observer.param_values if d.name in overrides and _delivers_topics(d)]
    if topic_overrides:
        current = overrides[topic_overrides[0]]
        message = (
            f"Selection of '{node.path}' in '{record.parameter_set}' is dropped: parameter "
            f"'{current.name}' takes the value {current.value!r} at priority {current.parameter_type.name}"
            f"{format_source(current.source)}"
        )
        logger.warning(message)
        result.warnings.append(message)
        result.dropped = True
        result.topics = []
        return False

    delivered = []
    for definition in observer.param_values:
        current = overrides.get(definition.name)
        if current is not None:
            logger.info(
                f"Delivery parameter '{definition.name}' of '{node.path}' takes the value {current.value!r} "
                f"at priority {current.parameter_type.name}{format_source(current.source)}"
            )
            result.parameters.append({"name": definition.name, "value": current.value, "overridden": True})
            continue
        value = _render(definition.value, topics)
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
    """Value of a delivery parameter: `${observed topic_list|message_type_list}` the lists,
    `${observed topic|message_type}` the one."""
    if not isinstance(template, str):
        return template
    if template.strip() == "${observed topic_list}":
        return [topic["topic"] for topic in topics]
    if template.strip() == "${observed message_type_list}":
        return [topic["message_type"] for topic in topics]

    def substitute(match) -> str:
        key = match.group(1).strip()
        if not topics:
            return ""
        return topics[0]["topic"] if key == "topic" else topics[0]["message_type"]

    return OBSERVED_PATTERN.sub(substitute, template)
