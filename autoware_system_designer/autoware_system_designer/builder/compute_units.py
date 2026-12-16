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

"""Declared compute units and communication domains of a resolved system and their binding rules."""

from __future__ import annotations

import dataclasses
import logging
import re
from typing import Any, Dict, Iterable, List, Optional

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.source_location import format_source, source_from_config
from autoware_system_designer.model import serde
from autoware_system_designer.model.config import COMPUTE_UNIT_NAME_PATTERN, SystemConfig
from autoware_system_designer.schema.issue import SchemaIssue
from autoware_system_designer.schema.system_checks import communication_domain_issues, compute_unit_issues

logger = logging.getLogger(__name__)


def compute_unit_names(system_config: SystemConfig) -> List[str]:
    """Declared unit names in declaration order; empty when the system declares none."""
    return [unit.name for unit in system_config.compute_units or []]


def compute_unit_records(system_config: SystemConfig, *, with_domain_id: bool = True) -> List[Dict[str, Any]]:
    """Export records of the declared units, each in its domain or the default one.

    With *with_domain_id*, a unit in a domain with an identifier carries it as ``domain_id``.
    """
    ids = {domain.name: domain.id for domain in system_config.communication_domains or []}
    default = default_communication_domain(system_config)
    records = []
    for unit in system_config.compute_units or []:
        domain = unit.communication_domain or default
        record = serde.dump(dataclasses.replace(unit, communication_domain=domain))
        if with_domain_id and ids.get(domain) is not None:
            record["domain_id"] = ids[domain]
        records.append(record)
    return records


def deployment_compute_unit_records(mode_configs: Iterable[SystemConfig]) -> List[Dict[str, Any]]:
    """Export records of the units of a deployment: each unit a mode declares, as the first mode declaring it does."""
    records: Dict[str, Dict[str, Any]] = {}
    for mode_config in mode_configs:
        for record in compute_unit_records(mode_config):
            records.setdefault(record["name"], record)
    return list(records.values())


def communication_domain_records(system_config: SystemConfig) -> List[Dict[str, Any]]:
    """Export records of the declared communication domains."""
    return [serde.dump(domain) for domain in system_config.communication_domains or []]


def raise_first_issue(system_config: SystemConfig, issues: List[SchemaIssue]) -> None:
    """Fail on the first issue of a resolved system, located in its design file."""
    if issues:
        src = source_from_config(system_config, issues[0].yaml_path)
        raise ValidationError(f"{issues[0].message}{format_source(src)}")


def declared_records(entries: Optional[list]) -> List[Dict[str, Any]]:
    """Typed declarations of a system as the YAML data the system rules read."""
    return [serde.dump(entry) for entry in entries or []]


def check_communication_domains(system_config: SystemConfig) -> None:
    """Communication domain rules on the resolved config, like the component binding check."""
    raise_first_issue(
        system_config,
        communication_domain_issues(
            declared_records(system_config.communication_domains), declared_records(system_config.compute_units)
        ),
    )


def default_communication_domain(system_config: SystemConfig) -> Optional[str]:
    """Domain of a unit declaring none: the declared domain of the lowest identifier, else the first declared."""
    domains = system_config.communication_domains or []
    with_id = [domain for domain in domains if domain.id is not None]
    if with_id:
        return min(with_id, key=lambda domain: domain.id).name
    return domains[0].name if domains else None


def apply_default_communication_domain(system_config: SystemConfig) -> Dict[str, str]:
    """Place each unit declaring no communication domain in the default one, once the system declares any.

    Returns the units placed there, with the default domain.
    """
    default = default_communication_domain(system_config)
    if default is None or not system_config.compute_units:
        return {}
    defaulted = {unit.name: default for unit in system_config.compute_units if unit.communication_domain is None}
    system_config.compute_units = [
        dataclasses.replace(unit, communication_domain=default) if unit.name in defaulted else unit
        for unit in system_config.compute_units
    ]
    return defaulted


def warn_default_communication_domains(defaulted: Dict[str, str]) -> None:
    """Warn of each unit running in the default communication domain without declaring it."""
    for unit, domain in defaulted.items():
        logger.warning(
            f"Compute unit '{unit}' declares no communication domain; it runs in the default communication domain "
            f"'{domain}'"
        )


def check_component_compute_units(system_config: SystemConfig) -> None:
    """Once a system declares compute units, their names are valid and unique and each component binds to one.

    Runs on the resolved config (base, variant and mode merged), so a variant or
    mode override cannot introduce a component on an undeclared unit.
    """
    declared = compute_unit_names(system_config)
    if not declared:
        return

    for idx, name in enumerate(declared):
        if not re.match(COMPUTE_UNIT_NAME_PATTERN, name):
            src = source_from_config(system_config, f"/compute_units/{idx}/name")
            raise ValidationError(
                f"Invalid compute unit name '{name}'; expected {COMPUTE_UNIT_NAME_PATTERN}{format_source(src)}"
            )

    raise_first_issue(
        system_config,
        compute_unit_issues(
            declared_records(system_config.compute_units), [("/components", declared_records(system_config.components))]
        ),
    )
