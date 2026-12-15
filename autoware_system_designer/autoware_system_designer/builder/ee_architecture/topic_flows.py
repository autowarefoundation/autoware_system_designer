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

"""Topics a system structure carries between compute units."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from autoware_system_designer.builder.ee_architecture.system_side import is_under


def held_paths(children: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Top-level component holding each node path and each of its own port paths, for components sharing a path."""
    held: Dict[str, Dict[str, Any]] = {}
    for child in children:
        for port in [*(child.get("in_ports") or []), *(child.get("out_ports") or [])]:
            if port.get("port_path"):
                held.setdefault(port["port_path"], child)
        for path in node_paths(child, set()):
            held.setdefault(path, child)
    return held


def unit_of_port(children: List[Dict[str, Any]]) -> Callable[[str], Optional[str]]:
    """Compute unit of a port or node path: the unit of the top-level component holding it, else of the deepest
    top-level component whose path contains it."""
    held = held_paths(children)
    roots = sorted(
        ((child.get("path") or "", child.get("compute_unit")) for child in children if child.get("path")),
        key=lambda item: -len(item[0]),
    )

    def unit_of(port_path: str) -> Optional[str]:
        path = port_path
        while path and path != "/":
            if path in held:
                return held[path].get("compute_unit")
            path = path.rsplit("/", 1)[0]
        return next((unit for root, unit in roots if is_under(port_path, root)), None)

    return unit_of


def _publish_rates(instance: Dict[str, Any], rates: Dict[str, float]) -> Dict[str, float]:
    """Rate of each topic, from the output event of the node port that publishes it."""
    if instance.get("entity_type") == "node":
        for port in instance.get("out_ports") or []:
            frequency = (port.get("event") or {}).get("frequency")
            if frequency and port.get("topic"):
                rates.setdefault("/" + "/".join(port["topic"]), frequency)
    for child in instance.get("children") or []:
        _publish_rates(child, rates)
    return rates


def _publishers(instance: Dict[str, Any], nodes: Dict[str, List[str]]) -> Dict[str, List[str]]:
    """Paths of the nodes that publish each topic, from their output ports."""
    if instance.get("entity_type") == "node" and instance.get("path"):
        for port in instance.get("out_ports") or []:
            if port.get("topic"):
                nodes.setdefault("/" + "/".join(port["topic"]), []).append(instance["path"])
    for child in instance.get("children") or []:
        _publishers(child, nodes)
    return nodes


def node_paths(instance: Dict[str, Any], paths: Set[str]) -> Set[str]:
    """Paths of the nodes in one mode's system structure."""
    if instance.get("entity_type") == "node" and instance.get("path"):
        paths.add(instance["path"])
    for child in instance.get("children") or []:
        node_paths(child, paths)
    return paths


def _ports_by_id(instance: Dict[str, Any], ports: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Every port of one mode's system structure by its unique id."""
    for port in [*(instance.get("in_ports") or []), *(instance.get("out_ports") or [])]:
        if port.get("unique_id"):
            ports.setdefault(port["unique_id"], port)
    for child in instance.get("children") or []:
        _ports_by_id(child, ports)
    return ports


def _observations(instance: Dict[str, Any], ports: Dict[str, Dict[str, Any]], pairs: List[Tuple[Dict, Dict]]):
    """(publisher port, observer input) of each observed output; an observer input carries no link."""
    for port in instance.get("in_ports") or []:
        if not port.get("observed"):
            continue
        for source_id in port.get("connected_ids") or []:
            if source_id in ports:
                pairs.append((ports[source_id], port))
    for child in instance.get("children") or []:
        _observations(child, ports, pairs)
    return pairs


def topic_flows(structure: Dict[str, Any]) -> Dict[Tuple[str, str], List[Dict[str, Any]]]:
    """Topics of one mode's system structure published on one compute unit and subscribed on another.

    Keyed by (publishing unit, subscribing unit); a topic counts once per pair however many nodes subscribe,
    with ``publishers``, the nodes of the publishing unit that publish it. An observer input subscribes the
    outputs it observes.
    """
    unit_of = unit_of_port(structure.get("children") or [])
    rates = _publish_rates(structure, {})
    publishing = _publishers(structure, {})
    flows: Dict[Tuple[str, str], Dict[str, Dict[str, Any]]] = {}
    connections = [
        (link.get("from_port") or {}, link.get("to_port") or {}, link.get("topic") or "", link.get("msg_type"))
        for link in structure.get("links") or []
    ]
    connections += [
        (source, target, "/" + "/".join(source.get("topic") or []), source.get("msg_type"))
        for source, target in _observations(structure, _ports_by_id(structure, {}), [])
    ]
    for source, target, topic, msg_type in connections:
        if (source.get("role") or "publisher") != "publisher":
            continue
        pair = (unit_of(source.get("port_path", "")), unit_of(target.get("port_path", "")))
        if None in pair or pair[0] == pair[1]:
            continue
        frequency = rates.get(topic) or (source.get("event") or {}).get("frequency")
        flows.setdefault(pair, {}).setdefault(
            topic,
            {
                "topic": topic,
                "msg_type": msg_type,
                "frequency": frequency or None,
                "bitrate": None,  # known only from measurement
                "publishers": sorted({node for node in publishing.get(topic, []) if unit_of(node) == pair[0]}),
            },
        )
    return {pair: list(topics.values()) for pair, topics in flows.items()}
