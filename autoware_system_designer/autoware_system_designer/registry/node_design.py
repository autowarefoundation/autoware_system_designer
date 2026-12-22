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

"""One node design read on its own, a variant merged onto its base."""

import os
from pathlib import Path
from typing import Callable, List, Optional, Sequence

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.path_utils import canonical_path, owning_package
from autoware_system_designer.model.config import ConfigSubType, NodeConfig
from autoware_system_designer.parser.data_parser import ConfigParser
from autoware_system_designer.parser.data_validator import split_package_qualifier
from autoware_system_designer.registry.config_registry import ConfigRegistry


class BaseNotFoundError(ValidationError):
    """No searched design file declares the base of a variant."""


def _base_candidates(variant: NodeConfig, design_files: Sequence[str]) -> List[str]:
    """Files among *design_files* that declare the base of *variant*."""
    package, name = split_package_qualifier(variant.base)
    file_name = f"{name.removesuffix('.node')}.node.yaml"
    own_path = canonical_path(str(variant.file_path))
    return [
        path
        for path in design_files
        if Path(path).name == file_name
        and canonical_path(path) != own_path
        and (package is None or owning_package(path)[0] == package)
    ]


def _merged_onto_base(variant: NodeConfig, base_files: Sequence[str]) -> NodeConfig:
    own_path = str(variant.file_path)
    packages = {path: owning_package(path)[0] for path in (own_path, *base_files)}
    registry = ConfigRegistry(
        list(packages),
        file_package_map={path: package for path, package in packages.items() if package},
        anchor_dir=os.path.dirname(own_path),
    )
    package = packages[own_path]
    return registry.get_node(f"{package}/{variant.name}" if package else variant.name)


def load_node_design(
    node_yaml_path: str,
    package_files: Sequence[str] = (),
    workspace_files: Optional[Callable[[], Sequence[str]]] = None,
) -> NodeConfig:
    """Read a node design file.

    The base of a variant is looked up in *package_files*, the designs of its package, then in the
    files *workspace_files* returns; BaseNotFoundError when neither declares it.
    """
    config = ConfigParser().parse_entity_file(node_yaml_path)
    if not isinstance(config, NodeConfig):
        raise ValidationError(f"Expected a node config file, got '{config.entity_type}': {node_yaml_path}")
    if config.sub_type != ConfigSubType.VARIANT:
        return config
    base_files = _base_candidates(config, package_files)
    if not base_files and workspace_files is not None:
        base_files = _base_candidates(config, workspace_files())
    if not base_files:
        raise BaseNotFoundError(f"The base of {config.full_name} is not found: {config.base}")
    return _merged_onto_base(config, base_files)
