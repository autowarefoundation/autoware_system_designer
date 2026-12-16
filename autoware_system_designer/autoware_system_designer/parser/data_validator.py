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

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.model.config import ConfigType
from autoware_system_designer.schema.yaml_schema import get_semantic_checks, validate_against_schema

# Package-qualified entity reference: '<package>/<Name>.<type>'.
_PACKAGE_QUALIFIED_REF = re.compile(r"^([a-z][a-z0-9_]*)/([^/]+)$")


def split_package_qualifier(entity_ref: str) -> Tuple[Optional[str], str]:
    """Split an entity reference into its package qualifier (None when bare) and the bare reference."""
    match = _PACKAGE_QUALIFIED_REF.match(entity_ref) if isinstance(entity_ref, str) else None
    if match is None:
        return None, entity_ref
    return match.group(1), match.group(2)


def entity_name_decode(entity_name: str) -> Tuple[str, str]:
    """Decode entity name into name and type components."""
    # example: 'my_node.module' -> ('my_node', 'module')

    if not entity_name or not isinstance(entity_name, str):
        raise ValidationError(f"Config name must be a non-empty string, got: {entity_name}")

    if "." not in entity_name:
        raise ValidationError(f"Invalid entity name format: '{entity_name}'. Expected format: 'name.type'")

    parts = entity_name.split(".")
    if len(parts) != 2:
        raise ValidationError(f"Invalid entity name format: '{entity_name}'. Expected exactly one dot separator")

    name, entity_type = parts

    if not name.strip():
        raise ValidationError(f"Config name cannot be empty in: '{entity_name}'")

    if not entity_type.strip():
        raise ValidationError(f"Config type cannot be empty in: '{entity_name}'")

    if entity_type not in ConfigType.get_all_types():
        raise ValidationError(f"Invalid entity type: '{entity_type}'. Valid types: {ConfigType.get_all_types()}")

    return name.strip(), entity_type.strip()


def _format_schema_issues(issues) -> str:
    return "\n".join(
        f"  - {i.message}" + (f" (yaml_path={i.yaml_path})" if getattr(i, "yaml_path", None) else "") for i in issues
    )


def validate_entity(config: Dict[str, Any], entity_type: str, expected_type: str, file_path: str) -> None:
    """Check an entity configuration against the schema and the semantic rules of its type."""
    if not config:
        raise ValidationError(f"Empty configuration file: {file_path}")
    if "name" not in config:
        raise ValidationError(f"Field 'name' is required in entity configuration. File: {file_path}")
    if entity_type not in ConfigType.get_all_types():
        raise ValidationError(f"Unknown entity type: {entity_type}")
    if entity_type != expected_type:
        raise ValidationError(f"Invalid entity type '{entity_type}'. Expected '{expected_type}'. File: {file_path}")

    format_version = config.get("autoware_system_design_format")
    issues = validate_against_schema(config, entity_type=entity_type, format_version=format_version)
    for check in get_semantic_checks(entity_type):
        try:
            issues.extend(check(config))
        except Exception as exc:
            raise ValidationError(f"Semantic check error: {str(exc)}")

    if issues:
        raise ValidationError(f"Schema validation failed for {file_path}:\n{_format_schema_issues(issues)}")
