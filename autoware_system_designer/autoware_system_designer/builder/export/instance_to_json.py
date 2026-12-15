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

"""Projection of the in-memory Instance graph to the system-structure payload.

Field-level serialization is generic (model.serde reads the record schema off
the model dataclasses); this module owns only what a record cannot know about
itself: the boundary-relative direction of link ends and tree assembly across the
instance's managers.
"""

from typing import TYPE_CHECKING, Any, Dict

from autoware_system_designer.builder.compute_units import communication_domain_records, compute_unit_records
from autoware_system_designer.builder.ee_architecture import peripheral_nodes
from autoware_system_designer.model.config import SystemConfig
from autoware_system_designer.model.export_schema import (
    SCHEMA_VERSION,
    EventData,
    InstanceData,
    ParameterData,
    ParameterFileData,
    PortData,
    SystemStructureMetadata,
    SystemStructurePayload,
)
from autoware_system_designer.model.serde import dump
from autoware_system_designer.structure.json_io import save_system_structure

if TYPE_CHECKING:
    from autoware_system_designer.builder.instances import Instance


def serialize_event(event) -> EventData | None:
    if not event:
        return None
    return dump(event)


def serialize_port(port) -> PortData:
    data = dump(port)
    # Base ports carry no server/user references.
    data.setdefault("connected_ids", [])
    if port.is_debug:
        data["debug"] = True
    return data


def collect_launcher_data(instance: "Instance") -> Dict[str, Any]:
    """Collect node data required for launcher generation."""
    if instance.entity_type != "node":
        return {}

    if getattr(instance, "launch_manager", None) is not None:
        return instance.launch_manager.get_launcher_data(instance)

    return {}


def collect_instance_data(instance: "Instance") -> InstanceData:
    """Assemble the instance tree payload from the instance and its managers."""
    data: InstanceData = {
        "name": instance.name,
        "unique_id": instance.unique_id,
        "entity_type": instance.entity_type,
        "namespace": instance.namespace.to_string(),
        "path": instance.path,
        "compute_unit": instance.compute_unit,
        "source_file": instance.source_file,
        "in_ports": _collect_in_ports(instance),
        "out_ports": _collect_out_ports(instance),
        "children": _collect_children(instance),
        "links": _collect_links(instance),
        "events": _collect_events(instance),
        "parameters": _collect_parameters(instance),
    }
    # Names of the instance and of its ports are unique within this communication domain.
    if instance.communication_domain:
        data["communication_domain"] = instance.communication_domain
    if instance.debug:
        data["debug"] = True

    if instance.entity_type == "node":
        data["package"] = instance.launch_manager.package_name
        data["parameter_files"] = _collect_parameter_files(instance)
        # A design-only node is launched outside the design; it and a debug node the debug level
        # turns off are not launched and carry no launcher.
        data["launched"] = bool(instance.launched)
        if instance.design_only:
            data["design_only"] = True
        elif instance.launched:
            data["launcher"] = collect_launcher_data(instance)

    return data


def _collect_in_ports(instance: "Instance") -> list[PortData]:
    """Collect and serialize all input ports."""
    return [serialize_port(p) for p in instance.link_manager.get_all_in_ports()]


def _collect_out_ports(instance: "Instance") -> list[PortData]:
    """Collect and serialize all output ports."""
    return [serialize_port(p) for p in instance.link_manager.get_all_out_ports()]


def _collect_children(instance: "Instance") -> list[InstanceData]:
    """Recursively collect child instance data."""
    if not hasattr(instance, "children"):
        return []
    return [collect_instance_data(child) for child in instance.children.values()]


def _collect_links(instance: "Instance") -> list[Dict[str, Any]]:
    """Collect and serialize all links by the ids of their ports; an outward end is a port of the instance itself."""
    if not hasattr(instance.link_manager, "links"):
        return []

    boundary_path = instance.resolved_path
    result = []
    for link in instance.link_manager.get_all_links():
        data = dump(link)
        data["from_port_id"] = link.from_port.unique_id
        data["to_port_id"] = link.to_port.unique_id
        data["from_outward"] = link.from_port.namespace == boundary_path
        data["to_outward"] = link.to_port.namespace == boundary_path
        if link.is_debug:
            data["debug"] = True
        result.append(data)
    return result


def _collect_events(instance: "Instance") -> list[EventData | None]:
    """Collect and serialize all events."""
    return [serialize_event(e) for e in instance.event_manager.get_all_events()]


