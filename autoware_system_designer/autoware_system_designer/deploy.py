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

"""Deployment pipeline orchestrator.

``DeploymentBuilder.build`` parses the workspace, builds every mode, exports
the system-structure JSON, and returns :class:`BuildArtifacts` — the complete
input of every generator. Generators are module functions over artifacts and
the exported JSON; the artifacts manifest (``deployment.json``) makes a
finished export self-describing, so artifacts can be reloaded without a build.
"""

import copy
import json
import logging
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from autoware_system_designer.builder.component_subsystems import (
    PARAMETER_SET_SUFFIX,
    ComponentSubsystemFiles,
    component_subsystem_files,
    component_subsystem_records,
)
from autoware_system_designer.builder.compute_units import compute_unit_records, warn_default_communication_domains
from autoware_system_designer.builder.config.config_registry import ConfigRegistry, format_duplicate_report
from autoware_system_designer.builder.deployment_instance import DeploymentInstance
from autoware_system_designer.builder.ee_architecture import peripheral_arguments, resolve_ee_architecture
from autoware_system_designer.builder.export.instance_to_json import collect_system_structure
from autoware_system_designer.builder.export.json_io import (
    compute_unit_domain_ids,
    extract_system_structure_data,
    iter_mode_data,
    iter_mode_payloads,
    launcher_compute_units,
    save_system_structure,
    save_system_structure_snapshot,
)
from autoware_system_designer.builder.instances.node_groups import external_containers
from autoware_system_designer.builder.modes import apply_mode_configuration, select_modes
from autoware_system_designer.builder.parameters.parameter_resolver import VAR_PATTERN
from autoware_system_designer.common.deployment_config import DeploymentConfig
from autoware_system_designer.common.exceptions import DeploymentError, ValidationError, annotate_error
from autoware_system_designer.common.export_layout import ExportLayout
from autoware_system_designer.common.path_utils import (
    PACKAGE_MAP_FILENAME,
    WORKSPACE_ROOT_ENV,
    WORKSPACE_ROOT_KEY,
    canonical_path,
    contract_workspace_paths,
    derive_workspace_root,
    expand_workspace_paths,
    export_path,
    has_workspace_token,
    is_within,
    owning_package,
    resolve_manifest_path,
)
from autoware_system_designer.common.source_location import SourceLocation, format_source
from autoware_system_designer.common.template_renderer import TemplateRenderer
from autoware_system_designer.generator import build_script_generator
from autoware_system_designer.generator.deploy_launchers import generate_deploy_launchers
from autoware_system_designer.generator.parameter_template_generator import ParameterTemplateGenerator
from autoware_system_designer.generator.ros2_launcher.domain_bridge_config import write_domain_bridge_configs
from autoware_system_designer.generator.ros2_launcher.generate_module_launcher import generate_module_launch_file
from autoware_system_designer.generator.subsystem_launcher import generate_subsystem_launcher
from autoware_system_designer.generator.subsystem_parameters import PackagePaths
from autoware_system_designer.model import serde
from autoware_system_designer.model.config import EXPERIMENTAL_FILE_SUFFIXES, NodeConfig, SystemConfig
from autoware_system_designer.model.export_schema import SCHEMA_VERSION
from autoware_system_designer.parser.data_validator import split_package_qualifier
from autoware_system_designer.parser.deployment_parser import (
    deployment_ee_architectures,
    peek_target_system_name,
    resolve_input_target,
)
from autoware_system_designer.parser.subsystem_parser import (
    KIND_SUBSYSTEM,
    KIND_SYSTEM,
    SUBSYSTEM_SUFFIX,
    SubsystemConfig,
    is_subsystem_file,
    parse_subsystem,
    subsystem_launch_file,
    subsystem_record,
)
from autoware_system_designer.parser.yaml_parser import yaml_parser

logger = logging.getLogger(__name__)

EE_ARCHITECTURE_SUFFIX = ".ee_architecture"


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
    # Compute units declared by the system; empty for designs that only tag components.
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


