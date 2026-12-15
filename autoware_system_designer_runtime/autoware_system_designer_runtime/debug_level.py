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

"""Launch of a system structure at a lower debug level than the one it was built at.

Levels rank off < local < full. Below the built level, the `${debug}` parameters take their value of
the launch level; at "local" and "off" the domain bridges drop the topics and services that carry debug
connections only; at "off" debug nodes, and node containers holding debug nodes only, are not launched.
Plain Python with no ROS import, shared by the launcher and the studio.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import yaml

logger = logging.getLogger(__name__)

DEBUG_LEVELS = ("off", "local", "full")
DOMAIN_BRIDGE_DIR = "domain_bridge"


def built_debug_level(data: Dict[str, Any]) -> str:
    """Debug level a system structure was built at; full for a structure that predates the field."""
    return (data.get("metadata") or {}).get("debug_level") or "full"


def launch_debug_levels(data: Dict[str, Any]) -> List[str]:
    """Debug levels a structure can launch at: its built level and the ones below."""
    return list(DEBUG_LEVELS[: DEBUG_LEVELS.index(built_debug_level(data)) + 1])


def apply_debug_level(data: Dict[str, Any], level: str, json_path: str, out_dir: Path) -> None:
    """Lower a loaded system structure, in place, to *level*; filtered bridge configs go to *out_dir*."""
    allowed = launch_debug_levels(data)
    if level not in allowed:
        raise ValueError(
            f"debug level '{level}' is above '{built_debug_level(data)}', the level the system structure was "
            f"built at; one of {allowed} is expected"
        )
    if level == built_debug_level(data):
        return
    nodes = list(_nodes(data["data"]))
    for node in nodes:
        for parameter in node.get("parameters") or []:
            switch = parameter.get("debug_switch")
            if switch and level in switch:
                parameter["value"] = switch[level]
    if level == "off":
        _drop_debug_nodes(nodes)
    if level != "full":
        _drop_debug_bridging(data, nodes, Path(json_path), out_dir)
    data["metadata"]["debug_level"] = level
    logger.info("debug level %s (built at %s)", level, allowed[-1])


def _nodes(entity: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    if entity.get("entity_type") == "node":
        yield entity
    for child in entity.get("children", []):
        yield from _nodes(child)


def _drop_debug_nodes(nodes: List[Dict[str, Any]]) -> None:
    members: Dict[str, List[Dict[str, Any]]] = {}
    for node in nodes:
        target = (node.get("launcher") or {}).get("container_target")
        if target:
            members.setdefault(target, []).append(node)
    for node in nodes:
        launcher = node.get("launcher")
        if not launcher:
            continue
        held = members.get(node.get("path", ""), [])
        if node.get("debug") or (
            launcher.get("launch_state") == "node_container" and held and all(m.get("debug") for m in held)
        ):
            del node["launcher"]
            node["launched"] = False


def _drop_debug_bridging(data: Dict[str, Any], nodes: List[Dict[str, Any]], json_path: Path, out_dir: Path) -> None:
    by_path = {node.get("path"): node for node in nodes}
    for record in (data.get("metadata") or {}).get("domain_bridges") or []:
        topics = {entry["topic"] for entry in record.get("topics", []) if entry.get("debug")}
        services = {entry["service"] for entry in record.get("services", []) if entry.get("debug")}
        if not topics and not services:
            continue
        record["topics"] = [entry for entry in record.get("topics", []) if not entry.get("debug")]
        record["services"] = [entry for entry in record.get("services", []) if not entry.get("debug")]
        node = by_path.get(record.get("node"))
        launcher: Optional[Dict[str, Any]] = node.get("launcher") if node else None
        if not launcher:
            continue
        source = json_path.parent.parent / DOMAIN_BRIDGE_DIR / json_path.stem / record["config_file"]
        config = yaml.safe_load(source.read_text())
        for name in topics:
            (config.get("topics") or {}).pop(name, None)
        for name in services:
            (config.get("services") or {}).pop(name, None)
        if "services" in config and not config["services"]:
            del config["services"]
        target = out_dir / DOMAIN_BRIDGE_DIR / record["config_file"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(yaml.safe_dump(config, sort_keys=False))
        launcher["args"] = str(target)
        logger.info(
            "domain bridge %s: %d debug topic(s) and %d service(s) not carried",
            record["name"],
            len(topics),
            len(services),
        )
