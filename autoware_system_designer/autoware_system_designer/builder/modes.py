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

from __future__ import annotations

import copy
import logging
from typing import List, Tuple

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.source_location import format_source, source_from_config
from autoware_system_designer.model.config import (
    REFERENCE_FIELDS,
    SystemConfig,
    declaring_package,
    entry_keys,
    set_declaring_package,
)
from autoware_system_designer.registry.variant_resolver import SystemVariantResolver

logger = logging.getLogger(__name__)


def _declared_mode_names(system_config: SystemConfig) -> List[str]:
    """Mode names declared under `modes`, regardless of whether they carry an override block."""
    return [m.get("name") for m in (system_config.modes or []) if isinstance(m, dict)]


def apply_mode_configuration(base_system_config: SystemConfig, mode_name: str) -> SystemConfig:
    """Create a copy of base system and apply mode-specific overrides/removals."""

    modified_config = copy.deepcopy(base_system_config)

    if mode_name == "default" or not base_system_config.mode_configs:
        return modified_config

    mode_config = base_system_config.mode_configs.get(mode_name)
    if not mode_config:
        # A declared mode carrying no override block is the base configuration itself.
        if mode_name not in _declared_mode_names(base_system_config):
            src = source_from_config(base_system_config, "/modes")
            logger.warning(
                "Mode '%s' not found in mode_configs, using base configuration%s",
                mode_name,
                format_source(src),
            )
        else:
            logger.debug("Mode '%s' has no override block; using base configuration", mode_name)
        return modified_config

    # Launch arguments are the launch interface of the whole system, the same in every mode.
    for section in ("override", "remove"):
        if "arguments" in (mode_config.get(section) or {}):
            raise ValidationError(
                f"Mode '{mode_name}' of system {base_system_config.full_name} sets arguments under '{section}'; "
                "launch arguments are the same in every mode, so they are declared on the system only",
                source=source_from_config(base_system_config, f"/{mode_name}/{section}/arguments"),
            )

    logger.info("Applying mode configuration for mode '%s'", mode_name)

    resolver = SystemVariantResolver()
    resolver.resolve(
        modified_config,
        {
            "override": mode_config.get("override", {}),
            "remove": mode_config.get("remove", {}),
        },
    )
    # Entries of the mode block are declared by the design holding the block.
    mode_package = declaring_package(base_system_config, "mode_configs", mode_name)
    for field_name in REFERENCE_FIELDS:
        for key in entry_keys((mode_config.get("override") or {}).get(field_name), field_name):
            set_declaring_package(modified_config, field_name, key, mode_package)

    return modified_config


def select_modes(system_config: SystemConfig) -> Tuple[List[str], str]:
    """Return (mode_names, default_mode) for a SystemConfig."""

    modes_config = system_config.modes or []

    if modes_config:
        mode_names = [m.get("name") for m in modes_config]
        default_mode = next(
            (m.get("name") for m in modes_config if m.get("default")),
            mode_names[0],
        )
        return mode_names, default_mode

    return ["default"], "default"


def mode_configurations(system_config: SystemConfig) -> List[SystemConfig]:
    """System configuration of each mode of a system, in the order the modes are built."""
    mode_names, _ = select_modes(system_config)
    return [apply_mode_configuration(system_config, mode_name) for mode_name in mode_names]