class DeploymentBuilder:
    """Parse the workspace, build every mode, and export the system structure."""

    def __init__(self, deploy_config: DeploymentConfig):
        self.deploy_config = deploy_config
        self.config_registry: Optional[ConfigRegistry] = None
        self._package_paths: Dict[str, str] = {}
        self._workspace_root: Optional[str] = None
        self._package_source_paths: Dict[str, str] = {}
        # Undefined $(var ...) references per mode: name -> source locations.
        self._undefined_variables: Dict[str, Dict[str, List[str]]] = {}
        self._domain_bridge_issues: Dict[str, List[str]] = {}
        # Compute units placed in the default communication domain, over every mode.
        self._defaulted_compute_units: Dict[str, str] = {}
        # Values holding $(command ...), by source location, over every mode.
        self._command_uses: Dict[str, str] = {}
        # Built system structure of each mode.
        self._structures: Dict[str, Dict[str, Any]] = {}

    def build(self) -> BuildArtifacts:
        try:
            system_config, deploy_variants, _table_path = self._resolve_target(self.deploy_config)
            system_config = self._with_peripheral_arguments(system_config)
            artifacts = self._init_artifacts(system_config, deploy_variants)
            self._check_deploy_arguments(artifacts)
            self._build_modes(system_config, artifacts)
            self._resolve_ee_architectures(system_config, artifacts)
            self._check_used_duplicates()
            self._check_undefined_variables(artifacts)
            warn_default_communication_domains(self._defaulted_compute_units)
            self._check_domain_bridge_issues()
            self._report_command_substitutions()
            self._collect_package_resolution(artifacts)
            save_artifacts_manifest(artifacts)
            return artifacts
        except Exception as exc:
            # Failure hints read the registry off the exception when the build aborts.
            exc.config_registry = self.config_registry
            raise

    def _resolve_target(self, deploy_config: DeploymentConfig):
        """Load YAML manifests and resolve the target system config."""
        system_yaml_list, package_paths, file_package_map = self._get_system_list(deploy_config)
        self._package_paths = package_paths
        config_registry = ConfigRegistry(
            system_yaml_list,
            package_paths,
            file_package_map,
            package_source_paths=self._package_source_paths,
            workspace_config=deploy_config.workspace_config,
            strict=deploy_config.strict,
            anchor_dir=deploy_config.anchor_dir or self._anchor_from_input(deploy_config.deployment_file),
        )
        self.config_registry = config_registry
        config_registry.deployment_package_name = deploy_config.deployment_package_name or file_package_map.get(
            canonical_path(deploy_config.deployment_file)
        )

        logger.info("deployment init Deployment file: %s", deploy_config.deployment_file)

        # Resolve input target (could be deployment file or system-only file)
        input_path = deploy_config.deployment_file

        # Ranking inputs must be final before the first memoizing lookup.
        self._finalize_selection_policy(input_path, config_registry, file_package_map)

        system_config, deploy_variants, deployment_table_path = resolve_input_target(input_path, config_registry)
        if not system_config:
            raise ValidationError(f"System not found from input: {input_path}")

        logger.info(f"Resolved system file path from registry: {system_config.file_path}")
        return system_config, deploy_variants, deployment_table_path

    @staticmethod
    def _finalize_selection_policy(
        input_path: str,
        config_registry: ConfigRegistry,
        file_package_map: Dict[str, str],
    ) -> None:
        """Pin the anchor and preferred package to the target system before the first memoizing lookup."""
        if config_registry.anchor_dir is not None and config_registry.deployment_package_name is not None:
            return
        try:
            system_name = peek_target_system_name(input_path)
        except ValidationError:
            # resolve_input_target raises the canonical error for a broken target.
            return
        group = config_registry.system_group(system_name)
        if group is None:
            # resolve_input_target raises the canonical not-found error.
            return
        package, _ = split_package_qualifier(system_name)
        try:
            picked = group.choose(config_registry.selection_policy, package)
        except ValidationError:
            # resolve_input_target raises the canonical error for a package lacking the system.
            return
        picked_path = canonical_path(str(picked.file_path))
        if config_registry.deployment_package_name is None:
            config_registry.deployment_package_name = file_package_map.get(picked_path) or picked.package
        if config_registry.anchor_dir is None:
            if group.is_duplicated and package is None:
                logger.warning(
                    f"Deployment target '{system_name}' is a bare entity name with duplicated definitions; "
                    f"the anchor comes from the load-order pick:\n{group.describe()}"
                )
            config_registry.anchor_dir = str(Path(picked_path).parent)

    def _init_artifacts(self, system_config: SystemConfig, deploy_variants: List[Dict[str, Any]]) -> BuildArtifacts:
        layout = ExportLayout(self.deploy_config.output_root_dir, system_config.name)
        deployment_file = self.deploy_config.deployment_file
        subsystem = parse_subsystem(deployment_file) if is_subsystem_file(deployment_file) else None
        return BuildArtifacts(
            kind=KIND_SUBSYSTEM if subsystem else KIND_SYSTEM,
            subsystem=subsystem_record(subsystem) if subsystem else None,
            subsystem_config=subsystem,
            layout=layout,
            workspace_root=self._export_workspace_root(),
            system_file=str(system_config.file_path),
            deployment_package_path=str(Path(self.deploy_config.output_root_dir).resolve()),
            deployment_package_name=getattr(self.config_registry, "deployment_package_name", None),
            argument_names=self._collect_system_argument_names(system_config),
            deploy_variants=deploy_variants,
            compute_units=compute_unit_records(system_config),
            file_package_map=self.config_registry.file_package_map,
            config_registry=self.config_registry,
        )

    @staticmethod
    def _with_peripheral_arguments(system_config: SystemConfig) -> SystemConfig:
        """Copy of the system declaring a system argument for each node parameter a peripheral takes from the E/E
        architecture; the registry's system stays as its file declares it."""
        declared = {argument.get("name") for argument in system_config.arguments or [] if isinstance(argument, dict)}
        added = []
        for entry in peripheral_arguments(system_config.peripherals):
            if entry["argument"] in declared:
                logger.warning(
                    f"System {system_config.full_name} declares argument '{entry['argument']}', which parameter "
                    f"'{entry['parameter']}' of peripheral '{entry['peripheral']}' is bound by; the system's own "
                    f"argument is kept"
                )
                continue
            declared.add(entry["argument"])
            added.append(
                {
                    "name": entry["argument"],
                    "description": f"{entry['value']} of peripheral '{entry['peripheral']}', set by the E/E architecture",
                }
            )
        if not added:
            return system_config
        system_config = copy.copy(system_config)
        system_config.arguments = [*(system_config.arguments or []), *added]
        return system_config

    def _resolve_ee_architectures(self, system_config: SystemConfig, artifacts: BuildArtifacts) -> None:
        """Resolve the E/E architectures the deployments table lists; one that fails warns and is left out."""
        names = deployment_ee_architectures(self.deploy_config.deployment_file)
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            logger.warning(f"E/E architecture(s) {duplicates} are listed more than once in the deployments table")
        names = list(dict.fromkeys(name.removesuffix(EE_ARCHITECTURE_SUFFIX) for name in names))
        local = None
        if names:
            local = ConfigRegistry(
                self._local_ee_design_files(),
                self.config_registry.package_paths,
                self.config_registry.file_package_map,
            )
        for name in names:
            try:
                record = resolve_ee_architecture(
                    local.get_ee_architecture(name),
                    system_config,
                    local.get_device,
                    self._structures,
                )
            except ValidationError as exc:
                logger.warning(f"E/E architecture '{name}' is left out of the build: {exc}")
                continue
            except Exception as exc:  # experimental format: a malformed description never fails the build
                logger.warning(
                    f"E/E architecture '{name}' is left out of the build: malformed description "
                    f"({type(exc).__name__}: {exc})"
                )
                logger.debug("E/E architecture resolution failure", exc_info=True)
                continue
            artifacts.ee_architectures.append(record)
        self._bind_deploy_architectures(artifacts, system_config, names)

    def _local_ee_design_files(self) -> List[str]:
        """E/E architecture and device files of the package holding the deployments table.

        They are local to that package, like the deployments table, and never looked up across the workspace.
        """
        root = self._deployment_package_root()
        files = sorted(str(path) for suffix in EXPERIMENTAL_FILE_SUFFIXES for path in Path(root).rglob(f"*{suffix}"))
        logger.debug(f"E/E design files of package '{root}': {files}")
        return files

    def _deployment_package_root(self) -> str:
        """Package directory of the deployments table: the registered package containing it, else the nearest
        directory with a package.xml, else the table's own directory."""
        table = Path(canonical_path(self.deploy_config.deployment_file))
        containing = [
            Path(canonical_path(path))
            for path in self.config_registry.package_paths.values()
            if path and is_within(str(table), canonical_path(path))
        ]
        if containing:
            return str(max(containing, key=lambda path: len(path.parts)))
        for directory in table.parents:
            if (directory / "package.xml").is_file():
                return str(directory)
        return str(table.parent)

    @staticmethod
    def _bind_deploy_architectures(artifacts: BuildArtifacts, system_config: SystemConfig, names: List[str]) -> None:
        """Set the peripheral arguments of each deploy from the E/E architecture it names.

        A deploy naming an architecture the build has no record of keeps no architecture and binds the arguments
        by hand; an argument the deploy sets itself keeps the deploy's value.
        """
        records = {record["name"]: record for record in artifacts.ee_architectures}
        bound = sorted({entry["argument"] for entry in peripheral_arguments(system_config.peripherals)})
        for deploy_item in artifacts.deploy_variants:
            name = deploy_item.pop("ee_architecture", None)
            if name is not None:
                name = name.removesuffix(EE_ARCHITECTURE_SUFFIX)
                if name not in records:
                    reason = "failed to resolve" if name in names else f"the deployments table does not list {names}"
                    logger.warning(
                        f"Deployment '{deploy_item.get('name')}' names E/E architecture '{name}', which {reason}"
                    )
                    name = None
            if name is None:
                if bound:
                    logger.warning(
                        f"Deployment '{deploy_item.get('name')}' has no E/E architecture; its launches bind "
                        f"argument(s) {bound} by hand"
                    )
                continue
            deploy_item["ee_architecture"] = name
            arguments = list(deploy_item.get("arguments") or [])
            deploy_item["arguments"] = arguments
            given = {argument.get("name") for argument in arguments if isinstance(argument, dict)}
            for parameter in (p for peripheral in records[name]["peripherals"] for p in peripheral["parameters"]):
                if parameter["argument"] in given:
                    logger.warning(
                        f"Deployment '{deploy_item.get('name')}' sets argument '{parameter['argument']}', which "
                        f"E/E architecture '{name}' sets; the deployment's value is kept"
                    )
                    continue
                arguments.append({"name": parameter["argument"], "value": parameter["resolved"]})

    def _export_workspace_root(self) -> Optional[str]:
        """Token base for exported paths; None when the export tree sits outside the workspace.

        The root is re-derived on load from where the export tree resides, which only
        works while the tree is under the root; otherwise paths are exported absolute.
        """
        root = self._workspace_root
        if root and not is_within(self.deploy_config.output_root_dir, root):
            logger.info(
                f"Export directory '{self.deploy_config.output_root_dir}' is outside the workspace root "
                f"'{root}'; exporting absolute paths."
            )
            return None
        return root

    @staticmethod
    def _collect_system_argument_names(system_config: SystemConfig) -> List[str]:
        result: List[str] = []
        seen = set()
        for argument in system_config.arguments or []:
            if not isinstance(argument, dict):
                continue
            name = argument.get("name")
            if not isinstance(name, str) or not name:
                continue
            if name not in seen:
                seen.add(name)
                result.append(name)
        return result

    @staticmethod
    def _anchor_from_input(input_path: str) -> Optional[str]:
        """Directory of the deployment target; None when the target is a bare entity name."""
        if not input_path:
            return None
        path = Path(input_path)
        return str(Path(canonical_path(input_path)).parent) if path.is_file() else None

    @staticmethod
    def _read_workspace_root(manifest_dir: str) -> Optional[str]:
        """Workspace root recorded alongside the package map; None when unrecorded or gone."""
        package_map_file = os.path.join(manifest_dir, PACKAGE_MAP_FILENAME)
        if not os.path.isfile(package_map_file):
            return None
        try:
            recorded = yaml_parser.load_config(package_map_file).get(WORKSPACE_ROOT_KEY)
        except Exception as e:
            logger.warning(f"Failed to read manifest anchor from {package_map_file}: {e}")
            return None
        if not recorded:
            return None
        if not os.path.isdir(recorded):
            logger.warning(
                f"Recorded workspace root '{recorded}' does not exist; "
                f"resolving relative manifest paths against {manifest_dir}"
            )
            return None
        # Canonical form so the export base matches the root re-derived on load.
        return canonical_path(recorded)

    def _get_system_list(self, deploy_config: DeploymentConfig) -> Tuple[List[str], Dict[str, str], Dict[str, str]]:
        system_list: list[str] = []
        package_paths: Dict[str, str] = {}
        file_package_map: Dict[str, str] = {}
        manifest_dir = deploy_config.manifest_dir
        if not os.path.isdir(manifest_dir):
            raise ValidationError(f"System design manifest directory not found or not a directory: {manifest_dir}")

        self._workspace_root = self._read_workspace_root(manifest_dir)
        self._package_source_paths = {}
        anchor = self._workspace_root or manifest_dir

        for entry in sorted(os.listdir(manifest_dir)):
            if not entry.endswith(".yaml"):
                continue
            manifest_file = os.path.join(manifest_dir, entry)
            try:
                manifest_yaml = yaml_parser.load_config(manifest_file)

                # Load package map if available
                if "package_map" in manifest_yaml:
                    package_paths.update(
                        {
                            name: resolve_manifest_path(path, anchor)
                            for name, path in manifest_yaml["package_map"].items()
                        }
                    )
                if manifest_yaml.get("source_map"):
                    self._package_source_paths.update(
                        {
                            name: resolve_manifest_path(path, anchor)
                            for name, path in manifest_yaml["source_map"].items()
                        }
                    )

                files = manifest_yaml.get("deploy_config_files")
                # Allow the field to be empty or null without raising an error
                if files in (None, []):
                    logger.debug(f"Manifest '{entry}' has empty deploy_config_files; skipping.")
                    continue
                if not isinstance(files, list):
                    manifest_src = SourceLocation(file_path=Path(manifest_file))
                    logger.warning(
                        f"Manifest '{entry}' has unexpected type for deploy_config_files: {type(files)}; skipping.{format_source(manifest_src)}"
                    )
                    continue
                for f in files:
                    file_path = f.get("path") if isinstance(f, dict) else None
                    if file_path:
                        file_path = resolve_manifest_path(file_path, anchor)
                    if file_path and file_path not in system_list:
                        system_list.append(file_path)

                    if file_path and "package_name" in manifest_yaml:
                        file_package_map[file_path] = manifest_yaml["package_name"]

            except Exception as e:
                manifest_src = SourceLocation(file_path=Path(manifest_file))
                logger.warning(f"Failed to load manifest {manifest_file}: {e}{format_source(manifest_src)}")
        if not system_list:
            raise ValidationError("No system design configuration files collected.")
        return system_list, package_paths, file_package_map

    def _create_snapshot_callback(
        self,
        mode_key: str,
        deploy_instance: DeploymentInstance,
        artifacts: BuildArtifacts,
        snapshot_store: Dict[str, Any],
    ):
        """Create callback for saving intermediate snapshots during instance population."""
        stage_snapshots = self.deploy_config.stage_snapshots

        def snapshot_callback(step: str, error: Exception | None = None) -> None:
            snapshot_path = export_path(artifacts.layout.system_structure_dir, f"{mode_key}_{step}.json")
            if error is None and not stage_snapshots:
                # A snapshot left by an earlier build would describe another design.
                if os.path.exists(snapshot_path):
                    os.remove(snapshot_path)
                return
            payload = save_system_structure_snapshot(
                snapshot_path,
                deploy_instance,
                artifacts.name,
                mode_key,
                step,
                error,
                workspace_root=artifacts.workspace_root,
            )
            snapshot_store[step] = payload

        return snapshot_callback

    def _build_mode_instance(
        self,
        mode_name: str,
        mode_system_config: SystemConfig,
        artifacts: BuildArtifacts,
    ) -> Tuple[str, DeploymentInstance, Dict[str, Any]]:
        """Populate one mode's DeploymentInstance from its SystemConfig."""
        mode_suffix = f"_{mode_name}" if mode_name else ""
        instance_name = f"{artifacts.name}{mode_suffix}"
        deploy_instance = DeploymentInstance(instance_name)

        snapshot_store: Dict[str, Any] = {}
        mode_key = mode_name if mode_name else artifacts.default_mode

        snapshot_callback = self._create_snapshot_callback(mode_key, deploy_instance, artifacts, snapshot_store)

        deploy_instance.set_system(
            mode_system_config,
            self.config_registry,
            package_paths=self._package_paths,
            snapshot_callback=snapshot_callback,
            domain_bridge_config_dir=self._domain_bridge_config_dir(artifacts, mode_key),
        )

        return mode_key, deploy_instance, snapshot_store

    @staticmethod
    def _domain_bridge_config_dir(artifacts: BuildArtifacts, mode_key: str) -> str:
        """Launch-time location of a mode's domain bridge configurations: in the installed deployment package."""
        if artifacts.deployment_package_name:
            share = f"$(find-pkg-share {artifacts.deployment_package_name})"
            return f"{share}/{artifacts.layout.domain_bridge_dir_in_package}/{mode_key}"
        return str(Path(artifacts.layout.domain_bridge_dir).resolve() / mode_key)

    def _export_mode_structure(
        self, mode_key: str, deploy_instance: DeploymentInstance, artifacts: BuildArtifacts
    ) -> Dict[str, Any]:
        """Serialize one mode's DeploymentInstance to the system-structure JSON."""
        structure_payload = collect_system_structure(deploy_instance, artifacts.name, mode_key)
        structure_path = export_path(artifacts.layout.system_structure_dir, f"{mode_key}.json")
        save_system_structure(structure_path, structure_payload, workspace_root=artifacts.workspace_root)
        return structure_payload

    def _build_modes(self, system_config: SystemConfig, artifacts: BuildArtifacts) -> None:
        mode_names, default_mode = select_modes(system_config)
        artifacts.default_mode = default_mode
        if system_config.modes:
            logger.info(f"Building deployment for {len(mode_names)} modes: {mode_names}, default: {default_mode}")
        else:
            logger.info("Building deployment with single 'default' mode")

        for mode_name in mode_names:
            mode_key = mode_name if mode_name else default_mode
            snapshot_store: Dict[str, Any] = {}
            try:
                mode_system_config = apply_mode_configuration(system_config, mode_name)
                mode_key, deploy_instance, snapshot_store = self._build_mode_instance(
                    mode_name, mode_system_config, artifacts
                )
                structure_payload = self._export_mode_structure(mode_key, deploy_instance, artifacts)
                self._structures[mode_key] = structure_payload["data"]
                if deploy_instance.domain_bridges.issues:
                    self._domain_bridge_issues[mode_key] = deploy_instance.domain_bridges.issues
                for unit, domain in deploy_instance.defaulted_compute_units.items():
                    self._defaulted_compute_units.setdefault(unit, domain)
                resolver = deploy_instance.parameter_resolver
                for location, value in (resolver.command_uses if resolver else {}).items():
                    self._command_uses.setdefault(location, value)
                undefined = resolver.undefined_variables if resolver else {}
                if undefined:
                    # A reference overridden before it reaches a launcher binds nothing at launch time.
                    launched = _launcher_var_names(structure_payload)
                    reached = {name: locations for name, locations in undefined.items() if name in launched}
                    if reached:
                        self._undefined_variables[mode_key] = reached

                # A subsystem is launched through its entry launch file; it has no unit launchers.
                launch_units = (
                    []
                    if artifacts.kind == KIND_SUBSYSTEM
                    else launcher_compute_units(*extract_system_structure_data(structure_payload))
                )
                if artifacts.subsystem is not None:
                    artifacts.subsystem.setdefault("external_containers", external_containers(deploy_instance))
                else:
                    self._derive_component_subsystems(
                        mode_key, mode_system_config, deploy_instance, artifacts, launch_units
                    )
                artifacts.mode_keys.append(mode_key)
                artifacts.launch_units[mode_key] = launch_units
                artifacts.debug_levels[mode_key] = deploy_instance.debug_level
                logger.info(f"Successfully built deployment instance for mode: {mode_key}")
                artifacts.system_structure_snapshots[mode_key] = snapshot_store

            except Exception as e:
                artifacts.system_structure_snapshots[mode_key] = snapshot_store
                default_note = " (default)" if mode_key == default_mode else ""
                system_path = getattr(system_config, "file_path", None)
                source = SourceLocation(file_path=Path(system_path)) if system_path else None
                error = annotate_error(
                    e, f"building deployment for mode '{mode_key}'{default_note}", source, wrap=DeploymentError
                )
                if error is e:
                    raise
                raise error from e

    def _derive_component_subsystems(
        self,
        mode_key: str,
        mode_system_config: SystemConfig,
        deploy_instance: DeploymentInstance,
        artifacts: BuildArtifacts,
        launch_units: List[str],
    ) -> None:
        """Record each component of a built mode as a subsystem, with the subsystem file that declares it."""
        layout = artifacts.layout
        records = component_subsystem_records(
            self._structures[mode_key],
            mode_system_config,
            _collect_deploy_variable_names(artifacts),
            f"{layout.launcher_dir_in_package}/{mode_key}",
            launch_units,
        )
        files = component_subsystem_files(
            deploy_instance, mode_system_config, records, self.config_registry, self._package_paths, mode_key
        )
        for name in files:
            records[name]["subsystem_file"] = f"{layout.subsystem_dir_in_package}/{mode_key}/{name}{SUBSYSTEM_SUFFIX}"
        artifacts.component_subsystems[mode_key] = records
        artifacts.component_subsystem_files[mode_key] = files

    def _check_used_duplicates(self) -> None:
        """Strict gate on duplicated names, raised once every mode has been built and reported."""
        duplicates = self.config_registry.used_duplicates()
        if not duplicates or not self.config_registry.strict:
            return
        raise ValidationError(
            f"{len(duplicates)} duplicated entity name(s) are used by this deployment; "
            f"'->' marks the definition in use:\n" + format_duplicate_report(duplicates)
        )

    def _check_domain_bridge_issues(self) -> None:
        """Strict gate on cross-domain connections no bridge carries and bridges joining a domain without nodes."""
        if not self._domain_bridge_issues or not self.config_registry.strict:
            return
        lines = [
            f"  [{mode_key}] {issue}" for mode_key, issues in self._domain_bridge_issues.items() for issue in issues
        ]
        raise ValidationError(f"{len(lines)} domain bridge defect(s):\n" + "\n".join(lines))

    def _check_undefined_variables(self, artifacts: BuildArtifacts) -> None:
        """Strict gate on $(var ...) references that name no variable, system argument or deployment argument."""
        if not self._undefined_variables or not self.config_registry.strict:
            return
        # Deployment arguments reach the launchers as launch arguments, as system arguments do.
        launch_arguments = set(_collect_deploy_variable_names(artifacts))
        lines = []
        for mode_key, undefined in self._undefined_variables.items():
            for name, locations in undefined.items():
                if name in launch_arguments:
                    continue
                lines.append(f"  [{mode_key}] $(var {name})")
                lines.extend(f"      {location.strip()}" for location in locations if location.strip())
        if not lines:
            return
        raise ValidationError(
            "Undefined $(var ...) references; declare each name as a system variable or argument:\n" + "\n".join(lines)
        )

    def _report_command_substitutions(self) -> None:
        """Announce the deprecation of every $(command ...) value on stderr, which the build shows at any print level."""
        if not self._command_uses:
            return
        lines = [
            "[autoware_system_designer] WARNING: $(command ...) is deprecated and will be removed. "
            "It runs a process at launch, so the design does not hold the value; generate it at build time:"
        ]
        for location, value in self._command_uses.items():
            lines.append(f"  {value}")
            if location != value:
                lines.append(f"      {location}")
        sys.stderr.write("\n".join(lines) + "\n")

    @staticmethod
    def _check_deploy_arguments(artifacts: BuildArtifacts) -> None:
        """Warn on deployment arguments the system does not declare."""
        declared = set(artifacts.argument_names)
        for deploy_item in artifacts.deploy_variants:
            for argument in deploy_item.get("arguments", deploy_item.get("variables", [])):
                name = argument.get("name") if isinstance(argument, dict) else None
                if name and name not in declared:
                    logger.warning(
                        f"Deployment '{deploy_item.get('name')}' sets argument '{name}', "
                        f"which system {artifacts.name} does not declare"
                    )

    def _collect_package_resolution(self, artifacts: BuildArtifacts) -> None:
        """Record per-package build resolution for the build-script generator."""
        package_resolution_by_name: Dict[str, str | None] = {}
        packages_without_provider: set[str] = set()
        for entity in self.config_registry.iter_used_configs():
            if not isinstance(entity, NodeConfig) or entity.design_only:
                continue
            pkg_name = entity.package_name
            if not pkg_name:
                continue
            if not entity.package_provider:
                packages_without_provider.add(pkg_name)
                continue
            resolution = entity.package_resolution
            if resolution is None:
                package_resolution_by_name.setdefault(pkg_name, None)
                continue
            existing = package_resolution_by_name.get(pkg_name)
            if existing != "source":
                package_resolution_by_name[pkg_name] = resolution
        artifacts.package_resolution_by_name = package_resolution_by_name
        artifacts.packages_without_provider = sorted(packages_without_provider)


