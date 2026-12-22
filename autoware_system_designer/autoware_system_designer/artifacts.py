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

"""Artifacts of one built deployment and their manifest.

The manifest (``deployment.json``) makes a finished export self-describing, so the artifacts
load without a build.

The manifest holds what spans the modes of a deployment: its target, modes, deploy variants and
E/E architectures, and per-mode indexes (launch units, debug levels, component subsystems). The
system structure file of a mode holds what the mode resolves: its units with their communication
domains, bridges, peripherals and instances. The unit list of the manifest is the index over
every mode, for consumers that list or launch units without loading a mode; a consumer of one
mode reads the units of its structure file.
"""

import json
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from autoware_system_designer.common.exceptions import DeploymentError
from autoware_system_designer.common.export_layout import ExportLayout
from autoware_system_designer.common.path_utils import (
    WORKSPACE_ROOT_ENV,
    contract_workspace_paths,
    derive_workspace_root,
    expand_workspace_paths,
    has_workspace_token,
)
from autoware_system_designer.model import serde
from autoware_system_designer.model.export_schema import SCHEMA_VERSION
from autoware_system_designer.subsystem.reader import KIND_SYSTEM, SubsystemConfig
from autoware_system_designer.subsystem.system import ComponentSubsystemFiles


@dataclass
class BuildArtifacts:
    """Everything a generator needs about one built deployment."""

    layout: ExportLayout
    system_file: str
    deployment_package_path: str
    deployment_package_name: Optional[str]
    argument_names: List[str]
    deploy_variants: List[Dict[str, Any]]
    default_mode: str = "default"
    mode_keys: List[str] = field(default_factory=list)
    # Compute units any mode declares, each as the default mode or else the first mode declaring it
    # resolves it; empty for designs that only tag components.
    compute_units: List[Dict[str, Any]] = field(default_factory=list)
    # Units each mode gets launchers for; the launchable set export consumers list.
    launch_units: Dict[str, List[str]] = field(default_factory=dict)
    # Debug level each mode is built at; a launch may lower it.
    debug_levels: Dict[str, str] = field(default_factory=dict)
    # E/E architectures the deployment declares the system for, resolved against its compute units.
    ee_architectures: List[Dict[str, Any]] = field(default_factory=list)
    file_package_map: Dict[str, str] = field(default_factory=dict)
    package_resolution_by_name: Dict[str, Optional[str]] = field(default_factory=dict)
    packages_without_provider: List[str] = field(default_factory=list)
    # A system, or a subsystem; the subsystem record is its launch-file interface.
    kind: str = KIND_SYSTEM
    subsystem: Optional[Dict[str, Any]] = None
    # Parsed subsystem file; absent for a system and when artifacts are loaded from a manifest.
    subsystem_config: Optional[SubsystemConfig] = field(default=None, metadata={"exclude": True})
    # Launch-file interface of each component of a system as a subsystem, by mode and component.
    component_subsystems: Dict[str, Dict[str, Dict[str, Any]]] = field(default_factory=dict)
    # Subsystem file of each component by mode; absent when artifacts are loaded from a manifest.
    component_subsystem_files: Dict[str, Dict[str, ComponentSubsystemFiles]] = field(
        default_factory=dict, metadata={"exclude": True}
    )
    # Base for tokenized paths in the export files; kept out of the manifest and
    # re-derived on load so exports stay machine-independent.
    workspace_root: Optional[str] = field(default=None, metadata={"exclude": True})
    # Build-time diagnostics; absent when artifacts are loaded from a manifest.
    config_registry: Any = field(default=None, metadata={"exclude": True})
    # Design files and system-level parameter files the build of each mode read.
    read_files: Dict[str, List[str]] = field(default_factory=dict, metadata={"exclude": True})
    system_structure_snapshots: Dict[str, Dict[str, Any]] = field(default_factory=dict, metadata={"exclude": True})

    @property
    def name(self) -> str:
        return self.layout.system_name


def save_artifacts_manifest(artifacts: BuildArtifacts) -> str:
    """Write the artifacts manifest that makes the export self-describing."""
    path = artifacts.layout.artifacts_manifest
    payload = {"schema_version": SCHEMA_VERSION, **serde.dump(artifacts)}
    payload = contract_workspace_paths(payload, artifacts.workspace_root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(payload, f, indent=2, ensure_ascii=True)
    return path


def load_build_artifacts(output_root_dir: str, system_name: str) -> BuildArtifacts:
    """Reconstruct artifacts from an exported manifest (no registry, no snapshots)."""
    layout = ExportLayout(output_root_dir, system_name)
    path = layout.artifacts_manifest
    with open(path) as f:
        payload = json.load(f)
    workspace_root = derive_workspace_root(output_root_dir, payload.get("deployment_package_path", ""))
    if workspace_root is None and has_workspace_token(payload):
        raise DeploymentError(
            f"Cannot locate the workspace root for tokenized paths in {path}; "
            f"set {WORKSPACE_ROOT_ENV} to the workspace root directory."
        )
    payload = expand_workspace_paths(payload, workspace_root)
    return BuildArtifacts(
        layout=layout,
        workspace_root=workspace_root,
        system_file=payload["system_file"],
        deployment_package_path=payload["deployment_package_path"],
        deployment_package_name=payload.get("deployment_package_name"),
        argument_names=payload.get("argument_names", []),
        deploy_variants=payload.get("deploy_variants", []),
        default_mode=payload.get("default_mode", "default"),
        mode_keys=payload.get("mode_keys", []),
        compute_units=payload.get("compute_units", []),
        launch_units=payload.get("launch_units", {}),
        debug_levels=payload.get("debug_levels", {}),
        ee_architectures=payload.get("ee_architectures", []),
        file_package_map=payload.get("file_package_map", {}),
        package_resolution_by_name=payload.get("package_resolution_by_name", {}),
        packages_without_provider=payload.get("packages_without_provider", []),
        kind=payload.get("kind", KIND_SYSTEM),
        subsystem=payload.get("subsystem"),
        component_subsystems=payload.get("component_subsystems", {}),
    )


def deploy_argument_names(artifacts: BuildArtifacts) -> List[str]:
    """Launch arguments of a deployment: the system arguments, then those its deploys set."""
    variable_names: List[str] = []
    seen = set()

    for name in artifacts.argument_names:
        if name not in seen:
            seen.add(name)
            variable_names.append(name)

    for deploy_item in artifacts.deploy_variants:
        for argument in deploy_item.get("arguments", []):
            if not isinstance(argument, dict):
                continue
            name = argument.get("name")
            if not isinstance(name, str) or not name or name in seen:
                continue
            seen.add(name)
            variable_names.append(name)
    return variable_names
