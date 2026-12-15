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

"""Binding of the compute units and peripherals of a system to the environments and devices of the description."""

from __future__ import annotations

import ipaddress
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from autoware_system_designer.builder.ee_architecture.base import KIND_ONBOARD, NETWORK_OWN, duplicates, logger
from autoware_system_designer.builder.ee_architecture.peripherals import peripheral_argument, peripheral_nodes


class SystemBinding:
    """Binds the compute units and peripherals of a system to the environments and devices of the description."""

    def bind(self, units: Dict[str, str], requirements: Dict[str, List[str]], system_name: str) -> None:
        for binding in self.architecture.bindings or []:
            if not isinstance(binding, dict) or ("compute_unit" in binding) == ("peripheral" in binding):
                raise self.fail(f"binding {binding!r} binds neither or both of a 'compute_unit' and a 'peripheral'")
        bindings = [b for b in self.architecture.bindings or [] if "compute_unit" in b]
        repeated = duplicates(binding["compute_unit"] for binding in bindings)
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
        repeated = duplicates(binding["peripheral"] for binding in bindings)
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
            for path in duplicates(nodes):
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
        repeated = duplicates(environment["daemon_port"] for environment in serving)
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
