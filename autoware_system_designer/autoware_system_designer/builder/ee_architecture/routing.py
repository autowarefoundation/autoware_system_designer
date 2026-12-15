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

"""Paths over the wiring and the load the data flows of a system put on each connection."""

from __future__ import annotations

from collections import deque
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from autoware_system_designer.builder.ee_architecture.base import (
    DEFAULT_INTERFACE_TYPE,
    FORWARDING_ROLES,
    KIND_BUS,
    Node,
    logger,
)
from autoware_system_designer.builder.ee_architecture.topic_flows import node_paths, topic_flows, unit_of_port


class RouteAnalysis:
    """Paths over the wiring and the load the data flows of a system put on each connection."""

    def _exits(self, node: Node) -> List[Node]:
        """Interfaces a frame arriving at an interface may leave by: itself, and every port of a forwarding device."""
        device = node[0]
        if self.devices[device]["role"] not in FORWARDING_ROLES:
            return [node]
        return [other for other in self.connections_of if other[0] == device]

    def _path(
        self, sources: List[Node], reached: Callable[[Node], bool], types: Optional[Set[str]] = None
    ) -> Optional[Tuple[Node, Node, List[str], List[Tuple[int, str]]]]:
        """Shortest chain of connections, of the given types when set, from one of the source interfaces to an
        interface that satisfies reached.

        Returns the source and reached interfaces, the connection ids, and per connection its index with the
        device the data enters it from.
        """
        queue = deque((source, source, None, []) for source in sources)
        seen: Set[Node] = set(sources)
        while queue:
            source, node, via, hops = queue.popleft()
            exits = self._exits(node)
            for exit_node in exits:
                for index in self.connections_of.get(exit_node, []):
                    if index == via or (types is not None and self.connections[index]["type"] not in types):
                        continue
                    for other in self.connections[index]["endpoints"]:
                        target = (other["device"], other["interface"])
                        if target == exit_node or target in seen:
                            continue
                        seen.add(target)
                        step = [*hops, (index, exit_node[0])]
                        if reached(target):
                            return source, target, [self.connections[i]["id"] for i, _ in step], step
                        queue.append((source, target, index, step))
        return None

    def _terminal(self, node: Node) -> bool:
        """An interface that ends a path: one in a single connection, unlike a port wired on through its device."""
        return node[1] is not None and len(self.connections_of.get(node, [])) == 1

    def _topic_interfaces(self, device: str) -> List[List[Node]]:
        """Connected interfaces of a device that carry topics, the preferred group first: those with a priority,
        highest first, or every interface of a device that sets none on any interface."""
        interfaces = self.devices[device]["interfaces"]
        connected = [i for i in interfaces if (device, i["name"]) in self.connections_of]
        if all(i["priority"] is None for i in interfaces):
            return [[(device, i["name"]) for i in connected]]
        ranked = [i for i in connected if i["priority"] is not None]
        levels = sorted({i["priority"] for i in ranked}, reverse=True)
        return [[(device, i["name"]) for i in ranked if i["priority"] == level] for level in levels]

    def _route(self, first: str, second: str) -> Optional[Tuple[List[str], List[Tuple[int, str]]]]:
        """Ethernet connections topic data takes from one device to another: none within a device, None when no
        path joins them. The path leaves by the sender's most preferred interfaces that reach an interface of the
        receiver carrying topics."""
        if first == second:
            return [], []
        if not self.wired:
            return None
        ends = {node for group in self._topic_interfaces(second) for node in group}
        for sources in self._topic_interfaces(first):
            found = self._path(sources, lambda node: node in ends or node == (second, None), {DEFAULT_INTERFACE_TYPE})
            if found is not None:
                return found[2], found[3]
        return None

    def _hop(self, index: int, sender: str) -> Dict[str, Any]:
        """A connection on a route with the side sending on it; a bus has no side."""
        connection = self.connections[index]
        return {"connection": connection["id"], "from": None if connection["kind"] == KIND_BUS else sender}

    def analyze(self, peripherals: List[Dict[str, Any]], structures: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        """Per mode, the flows into and out of the compute units, one per peripheral and compute unit of its gateway
        nodes in the mode and one per ordered pair of units, and the load they put on each connection.

        A peripheral none of whose gateway nodes is in the mode is disconnected in it and carries no flow.

        A link carries each direction on its own, so its load is that of its busiest direction; a bus shares
        its capacity among all senders. The interface of a peripheral's device sends its rate once on a
        connection, to every unit that takes it from there.
        """
        analysis: Dict[str, Any] = {}
        for mode, structure in structures.items():
            flows: List[Dict[str, Any]] = []
            # Per flow, the routes that carry data with the rate on each and the source that puts it out: the
            # interface of a peripheral's device, or the flow itself for topics.
            carriers: List[List[Tuple[List[Tuple[int, str]], int, Tuple[str, ...]]]] = []
            unit_of = unit_of_port(structure.get("children") or [])
            present = node_paths(structure, set())
            disconnected: List[str] = []
            for peripheral in peripherals:
                by_unit: Dict[str, List[Dict[str, Any]]] = {}
                for host in peripheral["hosts"]:
                    by_unit.setdefault(host["compute_unit"], []).append(host)
                # Gateway nodes of this mode on each unit; a peripheral naming no node feeds its component's units.
                # A gateway node on no compute unit carries no flow.
                gateways: Dict[str, List[str]] = {}
                in_mode = [gateway["node"] for gateway in peripheral["nodes"] if gateway["node"] in present]
                for node in in_mode:
                    unit = unit_of(node)
                    if unit is not None:
                        gateways.setdefault(unit, []).append(node)
                if peripheral["nodes"] and not in_mode:
                    disconnected.append(peripheral["name"])
                    continue
                units = list(gateways) if peripheral["nodes"] else list(by_unit)
                for unit in units:
                    hosts = by_unit.get(unit, [])
                    rates = [host["data_rate"] for host in hosts if host["data_rate"]]
                    routed = [host for host in hosts if host["path"] is not None]
                    flows.append(
                        {
                            "id": f"f{len(flows)}",
                            "kind": "peripheral",
                            "source": {"kind": "peripheral", "name": peripheral["name"]},
                            "target": {"kind": "compute_unit", "name": unit},
                            "nodes": gateways.get(unit, []),
                            "bitrate": sum(rates) if rates else None,
                            "unrated": 0 if rates else 1,
                            "routes": [host["path"] for host in routed],
                            "route_rates": [host["data_rate"] for host in routed],
                        }
                    )
                    carriers.append(
                        [
                            (host["hops"], host["data_rate"], (peripheral["device"], host["peer_interface"]))
                            for host in hosts
                            if host["data_rate"] and host["hops"]
                        ]
                    )
            for (first, second), topics in sorted(topic_flows(structure).items()):
                if first not in self.environment_of or second not in self.environment_of:
                    continue
                route = self._route(self.environment_of[first]["device"], self.environment_of[second]["device"])
                rates = [topic["bitrate"] for topic in topics if topic["bitrate"]]
                flows.append(
                    {
                        "id": f"f{len(flows)}",
                        "kind": "topics",
                        "source": {"kind": "compute_unit", "name": first},
                        "target": {"kind": "compute_unit", "name": second},
                        "topics": sorted(topics, key=lambda topic: topic["topic"]),
                        "bitrate": sum(rates) if rates else None,
                        "unrated": len(topics) - len(rates),
                        "routes": [] if route is None else [route[0]],
                        "hops": [] if route is None else [self._hop(index, sender) for index, sender in route[1]],
                        "local": route is not None and not route[0],
                    }
                )
                carriers.append([(route[1], sum(rates), (flows[-1]["id"],))] if route and rates else [])

            # A source puts its rate on a connection once, however many flows take it from there.
            sources: Dict[int, Dict[Optional[str], Dict[Tuple[str, ...], int]]] = {}
            carried: Dict[int, List[str]] = {}
            for flow, routes in zip(flows, carriers):
                for hops, rate, source in routes:
                    for index, sender in hops:
                        key = None if self.connections[index]["kind"] == KIND_BUS else sender
                        sent = sources.setdefault(index, {}).setdefault(key, {})
                        sent[source] = max(sent.get(source, 0), rate)
                        if flow["id"] not in carried.setdefault(index, []):
                            carried[index].append(flow["id"])
            load: Dict[int, Dict[Optional[str], int]] = {
                index: {key: sum(sent.values()) for key, sent in directions.items()}
                for index, directions in sources.items()
            }
            loads = []
            for index in sorted(load):
                connection = self.connections[index]
                busiest = max(load[index].values())
                capacity = connection["bitrate"]
                utilization = busiest / capacity if capacity else None
                loads.append(
                    {
                        "connection": connection["id"],
                        "load": busiest,
                        "capacity": capacity,
                        "utilization": utilization,
                        "directions": [
                            {"from": sender, "load": rate} for sender, rate in sorted(load[index].items(), key=str)
                        ],
                        "flows": carried[index],
                    }
                )
                if utilization is not None and utilization > 1:
                    label = connection["name"] or connection["id"]
                    logger.warning(
                        f"E/E architecture '{self.architecture.name}', mode '{mode}': connection '{label}' carries "
                        f"{busiest} bit/s, over its capacity of {capacity} bit/s{self.source}"
                    )
            analysis[mode] = {"flows": flows, "loads": loads, "disconnected": disconnected}
        return analysis
