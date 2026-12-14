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

import logging
import os
import re
from typing import TYPE_CHECKING, Any, Collection, Dict, List, Optional

from autoware_system_designer.builder.parameters.debug_switch import debug_switch
from autoware_system_designer.builder.parameters.parameter_resolver import VAR_PATTERN
from autoware_system_designer.common.exceptions import ParameterConfigurationError, ValidationError
from autoware_system_designer.common.parameter_types import (
    canonical_type_name,
    coerce_numeric_value,
    has_substitution,
    normalize_type_name,
    read_untyped_text,
    scalar_text,
)
from autoware_system_designer.common.source_location import SourceLocation, format_source, source_from_config
from autoware_system_designer.model.config import DEBUG_LEVELS
from autoware_system_designer.model.execution import LaunchState
from autoware_system_designer.model.export_schema import LauncherParamFileData, LauncherParamValueData
from autoware_system_designer.model.namespace import (
    is_root_namespace,
    namespace_path_is_descendant,
    namespace_paths_equal,
    node_group_pattern_matches,
    resolve_common_namespace_from_paths,
)
from autoware_system_designer.model.parameters import (
    ParameterFileList,
    ParameterList,
    ParameterType,
    parameter_type_to_str,
)
from autoware_system_designer.parser.yaml_parser import yaml_parser

if TYPE_CHECKING:
    from autoware_system_designer.builder.config.config_registry import ConfigRegistry
    from autoware_system_designer.builder.instances.instances import Instance

logger = logging.getLogger(__name__)
# $(find-pkg-share <name>) with a plain package name; a nested substitution in the name is resolved at launch.
_FIND_PKG_SHARE_PATTERN = re.compile(r"\$\(find-pkg-share\s+([^()$\s]+)\s*\)")


def _has_substitution(path: Optional[str]) -> bool:
    """Whether a resolved path still carries a substitution."""
    return bool(path) and "$(" in path


def _has_launch_time_substitution(path: Optional[str], known_packages: Optional[Collection[str]] = None) -> bool:
    """Whether a resolved path carries a substitution the build cannot expand.

    find-pkg-share of a plain name is expandable when the package is known; without a package
    list every plain name counts as known.
    """

    def expandable(match: "re.Match[str]") -> str:
        return "" if known_packages is None or match.group(1) in known_packages else match.group(0)

    return _has_substitution(_FIND_PKG_SHARE_PATTERN.sub(expandable, path or ""))


