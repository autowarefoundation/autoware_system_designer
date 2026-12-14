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

from typing import Dict, Iterator, List, Optional

from autoware_system_designer.builder.config.launch_manager import LaunchManager
from autoware_system_designer.builder.graph.event_manager import EventManager
from autoware_system_designer.builder.graph.link_manager import LinkManager
from autoware_system_designer.builder.parameters.parameter_manager import ParameterManager
from autoware_system_designer.common.deployment_config import deploy_config
from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.naming import generate_unique_id
from autoware_system_designer.model.config import (
    DEFAULT_DEBUG_LEVEL,
    ModuleConfig,
    NodeConfig,
    ParameterSetConfig,
    SystemConfig,
)
from autoware_system_designer.model.namespace import Namespace


class Instance:
    """Base class for all instances in the system hierarchy.

    Represents a node in the instance tree, which can be a system, module, or node.
    Manages configuration, topology, interfaces, parameters, and events.
    """

    def __init__(
        self, name: str, compute_unit: str = "", namespace: list[str] | Namespace | None = None, layer: int = 0
    ):
        self.name: str = name
        self.namespace: Namespace = Namespace(namespace)
        self.resolved_path = Namespace(list(self.namespace) + [self.name])

        self.compute_unit: str = compute_unit
        self.layer: int = layer
        if self.layer > deploy_config.layer_limit:
            raise ValidationError(f"Instance layer is too deep (limit: {deploy_config.layer_limit})")

        # configuration
        self.configuration: NodeConfig | ModuleConfig | ParameterSetConfig | SystemConfig | None = None
        self.source_file: Optional[str] = None

        # launch (node instances only)
        self.launch_manager: Optional[LaunchManager] = None

        # Debug instance: every node below it is a debug node.
        self.debug: bool = False
        # Selection a parameter set gives an observer node (builder.observations.ObservationRecord).
        self.observation = None
        # Delivery parameter values the selection resolved to, by the set and entry that gave it.
        self.observation_delivery: Optional[Dict] = None

        # instance topology
        self.entity_type: str = None
        # Name of the domain bridge this node is the process of.
        self.domain_bridge: Optional[str] = None
        self.parent: Instance = None
        self.children: Dict[str, Instance] = {}
        self.parent_module_list: List[str] = []

        # interface
        self.link_manager: LinkManager = LinkManager(self)

        # parameter manager
        self.parameter_manager: ParameterManager = ParameterManager(self)

        # parameter resolver (set later by deployment)
        self.parameter_resolver = None

        # event manager
        self.event_manager: EventManager = EventManager(self)

    def set_resolved_path(self, resolved_path: list[str] | Namespace) -> None:
        """Set resolved path and synchronize exported port namespace."""
        self.resolved_path = Namespace(resolved_path, domain=self.resolved_path.domain)

    @property
    def communication_domain(self) -> str:
        """Communication domain the instance runs in; empty without declared domains."""
        return self.resolved_path.domain

    def set_communication_domain(self, domain: str) -> None:
        """Place the instance in a communication domain. Its path carries the domain, so the ids of the
        ports, links and events on the path are unique per domain."""
        self.resolved_path.domain = domain

    @property
    def path_list(self) -> List:
        return list(self.resolved_path)

    def set_parameter_resolver(self, parameter_resolver):
        """Set the parameter resolver for this instance and propagate to parameter manager."""
        self.parameter_resolver = parameter_resolver
        if self.parameter_manager:
            self.parameter_manager.parameter_resolver = parameter_resolver

        # Recursively set for all children
        for child in self.children.values():
            child.set_parameter_resolver(parameter_resolver)

    @property
    def path(self) -> str:
        """Get the full path of this instance in the hierarchy."""
        if self.entity_type == "system":
            return "/"

        resolved = self.resolved_path.to_string()
        return resolved if resolved else "/"

    @property
    def design_only(self) -> bool:
        """A node in the graph for its ports only, as its node configuration declares."""
        return isinstance(self.configuration, NodeConfig) and self.configuration.design_only

    @property
    def debug_level(self) -> str:
        """Debug level of the system the instance is built in."""
        root = self
        while root.parent is not None:
            root = root.parent
        configuration = root.configuration
        return configuration.effective_debug_level if isinstance(configuration, SystemConfig) else DEFAULT_DEBUG_LEVEL

    @property
    def debug_off(self) -> bool:
        """A debug node its debug level turns off."""
        return self.debug and self.debug_level == "off"

    @property
    def launched(self) -> bool:
        """A node the deployment starts: neither design-only nor a debug node its debug level turns off."""
        return not self.design_only and not self.debug_off

    @property
    def unique_id(self):
        return generate_unique_id(self.path, "instance", self.compute_unit, self.layer, self.name)

    def get_child(self, name: str):
        if name in self.children:
            return self.children[name]
        raise ValidationError(f"Child not found: child name '{name}', instance of '{self.name}'")

    def check_ports(self):
        for child in self.children.values():
            child.check_ports()
        self.link_manager.check_ports()

    def iter_tree(self) -> Iterator["Instance"]:
        """This instance and every instance below it, parents first."""
        yield self
        for child in self.children.values():
            yield from child.iter_tree()

    def set_event_tree(self):
        # delegate to event manager; every node's processes exist before any rate propagates
        self.event_manager.initialize_processes()
        self.event_manager.set_event_tree()