def build_deployment(deploy_config: DeploymentConfig) -> BuildArtifacts:
    """Run the build stage and return the artifacts every generator consumes."""
    return DeploymentBuilder(deploy_config).build()


# ---------------------------------------------------------------------------
# Generators: consumers of BuildArtifacts and the exported JSON only.
# ---------------------------------------------------------------------------


def _iter_mode_data(artifacts: BuildArtifacts):
    return iter_mode_data(
        artifacts.mode_keys, artifacts.layout.system_structure_dir, workspace_root=artifacts.workspace_root
    )


# Reference measurements kept beside the system file, and the shapes accepted there.
REFERENCE_LATENCY_DIR = "latency"
REFERENCE_LATENCY_SUFFIXES = (".json", ".js")


def _launcher_var_names(value: Any, in_launcher: bool = False) -> set:
    """Names of the $(var ...) references left in the launcher data of a system structure."""
    names: set = set()
    if isinstance(value, dict):
        for key, item in value.items():
            names |= _launcher_var_names(item, in_launcher or key == "launcher")
    elif isinstance(value, list):
        for item in value:
            names |= _launcher_var_names(item, in_launcher)
    elif in_launcher and isinstance(value, str):
        names.update(VAR_PATTERN.findall(value))
    return names


def _iter_mode_payloads(artifacts: BuildArtifacts):
    return iter_mode_payloads(
        artifacts.mode_keys, artifacts.layout.system_structure_dir, workspace_root=artifacts.workspace_root
    )


