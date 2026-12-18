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

"""Directory contract of one exported system under <output_root>/exports/<name>/."""

import os
from dataclasses import dataclass

from autoware_system_designer.common.path_utils import validate_path_segment

# Artifacts manifest; sits beside the per-mode directories so no mode name can claim it.
ARTIFACTS_FILENAME = "deployment.json"
# Packages of each compute unit per mode.
UNIT_PACKAGES_FILENAME = "unit_packages.json"


@dataclass(frozen=True)
class ExportLayout:
    """Path scheme shared by the build, the generators, and export consumers."""

    output_root_dir: str
    system_name: str

    def __post_init__(self) -> None:
        validate_path_segment(self.system_name, "system name")

    @property
    def exports_dir(self) -> str:
        return os.path.join(self.output_root_dir, "exports", self.system_name)

    @property
    def launcher_dir(self) -> str:
        return os.path.join(self.exports_dir, "launcher/")

    @property
    def launcher_dir_in_package(self) -> str:
        """Launcher tree, relative to the package share directory."""
        return f"exports/{self.system_name}/launcher"

    @property
    def subsystem_dir_in_package(self) -> str:
        """Subsystem files of the system components per mode, relative to the package share directory."""
        return f"exports/{self.system_name}/subsystem"

    @property
    def subsystem_dir(self) -> str:
        return os.path.join(self.output_root_dir, self.subsystem_dir_in_package)

    @property
    def latency_dir(self) -> str:
        """Reference system measurements the design is compared against."""
        return os.path.join(self.exports_dir, "latency/")

    @property
    def config_dir_in_package(self) -> str:
        """Parameter files of a subsystem launch file, relative to the package share directory."""
        return f"exports/{self.system_name}/config"

    @property
    def config_dir(self) -> str:
        return os.path.join(self.output_root_dir, self.config_dir_in_package)

    @property
    def domain_bridge_dir_in_package(self) -> str:
        """Generated domain bridge configurations per mode, relative to the package share directory."""
        return f"exports/{self.system_name}/domain_bridge"

    @property
    def domain_bridge_dir(self) -> str:
        return os.path.join(self.output_root_dir, self.domain_bridge_dir_in_package)

    @property
    def parameter_set_dir(self) -> str:
        return os.path.join(self.exports_dir, "parameter_set/")

    @property
    def system_structure_dir(self) -> str:
        return os.path.join(self.exports_dir, "system_structure/")

    @property
    def artifacts_manifest(self) -> str:
        return os.path.join(self.exports_dir, ARTIFACTS_FILENAME)

    @property
    def unit_packages_file(self) -> str:
        return os.path.join(self.exports_dir, UNIT_PACKAGES_FILENAME)
