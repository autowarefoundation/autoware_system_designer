#!/usr/bin/env python3

"""Accessors over the children of a module or system design."""

from typing import Any, List, Optional, Tuple

from autoware_system_designer.model.config import Config, ConfigType


def get_field(item: Any, key: str) -> Any:
    """Field of a raw mapping or of a typed design record."""
    if isinstance(item, dict):
        return item.get(key)
    return getattr(item, key, None)


def children_key(config: Config) -> Optional[str]:
    """Design key holding the children of *config*: module instances or system components."""
    if config.entity_type == ConfigType.MODULE:
        return "instances"
    if config.entity_type == ConfigType.SYSTEM:
        return "components"
    return None


def child_refs(config: Config) -> List[Tuple[Optional[str], Optional[str]]]:
    """(name, entity) of each child of a module or system, in declaration order."""
    key = children_key(config)
    if key is None:
        return []
    return [(get_field(child, "name"), get_field(child, "entity")) for child in getattr(config, key, None) or []]


def child_entity(config: Config, child_name: str) -> Optional[str]:
    """Entity reference of the named child of a module or system."""
    for name, entity in child_refs(config):
        if name == child_name:
            return entity
    return None
