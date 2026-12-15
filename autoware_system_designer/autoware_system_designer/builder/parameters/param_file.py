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

"""Reading of ROS 2 parameter files: node sections, flattened names and the file on disk."""

from __future__ import annotations

import os
from typing import Any, Dict, Iterator, Optional

# Node section of a parameter file that applies to every node.
WILDCARD_NODE = "/**"
ROS_PARAMETERS = "ros__parameters"


def flatten_parameters(params: Dict[str, Any], parent_key: str = "", separator: str = ".") -> Dict[str, Any]:
    """Nested parameter mapping as one level of dot-separated names."""
    items: Dict[str, Any] = {}
    for key, value in params.items():
        name = f"{parent_key}{separator}{key}" if parent_key else key
        if isinstance(value, dict):
            items.update(flatten_parameters(value, name, separator))
        else:
            items[name] = value
    return items


def wildcard_parameters(data: Any) -> Optional[Dict[str, Any]]:
    """Parameters of the section applying to every node; None when the file has none."""
    section = data.get(WILDCARD_NODE) if isinstance(data, dict) else None
    parameters = section.get(ROS_PARAMETERS) if isinstance(section, dict) else None
    return parameters if isinstance(parameters, dict) else None


def node_parameter_sections(data: Any) -> Iterator[Dict[str, Any]]:
    """Parameters of every node section of a parameter file."""
    if not isinstance(data, dict):
        return
    for section in data.values():
        if isinstance(section, dict) and isinstance(section.get(ROS_PARAMETERS), dict):
            yield section[ROS_PARAMETERS]


def existing_parameter_file(path: str, config_registry: Any) -> Optional[str]:
    """The file at *path*, or its counterpart in the package source while the install is not populated."""
    if os.path.exists(path):
        return path
    counterpart = config_registry.source_counterpart(path) if config_registry else None
    if counterpart and os.path.exists(counterpart):
        return counterpart
    return None
