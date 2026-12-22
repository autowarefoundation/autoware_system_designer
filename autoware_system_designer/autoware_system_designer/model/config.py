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

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, TypedDict

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.selectors import OBSERVED_KEYS, OBSERVED_PATTERN, observed_mode
from autoware_system_designer.model.domain import (
    ObserverDefinition,
    ParameterFileDefinition,
    ParameterValueDefinition,
    PortDefinition,
)
from autoware_system_designer.model.execution import LaunchState

logger = logging.getLogger(__name__)


@dataclass
class RemapEntry:
    """A single topic remap directive from system YAML."""

    source: str  # '{instance}.{port_type}.{port_name}', port_type must be 'publisher' or 'server'
    topic: str  # absolute ROS topic, e.g. '/api/autoware/get/engage'

    @classmethod
    def from_dict(cls, d: dict) -> "RemapEntry":
        return cls(source=d["source"], topic=d["topic"])


@dataclass
class Component:
    """A component of a system: an instance of a module or a node, bound to a compute unit."""

    name: str
    entity: str
    # Instance path; None places the component at its name under the root.
    path: Optional[str] = None
    compute_unit: Optional[str] = None
    # Parameter set references, applied in order.
    parameter_sets: List[str] = field(default_factory=list)
    # Debug component: every node under it is a debug node.
    debug: bool = False

    @classmethod
    def from_dict(cls, d: dict) -> "Component":
        if "parameter_sets" in d and "parameter_set" in d:
            logger.warning(
                f"Component '{d.get('name')}' gives both 'parameter_sets' and 'parameter_set'; "
                "'parameter_set' is ignored"
            )
        return cls(
            name=d.get("name"),
            entity=d.get("entity"),
            path=d.get("path"),
            compute_unit=d.get("compute_unit"),
            parameter_sets=component_parameter_sets(d),
            debug=d.get("debug") is True,
        )


COMPUTE_UNIT_KINDS = ("onboard", "offboard")

# Debug levels of a system or mode: debug nodes and the connections into debug inputs run at "full";
# at "local" no domain bridge carries such a connection; at "off" debug nodes are not launched either.
DEBUG_LEVELS = ("off", "local", "full")
DEFAULT_DEBUG_LEVEL = "full"


def component_parameter_sets(component: Dict[str, Any]) -> List[str]:
    """Parameter set references of a component or subsystem instance: `parameter_sets`, else `parameter_set`."""
    sets = component["parameter_sets"] if "parameter_sets" in component else component.get("parameter_set")
    if not sets:
        return []
    return [sets] if isinstance(sets, str) else list(sets)


# Entry lists that reference entities, with the field keying their entries; None keys an entry by itself.
REFERENCE_FIELDS: Dict[str, Optional[str]] = {"instances": "name", "components": "name", "parameter_sets": None}


def reference_key(entry: Any, key_field: Optional[str]) -> Any:
    """Key of an entry of a reference list."""
    if key_field is None:
        return entry if isinstance(entry, str) else None
    return entry.get(key_field) if isinstance(entry, dict) else getattr(entry, key_field, None)


def entry_keys(entries: Any, field_name: str) -> List[Any]:
    """Keys of the entries of a reference list."""
    if field_name == "parameter_sets":
        entries = component_parameter_sets({"parameter_sets": entries})
    key_field = REFERENCE_FIELDS[field_name]
    return [key for key in (reference_key(entry, key_field) for entry in entries or []) if key is not None]


def declaring_package(config: Any, field_name: str, key: Any) -> Optional[str]:
    """Package of the design declaring an entry of a config: the package its bare references resolve in."""
    if config is None:
        return None
    return config.reference_packages.get(field_name, {}).get(key, config.package)


def set_declaring_package(config: Any, field_name: str, key: Any, package: Optional[str]) -> None:
    """Record the package declaring an entry of a config."""
    packages = config.reference_packages.setdefault(field_name, {})
    if package is None or package == config.package:
        packages.pop(key, None)
    else:
        packages[key] = package


def debug_level_value(raw: Any) -> Any:
    """Debug level as written; YAML 1.1 reads a bare `off` as false."""
    return "off" if raw is False else raw


# Unit names become launcher directory and file names and runtime selectors.
COMPUTE_UNIT_NAME_PATTERN = r"^[a-z][a-z0-9_]*$"


