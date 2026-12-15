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

"""Parameters a node takes from its own design: declared values, parameter files and their contents."""

import logging
import os
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from autoware_system_designer.builder.parameters.param_file import (
    existing_parameter_file,
    flatten_parameters,
    wildcard_parameters,
)
from autoware_system_designer.common.exceptions import ParameterConfigurationError
from autoware_system_designer.common.parameter_types import has_substitution
from autoware_system_designer.common.source_location import SourceLocation, format_source, source_from_config
from autoware_system_designer.model.parameters import ParameterType
from autoware_system_designer.parser.yaml_parser import yaml_parser

if TYPE_CHECKING:
    from autoware_system_designer.builder.config.config_registry import ConfigRegistry

from autoware_system_designer.builder.parameters.launch_parameters import _has_substitution

logger = logging.getLogger(__name__)


class NodeParameters:
    """Parameters a node takes from its own design: declared values, parameter files and their contents."""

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

        existing = existing_parameter_file(resolved_path, config_registry)
        if existing:
            return existing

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

            ros_params = wildcard_parameters(data)
            if not ros_params:
                return

            flattened_params = flatten_parameters(ros_params)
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
