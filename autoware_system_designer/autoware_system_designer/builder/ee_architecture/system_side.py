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

"""What an E/E architecture reads of the system design: compute units, components and their connections."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from autoware_system_designer.builder.ee_architecture.base import KIND_ONBOARD
from autoware_system_designer.builder.modes import mode_configurations
from autoware_system_designer.model.config import SystemConfig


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


def is_under(path: str, prefix: str) -> bool:
    return prefix == "/" or path == prefix or path.startswith(prefix.rstrip("/") + "/")


def node_component(mode_configs: List[SystemConfig], node: str) -> Optional[str]:
    """Top-level component the node path lies in, over the given modes of a system; the deepest one."""
    found: Dict[str, str] = {}
    for mode_config in mode_configs:
        for component in mode_config.components or []:
            if isinstance(component, dict) and component.get("name"):
                path = _component_path(component)
                if is_under(node, path):
                    found.setdefault(component["name"], path)
    return max(found, key=lambda name: len(found[name])) if found else None
