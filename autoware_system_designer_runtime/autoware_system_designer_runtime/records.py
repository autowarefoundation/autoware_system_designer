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


"""Measurement records of exported systems: where they live and how they are named.

A record is a run's result kept for later comparison, so it lives outside the install
tree, which every rebuild replaces, and outside the per-run log directories::

    <record root>/<package>/<system>/latency/<Mode>/<YYYYmmdd-HHMMSS>.json
    <record root>/<package>/<system>/latency/<Mode>/<launch id>/<compute unit>.json

A launch of several compute units is one record: a directory named by the launch id, one part
per unit, read back merged (``latency_merge``). A run without a launch id is a single file.

The record root is ``$AUTOWARE_SYSTEM_DESIGNER_RECORD_DIR``, else ``records`` of the config root, the
user home of user_home.
Plain Python with no ROS import: the studio reads records without a sourced workspace.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Optional

from .export_tree import read_manifest
from .user_home import home

RECORD_DIR_ENV = "AUTOWARE_SYSTEM_DESIGNER_RECORD_DIR"
RECORDS_DIR = "records"
LATENCY_KIND = "latency"
STAMP_FORMAT = "%Y%m%d-%H%M%S"
RECORD_SUFFIX = ".json"

SYSTEM_STRUCTURE_DIR = "system_structure"


def config_root() -> Path:
    """Directory of the kept files: records and saved setups, each in a subdirectory."""
    return home()


def record_root() -> Path:
    override = os.environ.get(RECORD_DIR_ENV)
    if override:
        return Path(override).expanduser()
    return config_root() / RECORDS_DIR


def system_record_dir(package: str, system: str, root: Optional[Path] = None) -> Path:
    return (root or record_root()) / package / system


def latency_record_dir(package: str, system: str, mode: str, root: Optional[Path] = None) -> Path:
    return system_record_dir(package, system, root) / LATENCY_KIND / mode


def new_record_name(stamp: Optional[str] = None) -> str:
    return f"{stamp or time.strftime(STAMP_FORMAT)}{RECORD_SUFFIX}"


# Part name of a launch that ran the whole system as one unit.
WHOLE_SYSTEM_PART = "system"


def launch_record_part(directory: Path, launch: str, unit: Optional[str]) -> Path:
    """The part one compute unit of a launch writes into the launch's record."""
    return directory / launch / f"{unit or WHOLE_SYSTEM_PART}{RECORD_SUFFIX}"


def record_parts(record: Path) -> list[Path]:
    """The files of a record: the file itself, or the unit parts of a launch directory by name."""
    if record.is_dir():
        return sorted(p for p in record.iterdir() if p.is_file() and p.suffix == RECORD_SUFFIX)
    return [record]


def record_sort_key(name: str) -> str:
    """Orders stamps (``YYYYmmdd-HHMMSS``) and launch ids (``YYYYmmdd_HHMMSS-xxxx``) by time."""
    return name.replace("_", "-", 1)


def latency_records(package: str, system: str, mode: str, root: Optional[Path] = None) -> list[Path]:
    """The mode's system measurements, newest first: files, and launch directories holding a part."""
    directory = latency_record_dir(package, system, mode, root)
    if not directory.is_dir():
        return []
    found = [
        p
        for p in directory.iterdir()
        if (p.is_file() and p.suffix == RECORD_SUFFIX) or (p.is_dir() and record_parts(p))
    ]
    return sorted(found, key=lambda p: record_sort_key(p.name), reverse=True)


def export_identity(json_path: Path) -> Optional[tuple[str, str]]:
    """(package, system) of the export a ``system_structure/<Mode>.json`` belongs to, from its manifest."""
    json_path = Path(json_path).resolve()
    if json_path.parent.name != SYSTEM_STRUCTURE_DIR:
        return None
    manifest = read_manifest(json_path) or {}
    package = manifest.get("deployment_package_name")
    if not isinstance(package, str) or not package:
        return None
    return package, json_path.parent.parent.name
