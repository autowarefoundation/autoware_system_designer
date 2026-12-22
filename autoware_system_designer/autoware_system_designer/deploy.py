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
the system-structure JSON, and returns :class:`BuildArtifacts`, the complete
input of every generation step in ``generator.pipeline``.
"""

import copy
import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from autoware_system_designer.artifacts import BuildArtifacts, deploy_argument_names, save_artifacts_manifest
from autoware_system_designer.builder.component_subsystems import component_subsystem_files
from autoware_system_designer.builder.compute_units import (
    deployment_compute_unit_records,
    warn_default_communication_domains,
)
from autoware_system_designer.builder.deployment_instance import DeploymentInstance
from autoware_system_designer.builder.ee_architecture import peripheral_arguments, resolve_ee_architecture
from autoware_system_designer.builder.export.instance_to_json import (
    collect_system_structure,
    save_system_structure_snapshot,
)
from autoware_system_designer.builder.instances.node_groups import external_containers
from autoware_system_designer.builder.modes import apply_mode_configuration, select_modes
from autoware_system_designer.builder.parameters.parameter_set_applier import (
    ParameterSetEntry,
    warn_unmatched_entries,
)
from autoware_system_designer.common.deployment_config import DeploymentConfig
from autoware_system_designer.common.exceptions import DeploymentError, ValidationError, annotate_error
from autoware_system_designer.common.export_layout import ExportLayout
from autoware_system_designer.common.path_utils import canonical_path, export_path, is_within
from autoware_system_designer.common.source_location import SourceLocation
from autoware_system_designer.model.config import EXPERIMENTAL_FILE_SUFFIXES, NodeConfig, SystemConfig
from autoware_system_designer.parser.data_validator import split_package_qualifier
from autoware_system_designer.registry.config_registry import ConfigRegistry, format_duplicate_report
from autoware_system_designer.structure.component_interface import component_subsystem_records
from autoware_system_designer.structure.json_io import (
    extract_system_structure_data,
    launcher_compute_units,
    save_system_structure,
)
from autoware_system_designer.structure.launcher_args import launcher_var_names
from autoware_system_designer.subsystem.reader import KIND_SUBSYSTEM, KIND_SYSTEM, SUBSYSTEM_SUFFIX
from autoware_system_designer.subsystem.system import subsystem_record
from autoware_system_designer.workspace.manifest import load_workspace_manifest
from autoware_system_designer.workspace.target import BuildTarget, parse_build_target, target_system_config

logger = logging.getLogger(__name__)

EE_ARCHITECTURE_SUFFIX = ".ee_architecture"


@dataclass
class ModeBuildResult:
    """Outcome of building one mode of a system."""

    mode_key: str
    # System configuration with the mode applied, as the build resolved it.
    system_config: Optional[SystemConfig] = None
    instance: Optional[DeploymentInstance] = None
    # Exported system structure payload.
    structure: Dict[str, Any] = field(default_factory=dict)
    # Compute units the mode gets launchers for.
    launch_units: List[str] = field(default_factory=list)
    # Stage snapshots saved while the instance was populated, by step.
    snapshots: Dict[str, Any] = field(default_factory=dict)
    # $(var ...) references reaching a launcher that name no variable or argument, with their locations.
    undefined_variables: Dict[str, List[str]] = field(default_factory=dict)
    # Values holding $(command ...), by source location.
    command_uses: Dict[str, str] = field(default_factory=dict)
    # Design files and system-level parameter files the build read.
    read_files: List[str] = field(default_factory=list)


class DeploymentBuilder:
    """Parse the workspace, build every mode, and export the system structure."""

    def __init__(self, deploy_config: DeploymentConfig):
        self.deploy_config = deploy_config
        self.config_registry: Optional[ConfigRegistry] = None
        self._package_paths: Dict[str, str] = {}
        self._workspace_root: Optional[str] = None
        self._target: Optional[BuildTarget] = None
        # Undefined $(var ...) references per mode: name -> source locations.
        self._undefined_variables: Dict[str, Dict[str, List[str]]] = {}
        # Parameter set entries of every mode, with whether a mode has a target node.
        self._parameter_set_entries: Dict[ParameterSetEntry, bool] = {}
        self._domain_bridge_issues: Dict[str, List[str]] = {}
        # Compute units placed in the default communication domain, over every mode.
        self._defaulted_compute_units: Dict[str, str] = {}
        # Values holding $(command ...), by source location, over every mode.
        self._command_uses: Dict[str, str] = {}
        # Built system structure of each mode.
        self._structures: Dict[str, Dict[str, Any]] = {}
        # System configuration each mode was built from.
        self._mode_configs: Dict[str, SystemConfig] = {}

    def build(self) -> BuildArtifacts:
        try:
            system_config, deploy_variants = self._resolve_target(self.deploy_config)
            system_config = self._with_peripheral_arguments(system_config)
            artifacts = self._init_artifacts(system_config, deploy_variants)
            self._check_deploy_arguments(artifacts)
            self._build_modes(system_config, artifacts)
            self._resolve_ee_architectures(system_config, artifacts)
            self._check_used_duplicates()
            self._check_undefined_variables(artifacts)
            warn_unmatched_entries(self._parameter_set_entries)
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
        manifest = load_workspace_manifest(deploy_config.manifest_dir)
        file_package_map = manifest.file_package_map
        self._package_paths = manifest.package_paths
        self._workspace_root = manifest.workspace_root
        config_registry = ConfigRegistry(
            manifest.design_files,
            manifest.package_paths,
            file_package_map,
            package_source_paths=manifest.package_source_paths,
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

        target = parse_build_target(input_path)
        self._target = target
        if config_registry.deployment_package_name is None and target.file_path is not None:
            config_registry.deployment_package_name = self._containing_package(target.file_path)

        # Ranking inputs must be final before the first memoizing lookup.
        self._finalize_selection_policy(target.system_name, config_registry, file_package_map)

        system_config = target_system_config(target, config_registry)
        if not system_config:
            raise ValidationError(f"System not found from input: {input_path}")

        logger.info(f"Resolved system file path from registry: {system_config.file_path}")
        return system_config, target.deploy_list

    @staticmethod
    def _finalize_selection_policy(
        system_name: str,
        config_registry: ConfigRegistry,
        file_package_map: Dict[str, str],
    ) -> None:
        """Pin the anchor and preferred package to the target system before the first memoizing lookup."""
        if config_registry.anchor_dir is not None and config_registry.deployment_package_name is not None:
            return
        group = config_registry.system_group(system_name)
        if group is None:
            # The lookup of the target raises the canonical not-found error.
            return
        package, _ = split_package_qualifier(system_name)
        try:
            picked = group.choose(config_registry.selection_policy, package)
        except ValidationError:
            # The lookup of the target raises the canonical error for a package lacking the system.
            return
        picked_path = canonical_path(str(picked.file_path))
        declared_by_deployment = config_registry.declared_by_deployment(group)
        if config_registry.deployment_package_name is None:
            config_registry.deployment_package_name = file_package_map.get(picked_path) or picked.package
        if config_registry.anchor_dir is None:
            if group.is_duplicated and package is None and not declared_by_deployment:
                logger.warning(
                    f"Deployment target '{system_name}' is a bare entity name with duplicated definitions; "
                    f"the anchor comes from the load-order pick:\n{group.describe()}"
                )
            config_registry.anchor_dir = str(Path(picked_path).parent)

    def _init_artifacts(self, system_config: SystemConfig, deploy_variants: List[Dict[str, Any]]) -> BuildArtifacts:
        layout = ExportLayout(self.deploy_config.output_root_dir, system_config.name)
        subsystem = self._target.subsystem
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
        names = list(self._target.ee_architectures)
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
                    list(self._mode_configs.values()),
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

    def _containing_package(self, file_path: str) -> Optional[str]:
        """Registered package whose directory holds a file, the innermost one; None when none does."""
        file_path = canonical_path(file_path)
        containing = [
            (name, Path(canonical_path(path)))
            for name, path in self.config_registry.package_paths.items()
            if path and is_within(file_path, canonical_path(path))
        ]
        return max(containing, key=lambda item: len(item[1].parts))[0] if containing else None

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

    def _build_mode(self, mode_name: str, system_config: SystemConfig, artifacts: BuildArtifacts) -> "ModeBuildResult":
        """Build one mode of the system and export its system structure."""
        result = ModeBuildResult(mode_key=mode_name if mode_name else artifacts.default_mode)
        result.system_config = apply_mode_configuration(system_config, mode_name)
        mode_suffix = f"_{mode_name}" if mode_name else ""
        instance = DeploymentInstance(f"{artifacts.name}{mode_suffix}")
        result.instance = instance
        self.config_registry.start_recording_files()
        self.config_registry.record_file(str(system_config.file_path))
        instance.set_system(
            result.system_config,
            self.config_registry,
            package_paths=self._package_paths,
            snapshot_callback=self._create_snapshot_callback(result.mode_key, instance, artifacts, result.snapshots),
            domain_bridge_config_dir=self._domain_bridge_config_dir(artifacts, result.mode_key),
        )
        result.read_files = self.config_registry.recorded_files()
        result.structure = self._export_mode_structure(result.mode_key, instance, artifacts)
        # A subsystem is launched through its entry launch file; it has no unit launchers.
        if artifacts.kind != KIND_SUBSYSTEM:
            result.launch_units = launcher_compute_units(*extract_system_structure_data(result.structure))
        resolver = instance.parameter_resolver
        result.command_uses = dict(resolver.command_uses) if resolver else {}
        undefined = resolver.undefined_variables if resolver else {}
        if undefined:
            # A reference overridden before it reaches a launcher binds nothing at launch time.
            launched = launcher_var_names(result.structure)
            result.undefined_variables = {name: locations for name, locations in undefined.items() if name in launched}
        return result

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
            result = ModeBuildResult(mode_key=mode_key)
            try:
                result = self._build_mode(mode_name, system_config, artifacts)
                self._collect_mode_result(result, artifacts)
                logger.info(f"Successfully built deployment instance for mode: {mode_key}")
            except Exception as e:
                default_note = " (default)" if mode_key == default_mode else ""
                system_path = getattr(system_config, "file_path", None)
                source = SourceLocation(file_path=Path(system_path)) if system_path else None
                error = annotate_error(
                    e, f"building deployment for mode '{mode_key}'{default_note}", source, wrap=DeploymentError
                )
                if error is e:
                    raise
                raise error from e
            finally:
                artifacts.system_structure_snapshots[mode_key] = result.snapshots
        default_first = sorted(self._mode_configs, key=lambda mode_key: mode_key != default_mode)
        artifacts.compute_units = deployment_compute_unit_records(self._mode_configs[key] for key in default_first)

    def _collect_mode_result(self, result: "ModeBuildResult", artifacts: BuildArtifacts) -> None:
        """Add the outcome of one built mode to the artifacts and to the diagnostics reported over every mode."""
        mode_key, instance = result.mode_key, result.instance
        self._mode_configs[mode_key] = result.system_config
        self._structures[mode_key] = result.structure["data"]
        if instance.domain_bridges.issues:
            self._domain_bridge_issues[mode_key] = instance.domain_bridges.issues
        for unit, domain in instance.defaulted_compute_units.items():
            self._defaulted_compute_units.setdefault(unit, domain)
        for location, value in result.command_uses.items():
            self._command_uses.setdefault(location, value)
        if result.undefined_variables:
            self._undefined_variables[mode_key] = result.undefined_variables
        for entry, matched in instance.parameter_set_entries.items():
            self._parameter_set_entries[entry] = self._parameter_set_entries.get(entry, False) or matched
        if artifacts.subsystem is not None:
            artifacts.subsystem.setdefault("external_containers", external_containers(instance))
        else:
            self._derive_component_subsystems(mode_key, result.system_config, instance, artifacts, result.launch_units)
        artifacts.mode_keys.append(mode_key)
        artifacts.read_files[mode_key] = result.read_files
        artifacts.launch_units[mode_key] = result.launch_units
        artifacts.debug_levels[mode_key] = instance.debug_level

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
            deploy_argument_names(artifacts),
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
        launch_arguments = set(deploy_argument_names(artifacts))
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
            for argument in deploy_item.get("arguments", []):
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
