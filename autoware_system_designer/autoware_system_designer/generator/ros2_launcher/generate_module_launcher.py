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

import logging
import os
from pathlib import Path
from typing import Any, Dict, List

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.naming import GLOBAL_PARAMETER_LOADER_PACKAGE
from autoware_system_designer.common.path_utils import export_path
from autoware_system_designer.common.source_location import SourceLocation, format_source
from autoware_system_designer.common.template_renderer import TemplateRenderer
from autoware_system_designer.generator.ros2_launcher.component_map import (
    build_serialized_system_component_maps,
    collect_component_nodes,
)
from autoware_system_designer.structure.component_interface import component_launch_file, component_subsystem_config

logger = logging.getLogger(__name__)


def _ensure_directory(directory_path: str) -> None:
    """Ensure directory exists by creating it if necessary."""

    os.makedirs(directory_path, exist_ok=True)


def _render_template_to_file(template_name: str, output_file_path: str, template_data: dict) -> None:
    """Render template and write to file with error handling."""

    try:
        renderer = TemplateRenderer()
        launcher_xml = renderer.render_template(template_name, **template_data)

        with open(output_file_path, "w") as f:
            f.write(launcher_xml)

        logger.info(f"Successfully generated launcher: {output_file_path}")
    except Exception as e:
        src = SourceLocation(file_path=Path(output_file_path))
        logger.error(f"Failed to generate launcher {output_file_path}: {e}{format_source(src)}")
        raise


def _generate_component_launcher(
    compute_unit: str,
    component: Dict[str, Any],
    output_dir: str,
    system_file: str,
    mode: str,
    component_forward_args: List[str] | None = None,
):
    """Generate the launcher of a system component, a subsystem behind its interface arguments."""

    # The subsystem launcher imports this package.
    from autoware_system_designer.generator.subsystem_launcher import generate_component_subsystem_launcher

    launcher_file = export_path(output_dir, *component_launch_file(compute_unit, component.get("name", "")))
    _ensure_directory(os.path.dirname(launcher_file))
    logger.debug(f"Creating component launcher: {launcher_file}")

    subsystem = component_subsystem_config(component, component_forward_args or [], system_file)
    try:
        generate_component_subsystem_launcher(subsystem, component, launcher_file, mode)
    except Exception as e:
        src = SourceLocation(file_path=Path(launcher_file))
        logger.error(f"Failed to generate launcher {launcher_file}: {e}{format_source(src)}")
        raise


# Domain identifiers of the default DDS port mapping.
ROS_DOMAIN_ID_MAX = 232


def _ros_domain_id(compute_unit: str, domain_id: int | None) -> int | None:
    """The communication domain identifier of a unit as a ROS domain."""
    if domain_id is not None and not 0 <= domain_id <= ROS_DOMAIN_ID_MAX:
        raise ValidationError(
            f"Compute unit '{compute_unit}': communication domain identifier {domain_id} is no ROS domain "
            f"(0..{ROS_DOMAIN_ID_MAX})"
        )
    return domain_id


def _generate_compute_unit_launcher(
    compute_unit: str,
    components: list,
    output_dir: str,
    forward_args: List[str] | None = None,
    component_forward_args: Dict[str, List[str]] | None = None,
    ros_domain_id: int | None = None,
    system_file: str = "",
):
    """Generate compute unit launcher from serialized system structure."""

    # The subsystem launcher imports this package.
    from autoware_system_designer.generator.subsystem_launcher import component_interface_arguments

    compute_unit_dir = export_path(output_dir, compute_unit)
    _ensure_directory(compute_unit_dir)

    launcher_file = export_path(compute_unit_dir, f"{compute_unit.lower()}.launch.xml")
    logger.debug(f"Creating compute unit launcher: {launcher_file}")

    # Components are included in system-design declaration order; global
    # parameter setters must run before the nodes that read them.
    components_data = []
    # Interface arguments an unscoped component leaves set, by name, with the component declaring them.
    unscoped_interfaces: Dict[str, str] = {}
    for component in components:
        component_name = component.get("name", "")
        args_for_component = (component_forward_args or {}).get(component_name, [])
        subsystem = component_subsystem_config(component, args_for_component, system_file)
        interfaces = [interface.name for interface in component_interface_arguments(subsystem, component)]
        shadowed = [name for name in interfaces if name in unscoped_interfaces]
        if shadowed:
            raise ValidationError(
                f"Compute unit '{compute_unit}': interface argument '{shadowed[0]}' of component '{component_name}' "
                f"is already set by component '{unscoped_interfaces[shadowed[0]]}', which is included unscoped for "
                "its global parameter loader; declare the loader as a component of its own"
            )
        # The parameters a global parameter loader sets must reach the components after it.
        scoped = all(
            node.get("package") != GLOBAL_PARAMETER_LOADER_PACKAGE for node in collect_component_nodes(component)
        )
        if not scoped:
            unscoped_interfaces.update({name: component_name for name in interfaces})
        components_data.append({"component": component_name, "args": args_for_component, "scoped": scoped})

    template_data = {
        "compute_unit": compute_unit,
        "components": components_data,
        "forward_args": forward_args or [],
        "ros_domain_id": ros_domain_id,
    }
    _render_template_to_file("compute_unit_launcher.xml.jinja2", launcher_file, template_data)


def generate_module_launch_file(
    instance: Dict[str, Any],
    output_dir: str,
    forward_args: List[str] | None = None,
    compute_units: List[str] | None = None,
    domain_ids: Dict[str, int] | None = None,
    mode: str = "",
):
    """Main entry point for launcher generation.

    *compute_units* is the list of launchable units; each gets a compute-unit
    launcher even when no component of this mode runs on it, and components on
    any other unit get none. Without a declaration the units are the ones the
    components reference. A unit in *domain_ids* launches its nodes in the ROS
    domain of that identifier. A unit launcher includes the launcher of each of
    its components and passes arguments only: every component launcher is a
    subsystem whose interface arguments default to the topics of the system.
    """

    logger.debug(f"Generating launcher from system structure data in {output_dir}")

    if instance.get("entity_type") != "system":
        logger.debug("Launcher generation expects system-level data; skipping.")
        return

    compute_unit_map, component_args_by_id, component_map = build_serialized_system_component_maps(
        instance, forward_args
    )

    launcher_units = compute_units if compute_units is not None else list(compute_unit_map)
    for compute_unit in launcher_units:
        components = compute_unit_map.get(compute_unit, [])
        component_args_map = {
            component.get("name", ""): component_args_by_id.get((compute_unit, component.get("name", "")), [])
            for component in components
        }
        _generate_compute_unit_launcher(
            compute_unit,
            components,
            output_dir,
            forward_args=forward_args,
            component_forward_args=component_args_map,
            ros_domain_id=_ros_domain_id(compute_unit, (domain_ids or {}).get(compute_unit)),
            system_file=instance.get("source_file") or "",
        )

    for (compute_unit, component_name), components in component_map.items():
        if compute_unit not in launcher_units:
            continue
        for component in components:
            _generate_component_launcher(
                compute_unit,
                component,
                output_dir,
                instance.get("source_file") or "",
                mode,
                component_forward_args=component_args_by_id.get((compute_unit, component_name), []),
            )
