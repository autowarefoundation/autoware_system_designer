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

"""System packages of the served workspace's sources: packages whose ``CMakeLists.txt`` calls
``autoware_system_designer_build_deploy``, with the systems each call exports once built."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Optional

from ..exports import ICON_FILE_SUFFIX, ICON_MAX_BYTES
from ..pages import system_icon

DEMO_PACKAGE = "autoware_system_designer_demo_systems"
SOURCE_DIR = "src"

_IGNORE_MARKERS = ("COLCON_IGNORE", "AMENT_IGNORE")
_SKIPPED_DIRS = ("node_modules", "__pycache__")
_BUILD_DEPLOY = re.compile(r"autoware_system_designer_build_deploy\s*\(\s*\S+\s+([^\s)]+)")
_PACKAGE_NAME = re.compile(r"<name>\s*([^<\s]+)\s*</name>")
_BASE = re.compile(r"^base:\s*['\"]?([^'\"\s#]+)", re.MULTILINE)
_SUBSYSTEM_SUFFIX = ".subsystem"
_SYSTEM_SUFFIX = ".system"
_DEPLOYMENTS_SUFFIX = ".deployments"
_DESIGN_EXTENSION = ".yaml"


def _strip(name: str, suffix: str) -> str:
    return name[: -len(suffix)] if name.endswith(suffix) else name


def _walked(dirs: list[str]) -> list[str]:
    return [d for d in dirs if not d.startswith(".") and d not in _SKIPPED_DIRS]


def _design_files(package_dir: Path) -> dict[str, Path]:
    """Design files of a package by target name, the first one walked per name."""
    found: dict[str, Path] = {}
    for root, dirs, files in os.walk(package_dir, followlinks=True):
        dirs[:] = _walked(dirs)
        for file in files:
            if file.endswith(_DESIGN_EXTENSION):
                found.setdefault(_strip(file, _DESIGN_EXTENSION), Path(root) / file)
    return found


def _icon(package: str, name: str, design: Optional[Path]) -> str:
    """SVG text of the icon the system shows once exported: its own beside its design file, else the default."""
    own = design.with_name(f"{name}{ICON_FILE_SUFFIX}") if design is not None else None
    try:
        if own is not None and own.is_file() and own.stat().st_size <= ICON_MAX_BYTES:
            return own.read_text(encoding="utf-8")
    except (OSError, ValueError):
        pass
    return system_icon.default_icon(f"{package}:{name}", name)


def _system(designs: dict[str, Path], package: str, target: str) -> dict[str, str]:
    """Name, kind and icon a build target exports; a deployments file names the system it deploys."""
    target_name = Path(target).name
    if target_name.endswith(_SUBSYSTEM_SUFFIX):
        name = _strip(target_name, _SUBSYSTEM_SUFFIX)
        design = designs.get(target_name)
        return {"name": name, "kind": "subsystem", "target": target, "icon": _icon(package, name, design)}
    system_target = _strip(target_name, _DESIGN_EXTENSION)
    if target_name.endswith(_DEPLOYMENTS_SUFFIX):
        path = designs.get(target_name)
        try:
            match = _BASE.search(path.read_text()) if path is not None else None
        except OSError:
            match = None
        system_target = _strip(match.group(1), _DESIGN_EXTENSION) if match else target_name
    name = _strip(_strip(system_target, _DEPLOYMENTS_SUFFIX), _SYSTEM_SUFFIX)
    design = designs.get(system_target) if system_target.endswith(_SYSTEM_SUFFIX) else None
    return {"name": name, "kind": "system", "target": target, "icon": _icon(package, name, design)}


def _package(package_dir: Path) -> Optional[dict[str, Any]]:
    try:
        cmake = (package_dir / "CMakeLists.txt").read_text()
    except OSError:
        return None
    targets = _BUILD_DEPLOY.findall(cmake)
    if not targets:
        return None
    try:
        match = _PACKAGE_NAME.search((package_dir / "package.xml").read_text())
    except OSError:
        match = None
    if not match:
        return None
    package = match.group(1)
    designs = _design_files(package_dir)
    return {"package": package, "systems": [_system(designs, package, target) for target in targets]}


def system_packages(workspace: Path) -> list[dict[str, Any]]:
    """System packages under the workspace's sources, the demo package first, then by name.

    Like colcon, the walk stops at a package and skips trees marked ignored.
    """
    found: dict[str, dict[str, Any]] = {}
    for root, dirs, files in os.walk(workspace / SOURCE_DIR, followlinks=True):
        if any(marker in files for marker in _IGNORE_MARKERS):
            dirs[:] = []
            continue
        if "package.xml" in files:
            dirs[:] = []
            if "CMakeLists.txt" in files:
                package = _package(Path(root))
                if package is not None:
                    found.setdefault(package["package"], package)
            continue
        dirs[:] = _walked(dirs)
    return sorted(found.values(), key=lambda p: (p["package"] != DEMO_PACKAGE, p["package"]))
