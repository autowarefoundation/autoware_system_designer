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

"""Configuration files of the ROS 2 ``domain_bridge`` process, written from the exported bridge records."""

import os
from typing import Any, Dict, List

import yaml

from autoware_system_designer.common.path_utils import export_path

_HEADER = "# This file is auto-generated domain bridge configuration by the Autoware System Designer\n"

# Stands in the file for a domain declared without an identifier; the bridge's command line gives the actual one.
_ENVIRONMENT_DOMAIN_ID = 0


def domain_bridge_config(record: Dict[str, Any]) -> Dict[str, Any]:
    """Configuration of one bridge: its first domain is the default origin, topics of the other way are reversed."""
    origin, destination = record["domains"]
    topics: Dict[str, Dict[str, Any]] = {}
    for entry in record.get("topics", []):
        topic: Dict[str, Any] = {"type": entry["message_type"]}
        if entry["from"] != origin["name"]:
            topic["reversed"] = True
        topics[entry["topic"]] = topic
    return {
        "name": record["name"],
        "from_domain": origin.get("id", _ENVIRONMENT_DOMAIN_ID),
        "to_domain": destination.get("id", _ENVIRONMENT_DOMAIN_ID),
        "topics": topics,
    }


def write_domain_bridge_configs(records: List[Dict[str, Any]], output_dir: str) -> List[str]:
    """Write the configuration file of each bridge record into *output_dir*; returns the written paths."""
    paths = []
    for record in records:
        path = export_path(output_dir, record["config_file"])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(_HEADER)
            yaml.safe_dump(domain_bridge_config(record), f, sort_keys=False)
        paths.append(path)
    return paths