@dataclass
class CommunicationDomain:
    """A communication domain declared by the system; compute units join one by name.

    Units of one domain exchange topics directly; units of different domains do not.
    ``id`` is the identifier the middleware knows the domain by; None leaves it
    to the environment. ``prefix`` is the name prefix the domain's topics and
    services take in another domain, across a domain bridge.
    """

    name: str
    description: str = ""
    id: Optional[int] = field(default=None, metadata={"omit_default": True})
    prefix: Optional[str] = field(default=None, metadata={"omit_default": True})

    @classmethod
    def from_dict(cls, d: dict) -> "CommunicationDomain":
        return cls(name=d["name"], description=d.get("description", ""), id=d.get("id"), prefix=d.get("prefix"))


@dataclass
class DomainBridge:
    """A bridge declared by the system between two of its communication domains.

    The bridge carries every connection whose ends lie in its two domains, in
    either direction. ``type`` names the bridge process, which runs as a member
    of ``compute_unit``. A topic or service of ``shared_names`` keeps its name in
    both domains; one of ``renames`` takes the declared name on the far side;
    every other one takes the prefix of its domain on the far side.
    """

    name: str
    type: str
    compute_unit: str
    domains: List[str]
    shared_names: List[str] = field(default_factory=list, metadata={"omit_default": True})
    renames: List["BridgeRename"] = field(default_factory=list, metadata={"omit_default": True})

    @classmethod
    def from_dict(cls, d: dict) -> "DomainBridge":
        return cls(
            name=d["name"],
            type=d.get("type", ""),
            compute_unit=d.get("compute_unit", ""),
            domains=list(d.get("domains") or []),
            shared_names=list(d.get("shared_names") or []),
            renames=[BridgeRename.from_dict(entry) for entry in d.get("renames") or []],
        )

    def far_names(self) -> Dict[Tuple[str, str], str]:
        """Declared far-side name of each (origin domain, name) pair."""
        return {(entry.origin, entry.name): entry.far_name for entry in self.renames}


@dataclass
class BridgeRename:
    """A topic or service of domain ``origin`` named ``far_name`` in the other domain of its bridge."""

    origin: str = field(metadata={"alias": "from"})
    name: str
    far_name: str = field(metadata={"alias": "as"})

    @classmethod
    def from_dict(cls, d: dict) -> "BridgeRename":
        return cls(origin=d.get("from", ""), name=d.get("name", ""), far_name=d.get("as", ""))


@dataclass
class ComputeUnit:
    """A compute unit declared by the system; components bind to one by name.

    A unit is one independently launched environment (an ECU, a container or a
    partition) with no copy-free IPC to other units. The hardware or execution
    environment hosting it is outside the system design.

    An ``onboard`` unit runs on the deployed vehicle and gets a launcher. An
    ``offboard`` unit is a participant outside the vehicle (infrastructure,
    cloud, remote operation); its components are declared for wiring only.

    ``requires`` names the capabilities (e.g. ``gpu``) the unit's execution
    environment has to provide, whatever hardware that turns out to be.

    ``communication_domain`` names the declared communication domain the unit's
    nodes run in; None takes the default domain, the declared one of the lowest
    identifier, and without declared domains leaves it to the environment.
    """

    name: str
    kind: str = "onboard"  # one of COMPUTE_UNIT_KINDS
    description: str = ""
    requires: List[str] = field(default_factory=list)
    communication_domain: Optional[str] = field(default=None, metadata={"omit_default": True})

    @classmethod
    def from_dict(cls, d: dict) -> "ComputeUnit":
        # One name or a list of names; the E/E architecture resolution rejects entries that are no name.
        requires = d.get("requires")
        if requires is None:
            requires = []
        elif not isinstance(requires, list):
            requires = [requires]
        return cls(
            name=d["name"],
            kind=d.get("kind", "onboard"),
            description=d.get("description", ""),
            requires=list(requires),
            communication_domain=d.get("communication_domain"),
        )


class LaunchConfigDict(TypedDict, total=False):
    plugin: str
    executable: str
    ros2_launch_file: str
    node_output: str
    args: str
    container_name: str
    type: str
    launch_state: str


class ProcessDict(TypedDict, total=False):
    name: str
    trigger_conditions: List[Any]
    outcomes: List[Any]
    reads: List[Any]


