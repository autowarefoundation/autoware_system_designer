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

"""Generation steps of a deployment: consumers of the build artifacts and the exported system structure."""

import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List

import yaml

from autoware_system_designer.artifacts import BuildArtifacts, deploy_argument_names
from autoware_system_designer.common.exceptions import DeploymentError, ValidationError
from autoware_system_designer.common.naming import PARAMETER_SET_SUFFIX
from autoware_system_designer.common.path_utils import export_path, owning_package
from autoware_system_designer.common.template_renderer import TemplateRenderer
from autoware_system_designer.generator import build_script_generator
from autoware_system_designer.generator.deploy_launchers import generate_deploy_launchers
from autoware_system_designer.generator.parameter_template_generator import ParameterTemplateGenerator
from autoware_system_designer.generator.ros2_launcher.domain_bridge_config import write_domain_bridge_configs
from autoware_system_designer.generator.ros2_launcher.generate_module_launcher import generate_module_launch_file
from autoware_system_designer.generator.subsystem_launcher import generate_subsystem_launcher
from autoware_system_designer.generator.subsystem_parameters import PackagePaths
from autoware_system_designer.generator.unit_packages import deploy_packages, design_packages, unit_packages
from autoware_system_designer.model.export_schema import SCHEMA_VERSION
from autoware_system_designer.structure.json_io import (
    compute_unit_domain_ids,
    iter_mode_data,
    iter_mode_payloads,
    launcher_compute_units,
)
from autoware_system_designer.subsystem.reader import KIND_SYSTEM, SUBSYSTEM_SUFFIX
from autoware_system_designer.subsystem.system import subsystem_launch_file

logger = logging.getLogger(__name__)


def _iter_mode_data(artifacts: BuildArtifacts):
    return iter_mode_data(
        artifacts.mode_keys, artifacts.layout.system_structure_dir, workspace_root=artifacts.workspace_root
    )


# Reference measurements kept beside the system file, and the shapes accepted there.
REFERENCE_LATENCY_DIR = "latency"
REFERENCE_LATENCY_SUFFIXES = (".json", ".js")


def _iter_mode_payloads(artifacts: BuildArtifacts):
    return iter_mode_payloads(
        artifacts.mode_keys, artifacts.layout.system_structure_dir, workspace_root=artifacts.workspace_root
    )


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


def export_unit_packages(artifacts: BuildArtifacts) -> str:
    """Write the packages each compute unit of each mode runs and reads, and the design packages of the mode.

    ``unit_packages.json`` lets a build narrow a workspace to one compute unit: the packages to
    build up to are its ``run`` and ``data`` packages, the packages of the deploy it launches and the
    deployment package, and the packages whose sources the deployment build reads are the ``design``
    packages of the mode.
    """
    package_paths = _package_paths(artifacts)
    launcher_dir = artifacts.layout.launcher_dir_in_package
    registry = artifacts.config_registry
    base_files = registry.base_files if registry is not None else (lambda _path: [])
    modes: Dict[str, Any] = {}
    mode_data: List[Dict[str, Any]] = []
    for mode_key, data, metadata in _iter_mode_payloads(artifacts):
        mode_data.append(data)
        units = unit_packages(data, package_paths)
        for unit in launcher_compute_units(data, metadata) if artifacts.kind == KIND_SYSTEM else []:
            units.setdefault(unit, {"run": [], "data": []})
            units[unit]["launch_file"] = f"{launcher_dir}/{mode_key}/{unit}/{unit.lower()}.launch.xml"
        modes[mode_key] = {
            "design": design_packages([data, metadata], artifacts.file_package_map, base_files),
            "compute_units": dict(sorted(units.items())),
        }
    payload = {
        "schema_version": SCHEMA_VERSION,
        "name": artifacts.name,
        "kind": artifacts.kind,
        "deployment_package": artifacts.deployment_package_name,
        "default_mode": artifacts.default_mode,
        "modes": modes,
        "deploys": {
            variant["name"]: sorted(deploy_packages(variant.get("arguments", []), mode_data, package_paths))
            for variant in artifacts.deploy_variants
            if variant.get("name")
        },
    }
    path = artifacts.layout.unit_packages_file
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(payload, f, indent=2, ensure_ascii=True)
        f.write("\n")
    return path


def generate_launchers(artifacts: BuildArtifacts) -> None:
    """Generate ROS 2 launch files from the exported JSON."""
    deploy_variable_names = deploy_argument_names(artifacts)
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
