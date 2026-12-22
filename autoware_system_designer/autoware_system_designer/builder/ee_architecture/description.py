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

"""Reading of the networks, devices and connections of the description into the resolver state."""

from __future__ import annotations

import ipaddress
from typing import Any, Dict, List, Optional, Tuple

from autoware_system_designer.builder.ee_architecture.base import (
    CARRIES_DAEMON,
    COMPUTE_KEYS,
    DEFAULT_INTERFACE_TYPE,
    FORWARDING_ROLES,
    MAX_VLAN,
    NETWORK_HOST,
    NETWORK_OWN,
    Node,
    duplicates,
    parse_bitrate,
)
from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.model.config import DEVICE_ROLES, DeviceConfig


class DescriptionReader:
    """Reads the networks, devices and connections of the description into the resolver state."""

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
        repeated = duplicates(network["name"] for network in networks)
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
        repeated = duplicates(entry["name"] for entry in entries)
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
        repeated = duplicates(attachment["network"] for attachment in attachments)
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
        if role not in DEVICE_ROLES:
            raise self.fail(f"{where} has unknown role '{role}' {list(DEVICE_ROLES)}")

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
        repeated = duplicates(device["name"] for device in devices)
        if repeated:
            raise self.fail(f"duplicate device(s) {repeated}")
        for device in devices:
            self._add_device(device["name"], device, device.get("device"), None, ())
        repeated = self._repeated_addresses()
        if repeated:
            raise self.fail(f"address(es) {repeated} are assigned more than once")

    def _repeated_addresses(self) -> List[str]:
        """Addresses assigned twice on one network; an environment's own address is unique over all networks."""
        repeated = [address for _, address in duplicates(self.addresses)]
        own = {address for network, address in self.addresses if network is None}
        repeated += [address for network, address in self.addresses if network is not None and address in own]
        return list(dict.fromkeys(repeated))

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
        repeated = duplicates(c["name"] for c in connections if isinstance(c, dict) and c.get("name"))
        if repeated:
            raise self.fail(f"duplicate connection(s) {repeated}")
        for connection in connections:
            self._add_connection(connection)

    @property
    def wired(self) -> bool:
        return bool(self.connections)
