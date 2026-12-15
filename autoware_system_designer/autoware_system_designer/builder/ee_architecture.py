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


"""E/E architecture of a system: checks of the description and its resolved export.

The description holds networks, device instances with their interfaces and
execution environments, the connections between interfaces, time
synchronization domains, and binds each compute unit of a system to one
environment and each peripheral to one device. Resolution checks the
description against the system, expands composite devices into their parts,
and derives what export consumers read: one record per environment, the
wiring, the path of every synchronized interface to its grandmaster, the
interfaces and addresses a peripheral is reached by with the node parameter
values they give, and per mode the data flows into and out of each compute
unit with the load they put on each connection.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from collections import deque
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from autoware_system_designer.builder.modes import mode_configurations
from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.quantity import parse_scaled
from autoware_system_designer.common.source_location import format_source, source_from_config
from autoware_system_designer.model.config import DeviceConfig, EeArchitectureConfig, SystemConfig

logger = logging.getLogger(__name__)

NETWORK_HOST = "host"
NETWORK_OWN = "own"
KIND_ONBOARD = "onboard"
CARRIES_DAEMON = "daemon"
MAX_VLAN = 4094
# Keys of a device's computing hardware.
COMPUTE_KEYS = ("processor", "cores", "memory", "gpu", "gpu_memory")
DEFAULT_INTERFACE_TYPE = "ethernet"
FORWARDING_ROLES = ("switch", "router")
KIND_BUS = "bus"

# (device id, interface name); the interface is None for an unspecified port of a forwarding device.
Node = Tuple[str, Optional[str]]
DeviceLookup = Callable[[str], DeviceConfig]


def parse_bitrate(value: Any) -> Optional[int]:
    """Rate in bit/s of an integer or a suffixed number such as 500k or 10G."""
    return parse_scaled(value)


def _duplicates(names: Iterable[Any]) -> List[Any]:
    seen: Set[Any] = set()
    repeated: List[Any] = []
    for name in names:
        if name in seen and name not in repeated:
            repeated.append(name)
        seen.add(name)
    return repeated


def system_units(system_config: SystemConfig, mode_configs: Optional[List[SystemConfig]] = None) -> Dict[str, str]:
    """Kind of each compute unit of a system; the units its components name in any mode when it declares none."""
    if system_config.compute_units:
        return {unit.name: unit.kind for unit in system_config.compute_units}
    return {unit: KIND_ONBOARD for units in component_units(system_config, mode_configs).values() for unit in units}


def system_requirements(system_config: SystemConfig) -> Dict[str, List[str]]:
    """Capabilities each declared compute unit of a system requires of its environment."""
    return {unit.name: list(unit.requires) for unit in system_config.compute_units or []}


def component_units(
    system_config: SystemConfig, mode_configs: Optional[List[SystemConfig]] = None
) -> Dict[str, List[str]]:
    """Compute units each top-level component runs on, over all modes of the system.

    *mode_configs* holds the configuration of each mode; without it the modes are resolved from the system.
    """
    units: Dict[str, List[str]] = {}
    for mode_config in mode_configs if mode_configs is not None else mode_configurations(system_config):
        for component in mode_config.components or []:
            if not isinstance(component, dict) or not component.get("name"):
                continue
            found = units.setdefault(component["name"], [])
            unit = component.get("compute_unit")
            if unit and unit not in found:
                found.append(unit)
    return units


def cross_unit_pairs(
    system_config: SystemConfig, mode_configs: Optional[List[SystemConfig]] = None
) -> Set[Tuple[str, str]]:
    """Pairs of compute units a connection crosses, in any mode of the system."""
    pairs: Set[Tuple[str, str]] = set()
    for mode_config in mode_configs if mode_configs is not None else mode_configurations(system_config):
        unit_of = {
            component.get("name"): component.get("compute_unit")
            for component in mode_config.components or []
            if isinstance(component, dict)
        }
        for connection in mode_config.connections or []:
            if not isinstance(connection, (list, tuple)):
                continue
            units = sorted(
                {unit_of.get(end.split(".", 1)[0]) for end in connection if isinstance(end, str)} - {None, ""}
            )
            pairs.update((a, b) for i, a in enumerate(units) for b in units[i + 1 :])
    return pairs


def _component_path(component: Dict[str, Any]) -> str:
    """Instance path of a top-level component: its `path`, else its name under the root."""
    path = (component.get("path") or "").strip()
    return "/" + (path.strip("/") if path else component.get("name", ""))


def _under(path: str, prefix: str) -> bool:
    return prefix == "/" or path == prefix or path.startswith(prefix.rstrip("/") + "/")


def node_component(mode_configs: List[SystemConfig], node: str) -> Optional[str]:
    """Top-level component the node path lies in, over the given modes of a system; the deepest one."""
    found: Dict[str, str] = {}
    for mode_config in mode_configs:
        for component in mode_config.components or []:
            if isinstance(component, dict) and component.get("name"):
                path = _component_path(component)
                if _under(node, path):
                    found.setdefault(component["name"], path)
    return max(found, key=lambda name: len(found[name])) if found else None


def peripheral_nodes(peripheral: Dict[str, Any]) -> List[str]:
    """Gateway nodes of a peripheral: the nodes that talk to its device, from `node` as one path or a list."""
    node = peripheral.get("node")
    paths = node if isinstance(node, list) else [node]
    return [path for path in paths if isinstance(path, str) and path]


def peripheral_argument(peripheral: str, parameter: str) -> str:
    """System argument a node parameter of a peripheral is bound by at launch."""
    return re.sub(r"[^a-z0-9_]", "_", f"{peripheral}_{parameter}".lower())


def peripheral_arguments(peripherals: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Node parameters the peripherals of a system take from an E/E architecture, each with its argument.

    Two parameters whose arguments get one name fail: each argument binds one parameter.
    """
    arguments = []
    owners: Dict[str, Tuple[str, str]] = {}
    for peripheral in peripherals if isinstance(peripherals, list) else []:
        if not isinstance(peripheral, dict) or not isinstance(peripheral.get("name"), str):
            continue
        parameters = peripheral.get("parameters")
        for parameter in parameters if isinstance(parameters, list) else []:
            if not isinstance(parameter, dict) or not isinstance(parameter.get("name"), str):
                continue
            argument = peripheral_argument(peripheral["name"], parameter["name"])
            owner = owners.setdefault(argument, (peripheral["name"], parameter["name"]))
            if owner != (peripheral["name"], parameter["name"]):
                raise ValidationError(
                    f"parameter '{parameter['name']}' of peripheral '{peripheral['name']}' and parameter "
                    f"'{owner[1]}' of peripheral '{owner[0]}' are both bound by argument '{argument}'"
                )
            arguments.append(
                {
                    "argument": argument,
                    "peripheral": peripheral["name"],
                    "nodes": peripheral_nodes(peripheral),
                    "parameter": parameter["name"],
                    "value": parameter.get("value"),
                }
            )
    return arguments


