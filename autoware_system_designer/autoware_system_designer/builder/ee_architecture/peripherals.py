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

"""Peripherals of a system design: their gateway nodes and the system arguments binding their node parameters."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from autoware_system_designer.common.exceptions import ValidationError


def peripheral_nodes(peripheral: Dict[str, Any]) -> List[str]:
    """Gateway nodes of a peripheral: the nodes that talk to its device, from `node` as one path or a list."""
    node = peripheral.get("node")
    paths = node if isinstance(node, list) else [node]
    return [path for path in paths if isinstance(path, str) and path]


def peripheral_argument(peripheral: str, parameter: str) -> str:
    """System argument a node parameter of a peripheral is bound by at launch."""
    return re.sub(r"[^a-z0-9_]", "_", f"{peripheral}_{parameter}".lower())


def peripheral_arguments(peripherals: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Node parameters the peripherals of a system take from an E/E architecture, each with its argument.

    Two parameters whose arguments get one name fail: each argument binds one parameter.
    """
    arguments = []
    owners: Dict[str, Tuple[str, str]] = {}
    for peripheral in peripherals if isinstance(peripherals, list) else []:
        if not isinstance(peripheral, dict) or not isinstance(peripheral.get("name"), str):
            continue
        parameters = peripheral.get("parameters")
        for parameter in parameters if isinstance(parameters, list) else []:
            if not isinstance(parameter, dict) or not isinstance(parameter.get("name"), str):
                continue
            argument = peripheral_argument(peripheral["name"], parameter["name"])
            owner = owners.setdefault(argument, (peripheral["name"], parameter["name"]))
            if owner != (peripheral["name"], parameter["name"]):
                raise ValidationError(
                    f"parameter '{parameter['name']}' of peripheral '{peripheral['name']}' and parameter "
                    f"'{owner[1]}' of peripheral '{owner[0]}' are both bound by argument '{argument}'"
                )
            arguments.append(
                {
                    "argument": argument,
                    "peripheral": peripheral["name"],
                    "nodes": peripheral_nodes(peripheral),
                    "parameter": parameter["name"],
                    "value": parameter.get("value"),
                }
            )
    return arguments
