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

"""Communication domain of a launch, taken from the compute units of the system structure."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, MutableMapping, Optional

from ...structure import launched_nodes


@dataclass(frozen=True)
class LaunchDomain:
    """Communication domain the launched units share: its name and the identifier the middleware knows it by."""

    name: Optional[str] = None
    id: Optional[int] = None


def unit_domains(structure: Mapping[str, Any]) -> dict[str, LaunchDomain]:
    """Communication domain of each compute unit that is in one, by unit name."""
    metadata = structure.get("metadata")
    units = metadata.get("compute_units") if isinstance(metadata, Mapping) else None
    declared = metadata.get("communication_domains") if isinstance(metadata, Mapping) else None
    ids = {domain.get("name"): domain.get("id") for domain in declared or [] if isinstance(domain, Mapping)}
    domains: dict[str, LaunchDomain] = {}
    for unit in units if isinstance(units, list) else []:
        if not isinstance(unit, Mapping) or not isinstance(unit.get("name"), str):
            continue
        name = unit.get("communication_domain")
        if not isinstance(name, str):
            continue
        domain_id = ids.get(name)
        valid = isinstance(domain_id, int) and not isinstance(domain_id, bool)
        domains[unit["name"]] = LaunchDomain(name, domain_id if valid else None)
    return domains


def launch_domain(structure: Mapping[str, Any], ecu: Optional[str]) -> LaunchDomain:
    """Communication domain the launched nodes run in; empty when their compute units are in none.

    One runtime process talks to its members in one domain, so the units it
    launches have to agree on theirs.
    """
    declared = unit_domains(structure)
    if not declared:
        return LaunchDomain()
    units = (
        {ecu}
        if ecu is not None
        else {node.get("compute_unit") or "" for node in launched_nodes(structure.get("data") or {})}
    )
    domains = {unit: declared.get(unit, LaunchDomain()) for unit in sorted(units)}
    if len(set(domains.values())) > 1:
        listing = ", ".join(f"{unit or '(no unit)'}={domain.name or 'none'}" for unit, domain in domains.items())
        raise RuntimeError(
            f"the compute units to launch are in different communication domains ({listing}); "
            "launch them one at a time with --compute-unit"
        )
    return next(iter(domains.values()), LaunchDomain())


def apply_domain_id(domain: LaunchDomain, environment: MutableMapping[str, str], variable: str) -> Optional[str]:
    """Sets the domain identifier as *variable* of *environment*; returns the value it replaced when that differs."""
    if domain.id is None or not variable:
        return None
    previous = environment.get(variable)
    environment[variable] = str(domain.id)
    return previous if previous not in (None, "", str(domain.id)) else None
