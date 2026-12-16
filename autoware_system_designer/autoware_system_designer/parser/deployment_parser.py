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

import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Tuple

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.path_utils import canonical_path
from autoware_system_designer.parser.data_validator import entity_name_decode, split_package_qualifier
from autoware_system_designer.parser.yaml_parser import yaml_parser

logger = logging.getLogger(__name__)


_TABLE_KEYS = ("autoware_system_design_format", "base", "ee_architectures", "deploy_list")
_DEPLOY_KEYS = ("name", "arguments", "ee_architecture")


def normalize_system_name(system_ref: str) -> str:
    """System name of a target; a package-qualified entity reference keeps its qualifier."""
    package, bare_ref = split_package_qualifier(system_ref)
    if package is None or bare_ref.endswith(".yaml"):
        package, bare_ref = None, os.path.basename(system_ref)
    if bare_ref.endswith(".yaml"):
        bare_ref = bare_ref[:-5]
    if "." in bare_ref:
        bare_ref, _ = entity_name_decode(bare_ref)
    return f"{package}/{bare_ref}" if package else bare_ref


def resolve_deployments_path(input_path: str) -> str:
    candidate = Path(input_path)
    if candidate.suffix != ".yaml":
        candidate = Path(f"{input_path}.yaml")

    if candidate.exists() and candidate.is_file():
        return canonical_path(str(candidate))

    raise ValidationError(
        f"Deployments table file not found: {candidate}. "
        f"Pass an existing '*.deployments.yaml' path to the build target."
    )


def parse_deployments_list(deployments_path: str) -> Tuple[str, List[Dict[str, Any]], List[str]]:
    config_yaml = yaml_parser.load_config(deployments_path)
    if not isinstance(config_yaml, dict):
        raise ValidationError(f"Invalid deployments table format: {deployments_path}")

    unknown = sorted(set(config_yaml) - set(_TABLE_KEYS))
    if unknown:
        raise ValidationError(
            f"Unknown key(s) {unknown} in deployments table; supported: {list(_TABLE_KEYS)}: {deployments_path}"
        )

    base = config_yaml.get("base")
    if not isinstance(base, str) or not base:
        raise ValidationError(f"Deployments table must define non-empty 'base' (string): {deployments_path}")

    raw_deploy_list = config_yaml.get("deploy_list", [])
    if not isinstance(raw_deploy_list, list):
        raise ValidationError(f"'deploy_list' must be a list in deployments table: {deployments_path}")

    deploy_list: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw_deploy_list):
        if not isinstance(item, dict):
            raise ValidationError(f"deploy_list[{idx}] must be an object in deployments table: {deployments_path}")
        name = item.get("name")
        if not isinstance(name, str) or not name:
            raise ValidationError(
                f"deploy_list[{idx}] requires non-empty 'name' in deployments table: {deployments_path}"
            )
        unknown = sorted(set(item) - set(_DEPLOY_KEYS))
        if unknown:
            raise ValidationError(
                f"Unknown key(s) {unknown} in deploy_list[{idx}]; supported: {list(_DEPLOY_KEYS)}: {deployments_path}"
            )
        arguments = item.get("arguments", [])
        if arguments is None:
            arguments = []
        if not isinstance(arguments, list):
            raise ValidationError(
                f"deploy_list[{idx}].arguments must be a list in deployments table: {deployments_path}"
            )
        entry = {"name": name, "arguments": arguments}
        ee_architecture = item.get("ee_architecture")
        if ee_architecture is not None:
            if isinstance(ee_architecture, str) and ee_architecture:
                entry["ee_architecture"] = ee_architecture
            else:
                logger.warning(
                    f"Ignoring deploy_list[{idx}].ee_architecture, which is no entity name, in deployments table: "
                    f"{deployments_path}"
                )
        deploy_list.append(entry)

    ee_architectures = config_yaml.get("ee_architectures") or []
    if not isinstance(ee_architectures, list):
        ee_architectures = [ee_architectures]
    named = [name for name in ee_architectures if isinstance(name, str) and name]
    if len(named) != len(ee_architectures):
        logger.warning(
            f"Ignoring 'ee_architectures' entries that are no entity names in deployments table: {deployments_path}"
        )
    ee_architectures = named

    return base, deploy_list, ee_architectures