def _collect_deploy_variable_names(artifacts: BuildArtifacts) -> List[str]:
    variable_names: List[str] = []
    seen = set()

    # 1) System arguments are treated as required launch arguments.
    for name in artifacts.argument_names:
        if name not in seen:
            seen.add(name)
            variable_names.append(name)

    # 2) Deploy-list variables are also forwarded.
    for deploy_item in artifacts.deploy_variants:
        for argument in deploy_item.get("arguments", deploy_item.get("variables", [])):
            if not isinstance(argument, dict):
                continue
            name = argument.get("name")
            if not isinstance(name, str) or not name or name in seen:
                continue
            seen.add(name)
            variable_names.append(name)
    return variable_names


def export_reference_latency(artifacts: BuildArtifacts) -> List[str]:
    """Copy the reference latency files kept beside the system file into the export; returns the modes copied.

    ``latency/<mode>_latency.json`` (or the ``.js`` script shape) beside the system file is a
    checked-in measurement the design is compared against; it travels with the export unchanged.
    """
    if not artifacts.system_file:
        return []
    source_dir = Path(artifacts.system_file).parent / REFERENCE_LATENCY_DIR
    if not source_dir.is_dir():
        return []
    copied: List[str] = []
    for mode_key in artifacts.mode_keys:
        for suffix in REFERENCE_LATENCY_SUFFIXES:
            source = source_dir / f"{mode_key}_latency{suffix}"
            if source.is_file():
                target = Path(export_path(artifacts.layout.latency_dir, source.name))
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read_bytes())
                copied.append(mode_key)
                logger.info(f"Exported reference latency: {source.name}")
                break
    return copied


