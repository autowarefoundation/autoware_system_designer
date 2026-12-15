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

"""Parameter values and parameter file paths of an instance in their resolved form."""

import logging
import os
from typing import TYPE_CHECKING, Any, Optional

from autoware_system_designer.common.exceptions import ParameterConfigurationError
from autoware_system_designer.common.parameter_types import coerce_numeric_value, normalize_type_name
from autoware_system_designer.common.source_location import SourceLocation, format_source

if TYPE_CHECKING:
    from autoware_system_designer.builder.config.config_registry import ConfigRegistry


logger = logging.getLogger(__name__)


class ParameterPaths:
    """Parameter values and parameter file paths of an instance in their resolved form."""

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