class InstanceRefDict(TypedDict, total=False):
    name: str
    entity: str


class ArgumentDict(TypedDict, total=False):
    name: str


class ModeDict(TypedDict, total=False):
    name: str
    description: str
    default: bool


class VariableDict(TypedDict, total=False):
    name: str
    value: Any
    default: Any


class VariableFileDict(TypedDict, total=False):
    name: str
    value: str


class NodeGroupDict(TypedDict, total=False):
    name: str
    type: str
    nodes: List[str]
    external: bool


class ParameterSetItemDict(TypedDict, total=False):
    node: str
    param_values: List[Dict[str, Any]]


class ObservationDict(TypedDict, total=False):
    node: str
    description: str
    select: Any
    expect: str


DEVICE_ROLES = ("ecu", "switch", "router", "sensor", "actuator", "other")

# Design files of the experimental E/E architecture; a failure in one warns and leaves the file out.
EXPERIMENTAL_FILE_SUFFIXES = (".ee_architecture.yaml", ".device.yaml")


class ConfigType:
    """Constants for entity types."""

    NODE = "node"
    MODULE = "module"
    PARAMETER_SET = "parameter_set"
    SYSTEM = "system"
    EE_ARCHITECTURE = "ee_architecture"
    DEVICE = "device"

    @classmethod
    def get_all_types(cls) -> List[str]:
        """Get all valid entity types."""
        return [cls.NODE, cls.MODULE, cls.PARAMETER_SET, cls.SYSTEM, cls.EE_ARCHITECTURE, cls.DEVICE]


class ConfigSubType:
    """Constants for entity sub-types."""

    # For SYSTEM
    BASE = "base"
    VARIANT = "variant"


@dataclass
class Config:
    """Pure data structure for entity configuration."""

    name: str
    full_name: str
    entity_type: str
    config: Dict[str, Any]
    file_path: Path
    source_map: Optional[Dict[str, Dict[str, int]]] = None
    package: Optional[str] = None
    sub_type: Optional[str] = None
    # Package of the design declaring an entry that references an entity, by field and entry key, for entries a
    # variant or a mode takes from another package; any other entry is declared by `package`.
    reference_packages: Dict[str, Dict[Any, str]] = field(default_factory=dict)

    def __post_init__(self):
        """Ensure file_path is a Path object."""
        if isinstance(self.file_path, str):
            self.file_path = Path(self.file_path)


@dataclass
class NodeConfig(Config):
    """Data structure for node entities."""

    base: Optional[str] = None  # Parent entity name for variants
    package_name: Optional[str] = None
    package_provider: Optional[str] = None
    package_resolution: Optional[str] = None  # "source" or "installed", set from workspace.yaml
    launch: Optional[LaunchConfigDict] = None
    inputs: List[PortDefinition] = None
    outputs: List[PortDefinition] = None
    param_files: Optional[List[ParameterFileDefinition]] = None
    param_values: Optional[List[ParameterValueDefinition]] = None
    processes: Optional[List[ProcessDict]] = None
    # Debug node: removing it leaves the behavior of the system unchanged.
    debug: bool = False

    @property
    def design_only(self) -> bool:
        """Ports only; the process serving them is started outside the design."""
        return LaunchState.from_config(self.launch) == LaunchState.DESIGN_ONLY

    @property
    def observer(self) -> Optional[ObserverDefinition]:
        """Observer node: a parameter default holds `${observed ...}`; it subscribes the topics a parameter
        set selects for it."""
        delivery = []
        keys = []
        for definition in self.param_values or []:
            if isinstance(definition.value, str):
                found = [match.group(1).strip() for match in OBSERVED_PATTERN.finditer(definition.value)]
                if found:
                    delivery.append(definition)
                    keys.extend(found)
        known = [key for mode_keys in OBSERVED_KEYS.values() for key in mode_keys]
        unknown = sorted({key for key in keys if key not in known})
        if unknown:
            raise ValidationError(
                f"[E_OBSERVER_SUBSTITUTION] Node '{self.name}' holds {', '.join(f'${{observed {k}}}' for k in unknown)}; "
                f"one of {', '.join(f'${{observed {k}}}' for k in known)} is expected"
            )
        mode = observed_mode(keys)
        if mode is None:
            return None
        if mode == "mixed":
            raise ValidationError(
                f"[E_OBSERVER_MODE] Node '{self.name}' mixes the substitutions of a multiple observer "
                f"({', '.join(OBSERVED_KEYS['multiple'])}) and of a single one ({', '.join(OBSERVED_KEYS['single'])})"
            )
        return ObserverDefinition(mode=mode, param_values=delivery)


