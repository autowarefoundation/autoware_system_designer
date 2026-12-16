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

"""Design file manifests the packages of a workspace install for a deployment build."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.path_utils import (
    PACKAGE_MAP_FILENAME,
    WORKSPACE_ROOT_KEY,
    canonical_path,
    resolve_manifest_path,
)
from autoware_system_designer.common.source_location import SourceLocation, format_source
from autoware_system_designer.parser.yaml_parser import yaml_parser

logger = logging.getLogger(__name__)


@dataclass
class WorkspaceManifest:
    """Design files and package locations read from a manifest directory."""

    design_files: List[str] = field(default_factory=list)
    # Install share directory of each package.
    package_paths: Dict[str, str] = field(default_factory=dict)
    # Source directory of each package the manifests record one for.
    package_source_paths: Dict[str, str] = field(default_factory=dict)
    # Package owning each design file.
    file_package_map: Dict[str, str] = field(default_factory=dict)
    # Workspace root recorded with the package map; None when unrecorded or gone.
    workspace_root: Optional[str] = None


def read_workspace_root(manifest_dir: str) -> Optional[str]:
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


def load_workspace_manifest(manifest_dir: str) -> WorkspaceManifest:
    """Read every manifest of *manifest_dir*; relative paths resolve against the recorded workspace root."""
    system_list: list[str] = []
    package_paths: Dict[str, str] = {}
    file_package_map: Dict[str, str] = {}
    if not os.path.isdir(manifest_dir):
        raise ValidationError(f"System design manifest directory not found or not a directory: {manifest_dir}")

    workspace_root = read_workspace_root(manifest_dir)
    package_source_paths: Dict[str, str] = {}
    anchor = workspace_root or manifest_dir

    for entry in sorted(os.listdir(manifest_dir)):
        if not entry.endswith(".yaml"):
            continue
        manifest_file = os.path.join(manifest_dir, entry)
        try:
            manifest_yaml = yaml_parser.load_config(manifest_file)

            # Load package map if available
            if "package_map" in manifest_yaml:
                package_paths.update(
                    {name: resolve_manifest_path(path, anchor) for name, path in manifest_yaml["package_map"].items()}
                )
            if manifest_yaml.get("source_map"):
                package_source_paths.update(
                    {name: resolve_manifest_path(path, anchor) for name, path in manifest_yaml["source_map"].items()}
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
    return WorkspaceManifest(
        design_files=system_list,
        package_paths=package_paths,
        package_source_paths=package_source_paths,
        file_package_map=file_package_map,
        workspace_root=workspace_root,
    )