class ParameterManager:
    """Manages parameter operations for Instance objects.

    This class handles:
    1. Applying parameters from parameter sets to target instances
    2. Initializing node parameters from configuration
    3. Managing parameter values and parameters
    4. Resolving parameter file paths with package prefixes
    """

    def __init__(self, instance: "Instance", parameter_resolver=None):
        self.instance = instance
        self.parameter_resolver = parameter_resolver
        self.parameters: ParameterList = ParameterList()
        self.parameter_files: ParameterFileList = ParameterFileList()
        self.input_topic_pattern = re.compile(r"\$\{input\s+([^}]+)\}")
        self.output_topic_pattern = re.compile(r"\$\{output\s+([^}]+)\}")
        self.parameter_pattern = re.compile(r"\$\{parameter\s+([^}]+)\}")
        self.debug_pattern = re.compile(r"\$\{debug(?:\s+([^}]*))?\}")
        # Debug level a ${debug ...} resolves at; None for the one of the system
        self._debug_level: Optional[str] = None
        self._substitution_source_context: Optional[SourceLocation] = None

    # =========================================================================
    # Public API Methods
    # =========================================================================

    def resolve_substitutions(self, input_string: str, source: Optional[SourceLocation] = None) -> str:
        """Resolve all substitutions in a string.

        Handles:
        1. ${input topic_name}
        2. ${output topic_name}
        3. ${debug [output ...]}
        4. ${parameter param_name}
        5. $(var ...), $(env ...), $(find-pkg-share ...) if resolver is available

        The elements of a list value are resolved one by one.
        """
        if isinstance(input_string, list):
            return [self.resolve_substitutions(element, source) for element in input_string]
        if not input_string or not isinstance(input_string, str):
            return input_string

        prev_ctx = self._substitution_source_context
        self._substitution_source_context = source
        try:
            resolved_value = input_string

            # 1. Resolve ${input ...}
            resolved_value = self._resolve_input_topic_string(resolved_value)

            # 2. Resolve ${output ...}
            resolved_value = self._resolve_output_topic_string(resolved_value)

            # 3. Resolve ${debug ...}
            resolved_value = self.debug_pattern.sub(self._resolve_debug_match, resolved_value)

            # 4. Resolve ${parameter ...}
            resolved_value = self._resolve_parameter_string(resolved_value)

            # 5. Resolve global/env vars if resolver exists
            if self.parameter_resolver:
                resolved_value = self.parameter_resolver.resolve_string(resolved_value, source=source)

            return resolved_value
        finally:
            self._substitution_source_context = prev_ctx

    def get_all_parameters(self):
        """Get all parameters."""
        return self.parameters.list

    def get_all_parameter_files(self):
        """Get all parameter files."""
        return self.parameter_files.list

    @staticmethod
    def _extract_used_system_args(value: Any, available_args: set[str]) -> set[str]:
        if not isinstance(value, str):
            return set()

        used_args = set()
        for arg_name in VAR_PATTERN.findall(value):
            if arg_name in available_args:
                used_args.add(arg_name)
        return used_args

    @classmethod
    def collect_component_required_system_args(
        cls, nodes: List[Dict[str, Any]], system_args: Optional[List[str]]
    ) -> List[str]:
        """Collect system args actually consumed by the component's launch payload.

        Args:
            nodes: Launcher node dictionaries (serialized or runtime-extracted).
            system_args: Full list of available system/deployment argument names.

        Returns:
            Ordered subset of `system_args` required by this component.
        """
        if not system_args:
            return []

        available_args = set(system_args)
        required = set()
        launch_param_types = {"DEFAULT", "DEFAULT_FILE", "MODE", "OVERRIDE"}

        for node in nodes:
            required |= cls._extract_used_system_args(node.get("args"), available_args)

            for param_file in node.get("param_files", []):
                required |= cls._extract_used_system_args(param_file.get("path"), available_args)

            for param in node.get("param_values", []):
                param_type = param.get("parameter_type", {})
                param_type_name = param_type.get("name") if isinstance(param_type, dict) else str(param_type)
                param_name = param.get("name")
                is_ros2_file = node.get("launch_state") == LaunchState.ROS2_LAUNCH_FILE
                if (
                    is_ros2_file
                    and param_type_name in launch_param_types
                    and isinstance(param_name, str)
                    and param_name in available_args
                ):
                    required.add(param_name)

                required |= cls._extract_used_system_args(param.get("value"), available_args)

            for param in node.get("global_parameters", []):
                required |= cls._extract_used_system_args(param.get("value"), available_args)

        return [arg for arg in system_args if arg in required]

    def get_parameters_for_launch(self) -> List[LauncherParamValueData]:
        """Get all parameters for launcher generation.

        Returns list of parameter dicts with name, value, and parameter_type.
        Global parameters are returned first (applied first in launcher), followed by other parameters.
        Higher priority parameters will override lower priority ones.
        """
        result: List[LauncherParamValueData] = []

        # Priority order: a smaller enum value is lower priority and comes earlier in the launcher.
        ordered = sorted(self.parameters.list, key=lambda x: x.parameter_type.value)

        # ROS parameter files cannot represent empty arrays; an empty-list value
        # crashes the rcl parser at node startup. Entries with empty-list values
        # are never emitted, and when the effective (highest-priority) value of a
        # name is empty, every entry of that name is omitted so the node's
        # declared default applies.
        def _is_empty_list(value: Any) -> bool:
            return isinstance(value, (list, tuple)) and len(value) == 0

        effective: Dict[str, Any] = {}
        for param in ordered:
            if param.value is not None:
                effective[param.name] = param.value
        omitted_names = {name for name, value in effective.items() if _is_empty_list(value)}
        for name in omitted_names:
            logger.debug(f"Parameter '{name}' resolves to an empty list; omitted so the node default applies.")

        # Add regular parameters
        for param in ordered:
            if param.name in omitted_names or _is_empty_list(param.value):
                continue
            if param.value is not None:
                entry: LauncherParamValueData = {
                    "name": param.name,
                    "value": param.value,
                    "type": param.data_type,
                    "parameter_type": parameter_type_to_str(param.parameter_type),
                }
                # Present only for a value whose substitutions are text.
                if not param.allow_substs:
                    entry["allow_substs"] = False
                result.append(entry)

        return result

    def get_parameter_files_for_launch(self) -> List[LauncherParamFileData]:
        """Get all parameter files for launcher generation.

        Returns list of parameter file dicts with name, path, allow_substs, and parameter_type.
        """
        result: List[LauncherParamFileData] = []
        for param_file in self.parameter_files.list:
            resolved_path = self._resolve_parameter_file_path(
                param_file.path, self._get_package_name(), param_file.is_override
            )
            # Default files are expanded into individual values, except those only resolvable at launch time.
            if param_file.parameter_type == ParameterType.DEFAULT_FILE and not self._is_launch_time_path(resolved_path):
                continue
            result.append(
                {
                    "name": param_file.name,
                    "path": resolved_path,
                    "allow_substs": param_file.allow_substs,
                    "parameter_type": parameter_type_to_str(param_file.parameter_type),
                }
            )
        return result

    def _is_launch_time_path(self, path: Optional[str]) -> bool:
        """Whether a parameter file is loaded at launch: its path keeps a substitution the build cannot expand."""
        known = self.parameter_resolver.package_paths if self.parameter_resolver else None
        return _has_launch_time_substitution(path, known)

    def get_launch_time_parameter_files(self) -> List[LauncherParamFileData]:
        """Get parameter files whose path keeps launch-time substitutions, in priority order.

        Such files cannot be expanded at build time, so the launcher loads them as files.
        """
        result: List[LauncherParamFileData] = []
        for param_file in sorted(self.parameter_files.list, key=lambda x: x.parameter_type.value):
            resolved_path = self._resolve_parameter_file_path(
                param_file.path, self._get_package_name(), param_file.is_override
            )
            if not self._is_launch_time_path(resolved_path):
                continue
            result.append(
                {
                    "name": param_file.name,
                    "path": resolved_path,
                    "allow_substs": param_file.allow_substs,
                    "parameter_type": parameter_type_to_str(param_file.parameter_type),
                }
            )
        return result

    def resolve_all_parameters(self):
        """Resolve any remaining substitutions in all parameters and parameter files."""
        # Resolve all parameter values
        for param in self.parameters.list:
            if isinstance(param.value, (str, list)) and param.allow_substs:
                if isinstance(param.value, str) and self.debug_pattern.search(param.value):
                    param.debug_switch = self._debug_switch_values(param)
                resolved_value = self._resolved_value(param)
                if resolved_value != param.value:
                    param.assign(resolved_value, param.data_type)

        # Resolve all parameter file paths
        for param_file in self.parameter_files.list:
            if param_file.path and isinstance(param_file.path, str):
                resolved_path = self.resolve_substitutions(param_file.path, source=getattr(param_file, "source", None))

                if resolved_path != param_file.path:
                    param_file.path = resolved_path

    def _resolve_input_topic_string(self, input_string: str) -> str:
        """Resolve ${input port_name} substitutions."""
        if not input_string or not isinstance(input_string, str):
            return input_string
        return self.input_topic_pattern.sub(self._resolve_input_topic_match, input_string)

    def _resolve_input_topic_match(self, match) -> str:
        """Resolve a single ${input port_name} match."""
        port_name = match.group(1).strip()
        try:
            in_port = self.instance.link_manager.get_in_port(port_name)
            topic = in_port.get_topic()
            if topic:
                return topic
            else:
                return "none"
        except ValidationError:
            logger.warning(
                f"Input port not found for substitution: {port_name} in {self.instance.name}{format_source(self._substitution_source_context)}"
            )
            return match.group(0)  # Return original if not found

    def _resolve_output_topic_string(self, input_string: str) -> str:
        """Resolve ${output port_name} substitutions."""
        if not input_string or not isinstance(input_string, str):
            return input_string
        return self.output_topic_pattern.sub(self._resolve_output_topic_match, input_string)

    def _resolve_output_topic_match(self, match) -> str:
        """Resolve a single ${output port_name} match."""
        port_name = match.group(1).strip()
        try:
            out_port = self.instance.link_manager.get_out_port(port_name)
            topic = out_port.get_topic()
            if topic:
                return topic
            else:
                return "none"
        except ValidationError:
            logger.warning(
                f"Output port not found for substitution: {port_name} in {self.instance.name}{format_source(self._substitution_source_context)}"
            )
            return match.group(0)  # Return original if not found

    def _resolve_debug_match(self, match) -> str:
        """Resolve a single ${debug [output ...]} match to "true" or "false"."""
        names = (match.group(1) or "").split()
        value = debug_switch(self.instance, names, self._substitution_source_context, self._debug_level)
        return "true" if value else "false"

    def _resolved_value(self, param) -> Any:
        """Value with its substitutions resolved; a string without a type is read as launch reads it."""
        resolved_value = self.resolve_substitutions(param.value, source=getattr(param, "source", None))
        if not isinstance(resolved_value, str):
            return resolved_value
        if param.data_type == "bool" and resolved_value in ("true", "false"):
            return resolved_value == "true"
        if not canonical_type_name(param.data_type):
            return read_untyped_text(resolved_value)[0]
        return resolved_value

    def _debug_switch_values(self, param) -> Dict[str, Any]:
        """Value of a ${debug ...} parameter at each debug level up to the one of the system."""
        values: Dict[str, Any] = {}
        for level in DEBUG_LEVELS[: DEBUG_LEVELS.index(self.instance.debug_level) + 1]:
            self._debug_level = level
            try:
                values[level] = self._resolved_value(param)
            finally:
                self._debug_level = None
        return values

    def _resolve_parameter_string(self, input_string: str) -> str:
        """Resolve ${parameter param_name} substitutions."""
        if not input_string or not isinstance(input_string, str):
            return input_string
        return self.parameter_pattern.sub(self._resolve_parameter_match, input_string)

    def _resolve_parameter_match(self, match) -> str:
        """Resolve a single ${parameter param_name} match."""
        param_name = match.group(1).strip()
        # Look up parameter in self.parameters
        # We need to get the effective value of the parameter
        param_value = self.parameters.get_parameter(param_name)

        if param_value is not None:
            return scalar_text(param_value)
        else:
            logger.warning(
                f"Parameter not found for substitution: {param_name} in {self.instance.name}{format_source(self._substitution_source_context)}"
            )
            return match.group(0)  # Return original if not found

    def _get_package_name(self) -> Optional[str]:
        """Get package name from instance launch_manager."""
        if self.instance.entity_type == "node" and getattr(self.instance, "launch_manager", None):
            return self.instance.launch_manager.package_name
        return None

    def _normalize_parameter_value(
        self,
        param_value: Any,
        param_type: Any,
        source: Optional[SourceLocation],
    ) -> Any:
        type_name = normalize_type_name(param_type)
        if not type_name:
            return param_value
        try:
            return coerce_numeric_value(param_value, type_name)
        except ValueError as exc:
            raise ParameterConfigurationError(f"{exc}{format_source(source)}") from exc

    # =========================================================================
    # Parameter Path Resolution
    # =========================================================================

    def _resolve_parameter_file_path(
        self,
        path: str,
        package_name: Optional[str] = None,
        is_override: bool = False,
        config_registry: Optional["ConfigRegistry"] = None,
        resolver=None,
    ) -> str:
        """Resolve parameter file path with package prefix if needed.

        Args:
            path: The parameter file path
            package_name: The ROS package name for default parameters
            is_override: True for override parameter files, False for default
            config_registry: Registry to look up package paths
            resolver: Substitution scope to resolve against; defaults to the instance resolver

        Returns:
            Resolved path with package prefix if applicable
        """

        if path is None:
            raise ParameterConfigurationError(
                f"path is None. package_name: {package_name}, node_path: {self.instance.path}, path: {path}"
            )

        # Resolve any substitutions in the path first
        active_resolver = resolver or self.parameter_resolver
        if active_resolver:
            path = active_resolver.resolve_string(path)

        # If path is now absolute, return it
        if path.startswith("/"):
            return path

        # A leading substitution left unresolved ($(find-pkg-share ...), a launch-time $(var ...))
        # roots the path itself, so it is not relative to the node package.
        if path.startswith("$("):
            return path

        # Check if this is a default parameter file (not override)
        is_default_file = not is_override

        # If we have config_registry and it's a parameter file, try to resolve to absolute path
        if is_default_file and package_name and config_registry:
            pkg_path = config_registry.get_package_path(package_name)
            if pkg_path:
                resolved_path = os.path.join(pkg_path, path)
                if os.path.exists(resolved_path):
                    return resolved_path

                # Fallback: Check if it's a generated file in install directory
                # This handles cases where config files are generated during build (e.g. from schema)
                # and are not present in the source directory.
                try:
                    # Iterate up to find a directory containing 'src' and 'install' (workspace root)
                    current_dir = pkg_path
                    workspace_root = None
                    while len(current_dir) > 1:
                        if os.path.exists(os.path.join(current_dir, "src")) and os.path.exists(
                            os.path.join(current_dir, "install")
                        ):
                            workspace_root = current_dir
                            break
                        current_dir = os.path.dirname(current_dir)

                    if workspace_root:
                        # Construct install path: install/<package>/share/<package>/<path>
                        install_path = os.path.join(
                            workspace_root, "install", package_name, "share", package_name, path
                        )
                        if os.path.exists(install_path):
                            logger.debug(f"Resolved generated parameter file in install: {install_path}")
                            return install_path
                except Exception as e:
                    logger.debug(f"Failed to resolve fallback path: {e}")

                return resolved_path

        # For parameter files without registry (or fallback), add package prefix for launch file
        if is_default_file and package_name:
            return f"$(find-pkg-share {package_name})/{path}"

        # For overrides or when no package name, return as-is
        return path

    # =========================================================================
    # Parameter Application (from parameter sets)
    # =========================================================================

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

    # =========================================================================
    # Node Finding (helper methods for parameter application)
    # =========================================================================

    def find_matching_nodes(self, target_path: str) -> List["Instance"]:
        """Find all nodes matching the absolute namespace path in the current instance's subtree.

        Args:
            target_path: Absolute namespace path or glob pattern
                (e.g., "/perception/object_recognition/node_tracker", "/*")
        Returns:
            List of matching Instance objects (nodes)
        """
        matches = []
        has_wildcard = any(ch in target_path for ch in ["*", "?", "["])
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

    # =========================================================================
    # Node Parameter Initialization
    # =========================================================================

    def initialize_node_parameters(self, config_registry: Optional["ConfigRegistry"] = None):
        """Initialize parameters for node entity during node configuration.
        This method initializes both default parameter_files and default parameters
        from the node's configuration file.
        """
        if self.instance.entity_type != "node":
            return

        package_name = None
        if self.instance.configuration and hasattr(self.instance.configuration, "package_name"):
            package_name = self.instance.configuration.package_name

        # 1. Resolve param_values first: they are the node's launch-arg scope, so the node's own
        # param files resolve their $(var ...) against them. The scope is a private copy, keeping
        # one node's values out of its siblings' resolution.
        resolved_param_values = self._resolve_node_param_values()
        node_resolver = self.parameter_resolver
        if resolved_param_values and node_resolver:
            node_resolver = node_resolver.copy()
            for entry in resolved_param_values:
                node_resolver.variable_map[entry["name"]] = str(entry["value"])

        # 2. Set default parameter_files from node configuration
        # Use new param_files field, fallback to parameter_files is handled in parser
        if hasattr(self.instance.configuration, "param_files") and self.instance.configuration.param_files:
            for idx, cfg_param in enumerate(self.instance.configuration.param_files):
                param_name = cfg_param.name
                param_value = cfg_param.path

                cfg_source = source_from_config(self.instance.configuration, f"/param_files/{idx}")

                if param_name is None or param_value is None:
                    raise ParameterConfigurationError(
                        f"param_name or param_value is None. path: {self.instance.path}, param_files: {self.instance.configuration.param_files}"
                    )

                # Resolve parameter file path if resolver is available
                if node_resolver:
                    param_value = node_resolver.resolve_parameter_file_path(param_value, source=cfg_source)

                # Add to parameter_files list
                self.parameter_files.add_parameter_file(
                    param_name,
                    param_value,
                    allow_substs=cfg_param.allow_substs,
                    is_override=False,
                    parameter_type=ParameterType.DEFAULT_FILE,
                    source=cfg_source,
                )

                # Load individual parameters from this file
                self._load_parameters_from_file(
                    param_value,
                    package_name=package_name,
                    is_override=False,  # Node configuration parameter files are defaults
                    config_registry=config_registry,
                    source=cfg_source,
                    resolver=node_resolver,
                    allow_substs=cfg_param.allow_substs,
                )

        # 3. Set default parameters from node parameters
        for entry in resolved_param_values:
            self.parameters.set_parameter(
                entry["name"],
                entry["value"],
                data_type=entry["type"],
                allow_substs=True,
                parameter_type=ParameterType.DEFAULT,  # These are default parameters
                source=entry["source"],
            )

    def _resolve_node_param_values(self) -> List[Dict[str, Any]]:
        """Resolve the node's param_values against the inherited substitution scope.

        Entries whose value normalizes to None are dropped; the survivors both seed the
        node's variable scope and become its DEFAULT parameters.
        """
        # Use new param_values field, fallback to parameters is handled in parser
        if not (hasattr(self.instance.configuration, "param_values") and self.instance.configuration.param_values):
            return []

        resolved: List[Dict[str, Any]] = []
        for idx, cfg_param in enumerate(self.instance.configuration.param_values):
            param_name = cfg_param.name
            param_value = cfg_param.value
            param_type = cfg_param.type

            cfg_source = source_from_config(self.instance.configuration, f"/param_values/{idx}")

            if param_name is None or param_value is None:
                raise ParameterConfigurationError(
                    f"param_name or param_value is None. path: {self.instance.path}, param_values: {self.instance.configuration.param_values}"
                )

            # Resolve parameter value if resolver is available
            if self.parameter_resolver:
                param_value = self.parameter_resolver.resolve_parameter_value(param_value, source=cfg_source)

            param_value = self._normalize_parameter_value(param_value, param_type, cfg_source)

            # Only set if a default value is provided
            if param_value is None:
                continue

            resolved.append({"name": param_name, "value": param_value, "type": param_type, "source": cfg_source})

        return resolved

    def _flatten_parameters(self, params: Dict[str, Any], parent_key: str = "", separator: str = ".") -> Dict[str, Any]:
        """Flatten nested dictionary into dot-separated keys.

        Args:
            params: The dictionary to flatten
            parent_key: Key prefix for recursion
            separator: Separator for keys

        Returns:
            Dict with flattened keys
        """
        items = {}
        for k, v in params.items():
            new_key = f"{parent_key}{separator}{k}" if parent_key else k

            if isinstance(v, dict):
                items.update(self._flatten_parameters(v, new_key, separator))
            else:
                items[new_key] = v
        return items

    def _resolve_existing_parameter_file_path(
        self,
        file_path: str,
        package_name: Optional[str],
        is_override: bool,
        config_registry: "ConfigRegistry",
        source: Optional[SourceLocation],
        resolver=None,
    ) -> Optional[str]:
        """Resolve a parameter file path to an existing absolute path (for visualization/template generation).

        This is used for *loading* parameter YAML contents. It intentionally returns None when the
        path can't be resolved to an existing absolute file.
        """

        resolved_path = self._resolve_parameter_file_path(
            file_path, package_name, is_override, config_registry, resolver=resolver
        )

        # Only load when resolved to an absolute filesystem path with no remaining substitutions.
        if not resolved_path or _has_substitution(resolved_path) or not os.path.isabs(resolved_path):
            logger.debug(
                f"Skipping parameter file load for {file_path}: Could not resolve to absolute path ({resolved_path})"
            )
            return None

        if os.path.exists(resolved_path):
            return resolved_path

        # Install share not populated yet: the same file in the package source.
        candidate = config_registry.source_counterpart(resolved_path)
        if candidate and os.path.exists(candidate):
            logger.debug(f"Resolved parameter file in the package source: {candidate}")
            return candidate

        logger.warning(f"Parameter file not found: {resolved_path}{format_source(source)}")
        return None

    def _load_parameters_from_file(
        self,
        file_path: str,
        package_name: Optional[str] = None,
        is_override: bool = True,
        config_registry: Optional["ConfigRegistry"] = None,
        parameter_type: Optional[ParameterType] = None,
        source: Optional[SourceLocation] = None,
        resolver=None,
        allow_substs: bool = True,
    ):
        """Load parameters from a YAML file and add them to the parameter list.

        Without allow_substs the values stay as written: a substitution in them is text.
        """
        if not config_registry:
            logger.debug(f"Skipping parameter file load for {file_path}: No config_registry provided")
            return

        try:
            existing_path = self._resolve_existing_parameter_file_path(
                file_path,
                package_name,
                is_override,
                config_registry,
                source,
                resolver=resolver,
            )
            if not existing_path:
                return

            logger.debug(f"Loading parameters from file: {existing_path}")
            data = yaml_parser.load_config(existing_path)
            if not data:
                return

            # Simplified contract: parameter files target only '/**'.
            global_section = data.get("/**") if isinstance(data, dict) else None
            ros_params = global_section.get("ros__parameters") if isinstance(global_section, dict) else None
            if not ros_params:
                return

            flattened_params = self._flatten_parameters(ros_params)
            effective_type = parameter_type or (
                ParameterType.OVERRIDE_FILE if is_override else ParameterType.DEFAULT_FILE
            )

            if effective_type not in (ParameterType.DEFAULT_FILE, ParameterType.OVERRIDE_FILE, ParameterType.MODE_FILE):
                return

            active_resolver = (resolver or self.parameter_resolver) if allow_substs else None
            for p_name, p_value in flattened_params.items():
                # The file types its values; text holding a substitution is typed once substituted.
                is_text = isinstance(p_value, str) and not (allow_substs and has_substitution(p_value))
                if active_resolver:
                    p_value = active_resolver.resolve_parameter_value(p_value, source=source)
                self.parameters.set_parameter(
                    p_name,
                    p_value,
                    data_type="string" if is_text else None,
                    allow_substs=allow_substs,
                    parameter_type=effective_type,
                    source=source,
                )
        except Exception as e:
            logger.warning(f"Failed to load parameters from file {file_path}: {e}{format_source(source)}")
