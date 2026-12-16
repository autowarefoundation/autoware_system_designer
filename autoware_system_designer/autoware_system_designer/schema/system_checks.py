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

"""Cross-field rules of the compute units, communication domains and domain bridges of a system.

The rules read the declarations as YAML data, so one implementation serves a design file as written and a
resolved system: every function returns the issues it finds, each with the path of the value in the system.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

from autoware_system_designer.schema.issue import SchemaIssue

KIND_ONBOARD = "onboard"


def _entries(value: Any) -> List[Tuple[int, Dict[str, Any]]]:
    """Mapping entries of a declared list with their index; anything else is left to the schema."""
    return (
        [(idx, entry) for idx, entry in enumerate(value) if isinstance(entry, dict)] if isinstance(value, list) else []
    )


def _names(value: Any) -> List[Any]:
    return [entry.get("name") for _, entry in _entries(value)]


def _duplicate_names(value: Any, what: str, base_path: str) -> List[SchemaIssue]:
    issues: List[SchemaIssue] = []
    seen: List[Any] = []
    for idx, entry in _entries(value):
        name = entry.get("name")
        if name in seen:
            issues.append(SchemaIssue(message=f"Duplicate {what} '{name}'", yaml_path=f"{base_path}/{idx}/name"))
        seen.append(name)
    return issues


def compute_unit_issues(compute_units: Any, component_sections: Iterable[Tuple[str, Any]]) -> List[SchemaIssue]:
    """Declared compute units are unique and every component binds to one.

    *component_sections* holds each component list to check with its path. A system declaring no unit has none
    to bind to and is not checked.
    """
    declared = _names(compute_units)
    if not declared:
        return []
    issues = _duplicate_names(compute_units, "compute unit", "/compute_units")
    for base_path, components in component_sections:
        for idx, component in _entries(components):
            unit = component.get("compute_unit")
            if unit in declared:
                continue
            name = component.get("name")
            if unit is None:
                message = f"Component '{name}' has no compute_unit; declared compute units: {declared}"
            else:
                message = (
                    f"Component '{name}' references undeclared compute unit '{unit}'; "
                    f"declared compute units: {declared}"
                )
            issues.append(SchemaIssue(message=message, yaml_path=f"{base_path}/{idx}/compute_unit"))
    return issues


def communication_domain_issues(communication_domains: Any, compute_units: Any) -> List[SchemaIssue]:
    """Declared domains are unique in name, identifier and prefix, and each unit's domain is a declared one."""
    issues = _duplicate_names(communication_domains, "communication domain", "/communication_domains")
    names = _names(communication_domains)
    for key, what, quote in (("id", "identifier", ""), ("prefix", "prefix", "'")):
        owners: Dict[Any, Any] = {}
        for idx, domain in _entries(communication_domains):
            value = domain.get(key)
            if value is None or value == "":
                continue
            other = owners.setdefault(value, domain.get("name"))
            if other != domain.get("name"):
                issues.append(
                    SchemaIssue(
                        message=(
                            f"Communication domains '{other}' and '{domain.get('name')}' share the {what} "
                            f"{quote}{value}{quote}"
                        ),
                        yaml_path=f"/communication_domains/{idx}/{key}",
                    )
                )
    for idx, unit in _entries(compute_units):
        domain = unit.get("communication_domain")
        if domain is not None and domain not in names:
            issues.append(
                SchemaIssue(
                    message=(
                        f"Compute unit '{unit.get('name')}' references undeclared communication domain '{domain}'; "
                        f"declared communication domains: {names}"
                    ),
                    yaml_path=f"/compute_units/{idx}/communication_domain",
                )
            )
    return issues


