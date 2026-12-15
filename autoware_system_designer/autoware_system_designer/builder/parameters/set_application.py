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

"""Application of parameter set entries to the nodes they target."""

import logging
from typing import TYPE_CHECKING, List, Optional

from autoware_system_designer.common.source_location import SourceLocation, format_source
from autoware_system_designer.model.namespace import (
    has_path_wildcard,
    is_root_namespace,
    namespace_path_is_descendant,
    namespace_paths_equal,
    node_group_pattern_matches,
    resolve_common_namespace_from_paths,
)
from autoware_system_designer.model.parameters import ParameterType

if TYPE_CHECKING:
    from autoware_system_designer.builder.config.config_registry import ConfigRegistry
    from autoware_system_designer.builder.instances.instances import Instance


logger = logging.getLogger(__name__)


class ParameterSetApplication:
    """Application of parameter set entries to the nodes they target."""

    def apply_node_parameters(
        self,
        node_path: str,
        param_files: list,
        param_values: list,
        config_registry: Optional["ConfigRegistry"] = None,
        file_parameter_type: ParameterType = ParameterType.OVERRIDE_FILE,
        direct_parameter_type: ParameterType = ParameterType.OVERRIDE,
        source: Optional[SourceLocation] = None,
        parameter_file_sources: Optional[List[SourceLocation]] = None,
        parameter_sources: Optional[List[SourceLocation]] = None,
        resolver=None,
        resolved: bool = False,
    ):
        """Apply parameters directly to a target node using new parameter set format.

        This method finds a node by its absolute namespace and applies both param_files
        and param_values directly to it. Parameters will override param_files.

        Args:
            node_path: Absolute namespace path to the target node
                           (e.g., "/perception/object_recognition/node_tracker")
            param_files: List of parameter file mappings
                            (e.g., [{"model_param_path": "path/to/file.yaml"}])
            param_values: List of direct parameters
                           (e.g., [{"name": "build_only", "type": "bool", "value": false}])
            config_registry: Registry for resolving paths
            file_parameter_type: ParameterType for parameters loaded from files
            direct_parameter_type: ParameterType for directly specified parameters
            resolver: Substitution scope of the parameter set; defaults to the instance resolver
            resolved: Whether the files and values are already resolved in that scope
        """
        # Handle global parameters (root node)
        if is_root_namespace(node_path):
            self.apply_parameters_to_all_nodes(
                param_files,
                param_values,
                config_registry,
                file_parameter_type,
                direct_parameter_type,
                parameter_file_sources=parameter_file_sources,
                parameter_sources=parameter_sources,
                resolver=resolver,
                resolved=resolved,
            )
            return

        target_instances = self.find_matching_nodes(node_path)
        if not target_instances:
            logger.warning(f"Target node not found: {node_path}{format_source(source)}")
            return

        for target_instance in target_instances:
            logger.info(f"Applying parameters to node: {node_path} (instance: {target_instance.name})")
            self._apply_parameters_to_instance(
                target_instance,
                param_files,
                param_values,
                config_registry,
                file_parameter_type,
                direct_parameter_type,
                parameter_file_sources=parameter_file_sources,
                parameter_sources=parameter_sources,
                resolver=resolver,
                resolved=resolved,
            )

    def apply_parameters_to_all_nodes(
        self,
        param_files: list,
        param_values: list,
        config_registry: Optional["ConfigRegistry"] = None,
        file_parameter_type: ParameterType = ParameterType.OVERRIDE_FILE,
        direct_parameter_type: ParameterType = ParameterType.OVERRIDE,
        *,
        parameter_file_sources: Optional[List[SourceLocation]] = None,
        parameter_sources: Optional[List[SourceLocation]] = None,
        resolver=None,
        resolved: bool = False,
    ):
        """Apply parameters to all nodes in the instance tree.

        Args:
            param_files: List of parameter file mappings
            param_values: List of direct parameters
            config_registry: Registry for resolving paths
            file_parameter_type: ParameterType for parameters loaded from files
            direct_parameter_type: ParameterType for directly specified parameters
        """
        logger.info("Applying parameters to all nodes (global scope)")

        # Start from the root deployment instance
        root_instance = self.instance
        while root_instance.parent is not None:
            root_instance = root_instance.parent

        self._apply_parameters_recursive(
            root_instance,
            param_files,
            param_values,
            config_registry,
            file_parameter_type,
            direct_parameter_type,
            parameter_file_sources=parameter_file_sources,
            parameter_sources=parameter_sources,
            resolver=resolver,
            resolved=resolved,
        )

    def _apply_parameters_recursive(
        self,
        instance,
        param_files,
        param_values,
        config_registry,
        file_parameter_type,
        direct_parameter_type,
        *,
        parameter_file_sources=None,
        parameter_sources=None,
        resolver=None,
        resolved=False,
    ):
        """Recursively apply parameters to instance tree."""
        if instance.entity_type == "node":
            self._apply_parameters_to_instance(
                instance,
                param_files,
                param_values,
                config_registry,
                file_parameter_type,
                direct_parameter_type,
                parameter_file_sources=parameter_file_sources,
                parameter_sources=parameter_sources,
                resolver=resolver,
                resolved=resolved,
            )

        for child in instance.children.values():
            self._apply_parameters_recursive(
                child,
                param_files,
                param_values,
                config_registry,
                file_parameter_type,
                direct_parameter_type,
                parameter_file_sources=parameter_file_sources,
                parameter_sources=parameter_sources,
                resolver=resolver,
                resolved=resolved,
            )

    def _apply_parameters_to_instance(
        self,
        target_instance,
        param_files: list,
        param_values: list,
        config_registry: Optional["ConfigRegistry"] = None,
        file_parameter_type: ParameterType = ParameterType.OVERRIDE_FILE,
        direct_parameter_type: ParameterType = ParameterType.OVERRIDE,
        *,
        parameter_file_sources: Optional[List[SourceLocation]] = None,
        parameter_sources: Optional[List[SourceLocation]] = None,
        resolver=None,
        resolved: bool = False,
    ):
        """Apply parameters directly to a target instance object.

        The files and values resolve in *resolver*, the scope of the parameter set that gives them;
        with *resolved* they are already resolved there. File contents always resolve in *resolver*.
        """
        resolver = resolver or self.parameter_resolver

        # Apply parameter files first (as overrides, not defaults)
        if param_files:
            for idx, param_file_mapping in enumerate(param_files):
                pf_source = None
                if parameter_file_sources and idx < len(parameter_file_sources):
                    pf_source = parameter_file_sources[idx]
                for param_name, param_path in param_file_mapping.items():
                    # Resolve parameter file path if resolver is available
                    if resolver and not resolved:
                        param_path = resolver.resolve_parameter_file_path(param_path, source=pf_source)

                    # A file given for a name of the node takes the substitution setting of that name.
                    allow_substs = target_instance.parameter_manager.parameter_files.allows_substs(param_name)
                    target_instance.parameter_manager.parameter_files.add_parameter_file(
                        param_name,
                        param_path,
                        allow_substs=allow_substs,
                        is_override=True,  # Parameter set parameter files are overrides
                        parameter_type=file_parameter_type,
                        source=pf_source,
                    )

                    # Load parameters from this file for visualization
                    target_instance.parameter_manager._load_parameters_from_file(
                        param_path,
                        is_override=True,
                        config_registry=config_registry,
                        parameter_type=file_parameter_type,
                        source=pf_source,
                        resolver=resolver,
                        allow_substs=allow_substs,
                    )

        # Apply parameters (these override parameter files)
        if param_values:
            for idx, param in enumerate(param_values):
                p_source = None
                if parameter_sources and idx < len(parameter_sources):
                    p_source = parameter_sources[idx]
                param_name = param.get("name")
                param_value = param.get("value")
                explicit_type = param.get("type")

                # Resolve parameter value if resolver is available
                if resolver and not resolved:
                    param_value = resolver.resolve_parameter_value(param_value, source=p_source)

                param_type = explicit_type
                param_value = self._normalize_parameter_value(param_value, param_type, p_source)

                target_instance.parameter_manager.parameters.set_parameter(
                    param_name,
                    param_value,
                    data_type=param_type,
                    allow_substs=True,
                    parameter_type=direct_parameter_type,  # Parameter set overrides
                    source=p_source,
                )

    def find_matching_nodes(self, target_path: str) -> List["Instance"]:
        """Find all nodes matching the absolute namespace path in the current instance's subtree.

        Args:
            target_path: Absolute namespace path or glob pattern
                (e.g., "/perception/object_recognition/node_tracker", "/*")
        Returns:
            List of matching Instance objects (nodes)
        """
        matches = []
        has_wildcard = has_path_wildcard(target_path)
        target_namespace_prefix = resolve_common_namespace_from_paths([target_path]) if has_wildcard else None
        target_namespace_path = f"/{'/'.join(target_namespace_prefix)}" if target_namespace_prefix else ""

        # Helper for recursive search
        def _search(inst):

            if inst.entity_type == "node":
                if has_wildcard:
                    if node_group_pattern_matches(target_path, inst.path):
                        matches.append(inst)
                elif namespace_paths_equal(inst.path, target_path):
                    matches.append(inst)

            # Optimization: only traverse if target could be deeper
            # i.e., target_path starts with current namespace
            # OR current namespace is root "/"
            # OR current namespace is a prefix of target

            should_traverse = is_root_namespace(inst.path)
            if not should_traverse:
                candidate_path = target_namespace_path if has_wildcard else target_path
                should_traverse = is_root_namespace(candidate_path) or namespace_path_is_descendant(
                    candidate_path,
                    inst.path,
                    include_self=True,
                )

            if should_traverse:
                for child in inst.children.values():
                    _search(child)

        _search(self.instance)
        return matches
