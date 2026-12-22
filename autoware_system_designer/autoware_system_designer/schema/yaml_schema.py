from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, List, Sequence, Tuple

import jsonschema

from autoware_system_designer.common.parameter_types import is_supported_parameter_type, normalize_type_name
from autoware_system_designer.common.selectors import (
    OBSERVED_KEYS,
    OBSERVED_LIST_KEYS,
    OBSERVED_PATTERN,
    SelectorError,
    observed_mode,
    parse_selector,
)
from autoware_system_designer.schema.format_version import (
    FormatVersionError,
    check_format_version,
    parse_format_version,
)
from autoware_system_designer.schema.issue import SchemaIssue
from autoware_system_designer.schema.json_schema_loader import load_schema
from autoware_system_designer.schema.system_checks import (
    communication_domain_issues,
    compute_unit_issues,
    domain_bridge_issues,
)


def _jp_escape(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


# Compiled validators by schema identity; each entry holds its schema so the id stays unique.
_VALIDATOR_CACHE: Dict[int, Tuple[dict, Any]] = {}


def _validator_for(schema: dict) -> Any:
    """Validator for a schema, checked against its metaschema once."""
    cached = _VALIDATOR_CACHE.get(id(schema))
    if cached is not None:
        return cached[1]
    validator_cls = jsonschema.validators.validator_for(schema)
    validator_cls.check_schema(schema)
    validator = validator_cls(schema)
    _VALIDATOR_CACHE[id(schema)] = (schema, validator)
    return validator


def _schema_issues(data: Any, schema: dict) -> List[SchemaIssue]:
    """Most relevant violation of the schema, if any, as a SchemaIssue."""
    try:
        error = jsonschema.exceptions.best_match(_validator_for(schema).iter_errors(data))
    except Exception as e:
        return [SchemaIssue(message=f"JSON Schema validation error: {str(e)}", yaml_path="")]
    if error is None:
        return []
    path = "/" + "/".join(str(p) for p in error.absolute_path) if error.absolute_path else ""
    return [SchemaIssue(message=error.message, yaml_path=path)]


def validate_against_schema(
    data: Any,
    *,
    entity_type: str = None,
    format_version: str = None,
    json_schema_dict: dict = None,
) -> List[SchemaIssue]:
    """Validate data against schema.

    This function uses JSON Schema validation and semantic checks.

    Args:
        data: Data to validate
        entity_type: Entity type for JSON Schema loading
        format_version: Format version for JSON Schema loading
        json_schema_dict: JSON Schema dictionary to validate against

    Returns:
        List of SchemaIssue objects
    """
    if not isinstance(data, dict):
        return [SchemaIssue(message="Root must be a mapping/object", yaml_path="")]

    if json_schema_dict is not None:
        return _schema_issues(data, json_schema_dict)

    if entity_type is not None and format_version is not None:
        try:
            json_schema = load_schema(entity_type, format_version)
        except FileNotFoundError as e:
            return [SchemaIssue(message=str(e), yaml_path="")]
        except Exception as e:
            return [SchemaIssue(message=f"Failed to load JSON Schema: {str(e)}", yaml_path="")]
        return _schema_issues(data, json_schema)

    return [SchemaIssue(message="No schema provided for validation", yaml_path="")]


# -------------------------
# Semantic checks
# -------------------------


def _node_semantics(config: Dict[str, Any]) -> Iterable[SchemaIssue]:
    launch = config.get("launch")
    if launch is None or not isinstance(launch, dict):
        launch = None

    issues: List[SchemaIssue] = []
    design_only = launch is not None and launch.get("launch_state") == "design_only"

    if launch is not None:
        if design_only:
            launch_settings = [key for key in launch if key != "launch_state"]
            if launch_settings:
                issues.append(
                    SchemaIssue(
                        message=f"A design_only node launches nothing; remove {launch_settings} from its launch config",
                        yaml_path="/launch",
                    )
                )
        elif not any(key in launch for key in ("plugin", "executable", "ros2_launch_file")):
            issues.append(
                SchemaIssue(
                    message="Launch config must have at least one of: 'plugin', 'executable', or 'ros2_launch_file'",
                    yaml_path="/launch",
                )
            )

    if "base" in config:
        sections = [("", config)] + [(f"/{key}", config.get(key)) for key in ("override", "remove")]
        for path, section in sections:
            if isinstance(section, dict) and "package" in section:
                issues.append(
                    SchemaIssue(
                        message="A variant is built and launched from the package of its base; remove 'package'",
                        yaml_path=f"{path}/package",
                    )
                )

    # From format 0.5.0 the schema leaves the provider optional; a node that is built still needs one.
    package = config.get("package")
    if (
        not design_only
        and isinstance(package, dict)
        and "provider" not in package
        and _declares_at_least(config, (0, 5, 0))
    ):
        issues.append(
            SchemaIssue(
                message="'provider' is required in the package of a node that is not design_only",
                yaml_path="/package",
            )
        )

    if config.get("debug") is True:
        for section in ("publishers", "servers"):
            for idx, port in enumerate(config.get(section) or []):
                if isinstance(port, dict) and port.get("global") is not None:
                    issues.append(
                        SchemaIssue(
                            message=f"A debug node publishes no global topic; '{port.get('name')}' is global",
                            yaml_path=f"/{section}/{idx}/global",
                        )
                    )

    issues.extend(_debug_substitution_semantics(config))
    issues.extend(_parameter_type_semantics(config.get("param_values"), base_path="/param_values"))
    issues.extend(_observed_substitution_semantics(config.get("param_values"), "/param_values"))
    override = config.get("override")
    if isinstance(override, dict):
        issues.extend(_observed_substitution_semantics(override.get("param_values"), "/override/param_values"))
    return issues


def _observed_substitution_semantics(param_values: Any, base_path: str) -> Iterable[SchemaIssue]:
    """`${observed ...}` substitutions of a node are those of one observer mode; a list one is the whole value."""
    if not isinstance(param_values, list):
        return []
    issues: List[SchemaIssue] = []
    keys: List[str] = []
    known = [key for mode_keys in OBSERVED_KEYS.values() for key in mode_keys]
    for idx, param in enumerate(param_values):
        if not isinstance(param, dict):
            continue
        for field_name in ("default", "value"):
            value = param.get(field_name)
            if not isinstance(value, str):
                continue
            yaml_path = f"{base_path}/{idx}/{field_name}"
            for match in OBSERVED_PATTERN.finditer(value):
                key = match.group(1).strip()
                if key not in known:
                    issues.append(
                        SchemaIssue(
                            message=f"'${{observed {key}}}' is unknown; one of "
                            + ", ".join(f"${{observed {k}}}" for k in known),
                            yaml_path=yaml_path,
                        )
                    )
                    continue
                keys.append(key)
                if key in OBSERVED_LIST_KEYS and value.strip() != match.group(0):
                    issues.append(
                        SchemaIssue(
                            message=f"'${{observed {key}}}' is a list, so it is the whole value", yaml_path=yaml_path
                        )
                    )
    if observed_mode(keys) == "mixed":
        issues.append(
            SchemaIssue(
                message="A node takes the substitutions of a multiple observer ("
                + ", ".join(f"${{observed {k}}}" for k in OBSERVED_KEYS["multiple"])
                + ") or of a single one ("
                + ", ".join(f"${{observed {k}}}" for k in OBSERVED_KEYS["single"])
                + "), not both",
                yaml_path=base_path,
            )
        )
    return issues


_DEBUG_SUBSTITUTION = re.compile(r"\$\{debug(?:\s+([^}]*))?\}")


def _debug_substitution_semantics(config: Dict[str, Any]) -> Iterable[SchemaIssue]:
    """A ${debug [output ...]} default names debug outputs of the node, or stands for all of them."""
    if "publishers" not in config:
        return []
    publishers = [port for port in config.get("publishers") or [] if isinstance(port, dict)]
    debug_outputs = {
        port.get("name") for port in publishers if config.get("debug") is True or port.get("debug") is True
    }
    issues: List[SchemaIssue] = []
    for idx, param in enumerate(config.get("param_values") or []):
        if not isinstance(param, dict):
            continue
        for key in ("default", "value"):
            text = param.get(key)
            if not isinstance(text, str):
                continue
            for match in _DEBUG_SUBSTITUTION.finditer(text):
                names = (match.group(1) or "").split()
                unknown = [name for name in names if name not in debug_outputs]
                if unknown:
                    message = f"'{match.group(0)}' names {unknown}, which are no debug outputs of the node"
                elif not debug_outputs:
                    message = f"'{match.group(0)}' switches no debug output; the node has none"
                else:
                    continue
                issues.append(SchemaIssue(message=message, yaml_path=f"/param_values/{idx}/{key}"))
    return issues


def _declares_at_least(config: Dict[str, Any], version: Tuple[int, int, int]) -> bool:
    try:
        declared = parse_format_version(config.get("autoware_system_design_format"))
    except FormatVersionError:
        return False
    return (declared.major, declared.minor, declared.patch) >= version


def _parameter_set_semantics(config: Dict[str, Any]) -> Iterable[SchemaIssue]:
    issues: List[SchemaIssue] = list(_observation_semantics(config.get("observations")))
    parameters = config.get("parameters")
    if not isinstance(parameters, list):
        return issues

    for idx, node_entry in enumerate(parameters):
        if not isinstance(node_entry, dict):
            continue
        issues.extend(
            _parameter_type_semantics(
                node_entry.get("param_values"),
                base_path=f"/parameters/{idx}/param_values",
            )
        )
    return issues


def _observation_semantics(observations: Any) -> Iterable[SchemaIssue]:
    """An observation names one node by its path, once per set, and its selector parses."""
    if not isinstance(observations, list):
        return []
    issues: List[SchemaIssue] = []
    seen = set()
    for idx, entry in enumerate(observations):
        if not isinstance(entry, dict):
            continue
        node = entry.get("node")
        if isinstance(node, str):
            if any(ch in node for ch in "*?["):
                issues.append(
                    SchemaIssue(
                        message=f"Observation node '{node}' is a pattern; an observation names one node",
                        yaml_path=f"/observations/{idx}/node",
                    )
                )
            elif node in seen:
                issues.append(
                    SchemaIssue(
                        message=f"Node '{node}' has two observations; a set gives a node one selection",
                        yaml_path=f"/observations/{idx}/node",
                    )
                )
            seen.add(node)
        if "select" in entry:
            try:
                parse_selector(entry["select"])
            except SelectorError as exc:
                issues.append(SchemaIssue(message=exc.message, yaml_path=f"/observations/{idx}/select{exc.path}"))
    return issues


def _parameter_type_semantics(parameters: Any, *, base_path: str) -> Iterable[SchemaIssue]:
    if not isinstance(parameters, list):
        return []

    issues: List[SchemaIssue] = []
    for idx, param in enumerate(parameters):
        if not isinstance(param, dict):
            continue
        raw_type = param.get("type")
        if raw_type is None:
            continue
        type_name = normalize_type_name(raw_type)
        if not is_supported_parameter_type(type_name):
            issues.append(
                SchemaIssue(
                    message=f"Unsupported parameter type '{raw_type}'",
                    yaml_path=f"{base_path}/{idx}/type",
                )
            )
    return issues


def _format_version_semantics(config: Dict[str, Any]) -> Iterable[SchemaIssue]:
    """Check the ``autoware_system_design_format`` field for compatibility."""
    raw = config.get("autoware_system_design_format")
    result = check_format_version(raw)

    if raw is None:
        # Missing version → emit a warning-level issue.
        yield SchemaIssue(
            message=result.message,
            yaml_path="/autoware_system_design_format",
        )
    elif not result.compatible:
        # Major version mismatch → error (must stop).
        yield SchemaIssue(
            message=result.message,
            yaml_path="/autoware_system_design_format",
        )
    # newer is intentionally not emitted here; SchemaIssues are
    # treated as hard errors by validate_all().  The newer-version
    # warning is handled at the config_registry and linter layers.


# Port sections of a node or module by side; the ports of a side share one name space.
_PORT_SIDES = (("subscribers", "clients"), ("publishers", "servers"))


def _port_name_semantics(config: Dict[str, Any]) -> Iterable[SchemaIssue]:
    """A port name is unique among the subscribers and clients, and among the publishers and servers."""
    issues: List[SchemaIssue] = []
    for base_path, section in (("", config), ("/override", config.get("override"))):
        if not isinstance(section, dict):
            continue
        for side in _PORT_SIDES:
            seen: Dict[str, str] = {}
            for key in side:
                ports = section.get(key)
                for idx, port in enumerate(ports if isinstance(ports, list) else []):
                    name = port.get("name") if isinstance(port, dict) else None
                    if not isinstance(name, str):
                        continue
                    if name in seen:
                        issues.append(
                            SchemaIssue(
                                message=f"Duplicate port name '{name}' in '{key}': '{seen[name]}' holds it already; "
                                f"{' and '.join(side)} share one name space",
                                yaml_path=f"{base_path}/{key}/{idx}/name",
                            )
                        )
                    else:
                        seen[name] = key
    return issues


def _system_root_key_semantics(config: Dict[str, Any]) -> Iterable[SchemaIssue]:
    """A root key of a system is a field of the format or the section of a declared mode.

    A variant file sets the sections of its modes under 'override'.
    """
    try:
        fields = set(load_schema("system", str(config.get("autoware_system_design_format"))).get("properties", {}))
    except Exception:
        return []
    variant = "base" in config
    modes = config.get("modes")
    declared = [] if variant else [m.get("name") for m in modes or [] if isinstance(m, dict)]
    issues: List[SchemaIssue] = []
    for key in config:
        if key in fields or key in declared:
            continue
        if variant:
            message = f"Unknown key '{key}': no field of a system; a variant sets a mode section under 'override'"
        else:
            message = f"Unknown key '{key}': no field of a system and no declared mode; declared modes: {declared}"
        issues.append(SchemaIssue(message=message, yaml_path=f"/{_jp_escape(str(key))}"))
    return issues


def _system_compute_unit_semantics(config: Dict[str, Any]) -> Iterable[SchemaIssue]:
    """Compute unit rules over the components of the system and of every mode section.

    A variant file inherits the declaration from its base, so its components are
    checked against the resolved system at build time instead.
    """
    if "base" in config:
        return []
    sections = [("/components", config.get("components"))]
    for mode in config.get("modes") or []:
        mode_name = mode.get("name") if isinstance(mode, dict) else None
        section = config.get(mode_name) if isinstance(mode_name, str) else None
        override = section.get("override") if isinstance(section, dict) else None
        if isinstance(override, dict):
            sections.append((f"/{_jp_escape(mode_name)}/override/components", override.get("components")))
    return compute_unit_issues(config.get("compute_units"), sections)


def _system_communication_domain_semantics(config: Dict[str, Any]) -> Iterable[SchemaIssue]:
    """Communication domain rules; a variant file is checked on the resolved system at build time."""
    if "base" in config:
        return []
    return communication_domain_issues(config.get("communication_domains"), config.get("compute_units"))


def _system_domain_bridge_semantics(config: Dict[str, Any]) -> Iterable[SchemaIssue]:
    """Domain bridge rules; a variant file is checked on the resolved system at build time."""
    if "base" in config:
        return []
    return domain_bridge_issues(
        config.get("domain_bridges"), config.get("communication_domains"), config.get("compute_units")
    )


def _variant_forbidden_root_fields_semantics(
    *,
    forbidden_fields: Sequence[str],
    message_prefix: str,
) -> Callable[[Dict[str, Any]], Iterable[SchemaIssue]]:
    def _check(config: Dict[str, Any]) -> Iterable[SchemaIssue]:
        if "base" not in config:
            return []

        issues: List[SchemaIssue] = []
        if "override" in config and not isinstance(config.get("override"), dict):
            issues.append(SchemaIssue(message="'override' must be a dictionary", yaml_path="/override"))
        if "remove" in config and not isinstance(config.get("remove"), dict):
            issues.append(SchemaIssue(message="'remove' must be a dictionary", yaml_path="/remove"))

        for key in forbidden_fields:
            if key in config:
                issues.append(
                    SchemaIssue(
                        message=f"{message_prefix}: field '{key}' must be under 'override' in variant config",
                        yaml_path=f"/{_jp_escape(key)}",
                    )
                )
        return issues

    return _check


def get_semantic_checks(
    entity_type: str,
) -> Tuple[Callable[[Dict[str, Any]], Iterable[SchemaIssue]], ...]:
    """Get semantic check functions for an entity type.

    Semantic checks are cross-field validation rules that cannot be
    expressed in JSON Schema (e.g., "at least one of X, Y, or Z").

    Args:
        entity_type: Entity type (node, module, system, parameter_set)

    Returns:
        Tuple of semantic check functions
    """
    if entity_type == "node":
        return (
            _format_version_semantics,
            _node_semantics,
            _port_name_semantics,
            _variant_forbidden_root_fields_semantics(
                forbidden_fields=(
                    "launch",
                    "debug",
                    "subscribers",
                    "publishers",
                    "servers",
                    "clients",
                    "param_files",
                    "param_values",
                    "processes",
                ),
                message_prefix="Variant rule",
            ),
        )
    elif entity_type == "module":
        return (
            _format_version_semantics,
            _port_name_semantics,
            _variant_forbidden_root_fields_semantics(
                forbidden_fields=("instances", "subscribers", "publishers", "servers", "clients", "connections"),
                message_prefix="Variant rule",
            ),
        )
    elif entity_type == "parameter_set":
        return (
            _format_version_semantics,
            _parameter_set_semantics,
        )
    elif entity_type == "system":
        return (
            _format_version_semantics,
            _system_root_key_semantics,
            _system_compute_unit_semantics,
            _system_communication_domain_semantics,
            _system_domain_bridge_semantics,
            _variant_forbidden_root_fields_semantics(
                forbidden_fields=(
                    "modes",
                    "parameter_sets",
                    "communication_domains",
                    "compute_units",
                    "domain_bridges",
                    "peripherals",
                    "components",
                    "connections",
                    "node_groups",
                    "remaps",
                    "global_parameters",
                    "debug_level",
                    "arguments",
                    "variables",
                    "variable_files",
                ),
                message_prefix="Variant rule",
            ),
        )
    elif entity_type == "ee_architecture":
        return (
            _format_version_semantics,
            _variant_forbidden_root_fields_semantics(
                forbidden_fields=("networks", "devices", "connections", "time_sync", "bindings", "main_environment"),
                message_prefix="Variant rule",
            ),
        )
    else:
        return (_format_version_semantics,)
