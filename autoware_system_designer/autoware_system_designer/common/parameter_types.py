from __future__ import annotations

import math
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional, Tuple

import yaml

STRING_TYPES = {"string", "str"}
BOOL_TYPES = {"bool", "boolean"}
INTEGER_TYPES = {
    "int",
    "integer",
    "int8",
    "int16",
    "int32",
    "int64",
    "uint8",
    "uint16",
    "uint32",
    "uint64",
    "short",
    "long",
}
FLOAT_TYPES = {"float", "double", "float32", "float64"}
ARRAY_TYPES = {"array", "string_array", "bool_array", "int_array", "double_array"}
PATH_TYPES = {"directory"}

_CANONICAL_TYPE_NAMES: Dict[str, str] = {
    **{name: "string" for name in STRING_TYPES | PATH_TYPES},
    **{name: "bool" for name in BOOL_TYPES},
    **{name: "int" for name in INTEGER_TYPES},
    **{name: "double" for name in FLOAT_TYPES},
}

ALLOWED_PARAMETER_TYPES = STRING_TYPES | BOOL_TYPES | INTEGER_TYPES | FLOAT_TYPES | ARRAY_TYPES | PATH_TYPES
NUMERIC_TYPES = INTEGER_TYPES | FLOAT_TYPES


def normalize_type_name(type_name: Any) -> Optional[str]:
    if type_name is None:
        return None
    if isinstance(type_name, str):
        return type_name.strip().lower()
    return str(type_name).strip().lower()


def is_supported_parameter_type(type_name: Optional[str]) -> bool:
    if not type_name:
        return False
    return type_name in ALLOWED_PARAMETER_TYPES


def is_numeric_type(type_name: Optional[str]) -> bool:
    return bool(type_name) and type_name in NUMERIC_TYPES


def is_integer_type(type_name: Optional[str]) -> bool:
    return bool(type_name) and type_name in INTEGER_TYPES


def coerce_numeric_value(value: Any, type_name: Optional[str]) -> Any:
    """Coerce numeric strings to numbers for numeric parameter types.

    Raises ValueError if the value cannot be coerced for integer types.
    """
    if value is None or not is_numeric_type(type_name):
        return value

    if isinstance(value, bool):
        raise ValueError(f"Invalid numeric value '{value}' for type '{type_name}'")

    if isinstance(value, (int, float)):
        if is_integer_type(type_name):
            if isinstance(value, float) and not value.is_integer():
                raise ValueError(f"Non-integral value '{value}' for type '{type_name}'")
            return int(value)
        return float(value)

    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"Empty numeric value for type '{type_name}'")
        try:
            dec = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid numeric value '{value}' for type '{type_name}'") from exc
        if is_integer_type(type_name):
            if dec != dec.to_integral_value():
                raise ValueError(f"Non-integral value '{value}' for type '{type_name}'")
            return int(dec)
        return float(dec)

    raise ValueError(f"Invalid numeric value '{value}' for type '{type_name}'")


def float_text(value: float) -> str:
    """Decimal text of a float that YAML reads back as the same float."""
    if math.isnan(value):
        return ".nan"
    if math.isinf(value):
        return ".inf" if value > 0 else "-.inf"
    text = format(Decimal(repr(value)), "f")
    return text if "." in text else text + ".0"


