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

import itertools
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from autoware_system_designer.common.parameter_types import canonical_type_name, float_text, read_untyped_text
from autoware_system_designer.common.source_location import SourceLocation
from autoware_system_designer.model.domain import ParameterType


def parameter_type_to_str(value) -> str:
    """Convert ParameterType enum (or any value with .name) to string for export."""
    if value is None:
        return ""
    if hasattr(value, "name"):
        return value.name
    return str(value)


def _infer_array_type(value: Any) -> str:
    """Infer the most specific ROS 2 array type from a Python list value."""
    if not isinstance(value, list) or not value:
        return "string_array"
    if all(isinstance(e, bool) for e in value):
        return "bool_array"
    if any(isinstance(e, bool) for e in value):
        return "string_array"
    if all(isinstance(e, int) for e in value):
        return "int_array"
    if all(isinstance(e, (int, float)) for e in value):
        return "double_array"
    return "string_array"


def canonical_parameter_type(data_type: Optional[str], value: Any) -> Optional[str]:
    """Canonical ROS 2 parameter type name; inferred from the value when absent.

    None for a string without a declared type whose type is only known at launch.
    """
    declared = canonical_type_name(data_type)

    # "array" without a subtype qualifier: infer the element type from value.
    if declared == "array":
        return _infer_array_type(value)
    if declared:
        return declared

    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "double"
    if isinstance(value, list):
        return _infer_array_type(value)
    if isinstance(value, str):
        return read_untyped_text(value)[1]
    return "string"


def _json_value(value: Any) -> Any:
    """Parameter value for the JSON export; a non-finite float, which JSON lacks, as its YAML text."""
    if isinstance(value, float) and not math.isfinite(value):
        return float_text(value)
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


@dataclass(eq=False)
class Parameter:
    """A single parameter; the value keeps its native type and the type name is canonical."""

    name: str
    value: Any = field(metadata={"dump": _json_value})
    # Canonical type name; None for a string whose type is only known at launch.
    data_type: Optional[str] = field(default=None, metadata={"alias": "type"})
    # path to the schema file if available
    schema_path: Optional[str] = field(default=None, metadata={"exclude": True})
    # whether to allow substitutions in ROS launch; exported only when False
    allow_substs: bool = field(default=True, metadata={"omit_default": True})
    # Parameter type with priority
    parameter_type: ParameterType = ParameterType.DEFAULT
    source: Optional[SourceLocation] = None
    # Value per debug level, up to the one of the system, of a value resolved from ${debug ...}
    debug_switch: Optional[Dict[str, Any]] = field(default=None, metadata={"omit_default": True})
    # Position of the latest setting in the order parameter sets apply; ties of priority go to the later one.
    order: int = field(default=0, metadata={"exclude": True})

    def __post_init__(self):
        self.assign(self.value, self.data_type)
        self.order = next_setting_order()

    def assign(self, value: Any, data_type: Optional[str]) -> None:
        """Store a value with its canonical type name; a string without a type is read as launch reads it."""
        if isinstance(value, str) and not canonical_type_name(data_type):
            value, self.data_type = read_untyped_text(value)
        else:
            self.data_type = canonical_parameter_type(data_type, value)
        self.value = value


_SETTING_ORDER = itertools.count(1)


def next_setting_order() -> int:
    """Next position in the order parameter values are set in."""
    return next(_SETTING_ORDER)


class ParameterList:
    """Manages a list of parameters with priority-based resolution.
    Higher priority parameters override lower priority ones.
    """

    def __init__(self):
        self.list: List[Parameter] = []

    def get_parameter(self, parameter_name):
        """Get the highest priority parameter value by name.
        Higher priority parameters override lower priority ones.
        """
        highest_priority_param = None
        for parameter in self.list:
            if parameter.name == parameter_name:
                if (
                    highest_priority_param is None
                    or parameter.parameter_type.value > highest_priority_param.parameter_type.value
                ):
                    highest_priority_param = parameter
        return highest_priority_param.value if highest_priority_param else None

    def set_parameter(
        self,
        parameter_name,
        parameter_value,
        data_type: Optional[str] = None,
        schema_path: Optional[str] = None,
        allow_substs: bool = True,
        parameter_type: ParameterType = ParameterType.DEFAULT,
        source: Optional[SourceLocation] = None,
    ):
        """Set a parameter value.

        Higher priority parameters override lower priority ones.
        Lower priority parameters cannot override higher priority ones.

        Args:
            parameter_name: Name of the parameter
            parameter_value: Value of the parameter
            data_type: Declared type of the value; None to infer it from the value
            schema_path: Optional schema path
            allow_substs: Whether to allow substitutions
            parameter_type: Type of parameter with priority
        """
        # Find existing parameter
        for parameter in self.list:
            if parameter.name == parameter_name:
                # Only update if the new parameter has equal or higher priority
                if parameter_type.value >= parameter.parameter_type.value:
                    parameter.assign(parameter_value, data_type)
                    parameter.schema_path = schema_path
                    parameter.allow_substs = allow_substs
                    parameter.parameter_type = parameter_type
                    parameter.order = next_setting_order()
                    if source is not None:
                        parameter.source = source
                # If lower priority, don't update (higher priority takes precedence)
                return

        # Not found, add new parameter
        self.list.append(
            Parameter(
                parameter_name,
                parameter_value,
                data_type,
                schema_path,
                allow_substs,
                parameter_type,
                source,
            )
        )


@dataclass(eq=False)
class ParameterFile:
    """Represents a parameter file reference."""

    name: str
    path: str
    # path to the schema file if available
    schema_path: Optional[str] = field(default=None, metadata={"exclude": True})
    # whether to allow substitutions in ROS launch
    allow_substs: bool = True
    # True for override parameter files, False for default
    is_override: bool = False
    parameter_type: ParameterType = ParameterType.DEFAULT_FILE
    source: Optional[SourceLocation] = None


class ParameterFileList:
    """Manages a list of parameter files.
    Parameter files are accumulated in the order they are added.
    Override parameter files take precedence over default parameter files.
    """

    def __init__(self):
        self.list: List[ParameterFile] = []

    def get_parameter_file(self, parameter_name):
        """Get the last (most recent/override) parameter file path by name."""
        for param_file in reversed(self.list):
            if param_file.name == parameter_name:
                return param_file.path
        # not found, return None
        return None

    def allows_substs(self, parameter_name) -> bool:
        """Substitution setting of the default parameter file of a name; True for an unknown name."""
        for param_file in self.list:
            if param_file.name == parameter_name and not param_file.is_override:
                return param_file.allow_substs
        return True

    def add_parameter_file(
        self,
        parameter_name,
        parameter_path,
        schema_path: Optional[str] = None,
        allow_substs: bool = True,
        is_override: bool = False,
        parameter_type: ParameterType = ParameterType.DEFAULT_FILE,
        source: Optional[SourceLocation] = None,
    ):
        """Add a parameter file.

        Parameter files are accumulated in the order they are added.
        Override parameter files take precedence over default parameter files.

        Args:
            parameter_name: Name of the parameter file
            parameter_path: Path to the parameter file
            schema_path: Optional schema path
            allow_substs: Whether to allow substitutions
            is_override: True for override parameter files, False for default
            parameter_type: Type of parameter file
        """
        new_param_file = ParameterFile(
            parameter_name,
            parameter_path,
            schema_path,
            allow_substs,
            is_override,
            parameter_type,
            source,
        )
        self.list.append(new_param_file)
