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

"""Command-line builder and runner for ros2_launch_file launch type.

Each wrapper unit runs its own LaunchService so the actor supervisor can manage
it as an independent process while still using the ROS 2 Python launch library
rather than the ``ros2 launch`` CLI.

The key advantage over ``ros2 launch``: global parameters (vehicle_info etc.)
can be injected as ``SetParameter`` actions *before* the include, so all nodes
launched by the included file receive them — even though each wrapper runs in a
separate process from the global_parameter_loader.

All imports from ``launch`` / ``launch_ros`` are deferred to function bodies to
avoid build-time import errors in the colcon workspace.

Invoked as:

    python3 -m autoware_system_designer_runtime._impl.ros2.launchers.launch_file \\
        --pkg <package> --file <launch_file.py> \\
        [--launch-arg key:=value ...] \\
        [--global-params-file /path/to/vehicle_info.param.yaml ...] \\
        [--global-param name:=<JSON value> ...] \\
        [--namespace /parent/namespace]

``--namespace`` pushes the namespace of the design node around the include, as the generated
launch files do, so the nodes of the included file run under the node's place in the design.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import Mapping, Optional

from ..common.namespace import parent_namespace
from ..common.params import params_dict, resolve_value, scalar_text

logger = logging.getLogger(__name__)


# ---- Command-line builder ---------------------------------------------------

# A launch file of this package sets global parameters for the nodes launched after it, so it
# is never placed in a namespace group (a group would keep its SetParameter actions inside).
GLOBAL_PARAMETER_LOADER_PACKAGE = "autoware_global_parameter_loader"


def is_global_parameter_loader(launcher: Mapping) -> bool:
    """Whether a ros2_launch_file member is the global parameter loader."""
    return launcher.get("package") == GLOBAL_PARAMETER_LOADER_PACKAGE


def launch_file_namespace(spec: Mapping) -> Optional[str]:
    """Namespace to push around the include of a ros2_launch_file member, or None.

    The namespace of the design node is its parent path, the same one the runtime gives a single
    node with ``__ns``. A member at the root, or the global parameter loader, gets none.
    """
    if is_global_parameter_loader(spec.get("launcher", {})):
        return None
    namespace = parent_namespace(spec.get("namespace"), spec.get("name"))
    return namespace if namespace != "/" else None


def _launch_arg_str(value: object) -> str:
    """Launch-argument text of a resolved value; booleans in the lowercase form launch files compare against."""
    if isinstance(value, list):
        return json.dumps(value)
    return scalar_text(value)


def include_cmdline(spec: Mapping, global_files: Optional[list[str]] = None) -> list[str]:
    """Command to run a ros2_launch_file via this module with global param injection."""
    launcher = spec["launcher"]
    cmd = [
        sys.executable,
        "-m",
        "autoware_system_designer_runtime._impl.ros2.launchers.launch_file",
        "--pkg",
        launcher["package"],
        "--file",
        launcher["ros2_launch_file"],
    ]
    namespace = launch_file_namespace(spec)
    if namespace:
        cmd += ["--namespace", namespace]
    for k, v in params_dict(spec.get("parameters", [])).items():
        if v is None or v == "":
            logger.debug("skipping empty launch arg %r for %s", k, launcher["ros2_launch_file"])
            continue
        cmd += ["--launch-arg", f"{k}:={_launch_arg_str(v)}"]
    for f in global_files or []:
        cmd += ["--global-params-file", f]
    for p in launcher.get("global_parameters", []):
        cmd += ["--global-param", f"{p['name']}:={json.dumps(resolve_value(p['value'], p.get('type')))}"]
    return cmd


# ---- Runner (invoked as __main__) -------------------------------------------


def _parse_kv(s: str) -> tuple[str, str]:
    if ":=" not in s:
        raise argparse.ArgumentTypeError(f"Expected KEY:=VALUE, got {s!r}")
    k, v = s.split(":=", 1)
    return k, v


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run a single ROS 2 launch file via LaunchService with optional global params.",
    )
    parser.add_argument("--pkg", required=True, help="ROS 2 package containing the launch file")
    parser.add_argument(
        "--file",
        required=True,
        help="Launch file name relative to share/<pkg>/launch/",
    )
    parser.add_argument(
        "--launch-arg",
        action="append",
        default=[],
        metavar="KEY:=VALUE",
        type=_parse_kv,
        help="Launch argument passed to the included file (repeatable)",
    )
    parser.add_argument(
        "--global-params-file",
        action="append",
        default=[],
        metavar="PATH",
        help="YAML parameter file injected as SetParameter actions before the include (repeatable)",
    )
    parser.add_argument(
        "--global-param",
        action="append",
        default=[],
        metavar="NAME:=JSON",
        type=_parse_kv,
        help="Parameter injected as a SetParameter action before the include, value as JSON (repeatable)",
    )
    parser.add_argument(
        "--namespace",
        default=None,
        metavar="NAMESPACE",
        help="Namespace pushed around the include (the parent path of the design node)",
    )
    args = parser.parse_args()

    sys.exit(
        _run(
            package=args.pkg,
            launch_file=args.file,
            launch_args=dict(args.launch_arg),
            global_params_files=args.global_params_file,
            global_params={name: json.loads(value) for name, value in args.global_param},
            namespace=args.namespace,
        )
    )


def _build_actions(
    full_path: str,
    launch_args: dict[str, str],
    global_params_files: list[str],
    global_params: Optional[dict[str, object]] = None,
    namespace: Optional[str] = None,
) -> list:
    """Actions of the launch description: parameters for the whole process, then the include.

    With a namespace the include runs in a group that pushes it, as a generated launch file does;
    the parameter actions stay outside the group so that they reach every node of the process.
    """
    from launch.actions import GroupAction, IncludeLaunchDescription
    from launch.launch_description_sources import AnyLaunchDescriptionSource

    actions = []
    for params_file in global_params_files:
        actions.extend(_set_params_from_yaml(params_file))
    if global_params:
        from launch_ros.actions import SetParameter

        actions.extend(SetParameter(name=name, value=value) for name, value in global_params.items())

    declared = _declared_args(full_path)
    actions.extend(_undeclared_args_as_set_params(launch_args, declared))

    str_args = {k: str(v) for k, v in launch_args.items()}
    include = IncludeLaunchDescription(
        AnyLaunchDescriptionSource(full_path),
        launch_arguments=str_args.items(),
    )
    if namespace:
        from launch_ros.actions import PushRosNamespace

        actions.append(GroupAction([PushRosNamespace(namespace), include]))
    else:
        actions.append(include)
    return actions


def _run(
    package: str,
    launch_file: str,
    launch_args: dict[str, str],
    global_params_files: list[str],
    global_params: Optional[dict[str, object]] = None,
    namespace: Optional[str] = None,
) -> int:
    import os
    import signal

    from ament_index_python.packages import get_package_share_directory
    from launch import LaunchDescription, LaunchService

    pkg_share = get_package_share_directory(package)
    full_path = os.path.normpath(os.path.join(pkg_share, "launch", launch_file))

    actions = _build_actions(full_path, launch_args, global_params_files, global_params, namespace)

    ls = LaunchService()
    ls.include_launch_description(LaunchDescription(actions))

    signal.signal(signal.SIGTERM, lambda sig, frame: ls.shutdown())

    return ls.run()


def _declared_args(launch_file_path: str) -> set:
    """Return arg names declared at the top level of an XML or Python launch file."""
    if launch_file_path.endswith(".xml"):
        import xml.etree.ElementTree as ET

        try:
            root = ET.parse(launch_file_path).getroot()
            return {el.get("name") for el in root.findall("arg") if el.get("name")}
        except Exception as exc:
            print(f"launch_runner: warning: cannot parse {launch_file_path}: {exc}", file=sys.stderr)
            return set()

    if launch_file_path.endswith(".py"):
        import ast

        try:
            with open(launch_file_path) as f:
                tree = ast.parse(f.read(), filename=launch_file_path)
            names: set = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    func = node.func
                    func_name = (
                        func.id
                        if isinstance(func, ast.Name)
                        else func.attr if isinstance(func, ast.Attribute) else None
                    )
                    if func_name == "DeclareLaunchArgument" and node.args:
                        first = node.args[0]
                        if isinstance(first, ast.Constant) and isinstance(first.value, str):
                            names.add(first.value)
            return names
        except Exception as exc:
            print(f"launch_runner: warning: cannot parse {launch_file_path}: {exc}", file=sys.stderr)
            return set()

    return set()


def _undeclared_args_as_set_params(launch_args: dict[str, str], declared: set) -> list:
    """Return SetParameter actions for args not declared by the launch file."""
    from launch_ros.actions import SetParameter

    return [SetParameter(name=key, value=_coerce(raw)) for key, raw in launch_args.items() if key not in declared]


def _coerce(raw: str) -> object:
    """Coerce a CLI string value to the natural Python type for SetParameter.

    Only called for args forwarded as SetParameter (undeclared by the launch
    file); declared args are always passed as strings via launch_arguments.
    Strings that look like integers but have leading zeros (e.g. "01") are
    preserved as strings to avoid silent data loss.
    """
    stripped = raw.strip()
    if stripped.startswith("["):
        import json as _json

        try:
            return _json.loads(stripped)
        except (ValueError, ImportError):
            pass
    try:
        v = int(stripped)
        if str(v) == stripped:  # reject "01", "+1" — preserve exact representation
            return v
    except ValueError:
        pass
    try:
        return float(stripped)
    except ValueError:
        pass
    low = stripped.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    return raw


def _set_params_from_yaml(yaml_path: str) -> list:
    """Return SetParameter actions for all params under ros__parameters in a YAML file."""
    import yaml
    from launch_ros.actions import SetParameter

    try:
        with open(yaml_path) as f:
            data = yaml.safe_load(f) or {}
    except Exception as exc:
        print(f"launch_runner: warning: cannot read {yaml_path}: {exc}", file=sys.stderr)
        return []

    params: dict = {}
    for ns_val in data.values():
        if isinstance(ns_val, dict):
            ros_params = ns_val.get("ros__parameters", {})
            if isinstance(ros_params, dict):
                params.update(ros_params)

    return [SetParameter(name=str(k), value=v) for k, v in params.items()]


if __name__ == "__main__":
    main()