def generate_build_scripts(artifacts: BuildArtifacts) -> None:
    """Generate shell build scripts from the exported JSON and package resolutions."""
    deploy_data = {mode_key: data for mode_key, data in _iter_mode_data(artifacts)}

    build_script_generator.generate_build_scripts(
        deploy_data,
        artifacts.layout.output_root_dir,
        artifacts.name,
        artifacts.system_file,
        artifacts.file_package_map,
        package_resolution_by_name=artifacts.package_resolution_by_name,
        packages_without_provider=set(artifacts.packages_without_provider),
    )


def generate_launchers(artifacts: BuildArtifacts) -> None:
    """Generate ROS 2 launch files from the exported JSON."""
    deploy_variable_names = _collect_deploy_variable_names(artifacts)
    # The launcher tree is wholly generated; launchers of units, modes or variants gone from the design go with it.
    shutil.rmtree(artifacts.layout.launcher_dir, ignore_errors=True)
    for mode_key, data, metadata in _iter_mode_payloads(artifacts):
        mode_launcher_dir = export_path(artifacts.layout.launcher_dir, mode_key)
        # A mode may declare units no component of it uses, and offboard units get no launcher.
        compute_units = launcher_compute_units(data, metadata)

        generate_module_launch_file(
            data,
            mode_launcher_dir,
            forward_args=deploy_variable_names,
            compute_units=compute_units,
            domain_ids=compute_unit_domain_ids(metadata),
            mode=mode_key,
        )

        logger.info(f"Generated launcher for mode: {mode_key}")

    if artifacts.deploy_variants:
        generate_deploy_launchers(
            mode_keys=artifacts.mode_keys,
            system_structure_dir=artifacts.layout.system_structure_dir,
            launcher_dir=artifacts.layout.launcher_dir,
            deployment_package_path=artifacts.deployment_package_path,
            system_name=artifacts.name,
            deploy_variants=artifacts.deploy_variants,
            workspace_root=artifacts.workspace_root,
        )


