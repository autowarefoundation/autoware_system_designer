import logging
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from autoware_system_designer.builder.config.launch_manager import LaunchManager
from autoware_system_designer.builder.ee_architecture import peripheral_arguments
from autoware_system_designer.builder.instances.node_groups import apply_node_groups
from autoware_system_designer.builder.parameters.global_parameters import apply_global_parameters
from autoware_system_designer.builder.parameters.parameter_set_applier import apply_parameter_set
from autoware_system_designer.common.exceptions import ValidationError, error_context
from autoware_system_designer.common.source_location import SourceLocation, format_source, source_from_config
from autoware_system_designer.model.config import component_parameter_sets, declaring_package
from autoware_system_designer.model.namespace import Namespace
from autoware_system_designer.model.parameters import ParameterType
from autoware_system_designer.parser.data_validator import entity_name_decode

if TYPE_CHECKING:
    from autoware_system_designer.builder.instances.instances import Instance
    from autoware_system_designer.registry.config_registry import ConfigRegistry

logger = logging.getLogger(__name__)


def _resolve_component_path(component_name: str, raw_path: str | None) -> tuple[Namespace, Namespace]:
    """Resolve component namespace and full component path."""
    if raw_path and not isinstance(raw_path, str):
        raise ValidationError(f"Invalid component path type for '{component_name}': {type(raw_path).__name__}")

    path = (raw_path or "").strip()
    # empty raw_path: place component under root with its name as namespace
    if not path:
        resolved_path = Namespace([component_name])
        return Namespace(), resolved_path

    # raw_path is root: place component directly at root
    resolved_path = Namespace.from_path(path)
    if not resolved_path:
        return Namespace(), Namespace()

    # raw_path is not root: remapped component. decompose to namespace and name
    return Namespace(resolved_path[:-1]), resolved_path


def set_instances(
    instance: "Instance",
    entity_id: str,
    config_registry: "ConfigRegistry",
    referrer_package: Optional[str] = None,
) -> None:
    """Resolve the entity of an instance and build its subtree; *referrer_package* is the package of the design
    holding the reference."""
    source = _config_source(instance)
    with error_context(f"setting instances for {entity_id}", source=source):
        entity_name, entity_type = entity_name_decode(entity_id)
        if entity_type == "system":
            set_system_instances(instance, config_registry)
        elif entity_type == "module":
            set_module_instances(instance, entity_id, entity_name, config_registry, referrer_package)
        elif entity_type == "node":
            set_node_instances(instance, entity_id, entity_name, config_registry, referrer_package)


def _config_source(instance: "Instance") -> Optional[SourceLocation]:
    if instance.configuration is None or instance.configuration.file_path is None:
        return None
    return SourceLocation(file_path=Path(instance.configuration.file_path))


def set_system_instances(instance: "Instance", config_registry: "ConfigRegistry") -> None:
    """Set instances for system entity type.

    Creates component instances from the system configuration.
    """
    if instance.configuration is not None:
        instance.source_file = (
            str(instance.configuration.file_path) if instance.configuration.file_path is not None else None
        )

    components_to_instantiate = instance.configuration.components

    # First pass: create all component instances
    for cfg_component in components_to_instantiate:
        compute_unit_name = cfg_component.compute_unit
        instance_name = cfg_component.name
        entity_id = cfg_component.entity
        namespace, resolved_path = _resolve_component_path(instance_name, cfg_component.path)

        # create instance
        child_instance = _create_child_instance(instance_name, compute_unit_name, namespace, instance)
        child_instance.set_resolved_path(resolved_path)
        child_instance.debug = cfg_component.debug

        with error_context(f"setting component instance '{instance_name}'", source=_config_source(instance)):
            try:
                set_instances(
                    child_instance,
                    entity_id,
                    config_registry,
                    declaring_package(instance.configuration, "components", instance_name),
                )
            except Exception:
                # keep the failed child visible for debugging
                instance.children[instance_name] = child_instance
                raise

        instance.children[instance_name] = child_instance
        logger.debug(
            f"System instance '{instance.path}' added component '{instance_name}' (uid={child_instance.unique_id})"
        )

    # Apply system-level parameter sets
    if hasattr(instance.configuration, "parameter_sets") and instance.configuration.parameter_sets:
        parameter_sets_to_apply = instance.configuration.parameter_sets
        count = 1 if isinstance(parameter_sets_to_apply, str) else len(parameter_sets_to_apply)
        logger.info(f"Applying {count} system-level parameter set(s)")

        # Apply to self (root), disabling namespace check to allow global parameters
        for position, reference in enumerate(component_parameter_sets({"parameter_sets": parameter_sets_to_apply})):
            apply_parameter_set(
                instance,
                instance,
                [reference],
                config_registry,
                check_namespace=False,
                file_parameter_type=ParameterType.MODE_FILE,
                direct_parameter_type=ParameterType.MODE,
                referrer_package=declaring_package(instance.configuration, "parameter_sets", position),
                entry_matches=instance.parameter_set_entries,
            )

    # Second pass: apply parameter sets after all instances are created
    # This ensures that parameter_sets can target nodes across different components
    for cfg_component in components_to_instantiate:
        child_instance = instance.children[cfg_component.name]
        apply_parameter_set(
            instance,
            child_instance,
            cfg_component.parameter_sets,
            config_registry,
            referrer_package=declaring_package(instance.configuration, "components", cfg_component.name),
            entry_matches=instance.parameter_set_entries,
        )

    # Third pass: node parameters an E/E architecture gives, bound at launch by their system arguments.
    apply_peripheral_parameters(instance, config_registry)

    # Fourth pass: global parameters of the system, given to every node at the lowest priority.
    apply_global_parameters(instance, config_registry)

    # Fifth pass: set node groups.
    apply_node_groups(instance)


