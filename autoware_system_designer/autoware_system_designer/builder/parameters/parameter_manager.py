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

import re
from typing import TYPE_CHECKING, Optional

from autoware_system_designer.common.source_location import SourceLocation
from autoware_system_designer.model.parameters import ParameterFileList, ParameterList

if TYPE_CHECKING:
    from autoware_system_designer.builder.instances.instances import Instance

from autoware_system_designer.builder.parameters.launch_parameters import LaunchParameters
from autoware_system_designer.builder.parameters.node_parameters import NodeParameters
from autoware_system_designer.builder.parameters.parameter_paths import ParameterPaths
from autoware_system_designer.builder.parameters.set_application import ParameterSetApplication
from autoware_system_designer.builder.parameters.substitution import ParameterSubstitution


class ParameterManager(
    ParameterSubstitution, LaunchParameters, ParameterPaths, ParameterSetApplication, NodeParameters
):
    """Parameters and parameter files of one instance.

    Holds what the instance is launched with: the values and files of its own design, those the parameter
    sets apply to it, and their substitutions resolved.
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

    def get_all_parameters(self):
        """Get all parameters."""
        return self.parameters.list

    def get_all_parameter_files(self):
        """Get all parameter files."""
        return self.parameter_files.list