def _bridge_domain_issue(
    bridge: Dict[str, Any], domains: Dict[Any, Dict[str, Any]], joined: Dict[frozenset, Any]
) -> Optional[str]:
    """First defect in the domains a bridge joins."""
    joins = bridge.get("domains")
    if not isinstance(joins, list):
        return None
    if len(joins) != 2 or joins[0] == joins[1]:
        return f"joins {joins}; a bridge joins two different communication domains"
    undeclared = [domain for domain in joins if domain not in domains]
    if undeclared:
        return (
            f"references undeclared communication domain(s) {undeclared}; "
            f"declared communication domains: {list(domains)}"
        )
    other = joined.setdefault(frozenset(joins), bridge.get("name"))
    if other != bridge.get("name"):
        return f"joins {joins}, which domain bridge '{other}' joins already"
    without_id = [domain for domain in joins if domains[domain].get("id") is None]
    if without_id:
        return f"joins {without_id}, declared without an identifier; a bridged communication domain needs an 'id'"
    without_prefix = [domain for domain in joins if not domains[domain].get("prefix")]
    if without_prefix:
        return (
            f"joins {without_prefix}, declared without a prefix; "
            "a bridged communication domain needs a 'prefix' for its names in the other domain"
        )
    return None


def _bridge_unit_issue(bridge: Dict[str, Any], units: Dict[Any, Dict[str, Any]]) -> Optional[str]:
    """Defect in the compute unit a bridge runs on."""
    name = bridge.get("compute_unit")
    if name is None:
        return None
    unit = units.get(name)
    if unit is None:
        return f"references undeclared compute unit '{name}'; declared compute units: {list(units)}"
    kind = unit.get("kind", KIND_ONBOARD)
    if kind != KIND_ONBOARD:
        return f"runs on the {kind} compute unit '{name}', which gets no launcher"
    return None


def _bridge_rename_issue(bridge: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """First contradicting rename of a bridge, with its field."""
    joins = bridge.get("domains") if isinstance(bridge.get("domains"), list) else []
    shared = bridge.get("shared_names") if isinstance(bridge.get("shared_names"), list) else []
    seen = set()
    for idx, rename in _entries(bridge.get("renames")):
        origin, name = rename.get("from", ""), rename.get("name", "")
        field = f"renames/{idx}"
        if origin not in joins:
            return f"renames '{name}' from '{origin}', which it does not join", field
        if (origin, name) in seen:
            return f"renames '{name}' from '{origin}' twice", field
        seen.add((origin, name))
        if name in shared:
            return f"renames '{name}', which it also shares under one name", field
    return None


def domain_bridge_issues(
    domain_bridges: Any,
    communication_domains: Any,
    compute_units: Any,
    bridge_types: Optional[Iterable[str]] = None,
) -> List[SchemaIssue]:
    """Each declared bridge is unique, runs on a declared onboard unit and joins two declared domains alone.

    Both domains carry an identifier, by which the bridge process enters them, and a prefix. With *bridge_types*
    the type of each bridge is one of them.
    """
    issues = _duplicate_names(domain_bridges, "domain bridge", "/domain_bridges")
    domains = {domain.get("name"): domain for _, domain in _entries(communication_domains)}
    units = {unit.get("name"): unit for _, unit in _entries(compute_units)}
    types = None if bridge_types is None else sorted(bridge_types)
    joined: Dict[frozenset, Any] = {}
    for idx, bridge in _entries(domain_bridges):
        found: List[Tuple[str, str]] = []
        if types is not None and bridge.get("type") not in types:
            found.append((f"uses unsupported type '{bridge.get('type')}'. Supported types: {', '.join(types)}", "type"))
        domain_issue = _bridge_domain_issue(bridge, domains, joined)
        if domain_issue:
            found.append((domain_issue, "domains"))
        unit_issue = _bridge_unit_issue(bridge, units)
        if unit_issue:
            found.append((unit_issue, "compute_unit"))
        rename_issue = _bridge_rename_issue(bridge)
        if rename_issue and not domain_issue:
            found.append(rename_issue)
        issues.extend(
            SchemaIssue(
                message=f"Domain bridge '{bridge.get('name')}' {message}", yaml_path=f"/domain_bridges/{idx}/{field}"
            )
            for message, field in found
        )
    return issues
