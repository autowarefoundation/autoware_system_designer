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

"""Parameters and parameter files of an instance as its launcher takes them."""

import logging
import re
from typing import Any, Collection, Dict, List, Optional

from autoware_system_designer.model.export_schema import LauncherParamFileData, LauncherParamValueData
from autoware_system_designer.model.parameters import ParameterType, parameter_type_to_str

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


class LaunchParameters:
    """Parameters and parameter files of an instance as its launcher takes them."""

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