@dataclass
class ModuleConfig(Config):
    """Data structure for module entities."""

    base: Optional[str] = None  # Parent entity name for variants
    instances: Optional[List[InstanceRefDict]] = None
    inputs: List[PortDefinition] = None
    outputs: List[PortDefinition] = None
    connections: Optional[List[Any]] = None


@dataclass
class ParameterSetConfig(Config):
    """Data structure for parameter set entities."""

    parameters: Optional[List[ParameterSetItemDict]] = None
    local_variables: Optional[List[VariableDict]] = None
    # Topic selection of observer nodes.
    observations: Optional[List[ObservationDict]] = None


@dataclass
class SystemConfig(Config):
    """Data structure for system entities."""

    base: Optional[str] = None  # Parent entity name for variants
    arguments: Optional[List[ArgumentDict]] = None
    modes: Optional[List[ModeDict]] = None
    mode_configs: Optional[Dict[str, Dict[str, Any]]] = None  # Mode-specific overrides/removals
    parameter_sets: Optional[List[str]] = None  # System-level parameter sets
    communication_domains: Optional[List[CommunicationDomain]] = None  # Declared domains; None without any
    compute_units: Optional[List[ComputeUnit]] = None  # Declared units; None when the system declares none
    domain_bridges: Optional[List[DomainBridge]] = None  # Bridges between declared domains; None without any
    peripherals: Optional[List[Dict[str, Any]]] = None  # Hardware a component talks to, by logical name
    components: Optional[List[Component]] = None
    connections: Optional[List[Any]] = None
    variables: Optional[List[VariableDict]] = None
    variable_files: Optional[List[VariableFileDict]] = None
    node_groups: Optional[List[NodeGroupDict]] = None
    remaps: Optional[List[RemapEntry]] = None
    # Boundary ports of a subsystem, each bound to a topic; absent from system files.
    inputs: Optional[List[PortDefinition]] = None
    outputs: Optional[List[PortDefinition]] = None
    # Parameters every node receives at the lowest priority: {"param_files": [...], "param_values": [...]}
    global_parameters: Optional[Dict[str, Any]] = None
    # One of DEBUG_LEVELS; None runs at DEFAULT_DEBUG_LEVEL.
    debug_level: Optional[str] = None
    # Subsystem boundary output -> lowest debug level at which a launched node outside the subsystem
    # reads it: "local" for a reader in the domain of its publisher, "full" for readers in other domains.
    debug_reads: Optional[Dict[str, str]] = None

    @property
    def effective_debug_level(self) -> str:
        return self.debug_level or DEFAULT_DEBUG_LEVEL


@dataclass
class EeArchitectureConfig(Config):
    """Data structure for E/E architecture entities.

    The physical side of a deployment: networks, devices with their execution
    environments, the connections between device interfaces, time
    synchronization, and the binding of each compute unit to one environment
    and of each peripheral to one device. It names compute units and
    peripherals only, never components.
    """

    base: Optional[str] = None  # Parent entity name for variants
    networks: Optional[List[Dict[str, Any]]] = None
    devices: Optional[List[Dict[str, Any]]] = None
    connections: Optional[List[Dict[str, Any]]] = None
    time_sync: Optional[List[Dict[str, Any]]] = None
    bindings: Optional[List[Dict[str, Any]]] = None
    main_environment: Optional[str] = None


@dataclass
class DeviceConfig(Config):
    """Data structure for device entities.

    One kind of hardware: its interfaces, the execution environments it
    offers, and for a composite device its parts and the connections between
    them. An E/E architecture instantiates it by name.
    """

    role: str = "other"  # one of DEVICE_ROLES
    hardware: Optional[str] = None
    interfaces: Optional[List[Dict[str, Any]]] = None
    environments: Optional[List[Dict[str, Any]]] = None
    parts: Optional[List[Dict[str, Any]]] = None
    connections: Optional[List[Dict[str, Any]]] = None
