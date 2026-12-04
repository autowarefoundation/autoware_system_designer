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

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, Iterator, List, Tuple

from autoware_system_designer.builder.export.instance_to_json import collect_system_structure
from autoware_system_designer.common.path_utils import contract_workspace_paths, expand_workspace_paths, export_path
from autoware_system_designer.common.source_location import SourceLocation, format_source
from autoware_system_designer.model.export_schema import (
    InstanceData,
    SystemStructureMetadata,
    SystemStructurePayload,
)

logger = logging.getLogger(__name__)


def build_system_structure(instance, system_name: str, mode: str) -> SystemStructurePayload:
    """Build a schema-versioned system structure payload from an Instance.

    Delegates to the authoritative serializer in instance_serializer module.
    """
    return collect_system_structure(instance, system_name, mode)


def build_system_structure_snapshot(
    instance, system_name: str, mode: str, step: str, error: Exception | None = None
) -> SystemStructurePayload:
    """Build a system structure payload with step/error metadata for snapshots."""

    payload = build_system_structure(instance, system_name, mode)
    metadata: SystemStructureMetadata = payload.setdefault("metadata", {})
    metadata["step"] = step
    if error:
        metadata["error"] = {
            "message": str(error),
            "type": error.__class__.__name__,
        }
    return payload


def save_system_structure_snapshot(
    output_path: str,
    instance,
    system_name: str,
    mode: str,
    step: str,
    error: Exception | None = None,
    workspace_root: str | None = None,
) -> SystemStructurePayload:
    """Build and save a system structure snapshot payload to JSON."""

    payload = build_system_structure_snapshot(instance, system_name, mode, step, error)
    save_system_structure(output_path, payload, workspace_root=workspace_root)
    return payload


def save_system_structure(output_path: str, payload: SystemStructurePayload, workspace_root: str | None = None) -> None:
    """Save system structure payload to JSON; workspace paths are stored tokenized."""

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    try:
        with open(output_path, "w") as f:
            json.dump(contract_workspace_paths(payload, workspace_root), f, indent=2, ensure_ascii=True)
        logger.info(f"Saved system structure JSON: {output_path}")
    except Exception as e:
        src = SourceLocation(file_path=Path(output_path))
        logger.error(f"Failed to save system structure JSON: {output_path}: {e}{format_source(src)}")
        raise


def load_system_structure(input_path: str, workspace_root: str | None = None) -> SystemStructurePayload:
    """Load system structure payload from JSON; tokenized workspace paths are expanded."""

    try:
        with open(input_path, "r") as f:
            return expand_workspace_paths(json.load(f), workspace_root)
    except Exception as e:
        src = SourceLocation(file_path=Path(input_path))
        logger.error(f"Failed to load system structure JSON: {input_path}: {e}{format_source(src)}")
        raise


def extract_system_structure_data(
    payload: Dict[str, Any],
) -> Tuple[InstanceData, SystemStructureMetadata]:
    """Return (data, metadata) from payload or raw data if unversioned."""

    if isinstance(payload, dict) and "schema_version" in payload and "data" in payload:
        return payload.get("data", {}), payload.get("metadata", {})
    return payload, {}


def iter_mode_payloads(
    mode_keys: List[str],
    system_structure_dir: str,
    workspace_root: str | None = None,
) -> Iterator[Tuple[str, InstanceData, SystemStructureMetadata]]:
    """Yield (mode_key, data, metadata) for each mode."""

    for mode_key in mode_keys:
        structure_path = export_path(system_structure_dir, f"{mode_key}.json")
        payload = load_system_structure(structure_path, workspace_root=workspace_root)
        data, metadata = extract_system_structure_data(payload)
        yield mode_key, data, metadata


def iter_mode_data(
    mode_keys: List[str],
    system_structure_dir: str,
    workspace_root: str | None = None,
) -> Iterator[Tuple[str, InstanceData]]:
    """Yield (mode_key, extracted_data) for each mode."""

    for mode_key, data, _ in iter_mode_payloads(mode_keys, system_structure_dir, workspace_root=workspace_root):
        yield mode_key, data


def launch_target_compute_units(metadata: SystemStructureMetadata) -> List[str] | None:
    """Names of the declared ``onboard`` units, the ones that get launchers.

    None when the export declares no units, so callers fall back to the units
    the components reference.
    """

    units = metadata.get("compute_units") if isinstance(metadata, dict) else None
    if not isinstance(units, list) or not units:
        return None
    return [
        unit["name"]
        for unit in units
        if isinstance(unit, dict) and unit.get("name") and unit.get("kind", "onboard") == "onboard"
    ]


def compute_unit_domain_ids(metadata: SystemStructureMetadata) -> Dict[str, int]:
    """Identifier of the communication domain of each declared unit that has one, by unit name."""

    units = metadata.get("compute_units") if isinstance(metadata, dict) else None
    return {
        unit["name"]: unit["domain_id"]
        for unit in (units if isinstance(units, list) else [])
        if isinstance(unit, dict) and unit.get("name") and isinstance(unit.get("domain_id"), int)
    }


def launcher_compute_units(data: InstanceData, metadata: SystemStructureMetadata) -> List[str]:
    """Units a mode gets launchers for: the declared ``onboard`` units, else the units its components reference."""

    declared = launch_target_compute_units(metadata)
    if declared is not None:
        return declared
    return sorted({child.get("compute_unit") for child in data.get("children", []) if child.get("compute_unit")})