def generate_domain_bridge_configs(artifacts: BuildArtifacts) -> List[str]:
    """Generate the configuration file of each domain bridge from the exported JSON."""
    # The tree is wholly generated; configurations of bridges or modes gone from the design go with it.
    if os.path.isdir(artifacts.layout.domain_bridge_dir):
        shutil.rmtree(artifacts.layout.domain_bridge_dir)
    output_paths = []
    for mode_key, _data, metadata in _iter_mode_payloads(artifacts):
        mode_dir = export_path(artifacts.layout.domain_bridge_dir, mode_key)
        output_paths.extend(write_domain_bridge_configs(metadata.get("domain_bridges", []), mode_dir))
    return output_paths


def export_component_subsystems(artifacts: BuildArtifacts) -> List[str]:
    """Write the subsystem file of each system component per mode, with the parameter sets narrowed to it.

    ``subsystem/<mode>/<component>.subsystem.yaml`` declares the component as the system builds it;
    a parameter set of the system that also reaches other components is written beside it, holding
    the entries of this component only.
    """
    # The tree is wholly generated; files of components or modes gone from the design go with it.
    shutil.rmtree(artifacts.layout.subsystem_dir, ignore_errors=True)
    system_file = os.path.basename(artifacts.system_file or "")
    output_paths: List[str] = []

    def write(path: str, header: str, data: Dict[str, Any]) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(f"# {header}\n")
            yaml.safe_dump(data, f, sort_keys=False, default_flow_style=False, width=1000)
        output_paths.append(path)

    for mode_key, files in artifacts.component_subsystem_files.items():
        mode_dir = export_path(artifacts.layout.subsystem_dir, mode_key)
        for name, component_files in files.items():
            origin = f"auto-generated by the autoware_system_designer from {system_file}, mode '{mode_key}'"
            write(
                export_path(mode_dir, f"{name}{SUBSYSTEM_SUFFIX}"),
                f"Subsystem of component '{name}', {origin}",
                component_files.subsystem,
            )
            for set_name, data in component_files.parameter_sets.items():
                write(
                    export_path(mode_dir, "parameter_set", f"{set_name}{PARAMETER_SET_SUFFIX}.yaml"),
                    f"Parameter set narrowed to component '{name}', {origin}",
                    data,
                )
    return output_paths


