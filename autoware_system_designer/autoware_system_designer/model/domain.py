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

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class ParameterType(Enum):
    """Parameter type with priority ordering (lower value = lower priority).
    Used only for individual parameters, not parameter files.
    """

    GLOBAL = 0  # Global parameter (lowest priority)
    DEFAULT_FILE = 1  # Parameter loaded from default parameter file
    DEFAULT = 2  # Default parameter
    OVERRIDE_FILE = 3  # Parameter loaded from override parameter file
    OVERRIDE = 4  # Directly set override parameter
    MODE_FILE = 5  # Parameter loaded from mode parameter file
    MODE = 6  # Mode specific parameter (highest priority)


# Roles of a port. A publisher owns the name of its topic and a server the name of its service: the
# source side of a connection. A subscriber and a client take the name: the target side.
SOURCE_ROLES = ("publisher", "server")
TARGET_ROLES = ("subscriber", "client")
TOPIC_ROLES = ("publisher", "subscriber")
SERVICE_ROLES = ("server", "client")
PORT_ROLES = (*TOPIC_ROLES, *SERVICE_ROLES)

# Namespace of the node-local name a port is remapped from when its design names none: that of its side.
_REMAP_NAMESPACES = {"subscriber": "input", "publisher": "output", "server": "output", "client": "input"}


def default_remap_target(role: str, name: str) -> str:
    """Node-local name a port of *role* is remapped from when its design gives no `remap_target`."""
    return f"~/{_REMAP_NAMESPACES[role]}/{name}"


@dataclass
class PortDefinition:
    """Typed definition for a port of a node or module."""

    name: str
    port_role: str  # one of PORT_ROLES
    message_type: Optional[str] = None
    remap_target: Optional[str] = None
    global_topic: Optional[str] = None  # global ROS topic override (the "global" key)
    topic: Optional[str] = None  # topic a subsystem interface port is bound to; absent from design files
    # Debug output (debug data) or debug input (reader of data for debugging).
    debug: bool = False
    qos: Optional[Dict[str, Any]] = None

    @classmethod
    def from_dict(cls, d: dict) -> PortDefinition:
        return cls(
            name=d["name"],
            port_role=d["port_role"],
            message_type=d.get("message_type"),
            remap_target=d.get("remap_target"),
            global_topic=d.get("global"),
            debug=d.get("debug") is True,
            qos=d.get("qos") or None,
        )


@dataclass
class ParameterFileDefinition:
    """Typed definition for a parameter file reference."""

    name: str
    path: str  # file path
    # whether launch substitutions in the file content are performed
    allow_substs: bool = True

    @classmethod
    def from_dict(cls, d: dict) -> ParameterFileDefinition:
        path = d.get("value") or d.get("default") or ""
        return cls(
            name=d["name"],
            path=path,
            allow_substs=bool(d.get("allow_substs", True)),
        )


@dataclass
class ParameterValueDefinition:
    """Typed definition for an inline parameter value."""

    name: str
    value: Any  # resolved value (from "value" or "default" in YAML)
    type: Optional[str] = None  # declared type; None when the design gives none

    @classmethod
    def from_dict(cls, d: dict) -> ParameterValueDefinition:
        value = d["value"] if "value" in d else d.get("default")
        return cls(
            name=d["name"],
            value=value,
            type=d.get("type"),
        )


@dataclass
class ObserverDefinition:
    """Observer of a node design: its parameters holding `${observed ...}` substitutions.

    *mode* "multiple" takes zero or more topics, "single" exactly one. *param_values* are the delivery
    parameters, the node parameters whose default holds a substitution.
    """

    mode: str
    param_values: List[ParameterValueDefinition] = field(default_factory=list)