def scalar_text(value: Any) -> str:
    """Text of a scalar value that YAML reads back as the same bool or number."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return float_text(value)
    return str(value)


# A float in exponent notation; includes the forms YAML 1.1 reads as a string (1e-3, 1.5e3).
EXPONENT_FLOAT = re.compile(r"^[-+]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)[eE][-+]?[0-9]+$")


def canonical_type_name(type_name: Any) -> Optional[str]:
    """Canonical ROS 2 name of a declared parameter type; None when no type is declared."""
    normalized = normalize_type_name(type_name)
    if not normalized:
        return None
    return _CANONICAL_TYPE_NAMES.get(normalized, normalized)


def has_substitution(text: str) -> bool:
    """Whether text holds a substitution still to be resolved."""
    return "$(" in text or "${" in text


def blank_substitutions(text: str) -> str:
    """Text with every outermost substitution replaced by a plain scalar, so its YAML structure
    is the one around the substitutions; an unclosed substitution runs to the end."""
    out = []
    i = 0
    while i < len(text):
        if text[i] == "$" and text[i + 1 : i + 2] in ("(", "{"):
            opening = text[i + 1]
            closing = ")" if opening == "(" else "}"
            depth = 0
            j = i + 1
            while j < len(text):
                if text[j] == opening:
                    depth += 1
                elif text[j] == closing:
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            out.append("_")
            i = j + 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def read_untyped_text(text: str) -> Tuple[Any, Optional[str]]:
    """Value and type of a string without a declared type, as launch reads it.

    A bool or number is returned as such, a float also in the exponent notation YAML
    reads as text, and text that YAML reads as itself, as null or as a mapping is a
    string. Text that is a mapping around its substitutions is a string too, since a
    parameter is never a map. Other text holding a substitution, or reading as a
    sequence, has no type until launch.
    """
    if has_substitution(text):
        try:
            node = yaml.compose(blank_substitutions(text), Loader=yaml.SafeLoader)
        except yaml.YAMLError:
            return text, None
        return text, "string" if isinstance(node, yaml.MappingNode) else None
    try:
        parsed = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError):
        return text, "string"
    if isinstance(parsed, bool):
        return parsed, "bool"
    if isinstance(parsed, int):
        return parsed, "int"
    if isinstance(parsed, float):
        return parsed, "double"
    if isinstance(parsed, str) and EXPONENT_FLOAT.match(parsed.strip()):
        return float(parsed), "double"
    if parsed is None or parsed == text or isinstance(parsed, dict):
        return text, "string"
    return text, None


def typed_parameter_value(value: Any, data_type: Optional[str]) -> Any:
    """Value in the form of its type: text for a string, floats for a double array."""
    if data_type == "string" and isinstance(value, (bool, int, float)):
        return scalar_text(value)
    if data_type == "double_array" and isinstance(value, (list, tuple)):
        return [float(e) if isinstance(e, int) and not isinstance(e, bool) else e for e in value]
    return value


def is_launch_text(value: Any, data_type: Optional[str]) -> bool:
    """Whether a launch XML parameter needs ``type="str"`` to stay the string it is.

    True for a string-typed value that YAML would read as another type, and for one
    whose text is only known after a launch-time substitution.
    """
    if data_type != "string":
        return False
    text = typed_parameter_value(value, data_type)
    if not isinstance(text, str):
        return False
    if has_substitution(text):
        return True
    try:
        return yaml.safe_load(text) != text
    except (yaml.YAMLError, ValueError):
        return True


def to_launch_param_attr(value: Any, data_type: Optional[str] = None) -> str:
    """Serialize a parameter value for a launch XML ``value`` attribute.

    The XML frontend reads the attribute as YAML unless the parameter carries
    ``type="str"``. A string-typed value is emitted verbatim; see is_launch_text.
    A string without a type that reads as YAML null (``null``, ``~``, empty) is
    single-quoted so it stays a string. Lists are YAML flow sequences.
    """
    value = typed_parameter_value(value, data_type)
    if isinstance(value, (list, tuple)):
        return yaml.safe_dump(list(value), default_flow_style=True, width=1_000_000_000).strip()
    if isinstance(value, str):
        if data_type == "string":
            return value
        try:
            reparsed = yaml.safe_load(value)
        except yaml.YAMLError:
            reparsed = value
        if reparsed is None:
            return "'" + value.replace("'", "''") + "'"
        return value
    return scalar_text(value)


def to_set_parameter_attr(value: Any, data_type: Optional[str] = None) -> str:
    """Serialize a value for the ``value`` attribute of a launch XML ``<set_parameter>``.

    ``<set_parameter>`` has no ``type`` attribute and its value is read as YAML, so a
    string that would read as another type is single-quoted.
    """
    if is_launch_text(value, data_type):
        return "'" + str(typed_parameter_value(value, data_type)).replace("'", "''") + "'"
    return to_launch_param_attr(value, data_type)


def escape_launch_substitutions(text: str) -> str:
    """Launch XML attribute text in which every substitution of *text* reads as written."""
    return text.replace("\\", "\\\\").replace("$(", "\\$(")


def to_launch_arg_attr(value: Any) -> str:
    """Serialize a value for the ``value`` attribute of a launch XML ``<arg>``."""
    if isinstance(value, (list, tuple)):
        return yaml.safe_dump(list(value), default_flow_style=True, width=1_000_000_000).strip()
    return scalar_text(value)