def export_parameter_set_templates(artifacts: BuildArtifacts) -> Dict[str, List[str]]:
    """Generate parameter set templates from the exported JSON."""
    if not artifacts.mode_keys:
        raise DeploymentError("Deployment instances are not initialized")

    output_paths = {}
    for mode_key, data in _iter_mode_data(artifacts):
        mode_parameter_dir = export_path(artifacts.layout.parameter_set_dir, mode_key)
        os.makedirs(mode_parameter_dir, exist_ok=True)

        renderer = TemplateRenderer()

        template_name = f"{artifacts.name}_{mode_key}" if mode_key != "default" else artifacts.name
        output_path_list = ParameterTemplateGenerator.generate_parameter_set_template_from_data(
            data, template_name, renderer, mode_parameter_dir
        )

        output_paths[mode_key] = output_path_list
        logger.info(f"Generated {len(output_path_list)} parameter set templates for mode: {mode_key}")

    return output_paths


def generate_subsystem_launch_file(artifacts: BuildArtifacts) -> str:
    """Generate the subsystem launch file at launch/<name>.launch.xml under the output root."""
    subsystem = artifacts.subsystem_config
    output_file = os.path.join(artifacts.layout.output_root_dir, subsystem_launch_file(subsystem.name))
    _, data, _ = next(iter(_iter_mode_payloads(artifacts)))
    package = artifacts.deployment_package_name or owning_package(str(subsystem.file_path))[0]
    if not package:
        raise ValidationError(
            f"Subsystem {subsystem.file_path.name}: the package that installs its launch file is unknown"
        )
    return generate_subsystem_launcher(
        subsystem, data, output_file, package, artifacts.layout, _package_paths(artifacts)
    )


def _package_paths(artifacts: BuildArtifacts) -> PackagePaths:
    """Share and source directories of every mapped package."""
    registry = artifacts.config_registry
    dirs = []
    for name, share_dir in registry.package_paths.items():
        dirs.append((share_dir, name))
        dirs.append((registry.get_package_source_path(name), name))
    return PackagePaths(dirs)
