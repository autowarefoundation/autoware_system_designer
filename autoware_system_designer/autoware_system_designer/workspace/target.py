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

"""Target of a build: what the build input designates."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.model.config import SystemConfig
from autoware_system_designer.parser.data_validator import split_package_qualifier
from autoware_system_designer.parser.deployment_parser import (
    normalize_system_name,
    parse_deployments_list,
    resolve_deployments_path,
)
from autoware_system_designer.registry.config_registry import ConfigRegistry
from autoware_system_designer.subsystem.reader import SubsystemConfig, is_subsystem_file, parse_subsystem
from autoware_system_designer.subsystem.system import subsystem_system_config


@dataclass
class BuildTarget:
    """What a build input designates: a system, with the deploys of its table or the subsystem it is built from."""

    system_name: str
    deploy_list: List[Dict[str, Any]] = field(default_factory=list)
    # E/E architecture entities a deployments table declares the system for.
    ee_architectures: List[str] = field(default_factory=list)
    # Deployments table or subsystem file; None for a system-only target.
    file_path: Optional[str] = None
    subsystem: Optional[SubsystemConfig] = None


def parse_build_target(input_path: str) -> BuildTarget:
    """Read a build input: a deployments table ('*.deployments[.yaml]'), a subsystem file or a system reference."""
    if is_subsystem_file(input_path):
        subsystem = parse_subsystem(input_path)
        return BuildTarget(system_name=subsystem.name, file_path=subsystem.file_path.as_posix(), subsystem=subsystem)
    if input_path.endswith(".deployments") or input_path.endswith(".deployments.yaml"):
        table_path = resolve_deployments_path(input_path)
        base_name, deploy_list, ee_architectures = parse_deployments_list(table_path)
        return BuildTarget(
            system_name=normalize_system_name(base_name),
            deploy_list=deploy_list,
            ee_architectures=ee_architectures,
            file_path=table_path,
        )
    return BuildTarget(system_name=normalize_system_name(input_path))


def target_system_config(target: BuildTarget, config_registry: ConfigRegistry) -> SystemConfig:
    """System a target builds: the named system, or the system of the one instance of a subsystem."""
    if target.subsystem is not None:
        return subsystem_system_config(target.subsystem, config_registry)
    if target.file_path is not None:
        _check_table_package(target, config_registry)
    return config_registry.get_system(target.system_name)


def _check_table_package(target: BuildTarget, config_registry: ConfigRegistry) -> None:
    """A deployments table deploys a system its own package declares."""
    package = config_registry.deployment_package_name
    group = config_registry.system_group(target.system_name)
    if package is None or group is None:
        # The lookup of the target raises the canonical not-found error.
        return
    qualifier, _ = split_package_qualifier(target.system_name)
    if qualifier in (None, package) and any(candidate.package == package for candidate in group.candidates):
        return
    declaring = sorted({candidate.package for candidate in group.candidates if candidate.package})
    raise ValidationError(
        f"Deployments table {target.file_path} deploys system '{target.system_name}', which its package "
        f"'{package}' does not declare (declared by {declaring}); a deployments table deploys a system of its own "
        "package"
    )