def apply_peripheral_parameters(instance: "Instance", config_registry: "ConfigRegistry") -> None:
    """Set each node parameter a peripheral takes from the E/E architecture to its system argument."""
    peripherals = getattr(instance.configuration, "peripherals", None)
    for entry in peripheral_arguments(peripherals):
        source = source_from_config(instance.configuration, "/peripherals")
        if not entry["nodes"]:
            logger.warning(
                f"Peripheral '{entry['peripheral']}' gives parameter '{entry['parameter']}' and names no node"
                f"{format_source(source)}"
            )
            continue
        for node in entry["nodes"]:
            if not instance.parameter_manager.find_matching_nodes(node):
                logger.info(f"Peripheral '{entry['peripheral']}': node '{node}' is not in this mode")
                continue
            try:
                instance.parameter_manager.apply_node_parameters(
                    node,
                    [],
                    [{"name": entry["parameter"], "type": "string", "value": f"$(var {entry['argument']})"}],
                    config_registry,
                    direct_parameter_type=ParameterType.MODE,
                    source=source,
                    parameter_sources=[source],
                )
            except Exception as exc:
                logger.warning(
                    f"Peripheral '{entry['peripheral']}': parameter '{entry['parameter']}' of node '{node}' is not "
                    f"set from the E/E architecture: {exc}"
                )


def set_module_instances(
    instance: "Instance",
    entity_id: str,
    entity_name: str,
    config_registry: "ConfigRegistry",
    referrer_package: Optional[str] = None,
) -> None:
    """Set instances for module entity type."""
    logger.info(f"Setting module entity {entity_id} for instance {instance.path}")
    instance.configuration = config_registry.get_module(entity_name, referrer_package)
    instance.source_file = (
        str(instance.configuration.file_path) if instance.configuration.file_path is not None else None
    )
    instance.entity_type = "module"

    # A module is identified by its design file: one entity can be referenced under several spellings.
    module_id = instance.source_file or entity_id
    if module_id in instance.parent_module_list:
        raise ValidationError(f"Config is already set: {entity_id}, avoid circular reference")
    instance.parent_module_list.append(module_id)

    # set children
    create_module_children(instance, config_registry)

    # run the module configuration
    run_module_configuration(instance)


def set_node_instances(
    instance: "Instance",
    entity_id: str,
    entity_name: str,
    config_registry: "ConfigRegistry",
    referrer_package: Optional[str] = None,
) -> None:
    """Set instances for node entity type."""
    logger.info(f"Setting node entity {entity_id} for instance {instance.path}")
    instance.configuration = config_registry.get_node(entity_name, referrer_package)
    instance.source_file = (
        str(instance.configuration.file_path) if instance.configuration.file_path is not None else None
    )
    instance.entity_type = "node"
    instance.debug = instance.debug or instance.configuration.debug
    instance.launch_manager = LaunchManager.from_config(instance.configuration)

    # run the node configuration
    run_node_configuration(instance, config_registry)


def create_module_children(instance: "Instance", config_registry: "ConfigRegistry") -> None:
    """Create child instances for module entities."""
    cfg_node_list = instance.configuration.instances
    for idx, cfg_node in enumerate(cfg_node_list):
        # check if cfg_node has 'name' and 'entity'
        if "name" not in cfg_node or "entity" not in cfg_node:
            raise ValidationError(
                f"Module instance configuration must have 'name' and 'entity' fields, at {instance.configuration.file_path}"
            )

        child_name = cfg_node.get("name")
        name_parts = child_name.split("/")
        actual_name = name_parts[-1]
        extra_ns = name_parts[:-1]
        effective_ns = list(instance.resolved_path) + extra_ns
        child_instance = _create_child_instance(
            actual_name,
            instance.compute_unit,
            effective_ns,
            instance,
            layer_delta=1,
        )
        child_instance.parent_module_list = instance.parent_module_list.copy()
        child_instance.debug = instance.debug or cfg_node.get("debug") is True

        # recursive call of set_instances
        with error_context(f"setting child instance '{child_name}'", source=_config_source(instance)):
            try:
                set_instances(
                    child_instance,
                    cfg_node.get("entity"),
                    config_registry,
                    declaring_package(instance.configuration, "instances", child_name),
                )
            except Exception:
                # keep the failed child visible for debugging
                instance.children[child_name] = child_instance
                raise
        instance.children[child_name] = child_instance


def run_module_configuration(instance: "Instance") -> None:
    if instance.entity_type != "module":
        raise ValidationError(
            f"run_module_configuration is only supported for module, at {instance.configuration.file_path}"
        )

    # link the children; the links create the module's boundary ports
    instance.link_manager.set_links()

    # log module configuration
    instance.link_manager.log_module_configuration()


def run_node_configuration(instance: "Instance", config_registry: "ConfigRegistry") -> None:
    if instance.entity_type != "node":
        raise ValidationError(
            f"run_node_configuration is only supported for node, at {instance.configuration.file_path}"
        )

    # set ports
    instance.link_manager.initialize_node_ports()

    # Initialize node parameters; processes are built once the tree's parameters are final
    instance.parameter_manager.initialize_node_parameters(config_registry)


def _create_child_instance(
    name: str,
    compute_unit: str,
    namespace: list[str],
    parent_instance: "Instance",
    layer_delta: int = 0,
) -> "Instance":
    from autoware_system_designer.builder.instances.instances import Instance

    child_instance = Instance(name, compute_unit, namespace, parent_instance.layer + layer_delta)
    child_instance.parent = parent_instance
    # parameter resolver propagation
    if parent_instance.parameter_resolver:
        child_instance.set_parameter_resolver(parent_instance.parameter_resolver)

    return child_instance
