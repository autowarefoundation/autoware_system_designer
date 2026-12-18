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
package. ``design`` packages hold the design files the mode is built from, over every unit. A
deploy names the packages its argument values point into.
"""

import re
from typing import Any, Dict, Iterable, Iterator, List, Set

from autoware_system_designer.generator.subsystem_parameters import PackagePaths
from autoware_system_designer.structure.json_io import launched_nodes

_PACKAGE_NAME = r"[A-Za-z][A-Za-z0-9_]*"
_PACKAGE_REFERENCE = re.compile(rf"\$\(find-pkg-(?:share|prefix) ({_PACKAGE_NAME})\)|package://({_PACKAGE_NAME})")
_DESIGN_FILE_KEYS = ("source_file", "file_path")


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
        referenced.setdefault(unit, set()).update(referenced_packages(node.get("launcher") or {}, package_paths))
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


def design_packages(payloads: Iterable[Any], file_package_map: Dict[str, str]) -> List[str]:
    """Packages owning the design files the given structure payloads were built from."""
    return sorted({file_package_map[path] for path in _design_files(list(payloads)) if path in file_package_map})
