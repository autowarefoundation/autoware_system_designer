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

import ast
import logging
import math
import operator
import os
import re
from typing import Any, Dict, List, Optional, Set

from autoware_system_designer.common.source_location import SourceLocation, format_source
from autoware_system_designer.parser.yaml_parser import yaml_parser

logger = logging.getLogger(__name__)


# Bounds on values an $(eval ...) expression may produce; integers wider than
# this and sequences longer than this are rejected, before the operation when
# its size is predictable.
MAX_EVAL_INT_BITS = 4096
MAX_EVAL_SEQUENCE_LENGTH = 4096


def _checked(value: Any) -> Any:
    if isinstance(value, int) and not isinstance(value, bool) and value.bit_length() > MAX_EVAL_INT_BITS:
        raise ValueError("integer result is too large")
    if isinstance(value, (str, list, tuple)) and len(value) > MAX_EVAL_SEQUENCE_LENGTH:
        raise ValueError("sequence result is too long")
    return value


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _checked_pow(base: Any, exponent: Any, *rest: Any) -> Any:
    if rest:
        raise ValueError("modular pow is not supported")
    if isinstance(exponent, (int, float)) and abs(exponent) > MAX_EVAL_INT_BITS:
        raise ValueError("exponent is too large")
    if _is_int(base) and _is_int(exponent) and abs(base) > 1 and base.bit_length() * exponent > MAX_EVAL_INT_BITS:
        raise ValueError("integer result is too large")
    return _checked(operator.pow(base, exponent))


def _checked_mod(left: Any, right: Any) -> Any:
    # String formatting sizes its result from the format text, e.g. "%999999999d".
    if isinstance(left, (str, bytes)):
        raise ValueError("string formatting is not supported")
    return operator.mod(left, right)


def _checked_mul(left: Any, right: Any) -> Any:
    for sequence, count in ((left, right), (right, left)):
        if (
            isinstance(sequence, (str, list, tuple))
            and _is_int(count)
            and len(sequence) * count > MAX_EVAL_SEQUENCE_LENGTH
        ):
            raise ValueError("sequence result is too long")
    return _checked(operator.mul(left, right))


# math.* members an expression may use; functions whose cost grows with the
# integer argument (factorial, comb, perm, prod) are not among them.
SAFE_MATH_NAMES = frozenset(
    {
        "pi", "e", "tau", "inf", "nan",
        "sin", "cos", "tan", "asin", "acos", "atan", "atan2",
        "sinh", "cosh", "tanh", "asinh", "acosh", "atanh",
        "sqrt", "isqrt", "exp", "expm1", "log", "log1p", "log2", "log10", "pow",
        "floor", "ceil", "trunc", "fabs", "fmod", "remainder", "modf", "hypot", "dist",
        "radians", "degrees", "copysign", "gcd", "lcm",
        "isclose", "isfinite", "isinf", "isnan",
    }
)  # fmt: skip

# Names an $(eval ...) expression may reference.
SAFE_EVAL_SCOPE = {
    "math": math,
    "abs": abs,
    "min": min,
    "max": max,
    "pow": _checked_pow,
    "round": round,
    "int": int,
    "float": float,
    "str": str,
    "pi": math.pi,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "sqrt": math.sqrt,
    "atan2": math.atan2,
}

_BINARY_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: _checked_mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: _checked_mod,
    ast.Pow: _checked_pow,
}
_UNARY_OPERATORS = {ast.UAdd: operator.pos, ast.USub: operator.neg, ast.Not: operator.not_}
_COMPARE_OPERATORS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}


def evaluate_safe_expression(expression: str) -> Any:
    """Value of an arithmetic expression over SAFE_EVAL_SCOPE.

    The expression is interpreted from its syntax tree: literals, the scope
    names, SAFE_MATH_NAMES under ``math``, operators, comparisons, conditionals
    and calls of scope functions. Any other construct, and any value beyond
    MAX_EVAL_INT_BITS or MAX_EVAL_SEQUENCE_LENGTH, raises ValueError.
    """
    tree = ast.parse(expression.strip(), mode="eval")
    return _evaluate_node(tree.body)


