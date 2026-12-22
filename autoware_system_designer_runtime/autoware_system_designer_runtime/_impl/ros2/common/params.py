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

"""Parameter resolution and ROS --ros-args formatting shared across all launch types."""

from __future__ import annotations

import logging
import re
import shlex
import subprocess
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Collection, Iterable, Iterator, Mapping, Optional, Sequence, Union

from .namespace import node_fqn, parent_namespace

logger = logging.getLogger(__name__)

# Matches ROS 2 launch $(command '<cmd>' ['<fallback>']) substitution.
_COMMAND_SUB = re.compile(r"^\$\(command\s+'(.+?)'(?:\s+'([^']*)')?\s*\)$", re.DOTALL)

_VALID_PARAM_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_./]*$")


_BOOL_TEXT = {
    **{text: True for text in ("true", "1", "yes", "on")},
    **{text: False for text in ("false", "0", "no", "off")},
}


def _command_output(text: str) -> Optional[str]:
    """Stdout of a ``$(command '<cmd>' ...)`` substitution, run without a shell; None for other text."""
    m = _COMMAND_SUB.match(text.strip())
    if not m:
        return None
    cmd_str = m.group(1)
    fallback = m.group(2) if m.group(2) is not None else ""
    try:
        argv = shlex.split(cmd_str)
        if not argv:
            return fallback
        result = subprocess.run(argv, capture_output=True, text=True, timeout=30)
        if result.returncode == 0:
            return result.stdout.strip()
        logger.warning(
            "command substitution failed (rc=%d): %s\n%s",
            result.returncode,
            cmd_str,
            result.stderr.strip(),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("command substitution error: %s: %s", cmd_str, exc)
    return fallback


def scalar_text(value: Any) -> str:
    """Text of a scalar that YAML reads back as the same bool or number."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if value != value:
            return ".nan"
        if value in (float("inf"), float("-inf")):
            return ".inf" if value > 0 else "-.inf"
        text = format(Decimal(repr(value)), "f")
        return text if "." in text else text + ".0"
    return str(value)


def resolve_value(value: Any, type_hint: Optional[str] = None, allow_substs: bool = True) -> Any:
    """Python value of a JSON param value of type *type_hint*.

    A ``string`` value is its text. Text of another type is read by that type, and
    text without a type, or not readable by its type, as YAML. The output of a
    ``$(command ...)`` substitution is text; without *allow_substs* the substitution is text.
    """
    hint = (type_hint or "").strip().lower()

    if isinstance(value, (bool, int, float)):
        return scalar_text(value) if hint == "string" else value
    if isinstance(value, list):
        return value

    s = str(value)

    output = _command_output(s) if allow_substs else None
    if output is not None:
        return output

    if hint == "string":
        return s
    # An empty value carries no truth: it falls through to the YAML reading.
    if hint == "bool" and s != "":
        known = _BOOL_TEXT.get(s.strip().lower())
        if known is not None:
            return known
        logger.warning("bool parameter value %r is not a boolean spelling", s)
    if hint == "int":
        try:
            number = Decimal(s.strip())
            if number.is_finite() and number == number.to_integral_value():
                return int(number)
        except (InvalidOperation, ValueError):
            pass
    if hint == "double":
        try:
            return float(s)
        except ValueError:
            pass

    import yaml

    try:
        parsed = yaml.safe_load(s)
        if isinstance(parsed, (bool, int, float, list)):
            return parsed
    except Exception:  # noqa: BLE001
        pass
    return s


def params_dict(params: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    return {p["name"]: resolve_value(p["value"], p.get("type"), p.get("allow_substs", True)) for p in params}


# A parameter file path, or inline values.
ParameterLayer = Union[str, dict[str, Any]]

# Priority tiers of the exported XML launchers: (value types expanded from files, file type, direct value types).
_PARAMETER_TIERS = (
    (("global", "default_file"), "default_file", ("default",)),
    (("override_file",), "override_file", ("override",)),
    (("mode_file",), "mode_file", ("mode",)),
)


def walk_parameters(node: Any, prefix: str = "") -> Iterator[tuple[str, Any]]:
    """Yield (dotted_key, leaf_value) pairs; nested dicts become dotted keys."""
    if isinstance(node, Mapping):
        for key, value in node.items():
            yield from walk_parameters(value, f"{prefix}.{key}" if prefix else str(key))
    else:
        yield prefix, node


def _section_pattern(key: str) -> str:
    """Regular expression of the node names a section key applies to, by the rclcpp rules: `*` is one
    name segment, `**` any number of them, and the leading slash is optional."""
    wildcards = {"*": r"/\w+", "**": r"(?:/\w+)*"}
    return "".join(wildcards.get(segment, "/" + re.escape(segment)) for segment in key.removeprefix("/").split("/"))


def matching_sections(fqn: str, candidate_keys: Iterable[str]) -> list[str]:
    """Section keys of a parameter file that apply to a node, the most specific last.

    A key naming more segments of the node is more specific, and the full name is the most specific.
    """

    def specificity(key: str) -> tuple[bool, int, bool]:
        segments = key.removeprefix("/").split("/")
        named = [segment for segment in segments if segment not in ("*", "**")]
        return named == segments, len(named), key != "/**"

    keys = [key for key in candidate_keys if isinstance(key, str)]
    matches = [key for key in keys if key == "/**" or re.fullmatch(_section_pattern(key), fqn)]
    return sorted(matches, key=specificity)


def _section_values(document: Mapping[str, Any], keys: Iterable[str]) -> dict[str, Any]:
    """Parameters of the sections *keys* of a parameter file; a later section wins."""
    values: dict[str, Any] = {}
    for key in keys:
        section = document[key]
        parameters = section.get("ros__parameters") if isinstance(section, Mapping) else None
        if isinstance(parameters, Mapping):
            values.update(walk_parameters(parameters))
    return values


def _substituted_values(
    paths: Sequence[str], launch_time_paths: Collection[str], expanded: Mapping[str, Any], fqn: str
) -> dict[str, Any]:
    """Values of the parameters whose text in the last of *paths* setting them holds a launch substitution.

    A node reads the text as is. *expanded* holds the build-time values of the section for every
    node; the value of a section naming the node wins over it. The build does not read
    *launch_time_paths*, so a parameter set last by one of them has no expanded value.
    """
    import yaml

    substituted: dict[str, Any] = {}
    for path in paths:
        try:
            document = yaml.safe_load(Path(path).read_text())
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(document, Mapping):
            continue
        keys = matching_sections(fqn, document)
        shared = _section_values(document, [key for key in keys if key == "/**"])
        own = _section_values(document, [key for key in keys if key != "/**"])
        for name in (*shared, *own):
            substituted.pop(name, None)
        if path in launch_time_paths:
            continue
        for name, value in shared.items():
            if name in expanded and "$(" in str(value):
                substituted[name] = own.get(name, expanded[name])
    return substituted


def parameter_layers(node_spec: Mapping[str, Any], base_files: Sequence[str] = ()) -> list[ParameterLayer]:
    """Parameter sources of a node, lowest priority first; a later layer wins.

    Base files precede every tier. Each tier lists the values expanded from its files, its
    files, the expanded values the files hold as a substitution, then its direct values. Default
    files are expanded at build time, except those whose path keeps a launch-time substitution,
    which the launcher lists to load as files.
    """
    params = node_spec.get("parameters", [])
    launch_time_files = node_spec.get("launcher", {}).get("launch_time_param_files", [])
    launch_time_paths = [f["path"] for f in launch_time_files]
    launch_time_defaults = [f["path"] for f in launch_time_files if f.get("parameter_type") == "default_file"]
    fqn = node_fqn(node_spec.get("name", ""), node_spec.get("namespace"))

    def values(types: Sequence[str]) -> dict[str, Any]:
        return params_dict(p for p in params if p.get("parameter_type", "default") in types)

    layers: list[ParameterLayer] = list(base_files)
    for file_value_types, file_type, value_types in _PARAMETER_TIERS:
        expanded = values(file_value_types)
        layers.append(expanded)
        if file_type == "default_file":
            layers.extend(launch_time_defaults)
        else:
            files = [f["path"] for f in node_spec.get("parameter_files", []) if f.get("parameter_type") == file_type]
            layers.extend(files)
            if expanded:
                layers.append(_substituted_values(files, launch_time_paths, expanded, fqn))
        layers.append(values(value_types))
    return [layer for layer in layers if layer]


def remap_pairs(ports: Iterable[Mapping[str, Any]]) -> list[tuple[str, str]]:
    return [(p["remap_target"], p["topic"]) for p in ports if p.get("remap_target") and p.get("topic")]


def _settable_param(name: str, value: Any) -> bool:
    """Whether rcl can set the parameter from a parameter file."""
    if not _VALID_PARAM_KEY.match(name):
        logger.warning("skipping unsafe param name %r", name)
        return False
    # An empty sequence carries no element type, so rcl rejects it; the name is
    # left unset and the node's declared default applies.
    if isinstance(value, (list, tuple)) and not value:
        logger.debug("param %r resolves to an empty list; omitted so the node default applies", name)
        return False
    return True


def _yaml_value(value: Any) -> Any:
    """*value* with every tuple as a list, the sequence type safe_dump takes."""
    if isinstance(value, (list, tuple)):
        return [_yaml_value(e) for e in value]
    if isinstance(value, Mapping):
        return {k: _yaml_value(v) for k, v in value.items()}
    return value


def _settable_values(values: Mapping[str, Any]) -> dict[str, Any]:
    return {k: _yaml_value(v) for k, v in values.items() if _settable_param(k, v)}


def parameter_file_text(values: Mapping[str, Any]) -> str:
    """Parameter file content setting *values* on any node."""
    import yaml

    return yaml.safe_dump({"/**": {"ros__parameters": dict(values)}}, default_flow_style=False)


def write_parameter_files(layers: Sequence[ParameterLayer], directory: Path) -> list[str]:
    """Parameter files of *layers* in their order; each inline layer is written to *directory*.

    A parameter file takes every name a node can declare, e.g. ``inputs_names.11``, which rcl
    rejects from ``-p``.
    """
    files: list[str] = []
    for index, layer in enumerate(layers):
        if isinstance(layer, str):
            files.append(layer)
            continue
        values = _settable_values(layer)
        if not values:
            continue
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"parameters_{index}.param.yaml"
        path.write_text(parameter_file_text(values))
        files.append(str(path))
    return files


def _ros_args(
    *,
    name: str,
    namespace: Any,
    parameter_files: Sequence[str],
    remaps: Sequence[tuple[str, str]],
) -> list[str]:
    args: list[str] = ["--ros-args"]
    ns = parent_namespace(namespace, name)
    if ns and ns != "/":
        args += ["-r", f"__ns:={ns}"]
    if name:
        args += ["-r", f"__node:={name}"]
    # rcl applies parameter files in command-line order, last wins.
    for path in parameter_files:
        args += ["--params-file", path]
    for src, dst in remaps:
        args += ["-r", f"{src}:={dst}"]
    return args


def _ros2_executable_path(package: str, executable: str) -> Optional[str]:
    """Return the direct binary path for a ROS 2 executable, or None to fall back to ros2 run.

    Direct spawn delivers the stop signal to rclcpp, not to an intermediate Python wrapper.
    """
    try:
        from ros2run.api import get_executable_path

        path = get_executable_path(package_name=package, executable_name=executable)
        if path:
            return path
    except Exception as exc:  # noqa: BLE001
        logger.debug("get_executable_path(%r, %r) failed: %s", package, executable, exc)
    return None


def build_cmd(launcher: Mapping[str, str]) -> list[str]:
    """Return [binary_path] or ['ros2', 'run', pkg, exe] for a launcher spec."""
    exec_path = _ros2_executable_path(launcher["package"], launcher["executable"])
    if exec_path:
        return [exec_path]
    logger.warning(
        "could not resolve executable path for %s/%s, falling back to ros2 run",
        launcher["package"],
        launcher["executable"],
    )
    return ["ros2", "run", launcher["package"], launcher["executable"]]
