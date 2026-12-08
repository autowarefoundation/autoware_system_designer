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

"""JSON Schema loader for autoware_system_design_format validation."""

import copy
import json
from pathlib import Path
from typing import Any, Dict

from autoware_system_designer.schema.format_version import FormatVersionError, parse_format_version

# Schema cache to avoid reloading files
_SCHEMA_CACHE: Dict[str, dict] = {}

# Key of a schema file that is a patch over an earlier version of the same entity type.
BASE_KEY = "$base"

# Experimental entity types (E/E architecture) whose format is still open; only the root has to be a mapping.
UNCHECKED_ENTITY_TYPES = ("ee_architecture", "device")
_UNCHECKED_SCHEMA = {"type": "object"}


def get_schema_path(entity_type: str, version: str) -> Path:
    """Get the path to a JSON Schema file for the given entity type and version.

    Args:
        entity_type: Entity type (node, module, system, parameter_set)
        version: Format version string (e.g., "0.2.0")

    Returns:
        Path to the schema file
    """
    # Get the directory containing this module
    schema_dir = Path(__file__).parent
    return schema_dir / version / f"{entity_type}.json"


def resolve_schema_version(entity_type: str, version: str) -> str:
    """Resolve the schema version, using the largest available schema within the same major version.

    Version resolution rules:
    - Major version must match exactly
    - If exact version exists, use it
    - Otherwise, use the largest available minor version within the same major version
      (supports both newer configs checking against older schemas, and older configs
      checking against newer schemas for backward compatibility)

    Args:
        entity_type: Entity type (node, module, system, parameter_set)
        version: Format version string (e.g., "0.2.0")

    Returns:
        Resolved version string that exists, or the original version if none found
    """
    try:
        parsed_version = parse_format_version(version)
    except Exception:
        # If version parsing fails, return original
        return version

    # Try the exact version first
    schema_path = get_schema_path(entity_type, version)
    if schema_path.exists():
        return version

    # Find all available schema files for this entity type and major version
    schema_dir = Path(__file__).parent
    available_versions = []

    # Look for all version directories
    for version_dir in schema_dir.iterdir():
        if not version_dir.is_dir():
            continue

        try:
            dir_version = parse_format_version(version_dir.name)
            # Only consider versions with matching major version
            if dir_version.major == parsed_version.major:
                # Check if the entity schema exists in this version
                if (version_dir / f"{entity_type}.json").exists():
                    available_versions.append(dir_version)
        except Exception:
            # Skip directories that don't match the version pattern
            continue

    if not available_versions:
        # No schemas found for this major version, return original (will cause error)
        return version

    # Prefer same minor version
    same_minor_versions = [v for v in available_versions if v.minor == parsed_version.minor]
    if same_minor_versions:
        # Use largest patch within same minor
        best_version = max(same_minor_versions, key=lambda v: v.patch)
        return str(best_version)

    # If no same minor version, look for larger minor versions (closest larger)
    larger_minor_versions = [v for v in available_versions if v.minor > parsed_version.minor]
    if larger_minor_versions:
        # Find the smallest minor version among the larger ones
        min_larger_minor = min(v.minor for v in larger_minor_versions)
        # Get all versions with that minor
        closest_minor_versions = [v for v in larger_minor_versions if v.minor == min_larger_minor]
        # Use largest patch within that minor
        best_version = max(closest_minor_versions, key=lambda v: v.patch)
        return str(best_version)

    # Fallback: Use the largest available version (highest minor, then highest patch)
    largest_version = max(available_versions, key=lambda v: (v.minor, v.patch))
    return str(largest_version)


def load_schema(entity_type: str, version: str) -> dict:
    """Load the JSON Schema for the given entity type and version.

    A schema file is either a complete schema or a patch over an earlier version of the same
    entity type: an object with ``"$base": "<version>"`` whose other keys are a JSON Merge Patch
    (RFC 7386) applied to the base schema. Objects merge key by key, any other value replaces the
    base value, and ``null`` removes the key.

    Args:
        entity_type: Entity type (node, module, system, parameter_set)
        version: Format version string (e.g., "0.2.0")

    Returns:
        Schema dictionary

    Raises:
        FileNotFoundError: If the schema file doesn't exist
        json.JSONDecodeError: If the schema file is invalid JSON
        ValueError: If a patch names a base that is missing or not earlier than the patch
    """
    if entity_type in UNCHECKED_ENTITY_TYPES:
        return _UNCHECKED_SCHEMA

    # Resolve version (may fall back to earlier minor version)
    resolved_version = resolve_schema_version(entity_type, version)
    schema_path = get_schema_path(entity_type, resolved_version)
    if not schema_path.exists():
        raise FileNotFoundError(
            f"Schema file not found for {entity_type} version {version} "
            f"(resolved to {resolved_version}): {schema_path}"
        )
    return _composed_schema(entity_type, resolved_version)


def _composed_schema(entity_type: str, version: str) -> dict:
    """Complete schema of the file at exactly *version*, with its base chain applied."""
    cache_key = f"{entity_type}-v{version}"
    if cache_key in _SCHEMA_CACHE:
        return _SCHEMA_CACHE[cache_key]

    schema_path = get_schema_path(entity_type, version)
    raw = _read_schema_file(schema_path)
    base_version = raw.pop(BASE_KEY, None)
    if base_version is None:
        schema = raw
    else:
        try:
            is_earlier = isinstance(base_version, str) and _version_key(base_version) < _version_key(version)
        except FormatVersionError:
            is_earlier = False
        if not is_earlier:
            raise ValueError(f"{schema_path}: '{BASE_KEY}' must name an earlier version, got {base_version!r}")
        if not get_schema_path(entity_type, base_version).exists():
            raise ValueError(f"{schema_path}: base schema {entity_type} {base_version} does not exist")
        schema = merge_patch(_composed_schema(entity_type, base_version), raw)

    _SCHEMA_CACHE[cache_key] = schema
    return schema


def _version_key(version: str) -> tuple:
    parsed = parse_format_version(version)
    return (parsed.major, parsed.minor, parsed.patch)


def _read_schema_file(schema_path: Path) -> dict:
    try:
        with open(schema_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        raise json.JSONDecodeError(
            f"Invalid JSON in schema file {schema_path}: {e.msg}",
            e.doc,
            e.pos,
        ) from e


def merge_patch(target: Any, patch: Any) -> Any:
    """JSON Merge Patch (RFC 7386) of *patch* onto *target*; neither argument is modified."""
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    result = copy.deepcopy(target) if isinstance(target, dict) else {}
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = merge_patch(result.get(key), value)
    return result


def clear_cache() -> None:
    """Clear the schema cache. Useful for testing."""
    global _SCHEMA_CACHE
    _SCHEMA_CACHE.clear()