def _evaluate_node(node: ast.AST) -> Any:
    if isinstance(node, ast.Constant):
        if node.value is None or isinstance(node.value, (bool, int, float, str)):
            return node.value
        raise ValueError(f"unsupported constant: {node.value!r}")
    if isinstance(node, ast.Name):
        if node.id in SAFE_EVAL_SCOPE:
            return SAFE_EVAL_SCOPE[node.id]
        raise ValueError(f"unknown name: {node.id}")
    if isinstance(node, ast.Attribute):
        if isinstance(node.value, ast.Name) and node.value.id == "math" and node.attr in SAFE_MATH_NAMES:
            return getattr(math, node.attr)
        raise ValueError("attribute access is limited to SAFE_MATH_NAMES under math")
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPERATORS:
        return _checked(_BINARY_OPERATORS[type(node.op)](_evaluate_node(node.left), _evaluate_node(node.right)))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPERATORS:
        return _UNARY_OPERATORS[type(node.op)](_evaluate_node(node.operand))
    if isinstance(node, ast.BoolOp):
        result: Any = None
        for value in node.values:
            result = _evaluate_node(value)
            if isinstance(node.op, ast.And) and not result:
                return result
            if isinstance(node.op, ast.Or) and result:
                return result
        return result
    if isinstance(node, ast.Compare):
        left = _evaluate_node(node.left)
        for op, comparator in zip(node.ops, node.comparators):
            if type(op) not in _COMPARE_OPERATORS:
                raise ValueError(f"unsupported comparison: {type(op).__name__}")
            right = _evaluate_node(comparator)
            if not _COMPARE_OPERATORS[type(op)](left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.IfExp):
        return _evaluate_node(node.body) if _evaluate_node(node.test) else _evaluate_node(node.orelse)
    if isinstance(node, ast.List):
        return [_evaluate_node(element) for element in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_evaluate_node(element) for element in node.elts)
    if isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute)):
        func = _evaluate_node(node.func)
        args = [_evaluate_node(arg) for arg in node.args]
        if any(keyword.arg is None for keyword in node.keywords):
            raise ValueError("keyword unpacking is not supported")
        kwargs = {keyword.arg: _evaluate_node(keyword.value) for keyword in node.keywords}
        return _checked(func(*args, **kwargs))
    raise ValueError(f"unsupported expression element: {type(node).__name__}")


# $(var <name>) with a plain name; a nested substitution in the name is resolved first.
VAR_PATTERN = re.compile(r"\$\(var\s+([^()$\s]+)\s*\)")
# $(env <name> [<default>]).
ENV_PATTERN = re.compile(r"\$\(env\s+([^()$\s]+)(?:\s+([^()$]*?))?\s*\)")


