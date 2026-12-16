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

"""Time synchronization domains of the description and the peripherals outside them."""

from __future__ import annotations

from typing import Any, Dict, List, Set

from autoware_system_designer.builder.ee_architecture.base import Node, logger


class TimeSync:
    """Time synchronization domains of the description and the peripherals outside them."""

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
