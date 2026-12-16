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

"""Resolution of the substitutions in the parameter values and parameter file paths of an instance."""

import logging
from typing import Any, Dict, Optional

from autoware_system_designer.builder.parameters.debug_switch import debug_switch
from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.parameter_types import canonical_type_name, read_untyped_text, scalar_text
from autoware_system_designer.common.source_location import SourceLocation, format_source
from autoware_system_designer.model.config import DEBUG_LEVELS

logger = logging.getLogger(__name__)


class ParameterSubstitution:
    """Resolution of the substitutions in the parameter values and parameter file paths of an instance."""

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
