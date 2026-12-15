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


"""Reader of an exported system structure: the versioned payload, its entity tree and its launched nodes.

Plain Python with no ROS import, shared by the launcher, the replay, the measurement and the studio.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Iterable, Mapping, Optional

from .export_tree import WORKSPACE_ROOT_ENV, resolve_structure_paths

logger = logging.getLogger(__name__)

# Version of the system structure this reader is written for.
SCHEMA_VERSION = "2.0"


class StructureVersionError(RuntimeError):
    """The system structure is of a version this reader does not read."""


def _version(text: Any) -> Optional[tuple[int, int]]:
    parts = str(text).split(".")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        return None
    return int(parts[0]), int(parts[1])


def check_schema_version(payload: Any, source: str = "system structure") -> None:
    """Accept a payload of the reader's major version; a newer minor version warns."""
    if not isinstance(payload, Mapping) or "data" not in payload:
        raise StructureVersionError(f"{source} is no system structure: it has no 'schema_version' and 'data'")
    found = _version(payload.get("schema_version"))
    supported = _version(SCHEMA_VERSION)
    if found is None or found[0] != supported[0]:
        raise StructureVersionError(
            f"{source} has schema version {payload.get('schema_version')!r}; this reader reads {SCHEMA_VERSION}. "
            "Rebuild the system with the autoware_system_designer of this runtime."
        )
    if found[1] > supported[1]:
        logger.warning(
            "%s has schema version %s, newer than the %s this reader reads",
            source,
            payload.get("schema_version"),
            SCHEMA_VERSION,
        )


def load_structure(json_path: str, *, expand_paths: bool = True) -> dict[str, Any]:
    """Payload of a system structure file, its version checked and its workspace paths expanded."""
    with open(json_path, encoding="utf-8") as handle:
        payload = json.load(handle)
    check_schema_version(payload, str(json_path))
    return resolve_structure_paths(payload, str(json_path)) if expand_paths else payload


def walk_entities(entity: Mapping[str, Any]) -> Iterable[Mapping[str, Any]]:
    """The entity and every entity below it, parents first."""
    yield entity
    for child in entity.get("children", []):
        yield from walk_entities(child)


def is_launched(entity: Mapping[str, Any]) -> bool:
    """Whether the entity is a node the system launches."""
    return entity.get("entity_type") == "node" and entity.get("launched") is True


def launched_nodes(data: Mapping[str, Any], ecu: Optional[str] = None) -> Iterable[Mapping[str, Any]]:
    """Launched nodes of the tree, of one compute unit when *ecu* is given."""
    for entity in walk_entities(data):
        if is_launched(entity) and (ecu is None or entity.get("compute_unit") == ecu):
            yield entity


__all__ = [
    "SCHEMA_VERSION",
    "WORKSPACE_ROOT_ENV",
    "StructureVersionError",
    "check_schema_version",
    "is_launched",
    "launched_nodes",
    "load_structure",
    "walk_entities",
]