def _held_paths(children: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Top-level component holding each node path and each of its own port paths, for components sharing a path."""
    held: Dict[str, Dict[str, Any]] = {}
    for child in children:
        for port in [*(child.get("in_ports") or []), *(child.get("out_ports") or [])]:
            if port.get("port_path"):
                held.setdefault(port["port_path"], child)
        for path in _node_paths(child, set()):
            held.setdefault(path, child)
    return held


def _unit_of_port(children: List[Dict[str, Any]]) -> Callable[[str], Optional[str]]:
    """Compute unit of a port or node path: the unit of the top-level component holding it, else of the deepest
    top-level component whose path contains it."""
    held = _held_paths(children)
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
        return next((unit for root, unit in roots if _under(port_path, root)), None)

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


def _node_paths(instance: Dict[str, Any], paths: Set[str]) -> Set[str]:
    """Paths of the nodes in one mode's system structure."""
    if instance.get("entity_type") == "node" and instance.get("path"):
        paths.add(instance["path"])
    for child in instance.get("children") or []:
        _node_paths(child, paths)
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
    unit_of = _unit_of_port(structure.get("children") or [])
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


class _Resolver:
    def __init__(self, architecture: EeArchitectureConfig, device_lookup: Optional[DeviceLookup] = None) -> None:
        self.architecture = architecture
        self.device_lookup = device_lookup
        self.source = format_source(source_from_config(architecture, None))
        self.networks: Dict[str, Optional[Any]] = {}
        self.daemon_networks: Set[str] = set()
        self.devices: Dict[str, Dict[str, Any]] = {}
        self.environments: Dict[str, Dict[str, Any]] = {}
        self.device_networks: Dict[str, List[Tuple[str, Optional[str]]]] = {}
        # (network, address) of every assigned address; the network is None for an environment's own address.
        self.addresses: List[Tuple[Optional[str], str]] = []
        self.connections: List[Dict[str, Any]] = []
        self.connections_of: Dict[Node, List[int]] = {}
        self.environment_of: Dict[str, Dict[str, Any]] = {}

    def fail(self, message: str) -> ValidationError:
        return ValidationError(f"E/E architecture '{self.architecture.name}': {message}{self.source}")

    def _require(self, entry: Any, key: str, where: str) -> Any:
        """Value of a key an entry of the description must set."""
        if not isinstance(entry, dict):
            raise self.fail(f"{where} is no mapping: {entry!r}")
        if entry.get(key) is None:
            raise self.fail(f"{where} has no '{key}'")
        return entry[key]

    def _rate(self, value: Any, where: str) -> Optional[int]:
        try:
            rate = parse_bitrate(value)
            if rate is not None and rate < 0:
                raise ValueError(value)
            return rate
        except (ValueError, IndexError, TypeError, OverflowError):
            raise self.fail(f"{where} has invalid rate '{value}'; an integer or a number suffixed k, M or G") from None

    def _integer(self, entry: Dict[str, Any], key: str, where: str, lowest: Optional[int] = None) -> Optional[int]:
        """Integer value of an optional key, not below lowest when given."""
        value = entry.get(key)
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or (lowest is not None and value < lowest):
            floor = "an integer" if lowest is None else f"an integer of {lowest} or more"
            raise self.fail(f"{where} has invalid {key} '{value}'; {floor}")
        return value

    def _compute(self, value: Any, where: str) -> Optional[Dict[str, Any]]:
        """Computing hardware of a device: processor, cores, memory, gpu, gpu_memory."""
        if value is None:
            return None
        unknown = sorted(set(value) - set(COMPUTE_KEYS)) if isinstance(value, dict) else None
        if unknown is None or unknown:
            raise self.fail(f"{where} has invalid compute {value!r}; a mapping of {list(COMPUTE_KEYS)}")
        self._integer(value, "cores", f"compute of {where}", 1)
        return dict(value)

    def _names(self, value: Any, key: str, where: str) -> List[str]:
        """Capability names of a key given as one name or a list of names."""
        names = [value] if isinstance(value, str) else value
        if names is None:
            return []
        if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
            raise self.fail(f"{where} has invalid '{key}' {value!r}; a name or a list of names")
        return list(names)

    def _address(self, text: Any, where: str) -> str:
        try:
            return str(ipaddress.ip_address(text))
        except ValueError:
            raise self.fail(f"{where} has invalid address '{text}'") from None

    def read_networks(self) -> None:
        networks = self.architecture.networks or []
        for network in networks:
            self._require(network, "name", "a network")
        repeated = _duplicates(network["name"] for network in networks)
        if repeated:
            raise self.fail(f"duplicate network(s) {repeated}")
        for network in networks:
            subnet = network.get("subnet")
            try:
                self.networks[network["name"]] = None if subnet is None else ipaddress.ip_network(subnet)
            except ValueError:
                raise self.fail(f"network '{network['name']}' has invalid subnet '{subnet}'") from None
            if CARRIES_DAEMON in (network.get("carries") or []):
                self.daemon_networks.add(network["name"])
            where = f"network '{network['name']}'"
            vlan = self._integer(network, "vlan", where, 1)
            if vlan is not None and vlan > MAX_VLAN:
                raise self.fail(f"{where} has invalid vlan '{vlan}'; at most {MAX_VLAN}")
            gateway = network.get("gateway")
            if gateway is not None:
                address = ipaddress.ip_address(self._address(gateway, where))
                subnet = self.networks[network["name"]]
                if subnet is not None and address not in subnet:
                    raise self.fail(f"{where} has gateway {gateway} outside {subnet}")

    # ---- devices

    def _definition(self, name: str, where: str, stack: Tuple[str, ...]) -> DeviceConfig:
        if name in stack:
            raise self.fail(f"{where} is of device '{name}', which contains itself {list(stack)}")
        if self.device_lookup is None:
            raise self.fail(f"{where} is of device '{name}', and no device entities are available")
        try:
            return self.device_lookup(name)
        except ValidationError as error:
            raise self.fail(f"{where}: {error}") from None

    def _named(self, entries: Optional[List[Dict[str, Any]]], what: str, where: str) -> Dict[str, Dict[str, Any]]:
        entries = entries or []
        for entry in entries:
            self._require(entry, "name", f"a {what} of {where}")
        repeated = _duplicates(entry["name"] for entry in entries)
        if repeated:
            raise self.fail(f"{where} has duplicate {what}(s) {repeated}")
        return {entry["name"]: entry for entry in entries}

    def _configured(
        self, defined: Dict[str, Dict[str, Any]], given: Dict[str, Dict[str, Any]], what: str, where: str
    ) -> List[Dict[str, Any]]:
        """Entries of a device entity with the instance's settings of the same name laid over them."""
        unknown = sorted(set(given) - set(defined))
        if unknown:
            raise self.fail(f"{where} configures {what}(s) {unknown} its device does not have {sorted(defined)}")
        return [{**entry, **given.get(name, {})} for name, entry in defined.items()]

    def _attachments(self, interface: Dict[str, Any], where: str) -> List[Dict[str, Any]]:
        entries = list(interface.get("networks") or [])
        if "network" in interface:
            entries.insert(0, {"network": interface["network"], "address": interface.get("address")})
        elif "address" in interface:
            raise self.fail(f"{where} has an address and names no network")
        attachments = []
        for entry in entries:
            network = self._require(entry, "network", f"a network entry of {where}")
            if network not in self.networks:
                raise self.fail(f"{where} is on undeclared network '{network}'")
            address = entry.get("address")
            if address is not None:
                address = self._address(address, where)
                subnet = self.networks[network]
                if subnet is not None and ipaddress.ip_address(address) not in subnet:
                    raise self.fail(f"{where} has address {address} outside {subnet} of network '{network}'")
                self.addresses.append((network, address))
            attachments.append({"network": network, "address": address})
        repeated = _duplicates(attachment["network"] for attachment in attachments)
        if repeated:
            raise self.fail(f"{where} is on network(s) {repeated} more than once")
        return attachments

    def _add_device(
        self,
        device_id: str,
        instance: Dict[str, Any],
        definition_name: Optional[str],
        parent: Optional[str],
        stack: Tuple[str, ...],
    ) -> None:
        """Resolved record of one device instance and, for a composite device, of its parts."""
        where = f"device '{device_id}'"
        given_interfaces = self._named(instance.get("interfaces"), "interface", where)
        given_environments = self._named(instance.get("environments"), "environment", where)
        given_parts = self._named(instance.get("parts"), "part", where)
        definition: Optional[DeviceConfig] = None
        if definition_name is None:
            interfaces = list(given_interfaces.values())
            environments = list(given_environments.values())
            role = instance.get("role") or ("ecu" if environments else "other")
            hardware = instance.get("hardware")
            compute = self._compute(instance.get("compute"), where)
            if given_parts:
                raise self.fail(f"{where} configures parts and is of no device entity")
        else:
            definition = self._definition(definition_name, where, stack)
            for key in ("role", "hardware", "compute"):
                if key in instance:
                    raise self.fail(f"{where} takes its {key} from device '{definition_name}'")
            interfaces = self._configured(
                self._named(definition.interfaces, "interface", f"device '{definition_name}'"),
                given_interfaces,
                "interface",
                where,
            )
            environments = self._configured(
                self._named(definition.environments, "environment", f"device '{definition_name}'"),
                given_environments,
                "environment",
                where,
            )
            role, hardware = definition.role, definition.hardware
            compute = self._compute(definition.config.get("compute"), f"device '{definition_name}'")

        record = {
            "id": device_id,
            "name": instance["name"],
            "parent": parent,
            "definition": definition_name,
            "role": role,
            "hardware": hardware,
            "compute": compute,
            "description": instance.get("description")
            or (definition.config.get("description", "") if definition else ""),
            "interfaces": [],
            "environments": [],
        }
        self.devices[device_id] = record
        attached: List[Tuple[str, Optional[str]]] = []
        for interface in interfaces:
            label = f"interface '{interface['name']}' of {where}"
            attachments = self._attachments(interface, label)
            attached.extend((attachment["network"], attachment["address"]) for attachment in attachments)
            record["interfaces"].append(
                {
                    "name": interface["name"],
                    "type": interface.get("type", DEFAULT_INTERFACE_TYPE),
                    "bitrate": self._rate(interface.get("bitrate"), label),
                    "data_rate": self._rate(interface.get("data_rate"), label),
                    "mtu": self._integer(interface, "mtu", label, 1),
                    "priority": self._integer(interface, "priority", label),
                    "description": interface.get("description", ""),
                    "attachments": attachments,
                }
            )
        self.device_networks[device_id] = attached

        for environment in environments:
            key = f"{device_id}/{environment['name']}"
            network = environment.get("network", NETWORK_HOST)
            if network not in (NETWORK_HOST, NETWORK_OWN):
                raise self.fail(
                    f"environment '{key}' has invalid network '{network}'; '{NETWORK_HOST}' or '{NETWORK_OWN}'"
                )
            daemon_port = environment.get("daemon_port")
            if daemon_port is not None and (
                isinstance(daemon_port, bool) or not isinstance(daemon_port, int) or not 0 < daemon_port <= 65535
            ):
                raise self.fail(f"environment '{key}' has invalid daemon_port '{daemon_port}'; a port number")
            address = environment.get("address")
            if network == NETWORK_OWN:
                if address is None:
                    raise self.fail(f"environment '{key}' has its own network and needs an address")
                address = self._address(address, f"environment '{key}'")
                self.addresses.append((None, address))
            elif address is not None:
                raise self.fail(f"environment '{key}' shares the device's network and takes no address")
            record["environments"].append(key)
            self.environments[key] = {
                "id": key,
                "device": device_id,
                "name": environment["name"],
                "kind": environment.get("kind", "host"),
                "os": environment.get("os"),
                "network": network,
                "network_namespace": key if network == NETWORK_OWN else device_id,
                "address": address,
                "shared_memory": bool(environment.get("shared_memory", False)),
                "daemon_port": daemon_port,
                "provides": self._names(environment.get("provides"), "provides", f"environment '{key}'"),
                "compute_units": [],
            }

        if definition is None:
            return
        parts = self._named(definition.parts, "part", f"device '{definition_name}'")
        unknown = sorted(set(given_parts) - set(parts))
        if unknown:
            raise self.fail(f"{where} configures part(s) {unknown} its device does not have {sorted(parts)}")
        for name, part in parts.items():
            self._add_device(
                f"{device_id}.{name}",
                {"description": part.get("description", ""), **given_parts.get(name, {}), "name": name},
                self._require(part, "device", f"part '{name}' of device '{definition_name}'"),
                device_id,
                (*stack, definition_name),
            )
        for connection in definition.connections or []:
            self._add_connection(connection, internal=device_id)

    def read_devices(self) -> None:
        devices = self.architecture.devices or []
        for device in devices:
            self._require(device, "name", "a device")
        repeated = _duplicates(device["name"] for device in devices)
        if repeated:
            raise self.fail(f"duplicate device(s) {repeated}")
        for device in devices:
            self._add_device(device["name"], device, device.get("device"), None, ())
        repeated = self._repeated_addresses()
        if repeated:
            raise self.fail(f"address(es) {repeated} are assigned more than once")

    def _repeated_addresses(self) -> List[str]:
        """Addresses assigned twice on one network; an environment's own address is unique over all networks."""
        repeated = [address for _, address in _duplicates(self.addresses)]
        own = {address for network, address in self.addresses if network is None}
        repeated += [address for network, address in self.addresses if network is not None and address in own]
        return list(dict.fromkeys(repeated))

    # ---- connections

    def _interface(self, node: Node) -> Optional[Dict[str, Any]]:
        device, name = node
        return next((i for i in self.devices[device]["interfaces"] if i["name"] == name), None)

    def _node(self, text: str, where: str, internal: Optional[str] = None, port_optional: bool = True) -> Node:
        """Interface an endpoint names; inside a device entity the endpoint is relative to its instance."""
        path = f"{internal}.{text}" if internal else text
        if path in self.devices:
            if not port_optional or self.devices[path]["role"] not in FORWARDING_ROLES:
                raise self.fail(f"{where} names device '{path}' and no interface of it")
            return path, None
        device, _, name = path.rpartition(".")
        if device not in self.devices:
            raise self.fail(f"{where} names '{text}', which is no interface of a declared device")
        node = (device, name)
        if self._interface(node) is None:
            known = sorted(i["name"] for i in self.devices[device]["interfaces"])
            raise self.fail(f"{where} names interface '{name}', which device '{device}' does not have {known}")
        return node

    def _add_connection(self, connection: Dict[str, Any], internal: Optional[str] = None) -> None:
        inside = f" inside device '{internal}'" if internal else ""
        if not isinstance(connection, dict) or ("link" in connection) == ("bus" in connection):
            raise self.fail(f"connection {connection!r}{inside} sets neither or both of 'link' and 'bus'")
        kind = "link" if "link" in connection else "bus"
        index = len(self.connections)
        label = connection.get("name") or f"{kind} {connection[kind]}"
        where = f"connection '{label}'{inside}"
        if not isinstance(connection[kind], list) or not all(isinstance(text, str) for text in connection[kind]):
            raise self.fail(f"{where} lists no interfaces in its '{kind}'")
        nodes = [self._node(text, where, internal) for text in connection[kind]]
        for node in nodes:
            if node[1] is None:
                continue
            taken = [self.connections[i] for i in self.connections_of.get(node, [])]
            if any(other["internal"] == internal for other in taken):
                raise self.fail(f"{where} uses interface '{node[0]}.{node[1]}', which is connected already")
        interfaces = [self._interface(node) for node in nodes if node[1] is not None]
        types = sorted({interface["type"] for interface in interfaces})
        if len(types) > 1:
            raise self.fail(f"{where} joins interfaces of different types {types}")
        bitrate = self._rate(connection.get("bitrate"), where)
        if bitrate is None:
            rates = [interface["bitrate"] for interface in interfaces if interface["bitrate"]]
            bitrate = min(rates) if rates else None
        mtus = [interface["mtu"] for interface in interfaces if interface["mtu"]]
        self.connections.append(
            {
                "id": f"c{index}",
                "kind": kind,
                "name": connection.get("name"),
                "type": types[0] if types else DEFAULT_INTERFACE_TYPE,
                "bitrate": bitrate,
                "mtu": min(mtus) if mtus else None,
                "description": connection.get("description", ""),
                "internal": internal,
                "endpoints": [{"device": device, "interface": name} for device, name in nodes],
            }
        )
        for node in nodes:
            self.connections_of.setdefault(node, []).append(index)

    def read_connections(self) -> None:
        connections = self.architecture.connections or []
        repeated = _duplicates(c["name"] for c in connections if isinstance(c, dict) and c.get("name"))
        if repeated:
            raise self.fail(f"duplicate connection(s) {repeated}")
        for connection in connections:
            self._add_connection(connection)

    @property
    def wired(self) -> bool:
        return bool(self.connections)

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

    # ---- bindings

    def bind(self, units: Dict[str, str], requirements: Dict[str, List[str]], system_name: str) -> None:
        for binding in self.architecture.bindings or []:
            if not isinstance(binding, dict) or ("compute_unit" in binding) == ("peripheral" in binding):
                raise self.fail(f"binding {binding!r} binds neither or both of a 'compute_unit' and a 'peripheral'")
        bindings = [b for b in self.architecture.bindings or [] if "compute_unit" in b]
        repeated = _duplicates(binding["compute_unit"] for binding in bindings)
        if repeated:
            raise self.fail(f"compute unit(s) {repeated} are bound more than once")
        for binding in bindings:
            unit = binding["compute_unit"]
            key = self._require(binding, "environment", f"binding of compute unit '{unit}'")
            if unit not in units:
                raise self.fail(f"binds '{unit}', which is no compute unit of system '{system_name}' {sorted(units)}")
            if units[unit] != KIND_ONBOARD:
                raise self.fail(f"binds '{unit}', an {units[unit]} compute unit of system '{system_name}'")
            if key not in self.environments:
                raise self.fail(f"binds '{unit}' to undeclared environment '{key}' {sorted(self.environments)}")
            required = self._names(
                requirements.get(unit), "requires", f"compute unit '{unit}' of system '{system_name}'"
            )
            missing = [name for name in required if name not in self.environments[key]["provides"]]
            if missing:
                raise self.fail(
                    f"binds '{unit}' to environment '{key}', which does not provide {missing} the unit requires"
                )
            self.environments[key]["compute_units"].append(unit)
            self.environment_of[unit] = self.environments[key]
        bound = {binding["compute_unit"] for binding in bindings}
        unbound = [unit for unit, kind in units.items() if kind == KIND_ONBOARD and unit not in bound]
        if unbound:
            raise self.fail(f"onboard compute unit(s) {unbound} of system '{system_name}' are bound to no environment")

    def _shared_network(self, host: Dict[str, Any], peer: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
        """Network two interfaces are both on, and the host interface's address on it."""
        peer_networks = {attachment["network"] for attachment in peer["attachments"]}
        for attachment in host["attachments"]:
            if attachment["network"] in peer_networks:
                return attachment["network"], attachment["address"]
        return None, None

    def _hosts(
        self, unit: str, device: str, peripheral: str, interfaces: Optional[List[Dict[str, Any]]] = None
    ) -> List[Dict[str, Any]]:
        """Interfaces a compute unit's device reaches a peripheral's device by, one per reached interface of it;
        only the given interfaces of it when the binding names one.

        Of several interfaces that reach one, the one on a network the peripheral's interface is on is taken, then
        the one with the fewest connections on the way.
        """
        if interfaces is None:
            interfaces = self.devices[device]["interfaces"]
        environment = self.environment_of[unit]
        host_device = environment["device"]
        own = self.devices[host_device]["interfaces"]
        pairs: List[Tuple[Dict[str, Any], Dict[str, Any], Optional[Tuple]]] = []
        if self.wired:
            for peer in interfaces:
                target = (device, peer["name"])
                if not self._terminal(target):
                    continue
                # Routed from the peripheral, the direction its data flows in.
                found = [
                    (
                        candidate,
                        self._path([target], lambda node, h=(host_device, candidate["name"]): node == h),
                    )
                    for candidate in own
                ]
                reaching = [(candidate, path) for candidate, path in found if path is not None]
                if reaching:
                    best = min(reaching, key=lambda c: (self._shared_network(c[0], peer)[0] is None, len(c[1][2])))
                    pairs.append((best[0], peer, best[1]))
            if not pairs:
                raise self.fail(
                    f"peripheral '{peripheral}' is device '{device}', which no connection path joins to device "
                    f"'{host_device}' of compute unit '{unit}'"
                )
        else:
            pairs = [
                (candidate, peer, None)
                for peer in interfaces
                for candidate in own
                if self._shared_network(candidate, peer)[0] is not None
            ][:1]
        hosts = []
        for candidate, peer, path in pairs:
            network, address = self._shared_network(candidate, peer)
            peer_address = next(
                (a["address"] for a in peer["attachments"] if network is not None and a["network"] == network), None
            )
            hosts.append(
                {
                    "compute_unit": unit,
                    "environment": environment["id"],
                    "device": host_device,
                    "interface": candidate["name"],
                    "peer_interface": peer["name"],
                    "peer_address": peer_address,
                    "network": network,
                    "address": address,
                    "data_rate": peer["data_rate"],
                    "path": None if path is None else path[2][::-1],
                    "hops": None if path is None else path[3],
                }
            )
        return hosts

    def _parameter_values(self, name: str, device: str, hosts: List[Dict[str, Any]], parameters: List[Dict[str, Any]]):
        """Value of each node parameter of a peripheral, from the first interface each compute unit reaches it by.

        A value differing between the compute units of the node fails: the node takes one value per architecture.
        """
        values = []
        firsts = {}
        for host in hosts:
            firsts.setdefault(host["compute_unit"], host)
        for parameter in parameters:
            found = set()
            for host in firsts.values():
                derived = {
                    "address": host["peer_address"],
                    "interface": host["peer_interface"],
                    "network": host["network"],
                    "host_address": host["address"],
                    "host_interface": host["interface"],
                    "device": device,
                }
                if not isinstance(parameter.get("value"), str) or parameter["value"] not in derived:
                    raise self.fail(
                        f"peripheral '{name}' gives parameter '{parameter.get('name')}' an unknown value "
                        f"'{parameter.get('value')}' {sorted(derived)}"
                    )
                found.add(derived[parameter["value"]])
            if not found or None in found:
                raise self.fail(
                    f"peripheral '{name}' gives parameter '{parameter['name']}' its {parameter['value']}, which "
                    f"device '{device}' has none of on the way to the node's compute unit"
                )
            if len(found) > 1:
                raise self.fail(
                    f"peripheral '{name}' gives parameter '{parameter['name']}' different values {sorted(found)} on "
                    f"the compute units of its node"
                )
            values.append(
                {
                    "name": parameter["name"],
                    "value": parameter["value"],
                    "argument": peripheral_argument(name, parameter["name"]),
                    "resolved": found.pop(),
                }
            )
        return values

    def _warn_namespace(self, name: str, device: str, hosts: List[Dict[str, Any]]) -> None:
        """Warns of a gateway environment with its own network namespace that the host interface is outside of.

        Such an environment reaches an Ethernet peripheral only by its own address on the peripheral's network, and
        a CAN or other bus interface not at all.
        """
        for host in hosts:
            environment = self.environments[host["environment"]]
            if environment["network"] != NETWORK_OWN:
                continue
            subnet = self.networks.get(host["network"]) if host["network"] else None
            own = ipaddress.ip_address(environment["address"])
            if subnet is not None and own.version == subnet.version and own in subnet:
                continue
            logger.warning(
                f"E/E architecture '{self.architecture.name}': peripheral '{name}' (device '{device}') reaches "
                f"compute unit '{host['compute_unit']}' over interface '{host['interface']}' of device "
                f"'{host['device']}', outside the own network namespace of environment '{environment['id']}'"
                f"{self.source}"
            )

    def warn_time_sync(self, peripherals: List[Dict[str, Any]], domains: List[Dict[str, Any]]) -> None:
        """Warns of a peripheral whose device is synchronized while the device of a gateway node's compute unit has
        no interface on that time base.

        Domains linked by their source share one time base.
        """
        base: Dict[str, str] = {}
        source_of = {domain["name"]: domain["source"] for domain in domains}
        for name in source_of:
            root = name
            while source_of.get(root) is not None and source_of[root] in source_of:
                root = source_of[root]
            base[name] = root
        bases_of: Dict[Node, Set[str]] = {}
        for domain in domains:
            ends = [domain["grandmaster"], *domain["members"]]
            for end in ends:
                bases_of.setdefault((end["device"], end["interface"]), set()).add(base[domain["name"]])
        for peripheral in peripherals:
            device = peripheral["device"]
            synchronized = set().union(*(found for (d, _), found in bases_of.items() if d == device))
            if not synchronized:
                continue
            for host_device in dict.fromkeys(host["device"] for host in peripheral["hosts"]):
                if any(found & synchronized for (d, _), found in bases_of.items() if d == host_device):
                    continue
                units = sorted({host["compute_unit"] for host in peripheral["hosts"] if host["device"] == host_device})
                logger.warning(
                    f"E/E architecture '{self.architecture.name}': peripheral '{peripheral['name']}' is synchronized "
                    f"by {sorted(synchronized)}, which device '{host_device}' of its compute unit(s) {units} is not"
                    f"{self.source}"
                )

    def bind_peripherals(
        self,
        peripherals: List[Dict[str, Any]],
        units_of: Dict[str, List[str]],
        system_name: str,
        component_of: Callable[[str], Optional[str]],
    ) -> List[Dict[str, Any]]:
        """Device of every peripheral of the system, with its gateway nodes, the interfaces their compute units reach
        it by and the values the nodes take.

        A peripheral naming no node is reached from the compute units of its component.
        """
        declared = self._named(peripherals, "peripheral", f"system '{system_name}'")
        bindings = [b for b in self.architecture.bindings or [] if "peripheral" in b]
        repeated = _duplicates(binding["peripheral"] for binding in bindings)
        if repeated:
            raise self.fail(f"peripheral(s) {repeated} are bound more than once")
        records = []
        for binding in bindings:
            name = binding["peripheral"]
            device = self._require(binding, "device", f"binding of peripheral '{name}'")
            if name not in declared:
                raise self.fail(f"binds '{name}', which is no peripheral of system '{system_name}' {sorted(declared)}")
            if device not in self.devices:
                raise self.fail(f"binds peripheral '{name}' to undeclared device '{device}' {sorted(self.devices)}")
            interfaces = self.devices[device]["interfaces"]
            if binding.get("interface") is not None:
                interfaces = [i for i in interfaces if i["name"] == binding["interface"]]
                if not interfaces:
                    raise self.fail(
                        f"binds peripheral '{name}' to interface '{binding['interface']}', which device '{device}' "
                        f"does not have"
                    )
            nodes = peripheral_nodes(declared[name])
            for path in _duplicates(nodes):
                logger.warning(
                    f"E/E architecture '{self.architecture.name}': peripheral '{name}' names node '{path}' more than "
                    f"once{self.source}"
                )
            nodes = list(dict.fromkeys(nodes))
            component = declared[name].get("component")
            if component is not None and component not in units_of:
                raise self.fail(f"peripheral '{name}' names '{component}', which is no component of '{system_name}'")
            gateways = []
            for path in nodes:
                held_by = component_of(path)
                if held_by is None:
                    raise self.fail(
                        f"peripheral '{name}' names node '{path}', which no component of '{system_name}' holds"
                    )
                gateways.append({"node": path, "component": held_by, "compute_units": units_of.get(held_by, [])})
            if gateways:
                units = [unit for gateway in gateways for unit in gateway["compute_units"]]
            else:
                units = units_of.get(component, [])
            units = list(dict.fromkeys(units))
            bound = [unit for unit in units if unit in self.environment_of]
            if declared[name].get("parameters") and units and not bound:
                raise self.fail(
                    f"peripheral '{name}' gives node parameters, and none of its compute unit(s) {units} is bound to "
                    f"an environment"
                )
            units = bound
            hosts = [host for unit in units for host in self._hosts(unit, device, name, interfaces)]
            self._warn_namespace(name, device, hosts)
            records.append(
                {
                    "name": name,
                    "device": device,
                    "interface": binding.get("interface"),
                    "component": component if component is not None or not gateways else gateways[0]["component"],
                    "nodes": gateways,
                    "description": declared[name].get("description", ""),
                    "addresses": [
                        {"interface": interface["name"], **attachment}
                        for interface in interfaces
                        for attachment in interface["attachments"]
                    ],
                    "hosts": hosts,
                    "parameters": self._parameter_values(name, device, hosts, declared[name].get("parameters") or []),
                }
            )
        unbound = sorted(set(declared) - {binding["peripheral"] for binding in bindings})
        if unbound:
            raise self.fail(f"peripheral(s) {unbound} of system '{system_name}' are bound to no device")
        return records

    # ---- data flows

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
            unit_of = _unit_of_port(structure.get("children") or [])
            present = _node_paths(structure, set())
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

    # ---- time synchronization

    def time_sync(self) -> List[Dict[str, Any]]:
        """Domains with the connection path from the grandmaster to each member."""
        domains = self._named(self.architecture.time_sync, "time sync domain", "the architecture")
        member_of: Dict[Node, str] = {}
        records = []
        for name, domain in domains.items():
            where = f"time sync domain '{name}'"
            grandmaster = self._node(
                self._require(domain, "grandmaster", where), f"grandmaster of {where}", port_optional=False
            )
            members = []
            for text in domain.get("members") or []:
                node = self._node(text, f"member of {where}", port_optional=False)
                if node == grandmaster:
                    raise self.fail(f"{where} lists its grandmaster '{text}' as a member")
                if node in member_of:
                    raise self.fail(
                        f"interface '{text}' is a member of time sync domains '{member_of[node]}' and '{name}'"
                    )
                member_of[node] = name
                path = None
                if self.wired:
                    found = self._path([grandmaster], lambda reached, node=node: reached == node)
                    if found is None:
                        raise self.fail(
                            f"{where}: no connection path joins grandmaster '{domain['grandmaster']}' to '{text}'"
                        )
                    path = found[2]
                members.append({"device": node[0], "interface": node[1], "path": path})
            source = domain.get("source")
            if source is not None and "reference" in domain:
                raise self.fail(f"{where} has a source domain and takes no reference")
            records.append(
                {
                    "name": name,
                    "description": domain.get("description", ""),
                    "profile": domain.get("profile"),
                    "reference": domain.get("reference"),
                    "source": source,
                    "grandmaster": {"device": grandmaster[0], "interface": grandmaster[1]},
                    "members": members,
                }
            )
        for record in records:
            source, name = record["source"], record["name"]
            if source is not None and (not isinstance(source, str) or source not in domains):
                raise self.fail(f"time sync domain '{name}' has undeclared source domain '{source}' {sorted(domains)}")
        for record in records:
            source, name = record["source"], record["name"]
            if source is None:
                continue
            device = record["grandmaster"]["device"]
            if not any(member_of.get(node) == source for node in member_of if node[0] == device):
                raise self.fail(
                    f"time sync domain '{name}' takes its time from '{source}', of which device '{device}' has no "
                    f"member interface"
                )
            chain = [name]
            while source is not None:
                if source in chain:
                    raise self.fail(f"time sync domains {chain} take their time from each other")
                chain.append(source)
                source = domains[source].get("source")
        return records

    # ---- daemons

    def _reach_address(self, environment: Dict[str, Any], main_device: Optional[str]) -> Optional[str]:
        """Address the environment answers on: on a network that carries daemon traffic when one is declared,
        else preferring a network the main environment's device is on."""
        if environment["network"] == NETWORK_OWN:
            return environment["address"]
        attached = [(network, address) for network, address in self.device_networks[environment["device"]] if address]
        if self.daemon_networks:
            return next((address for network, address in attached if network in self.daemon_networks), None)
        shared = {network for network, _ in self.device_networks.get(main_device, [])}
        for network, address in attached:
            if network in shared:
                return address
        return attached[0][1] if attached else None

    def check_daemons(self) -> Optional[str]:
        """Daemon reachability of the bound environments; returns the main environment."""
        main = self.architecture.main_environment
        if main is not None and main not in self.environments:
            raise self.fail(f"main environment '{main}' is not declared {sorted(self.environments)}")
        main_device = self.environments[main]["device"] if main else None
        for environment in self.environments.values():
            environment["address"] = self._reach_address(environment, main_device)
        bound = [environment for environment in self.environments.values() if environment["compute_units"]]
        if len(bound) < 2:
            return main
        if main is None:
            raise self.fail("compute units are bound to several environments; 'main_environment' names the serving one")
        serving = bound if self.environments[main] in bound else [self.environments[main], *bound]
        missing = [environment["id"] for environment in serving if environment["daemon_port"] is None]
        if missing:
            raise self.fail(f"environment(s) {missing} need a 'daemon_port'")
        repeated = _duplicates(environment["daemon_port"] for environment in serving)
        if repeated:
            raise self.fail(f"daemon port(s) {repeated} are used by more than one environment")
        main_namespace = self.environments[main]["network_namespace"]
        for environment in bound:
            if environment["network_namespace"] != main_namespace and environment["address"] is None:
                raise self.fail(
                    f"environment '{environment['id']}' is outside the main environment's network and has no address"
                )
        return main

    def warn_shared_memory(self, pairs: Set[Tuple[str, str]]) -> List[str]:
        """Warnings for connections between environments of one device that share no memory."""
        environment_of = {
            unit: environment for environment in self.environments.values() for unit in environment["compute_units"]
        }
        warnings: List[str] = []
        for first, second in sorted(pairs):
            a, b = environment_of.get(first), environment_of.get(second)
            if a is None or b is None or a is b or a["device"] != b["device"]:
                continue
            if a["shared_memory"] and b["shared_memory"]:
                continue
            warnings.append(
                f"E/E architecture '{self.architecture.name}': compute units '{first}' ({a['id']}) and '{second}' "
                f"({b['id']}) exchange topics on device '{a['device']}' without shared memory; disable the DDS "
                f"shared memory transport in these environments{self.source}"
            )
        return warnings


def resolve_ee_architecture(
    architecture: EeArchitectureConfig,
    system_config: SystemConfig,
    device_lookup: Optional[DeviceLookup] = None,
    structures: Optional[Dict[str, Dict[str, Any]]] = None,
    mode_configs: Optional[List[SystemConfig]] = None,
) -> Dict[str, Any]:
    """Check an E/E architecture against a system and return its export record.

    Every onboard compute unit is bound to exactly one declared environment,
    which provides what the unit requires, and no offboard unit is bound. With units in several environments, each has a
    distinct daemon port and one reachable from the main environment. Every
    peripheral of the system is bound to one device. Once the architecture
    declares connections, a path of them joins each peripheral to the devices
    of its component's units and each time sync member to its grandmaster.

    device_lookup returns the device entity of a name, for instances that are of one.
    structures holds the built system structure of each mode, whose cross-unit topics the analysis reads.
    mode_configs holds the system configuration of each mode; without it the modes are resolved from the system.
    """
    if mode_configs is None:
        mode_configs = mode_configurations(system_config)
    resolver = _Resolver(architecture, device_lookup)
    resolver.read_networks()
    resolver.read_devices()
    resolver.read_connections()
    resolver.bind(system_units(system_config, mode_configs), system_requirements(system_config), system_config.name)
    held: Dict[str, str] = {}
    for structure in (structures or {}).values():
        for path, child in _held_paths(structure.get("children") or []).items():
            if child.get("name"):
                held.setdefault(path, child["name"])
    peripherals = resolver.bind_peripherals(
        system_config.peripherals or [],
        component_units(system_config, mode_configs),
        system_config.name,
        lambda node: held.get(node) or node_component(mode_configs, node),
    )
    time_sync = resolver.time_sync()
    resolver.warn_time_sync(peripherals, time_sync)
    main = resolver.check_daemons()
    analysis = resolver.analyze(peripherals, structures or {})
    for peripheral in peripherals:
        for host in peripheral["hosts"]:
            host.pop("hops")
    for warning in resolver.warn_shared_memory(cross_unit_pairs(system_config, mode_configs)):
        logger.warning(warning)
    return {
        "name": architecture.name,
        "description": architecture.config.get("description", ""),
        "main_environment": main,
        "networks": architecture.networks or [],
        "devices": architecture.devices or [],
        "bindings": architecture.bindings or [],
        "environments": list(resolver.environments.values()),
        "wiring": {"devices": list(resolver.devices.values()), "connections": resolver.connections},
        "time_sync": time_sync,
        "peripherals": peripherals,
        "analysis": analysis,
    }