def _local_source(record: Dict[str, Any], instance: "Instance") -> Dict[str, Any]:
    """*record* with a source in the design file of the instance left without ``file_path``."""
    source = record.get("source")
    if source and instance.source_file and source.get("file_path") == str(instance.source_file):
        del source["file_path"]
    return record


def _collect_parameters(instance: "Instance") -> list[ParameterData]:
    """Collect and serialize all parameters."""
    return [_local_source(dump(p), instance) for p in instance.parameter_manager.get_all_parameters()]


def _collect_parameter_files(instance: "Instance") -> list[ParameterFileData]:
    """Collect and serialize all parameter files."""
    return [_local_source(dump(pf), instance) for pf in instance.parameter_manager.get_all_parameter_files()]


def _collect_compute_units(instance: "Instance") -> list[Dict[str, Any]]:
    """Compute units declared by the system config in effect for this mode; each names its communication domain."""
    configuration = getattr(instance, "configuration", None)
    if not getattr(configuration, "compute_units", None):
        return []
    return compute_unit_records(configuration, with_domain_id=False)


def _collect_communication_domains(instance: "Instance") -> list[Dict[str, Any]]:
    """Communication domains declared by the system config in effect for this mode."""
    configuration = getattr(instance, "configuration", None)
    return communication_domain_records(configuration) if isinstance(configuration, SystemConfig) else []


def _node_paths(instance: "Instance", paths: set) -> set:
    if instance.entity_type == "node":
        paths.add(instance.path)
    for child in getattr(instance, "children", {}).values():
        _node_paths(child, paths)
    return paths


def _collect_peripherals(instance: "Instance") -> list[Dict[str, Any]]:
    """Peripherals of the system with their gateway nodes in this mode: the nodes that talk to the hardware."""
    peripherals = getattr(getattr(instance, "configuration", None), "peripherals", None)
    if not isinstance(peripherals, list):
        return []
    present = _node_paths(instance, set())
    return [
        {
            "name": peripheral["name"],
            "description": peripheral.get("description", ""),
            "component": peripheral.get("component"),
            "nodes": [path for path in peripheral_nodes(peripheral) if path in present],
        }
        for peripheral in peripherals
        if isinstance(peripheral, dict) and isinstance(peripheral.get("name"), str)
    ]


def collect_system_structure(instance: "Instance", system_name: str, mode: str) -> SystemStructurePayload:
    """Collect instance data with schema/version metadata for JSON handover."""
    metadata = {
        "system_name": system_name,
        "mode": mode,
        "compute_units": _collect_compute_units(instance),
        "communication_domains": _collect_communication_domains(instance),
    }
    configuration = getattr(instance, "configuration", None)
    if isinstance(configuration, SystemConfig):
        metadata["debug_level"] = configuration.effective_debug_level
    # A deployment instance holds what its bridges carry once its connections are set.
    carriage = getattr(instance, "domain_bridges", None)
    if carriage is not None and carriage.records:
        metadata["domain_bridges"] = carriage.records
    peripherals = _collect_peripherals(instance)
    if peripherals:
        metadata["peripherals"] = peripherals
    global_parameters = getattr(instance, "global_parameters", None)
    if global_parameters:
        metadata["global_parameters"] = [_local_source(dump(p), instance) for p in global_parameters]
    observations = getattr(instance, "observations", None)
    if observations:
        metadata["observations"] = observations
    return {
        "schema_version": SCHEMA_VERSION,
        "metadata": metadata,
        "data": collect_instance_data(instance),
    }


def build_system_structure_snapshot(
    instance, system_name: str, mode: str, step: str, error: Exception | None = None
) -> SystemStructurePayload:
    """Build a system structure payload with step/error metadata for snapshots."""

    payload = collect_system_structure(instance, system_name, mode)
    metadata: SystemStructureMetadata = payload.setdefault("metadata", {})
    metadata["step"] = step
    if error:
        metadata["error"] = {
            "message": str(error),
            "type": error.__class__.__name__,
        }
    return payload


def save_system_structure_snapshot(
    output_path: str,
    instance,
    system_name: str,
    mode: str,
    step: str,
    error: Exception | None = None,
    workspace_root: str | None = None,
) -> SystemStructurePayload:
    """Build and save a system structure snapshot payload to JSON."""

    payload = build_system_structure_snapshot(instance, system_name, mode, step, error)
    save_system_structure(output_path, payload, workspace_root=workspace_root)
    return payload
