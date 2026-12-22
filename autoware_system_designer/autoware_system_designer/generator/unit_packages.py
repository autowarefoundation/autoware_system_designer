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

"""Packages each compute unit of a mode needs, from the exported system structure.

``run`` packages hold what the launch of a unit executes: node executables, component plugins and
launch files. ``data`` packages hold files its launch reads: parameter files and resources named by
package. ``design`` packages hold the design files the mode is built from, over every unit, base
designs of variants included. A deploy names the packages its argument values point into, and the
packages a launch names through its arguments, such as ``$(find-pkg-share $(var model)_description)``.
"""

import logging
import re
from typing import Any, Dict, Iterable, Iterator, List, Set

from autoware_system_designer.common.substitutions import VAR_PATTERN
from autoware_system_designer.generator.subsystem_parameters import PackagePaths
from autoware_system_designer.structure.json_io import launched_nodes

_PACKAGE_NAME = r"[A-Za-z][A-Za-z0-9_]*"
_PACKAGE_REFERENCE = re.compile(
    rf"\$\(find-pkg-(?:share|prefix)\s+({_PACKAGE_NAME})\s*\)|package://({_PACKAGE_NAME})(?=/|$)"
)
# A package reference whose name holds a launch argument.
_ARGUMENT_PACKAGE_REFERENCE = re.compile(
    r"\$\(find-pkg-(?:share|prefix)\s+[^()\s]*\$\(var\s|package://[^/\s]*\$\(var\s"
)
_DESIGN_FILE_KEYS = ("source_file", "file_path")

logger = logging.getLogger(__name__)


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def referenced_packages(value: Any, package_paths: PackagePaths) -> Set[str]:
    """Packages the strings of a value name, by substitution, resource URL or a path under a package directory."""
    packages: Set[str] = set()
    for text in _strings(package_paths.portable(value)):
        for match in _PACKAGE_REFERENCE.finditer(text):
            packages.add(match.group(1) or match.group(2))
    return packages


def _launcher_strings(payloads: Iterable[Dict[str, Any]]) -> Iterator[str]:
    """Strings of the launchers of the launched nodes of each payload."""
    for data in payloads:
        for node in launched_nodes(data):
            if node.get("compute_unit") and not node.get("design_only"):
                yield from _strings(node.get("launcher") or {})


def deploy_packages(arguments: List[Any], payloads: Iterable[Dict[str, Any]], package_paths: PackagePaths) -> Set[str]:
    """Packages a deploy reads: the ones its argument values point into, and the ones a launch names
    through an argument the deploy sets."""
    packages = referenced_packages(arguments, package_paths)
    values = {
        str(argument["name"]): str(argument["value"])
        for argument in arguments
        if isinstance(argument, dict) and argument.get("name") is not None and argument.get("value") is not None
    }
    for text in set(_launcher_strings(payloads)):
        if not _ARGUMENT_PACKAGE_REFERENCE.search(text):
            continue
        substituted = VAR_PATTERN.sub(lambda match: values.get(match.group(1), match.group(0)), text)
        if _ARGUMENT_PACKAGE_REFERENCE.search(substituted):
            logger.warning(f"Package of '{text}' is not listed: the deploy sets no value for its launch argument")
        packages |= referenced_packages(substituted, package_paths) - referenced_packages(text, package_paths)
    return packages


def _run_packages(node: Dict[str, Any]) -> Set[str]:
    launcher = node.get("launcher") or {}
    packages = {launcher.get("package") or node.get("package")}
    packages.update(component.get("package") for component in launcher.get("container_components", []))
    return {package for package in packages if package}


def unit_packages(data: Dict[str, Any], package_paths: PackagePaths) -> Dict[str, Dict[str, List[str]]]:
    """Run and data packages of each compute unit that launches a node."""
    run: Dict[str, Set[str]] = {}
    referenced: Dict[str, Set[str]] = {}
    for node in launched_nodes(data):
        unit = node.get("compute_unit")
        if not unit or node.get("design_only"):
            continue
        run.setdefault(unit, set()).update(_run_packages(node))
        read = [node.get("launcher") or {}, [file.get("path") for file in node.get("parameter_files") or []]]
        referenced.setdefault(unit, set()).update(referenced_packages(read, package_paths))
    return {
        unit: {"run": sorted(packages), "data": sorted(referenced[unit] - packages)}
        for unit, packages in sorted(run.items())
    }


def _design_files(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _DESIGN_FILE_KEYS and isinstance(item, str):
                yield item
            else:
                yield from _design_files(item)
    elif isinstance(value, list):
        for item in value:
            yield from _design_files(item)


def design_packages(
    payloads: Iterable[Any],
    file_package_map: Dict[str, str],
    read_files: Iterable[str],
    package_paths: PackagePaths,
) -> List[str]:
    """Packages owning the design files the given structure payloads were built from, and the files the
    build of the mode read."""
    files = {*_design_files(list(payloads)), *read_files}
    packages = {file_package_map[path] for path in files if path in file_package_map}
    return sorted(
        packages | referenced_packages([path for path in files if path not in file_package_map], package_paths)
    )
