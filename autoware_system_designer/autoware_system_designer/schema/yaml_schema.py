from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import jsonschema

from autoware_system_designer.common.parameter_types import is_supported_parameter_type, normalize_type_name
from autoware_system_designer.common.selectors import (
    OBSERVED_KEYS,
    OBSERVED_LIST_KEYS,
    OBSERVED_PATTERN,
    SelectorError,
    parse_selector,
)
from autoware_system_designer.schema.format_version import (
    FormatVersionError,
    check_format_version,
    parse_format_version,
)
from autoware_system_designer.schema.json_schema_loader import load_schema

JsonPointer = str


@dataclass(frozen=True)
class SchemaIssue:
    message: str
    yaml_path: Optional[JsonPointer] = None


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
    issues.extend(_observer_semantics(config.get("observer"), "/observer"))
    override = config.get("override")
    if isinstance(override, dict):
        issues.extend(_observer_semantics(override.get("observer"), "/override/observer"))
    return issues


def _observer_semantics(observer: Any, base_path: str) -> Iterable[SchemaIssue]:
    """Each delivery parameter of an observer holds `${observed ...}` substitutions of its mode.

    `${observed topics}` and `${observed message_types}` are lists, so each is the whole value.
    """
    if not isinstance(observer, dict):
        return []
    keys = OBSERVED_KEYS.get(observer.get("mode"))
    if keys is None:
        return []
    issues: List[SchemaIssue] = []
    names = set()
    for idx, param in enumerate(observer.get("param_values") or []):
        if not isinstance(param, dict):
            continue
        yaml_path = f"{base_path}/param_values/{idx}"
        if param.get("name") in names:
            issues.append(
                SchemaIssue(message=f"Delivery parameter '{param.get('name')}' is given twice", yaml_path=yaml_path)
            )
        names.add(param.get("name"))
        value = param.get("value")
        if not isinstance(value, str):
            continue
        found = [match.group(1).strip() for match in OBSERVED_PATTERN.finditer(value)]
        if not found:
            issues.append(
                SchemaIssue(
                    message=f"'{value}' delivers nothing; a delivery parameter holds "
                    + " or ".join(f"${{observed {key}}}" for key in keys),
                    yaml_path=f"{yaml_path}/value",
                )
            )
        for key in found:
            if key not in keys:
                issues.append(
                    SchemaIssue(
                        message=f"'${{observed {key}}}' is not given to a '{observer['mode']}' observer; it takes "
                        + ", ".join(f"${{observed {k}}}" for k in keys),
                        yaml_path=f"{yaml_path}/value",
                    )
                )
        for key in OBSERVED_LIST_KEYS:
            if key in found and value.strip() != f"${{observed {key}}}":
                issues.append(
                    SchemaIssue(
                        message=f"'${{observed {key}}}' is a list, so it is the whole value",
                        yaml_path=f"{yaml_path}/value",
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


def _component_compute_unit_issue(component: Any, declared: List[str], yaml_path: str) -> Optional[SchemaIssue]:
    """Issue for a component whose compute_unit is not one of *declared*; None when it is."""
    if not isinstance(component, dict):
        return None
    unit = component.get("compute_unit")
    if unit in declared:
        return None
    component_name = component.get("name")
    if unit is None:
        message = f"Component '{component_name}' has no compute_unit; declared compute units: {declared}"
    else:
        message = f"Component '{component_name}' references undeclared compute unit '{unit}'; declared: {declared}"
    return SchemaIssue(message=message, yaml_path=yaml_path)


def _system_compute_unit_semantics(config: Dict[str, Any]) -> Iterable[SchemaIssue]:
    """Declared compute units are unique and every component, in every mode section, binds to one.

    A variant file inherits the declaration from its base, so its components are
    checked against the resolved system at build time instead.
    """
    if "base" in config:
        return []
    declared = config.get("compute_units")
    if not isinstance(declared, list):
        return []

    issues: List[SchemaIssue] = []
    names: List[str] = []
    for idx, unit in enumerate(declared):
        if not isinstance(unit, dict):
            continue
        name = unit.get("name")
        if name in names:
            issues.append(
                SchemaIssue(message=f"Duplicate compute unit '{name}'", yaml_path=f"/compute_units/{idx}/name")
            )
        names.append(name)

    sections = [("/components", config.get("components"))]
    for mode in config.get("modes") or []:
        mode_name = mode.get("name") if isinstance(mode, dict) else None
        section = config.get(mode_name) if isinstance(mode_name, str) else None
        override = section.get("override") if isinstance(section, dict) else None
        if isinstance(override, dict):
            sections.append((f"/{_jp_escape(mode_name)}/override/components", override.get("components")))

    for base_path, components in sections:
        if not isinstance(components, list):
            continue
        for idx, component in enumerate(components):
            issue = _component_compute_unit_issue(component, names, f"{base_path}/{idx}/compute_unit")
            if issue is not None:
                issues.append(issue)
    return issues


def _system_communication_domain_semantics(config: Dict[str, Any]) -> Iterable[SchemaIssue]:
    """Declared communication domains are unique and every compute unit's domain is a declared one.

    A variant file inherits the declarations from its base and is checked on the resolved system at build time.
    """
    if "base" in config:
        return []
    domains = config.get("communication_domains")
    domains = domains if isinstance(domains, list) else []
    issues: List[SchemaIssue] = []
    names: List[str] = []
    for idx, domain in enumerate(domains):
        if not isinstance(domain, dict):
            continue
        name = domain.get("name")
        if name in names:
            issues.append(
                SchemaIssue(
                    message=f"Duplicate communication domain '{name}'", yaml_path=f"/communication_domains/{idx}/name"
                )
            )
        names.append(name)
    units = config.get("compute_units")
    for idx, unit in enumerate(units if isinstance(units, list) else []):
        domain = unit.get("communication_domain") if isinstance(unit, dict) else None
        if domain is not None and domain not in names:
            issues.append(
                SchemaIssue(
                    message=(
                        f"Compute unit '{unit.get('name')}' references undeclared communication domain '{domain}'; "
                        f"declared communication domains: {names}"
                    ),
                    yaml_path=f"/compute_units/{idx}/communication_domain",
                )
            )
    return issues


def _system_domain_bridge_semantics(config: Dict[str, Any]) -> Iterable[SchemaIssue]:
    """Declared domain bridges are unique, join declared domains and run on a declared compute unit.

    A variant file inherits the declarations from its base and is checked on the resolved system at build time.
    """
    if "base" in config:
        return []
    bridges = config.get("domain_bridges")
    if not isinstance(bridges, list):
        return []

    def declared(field: str) -> List[Any]:
        entries = config.get(field)
        return [entry.get("name") for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []

    domains = declared("communication_domains")
    units = declared("compute_units")
    issues: List[SchemaIssue] = []
    names: List[Any] = []
    for idx, bridge in enumerate(bridges):
        if not isinstance(bridge, dict):
            continue
        name = bridge.get("name")
        if name in names:
            issues.append(
                SchemaIssue(message=f"Duplicate domain bridge '{name}'", yaml_path=f"/domain_bridges/{idx}/name")
            )
        names.append(name)
        bridge_domains = bridge.get("domains")
        for domain in bridge_domains if isinstance(bridge_domains, list) else []:
            if domain not in domains:
                issues.append(
                    SchemaIssue(
                        message=(
                            f"Domain bridge '{name}' references undeclared communication domain '{domain}'; "
                            f"declared communication domains: {domains}"
                        ),
                        yaml_path=f"/domain_bridges/{idx}/domains",
                    )
                )
        unit = bridge.get("compute_unit")
        if unit is not None and unit not in units:
            issues.append(
                SchemaIssue(
                    message=(
                        f"Domain bridge '{name}' references undeclared compute unit '{unit}'; "
                        f"declared compute units: {units}"
                    ),
                    yaml_path=f"/domain_bridges/{idx}/compute_unit",
                )
            )
    return issues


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
            _variant_forbidden_root_fields_semantics(
                forbidden_fields=(
                    "package",
                    "launch",
                    "inputs",
                    "outputs",
                    "param_files",
                    "param_values",
                    "processes",
                    "observer",
                ),
                message_prefix="Variant rule",
            ),
        )
    elif entity_type == "module":
        return (
            _format_version_semantics,
            _variant_forbidden_root_fields_semantics(
                forbidden_fields=("instances", "inputs", "outputs", "connections"),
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
                    "global_parameters",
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
