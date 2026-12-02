#!/usr/bin/env python3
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

from setuptools import find_packages, setup

package_name = "autoware_system_designer_runtime"

setup(
    name=package_name,
    version="0.6.2",
    packages=find_packages(exclude=["test"]),
    # Default configuration files read from the package directory.
    package_data={package_name: ["config/*.yaml"]},
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        # PATH entry points beside the ros2 run console scripts under lib/<package>.
        (
            "bin",
            [
                "scripts/autoware-system-designer-launch",
                "scripts/autoware-system-designer-measure-analyze",
                "scripts/autoware-system-designer-replay",
            ],
        ),
    ],
    install_requires=["setuptools"],
    extras_require={"test": ["pytest"]},
    zip_safe=True,
    maintainer="Taekjin Lee",
    maintainer_email="taekjin.lee@tier4.jp",
    description="Launch-time runner supervising system_structure node processes",
    license="Apache License 2.0",
    entry_points={
        "console_scripts": [
            "autoware-system-designer-launch = autoware_system_designer_runtime.system_runner:main",
            "autoware-system-designer-measure-analyze = autoware_system_designer_runtime.measure_analyze:main",
            "autoware-system-designer-replay = autoware_system_designer_runtime.replay:main",
        ],
    },
)