class ParameterResolver:
    """Resolves ROS-specific substitutions in parameters to make autoware_system_designer ROS-independent.

    Handles:
    1. $(env ENV_VAR [default]) -> environment variable value; left for launch when unset
    2. $(var variable_name) -> resolved variable value; a declared system argument stays as a
       launch-time $(var ...) reference
    3. $(find-pkg-share package_name) -> absolute package path
    4. $(eval expression) -> evaluated python expression (e.g., $(eval 1 + 2))
    5. Nested substitutions: $(find-pkg-share $(var vehicle_model)_description)

    Resolution order: environment variables first, then variables, then find-pkg-share commands, then eval.
    """

    def __init__(self, variables: List[Dict[str, Any]], package_paths: Dict[str, str]):
        """Initialize resolver with deployment parameters and package paths.

        Args:
            variables: Variables from deployment.yaml
            package_paths: Mapping of package_name -> absolute_path from manifest_dir
        """
        self.variable_map = self._build_variable_map(variables)
        self.package_paths = package_paths.copy()

        # System arguments resolved by ros2 launch; shared by copies along with the record of
        # undefined references, which the deployment build reports once per system mode.
        self.argument_names: Set[str] = set()
        self.undefined_variables: Dict[str, List[str]] = {}
        # Values holding $(command ...), by source location; shared by copies.
        self.command_uses: Dict[str, str] = {}

        # Optional location context for improved warning messages
        self._source_context: Optional[SourceLocation] = None

        # Regex patterns for substitutions
        self.env_pattern = ENV_PATTERN
        self.var_pattern = VAR_PATTERN
        self.pkgshare_pattern = re.compile(r"\$\(find-pkg-share\s+([^)]+)\)")
        # eval_pattern removed in favor of manual parsing to support balanced parentheses

    def copy(self) -> "ParameterResolver":
        """Create a shallow copy of the resolver with independent variable map.

        Returns:
            New ParameterResolver instance with copied variable map
        """
        # Create a new instance with empty params
        # We rely on manual population of variable_map and package_paths
        new_resolver = ParameterResolver([], self.package_paths)
        new_resolver.variable_map = self.variable_map.copy()
        new_resolver.argument_names = self.argument_names
        new_resolver.undefined_variables = self.undefined_variables
        new_resolver.command_uses = self.command_uses
        return new_resolver

    def declare_arguments(self, names: List[str]):
        """Declare system argument names, left for ros2 launch to resolve."""
        self.argument_names.update(name for name in names if name)

    def update_variables(self, new_variables: Dict[str, str]):
        """Update the variable map with new variables.
        Prioritizes non-empty values.

        Args:
            new_variables: Dictionary of new variables to add/update
        """
        for k, v in new_variables.items():
            if v or k not in self.variable_map:
                self.variable_map[k] = v

    def _build_variable_map(self, variables_list: List[Dict[str, Any]]) -> Dict[str, str]:
        """Build variable mapping from deployment parameters."""
        variables = {}

        # Add variables
        for param in variables_list:
            name = param.get("name")
            value = param.get("value")
            if name and value is not None:
                variables[name] = str(value)

        return variables

    def resolve_string(self, input_string: str, source: Optional[SourceLocation] = None) -> str:
        """Resolve all substitutions in a string.

        Args:
            input_string: String containing $(var ...) and/or $(find-pkg-share ...) substitutions

        Returns:
            String with all substitutions resolved
        """
        if not input_string or not isinstance(input_string, str):
            return input_string

        prev_source = self._source_context
        if source is not None:
            self._source_context = source

        if "$(command" in input_string:
            self.command_uses.setdefault(format_source(self._source_context).strip() or input_string, input_string)

        try:
            result = input_string
            max_iterations = 10  # Prevent infinite loops from circular references
            iteration = 0

            while iteration < max_iterations:
                # Track if any substitutions were made this iteration
                original_result = result

                # First resolve environment variables (they might be used in other substitutions)
                result = self.env_pattern.sub(self._resolve_env_match, result)

                # Then resolve variables (they might be used in find-pkg-share)
                result = self.var_pattern.sub(self._resolve_var_match, result)

                # Then resolve find-pkg-share commands
                result = self.pkgshare_pattern.sub(self._resolve_pkgshare_match, result)

                # Then resolve eval commands (last step to ensure all variables are resolved)
                result = self._resolve_eval_substitutions(result)

                # If no changes were made, we're done
                if result == original_result:
                    break

                iteration += 1

            if iteration >= max_iterations:
                logger.warning(
                    f"Possible circular reference in parameter resolution: {input_string}{format_source(self._source_context)}"
                )

            return result
        finally:
            self._source_context = prev_source

    def _resolve_env_match(self, match) -> str:
        """Resolve a single $(env ENV_VAR [default]) match.

        An unset variable with a default stays as written: the launcher applies the default,
        so the launch environment can still set the variable.
        """
        env_var = match.group(1)
        env_value = os.environ.get(env_var)
        if env_value is not None:
            return env_value
        if match.group(2) is None:
            logger.warning(f"Environment variable not set: $(env {env_var}){format_source(self._source_context)}")
        return match.group(0)

    def _resolve_var_match(self, match) -> str:
        """Resolve a single $(var variable_name) match."""
        var_name = match.group(1)
        if var_name in self.variable_map:
            return self.variable_map[var_name]
        if var_name in self.argument_names:
            return match.group(0)

        location = format_source(self._source_context)
        locations = self.undefined_variables.setdefault(var_name, [])
        if location not in locations:
            locations.append(location)
            logger.warning(
                f"Undefined variable: $(var {var_name}) is neither a system variable nor a system argument{location}"
            )
        return match.group(0)

    def _resolve_pkgshare_match(self, match) -> str:
        """Resolve a single $(find-pkg-share package_name) match."""
        package_expr = match.group(1).strip()

        # Handle nested environment variables and variables in package name
        resolved_package = self.env_pattern.sub(self._resolve_env_match, package_expr)
        resolved_package = self.var_pattern.sub(self._resolve_var_match, resolved_package)

        if resolved_package in self.package_paths:
            return self.package_paths[resolved_package]
        if "$(" in resolved_package:
            # The name holds a launch argument; ros2 launch resolves it.
            return match.group(0)
        else:
            logger.warning(
                f"Package not found in manifest: $(find-pkg-share {resolved_package}){format_source(self._source_context)}"
            )
            return match.group(0)  # Return original if not found

    def _resolve_eval_substitutions(self, text: str) -> str:
        """Resolve $(eval ...) expressions.

        Note: Nested eval expressions are not supported (eval inside eval).
        However, $(var ...) and $(env ...) can be inside $(eval ...).
        """
        if not text or "$(eval " not in text:
            return text

        result = []
        current_idx = 0

        while True:
            start_idx = text.find("$(eval ", current_idx)
            if start_idx == -1:
                result.append(text[current_idx:])
                break

            result.append(text[current_idx:start_idx])

            # Search for balanced closing parenthesis
            balance = 1
            # Length of "$(eval " is 7
            scan_idx = start_idx + 7
            found_closure = False

            while scan_idx < len(text):
                char = text[scan_idx]
                if char == "(":
                    balance += 1
                elif char == ")":
                    balance -= 1
                    if balance == 0:
                        found_closure = True
                        break
                scan_idx += 1

            if found_closure:
                # Extract content inside $(eval ...)
                expression = text[start_idx + 7 : scan_idx]
                evaluated = self._evaluate_expression(expression)
                result.append(evaluated)
                current_idx = scan_idx + 1
            else:
                logger.warning(
                    f"Unbalanced parentheses in eval substitution: {text[start_idx:]}{format_source(self._source_context)}"
                )
                result.append(text[start_idx:])
                # Stop processing as we can't determine where this eval ends
                current_idx = len(text)
                break

        return "".join(result)

    def _evaluate_expression(self, expression: str) -> str:
        """Evaluate an $(eval ...) expression; the original text stands when it cannot be evaluated."""
        expression = expression.strip()

        if "$" in expression:
            return f"$(eval {expression})"

        try:
            return str(evaluate_safe_expression(expression))
        except Exception as e:
            logger.warning(
                f"Failed to evaluate expression '$(eval {expression})': {e}{format_source(self._source_context)}"
            )
            return f"$(eval {expression})"

    def resolve_parameter_file_path(self, file_path: str, source: Optional[SourceLocation] = None) -> str:
        """Resolve substitutions in a parameter file path.

        Args:
            file_path: Parameter file path that may contain substitutions

        Returns:
            Resolved file path
        """
        return self.resolve_string(file_path, source=source)

    def resolve_parameter_value(self, param_value: Any, source: Optional[SourceLocation] = None) -> Any:
        """Resolve substitutions in a parameter value.

        Args:
            param_value: Parameter value (string, list, dict) that may contain substitutions

        Returns:
            Parameter value with substitutions resolved
        """
        if isinstance(param_value, str):
            return self.resolve_string(param_value, source=source)
        elif isinstance(param_value, list):
            return [self.resolve_parameter_value(item, source=source) for item in param_value]
        elif isinstance(param_value, dict):
            return {key: self.resolve_parameter_value(value, source=source) for key, value in param_value.items()}
        else:
            # Non-string values (int, float, bool) don't need resolution
            return param_value

    def resolve_parameters(self, parameters: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Resolve substitutions in a list of parameter configurations.

        Args:
            parameters: List of parameter dicts with 'name', 'value', etc.

        Returns:
            Parameters with resolved values
        """
        resolved_params = []
        for param in parameters:
            resolved_param = param.copy()
            if "value" in resolved_param:
                resolved_param["value"] = self.resolve_parameter_value(resolved_param["value"])
                if "name" in resolved_param:
                    self.variable_map[resolved_param["name"]] = str(resolved_param["value"])
            resolved_params.append(resolved_param)
        return resolved_params

    def resolve_parameter_files(self, parameter_files: List[Dict[str, str]]) -> List[Dict[str, str]]:
        """Resolve substitutions in parameter file mappings.

        Args:
            parameter_files: List of dicts mapping parameter names to file paths

        Returns:
            Parameter files with resolved paths
        """
        resolved_files = []
        for file_mapping in parameter_files:
            resolved_mapping = {}
            for param_name, file_path in file_mapping.items():
                resolved_mapping[param_name] = self.resolve_parameter_file_path(file_path)
            resolved_files.append(resolved_mapping)
        return resolved_files

    def get_resolved_package_path(self, package_name: str) -> Optional[str]:
        """Get the resolved absolute path for a package.

        Args:
            package_name: Package name (may contain variables)

        Returns:
            Absolute package path or None if not found
        """
        resolved_name = self.resolve_string(package_name)
        return self.package_paths.get(resolved_name)

    def load_system_variables(self, variables: List[Dict[str, Any]]):
        """Load system variables into the resolver, respecting existing overrides.

        System variables act as defaults. If a variable is already defined (e.g. from deployment),
        it will NOT be overwritten by the system variable unless the deployment variable is empty.

        Args:
            variables: List of variable dictionaries from system configuration
        """
        if not variables:
            return

        system_variables = {}
        for param in variables:
            name = param.get("name")
            value = param.get("value")
            if name and value is not None:
                system_variables[name] = str(value)

        # Update variables in the resolver
        # Add system variables if not in map OR if existing map value is empty (prioritize non-empty)
        for k, v in system_variables.items():
            if k not in self.variable_map or not self.variable_map[k]:
                self.variable_map[k] = v
                logger.debug(f"Added/Updated system variable default: {k}={v}")
            else:
                logger.debug(f"System variable '{k}' overridden by non-empty deployment variable")

    def load_system_variable_files(self, variable_files: List[Dict[str, str]]):
        """Load variables from system variable files.

        Args:
            variable_files: List of dicts with 'name' (prefix) and 'value' (file path)
        """
        if not variable_files:
            return

        variables_to_add = {}

        for file_entry in variable_files:
            prefix = file_entry.get("name")
            file_path = file_entry.get("value")

            if not prefix or not file_path:
                logger.warning(
                    f"Skipping invalid system variable file entry: {file_entry}{format_source(self._source_context)}"
                )
                continue

            resolved_path = self.resolve_string(file_path)

            if resolved_path.startswith("$"):
                logger.warning(
                    f"Could not resolve path for system variable file: {file_path}{format_source(self._source_context)}"
                )
                continue

            if not os.path.exists(resolved_path):
                logger.warning(f"System variable file not found: {resolved_path}{format_source(self._source_context)}")
                continue

            try:
                data = yaml_parser.load_config(resolved_path)
                if not data:
                    continue

                # Iterate through nodes in the yaml (standard ROS 2 param file structure)
                for node_name, node_data in data.items():
                    if isinstance(node_data, dict) and "ros__parameters" in node_data:
                        params = node_data["ros__parameters"]
                        flattened = self._flatten_parameters(params, parent_key=prefix)
                        variables_to_add.update(flattened)

            except Exception as e:
                logger.warning(
                    f"Failed to load system variable file {resolved_path}: {e}{format_source(self._source_context)}"
                )

        # Update resolver with new variables if they don't exist or if existing is empty
        for k, v in variables_to_add.items():
            if k not in self.variable_map or not self.variable_map[k]:
                self.variable_map[k] = v
                logger.debug(f"Added/Updated system variable file parameter default: {k}={v}")

    def _flatten_parameters(self, params: Dict[str, Any], parent_key: str = "", separator: str = ".") -> Dict[str, str]:
        """Flatten nested dictionary into dot-separated keys.

        Args:
            params: Dictionary to flatten
            parent_key: Key prefix from parent levels
            separator: Separator for keys

        Returns:
            Flattened dictionary with string values
        """
        items = {}
        for k, v in params.items():
            new_key = f"{parent_key}{separator}{k}" if parent_key else k

            if isinstance(v, dict):
                items.update(self._flatten_parameters(v, new_key, separator))
            else:
                items[new_key] = str(v)
        return items
