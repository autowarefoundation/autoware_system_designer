"""Template rendering utilities for consistent Jinja2 rendering across the project."""

from __future__ import annotations

import json
import os
from functools import lru_cache
from typing import Any, Mapping, Optional, Tuple

import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from autoware_system_designer.common.naming import GLOBAL_PARAMETER_LOADER_PACKAGE
from autoware_system_designer.common.parameter_types import (
    escape_launch_substitutions,
    is_launch_text,
    scalar_text,
    to_launch_arg_attr,
    to_launch_param_attr,
    to_set_parameter_attr,
    typed_parameter_value,
)


def _get_template_directories() -> list[str]:
    """Resolve template search paths.

    Supports both source checkout and installed site-packages layouts.
    """

    # Base dir is .../autoware_system_designer/common
    base_dir = os.path.dirname(os.path.abspath(__file__))

    # Templates bundled in-package
    core_template_dir = os.path.abspath(os.path.join(base_dir, "../generator/templates"))
    ros2_launcher_template_dir = os.path.abspath(os.path.join(base_dir, "../generator/ros2_launcher/templates"))

    template_dirs: list[str] = []

    if os.path.exists(core_template_dir):
        template_dirs.append(core_template_dir)

    if os.path.exists(ros2_launcher_template_dir):
        template_dirs.append(ros2_launcher_template_dir)

    if template_dirs:
        return template_dirs

    # Fallback: try ROS package share directory
    try:
        from ament_index_python.packages import get_package_share_directory

        share_dir = get_package_share_directory("autoware_system_designer")
        share_template_dir = os.path.join(share_dir, "generator", "templates")
        share_ros2_launcher_template_dir = os.path.join(share_dir, "generator", "ros2_launcher", "templates")

        if os.path.exists(share_template_dir):
            template_dirs.append(share_template_dir)

        if os.path.exists(share_ros2_launcher_template_dir):
            template_dirs.append(share_ros2_launcher_template_dir)

        return template_dirs
    except Exception:
        return []


@lru_cache(maxsize=None)
def _environment(template_dirs: Tuple[str, ...]) -> Environment:
    """Environment per template search path, shared by renderers so each template compiles once."""
    env = Environment(
        loader=FileSystemLoader(list(template_dirs)),
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
        newline_sequence="\n",
        # Markup templates escape every interpolated value; JS templates quote via tojson.
        autoescape=select_autoescape(enabled_extensions=("html.jinja2", "xml.jinja2"), default=False),
    )
    # tojson keeps declaration key order.
    env.policies["json.dumps_kwargs"] = {}
    env.filters["launch_param_attr"] = to_launch_param_attr
    env.filters["launch_arg_attr"] = to_launch_arg_attr
    env.filters["launch_param_value"] = _launch_param_value
    env.filters["yaml_param_value"] = _yaml_param_value
    env.filters["set_parameter_attr"] = lambda param: to_set_parameter_attr(param["value"], param.get("type"))
    env.globals["launch_file_namespace"] = launch_file_namespace
    env.globals["launch_file_scoped"] = launch_file_scoped
    return env


def launch_file_namespace(node: Mapping[str, Any]) -> Optional[str]:
    """Namespace that a launcher pushes around an included launch file, or None for no push.

    None (a subsystem: the enclosing groups give it), the root and the global parameter loader,
    whose SetParameter actions must reach the nodes launched after it, get no push.
    """
    namespace = node.get("namespace")
    if namespace in (None, "", "/") or node.get("package") == GLOBAL_PARAMETER_LOADER_PACKAGE:
        return None
    return namespace


def launch_file_scoped(node: Mapping[str, Any]) -> bool:
    """Whether a launcher keeps an included launch file in a group of its own.

    The group holds the arguments of the include and the parameters it sets; the global
    parameter loader has none, as its parameters are for the nodes launched after it.
    """
    return node.get("package") != GLOBAL_PARAMETER_LOADER_PACKAGE


def _yaml_param_value(param: Mapping[str, Any]) -> str:
    """Single-line YAML text of a parameter value that reads back as the value of its type."""
    value = typed_parameter_value(param["value"], param.get("type"))
    if isinstance(value, tuple):
        value = list(value)
    if isinstance(value, (bool, int, float)):
        return scalar_text(value)
    # Text holding a line break is written as a JSON string, which YAML reads on one line.
    items = value if isinstance(value, list) else [value]
    if any(isinstance(item, str) and "\n" in item for item in items):
        return json.dumps(value)
    # A one-element flow sequence keeps the scalar on one line without a document end marker.
    return yaml.safe_dump([value], default_flow_style=True, width=1_000_000_000).strip()[1:-1]


def _launch_param_value(param: Mapping[str, Any]) -> Markup:
    """The ``value`` attribute of a launch XML ``<param>``, with ``type="str"`` where the value needs it."""
    data_type = param.get("type")
    text = to_launch_param_attr(param["value"], data_type)
    if not param.get("allow_substs", True):
        text = escape_launch_substitutions(text)
    attrs = Markup('value="{}"').format(text)
    if is_launch_text(param["value"], data_type):
        attrs += Markup(' type="str"')
    return attrs


class TemplateRenderer:
    """Unified template rendering utility."""

    def __init__(self, template_dir: str | list[str] | None = None):
        if template_dir is None:
            template_dirs = _get_template_directories()
        elif isinstance(template_dir, str):
            template_dirs = [template_dir]
        else:
            template_dirs = list(template_dir)

        self.template_dirs = template_dirs
        self.env = _environment(tuple(template_dirs))

    def render_template(self, template_name: str, **kwargs) -> str:
        template = self.env.get_template(template_name)
        return template.render(**kwargs)

    def render_template_to_file(self, template_name: str, output_path: str, **kwargs) -> None:
        content = self.render_template(template_name, **kwargs)
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        if os.path.exists(output_path):
            os.remove(output_path)
        with open(output_path, "w") as f:
            f.write(content)
