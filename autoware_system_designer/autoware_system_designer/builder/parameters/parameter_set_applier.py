import logging
from typing import TYPE_CHECKING, Dict, List, NamedTuple, Optional

from autoware_system_designer.builder.observations import record_observations
from autoware_system_designer.common.exceptions import ValidationError, error_context
from autoware_system_designer.common.parameter_types import scalar_text
from autoware_system_designer.common.source_location import format_source, source_from_config
from autoware_system_designer.model.namespace import node_target_in_scope
from autoware_system_designer.model.parameters import ParameterType
from autoware_system_designer.parser.data_validator import entity_name_decode

if TYPE_CHECKING:
    from autoware_system_designer.builder.instances.instances import Instance
    from autoware_system_designer.registry.config_registry import ConfigRegistry

logger = logging.getLogger(__name__)


class ParameterSetEntry(NamedTuple):
    """Node entry of a parameter set."""

    parameter_set: str
    node: str
    source: str


def warn_unmatched_entries(entry_matches: Dict[ParameterSetEntry, bool]) -> None:
    """Report the parameter set entries without a target node."""
    for entry, matched in entry_matches.items():
        if not matched:
            logger.warning(f"Parameter set '{entry.parameter_set}': no node matches '{entry.node}'{entry.source}")


def apply_parameter_set(
    owner_instance: "Instance",
    target_instance: "Instance",
    parameter_sets: List[str],
    config_registry: "ConfigRegistry",
    check_namespace: bool = True,
    file_parameter_type: ParameterType = ParameterType.OVERRIDE_FILE,
    direct_parameter_type: ParameterType = ParameterType.OVERRIDE,
    referrer_package: Optional[str] = None,
    entry_matches: Optional[Dict[ParameterSetEntry, bool]] = None,
) -> None:
    """Apply parameter set(s) to an instance using direct node targeting.

    The sets are applied in the listed order, so a later set overwrites an earlier one.

    Only applies parameters to nodes that are descendants of the given instance. *referrer_package* is
    the package of the design holding the references, the owner's package when not given. *entry_matches*
    collects whether each entry of the sets has a target node.
    """
    for param_set_id in parameter_sets:
        with error_context(f"applying parameter set '{param_set_id}' to instance '{target_instance.name}'"):
            param_set_name, entity_type = entity_name_decode(param_set_id)
            if entity_type != "parameter_set":
                raise ValidationError(
                    f"Invalid parameter set type: {entity_type}, at {owner_instance.configuration.file_path}"
                )

            owner_config = owner_instance.configuration
            if referrer_package is None and owner_config is not None:
                referrer_package = owner_config.package
            cfg_param_set = config_registry.get_parameter_set(param_set_name, referrer_package)

            def in_scope(node_path: str) -> bool:
                """Whether a node path lies under the instance the set is applied to."""
                return node_target_in_scope(node_path, target_instance.resolved_path)

            node_params = cfg_param_set.parameters
            logger.info(f"Applying parameter set '{param_set_name}' to component '{target_instance.name}'")

            # Substitution scope of this set: its local variables and the values it applies stay inside it.
            resolver_to_use = owner_instance.parameter_resolver
            if resolver_to_use:
                resolver_to_use = resolver_to_use.copy()
                for lv_idx, lv in enumerate(cfg_param_set.local_variables or []):
                    if not isinstance(lv, dict) or "name" not in lv or "value" not in lv:
                        continue
                    lv_source = source_from_config(cfg_param_set, f"/local_variables/{lv_idx}")
                    value = resolver_to_use.resolve_parameter_value(lv["value"], source=lv_source)
                    resolver_to_use.variable_map[lv["name"]] = scalar_text(value)

            for node_idx, param_config in enumerate(node_params):
                if isinstance(param_config, dict) and "node" in param_config:
                    node_namespace = param_config.get("node")
                    node_source = source_from_config(cfg_param_set, f"/parameters/{node_idx}/node")

                    entry = ParameterSetEntry(param_set_name, str(node_namespace), format_source(node_source))
                    if entry_matches is not None:
                        entry_matches.setdefault(entry, False)

                    # Only apply if the target node or wildcard prefix is under this component's namespace
                    if check_namespace and not in_scope(node_namespace):
                        logger.debug(
                            f"Parameter set '{param_set_name}' skip node '{node_namespace}' (component path '{target_instance.path}')"
                        )
                        continue

                    # Pre-check: verify the target node actually exists in this
                    # component's instance subtree.
                    if not target_instance.parameter_manager.find_matching_nodes(node_namespace):
                        logger.debug(
                            f"Parameter set '{param_set_name}' skip node '{node_namespace}' "
                            f"(not in '{target_instance.name}' subtree)"
                        )
                        continue

                    if entry_matches is not None:
                        entry_matches[entry] = True

                    param_files_raw = param_config.get("param_files") or []
                    param_values_raw = param_config.get("param_values") or []

                    # Resolve + validate parameter_files with per-entry source context
                    param_files = []
                    parameter_file_sources = []
                    if param_files_raw:
                        for pf_idx, pf in enumerate(param_files_raw):
                            if not isinstance(pf, dict):
                                logger.warning(
                                    f"Invalid param_files format in parameter set '{param_set_name}': {pf}{format_source(node_source)}"
                                )
                                continue
                            pf_source = source_from_config(
                                cfg_param_set, f"/parameters/{node_idx}/param_files/{pf_idx}"
                            )
                            resolved_mapping = {}
                            for param_name, file_path in pf.items():
                                if resolver_to_use:
                                    resolved_mapping[param_name] = resolver_to_use.resolve_parameter_file_path(
                                        file_path, source=pf_source
                                    )
                                else:
                                    resolved_mapping[param_name] = file_path
                            param_files.append(resolved_mapping)
                            parameter_file_sources.append(pf_source)

                    # Resolve parameters with per-entry source context
                    param_values = []
                    parameter_sources = []
                    if param_values_raw:
                        for p_idx, p in enumerate(param_values_raw):
                            if not isinstance(p, dict):
                                continue
                            p_source = source_from_config(cfg_param_set, f"/parameters/{node_idx}/param_values/{p_idx}")
                            resolved_p = p.copy()
                            if resolver_to_use and "value" in resolved_p:
                                resolved_p["value"] = resolver_to_use.resolve_parameter_value(
                                    resolved_p["value"], source=p_source
                                )
                            if resolver_to_use and "name" in resolved_p and "value" in resolved_p:
                                resolver_to_use.variable_map[resolved_p["name"]] = scalar_text(resolved_p["value"])
                            param_values.append(resolved_p)
                            parameter_sources.append(p_source)

                    # Apply parameters directly to the target node
                    target_instance.parameter_manager.apply_node_parameters(
                        node_namespace,
                        param_files,
                        param_values,
                        config_registry,
                        file_parameter_type=file_parameter_type,
                        direct_parameter_type=direct_parameter_type,
                        source=node_source,
                        parameter_file_sources=parameter_file_sources,
                        parameter_sources=parameter_sources,
                        resolver=resolver_to_use,
                        resolved=resolver_to_use is not None,
                    )
                    logger.debug(
                        f"Applied parameters to node '{node_namespace}' from set '{param_set_name}' files={len(param_files)} configs={len(param_values)}"
                    )

            record_observations(
                target_instance, cfg_param_set, param_set_name, direct_parameter_type, check_namespace, in_scope
            )
