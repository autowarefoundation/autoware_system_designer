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
from typing import Any, ClassVar, Dict, Iterable, List, Optional, Set

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.naming import generate_unique_id
from autoware_system_designer.model.domain import (
    PORT_ROLES,
    SOURCE_ROLES,
    TARGET_ROLES,
    TOPIC_ROLES,
    default_remap_target,
)
from autoware_system_designer.model.events import Event

logger = logging.getLogger(__name__)


def _append_new(ports: List["Port"], seen: Set[int], candidates: Iterable["Port"]) -> List["Port"]:
    """Append the candidates absent from the list, by object identity; returns the ports added."""
    added = []
    for port in candidates:
        if id(port) not in seen:
            seen.add(id(port))
            ports.append(port)
            added.append(port)
    return added


def generate_port_path(namespace: List[str], name: str) -> str:
    if namespace:
        return "/" + "/".join(namespace) + "/" + name
    return "/" + name


@dataclass(init=False, eq=False, repr=False)
class PortEvent(Event):
    direction: str = field(default="", metadata={"exclude": True})  # "input" or "output"
    port_name: str = field(default="", metadata={"exclude": True})

    def __init__(self, name: str, namespace: List[str], direction: str, port_name: str):
        super().__init__(name, namespace)
        self.direction = direction
        self.port_name = port_name

    @property
    def unique_id(self):
        # Match the Port's unique_id format
        return generate_unique_id(self.namespace, "port", self.direction, self.port_name)


@dataclass(init=False, eq=False, repr=False)
class Port:
    name: str
    msg_type: str = field(metadata={"alias": "message_type"})
    # Path segments of the owning instance; the port path carries them.
    namespace: List[str] = field(default_factory=list, metadata={"exclude": True})
    # Reference list: ports that this port points to (for hierarchical port connections).
    # OutPort (publisher) can have at most 1 reference (one topic published by one node).
    # InPort (subscriber) can have multiple references (one topic subscribed by multiple nodes).
    reference: List["Port"] = field(default_factory=list, metadata={"exclude": True})
    # Topic owned by a node port; interface ports of modules hold none and resolve
    # theirs from the publishing node port.
    own_topic: List[str] = field(default_factory=list, metadata={"exclude": True})
    event: Optional[Event] = field(default=None, metadata={"omit_none": True})
    is_global: bool = False
    # True when topic is set by a system remap entry
    is_remapped: bool = False
    remap_target: Optional[str] = field(default=None, metadata={"omit_none": True})
    # One of PORT_ROLES; the port class holds the roles of its side.
    role: str = ""
    # Debug flag of a node port; None on an interface port, which takes it from its node ports.
    debug: Optional[bool] = field(default=None, metadata={"exclude": True})
    # Node port of a debug node its debug level turns off; no connection links it.
    idle: bool = field(default=False, metadata={"exclude": True})
    # Input of an observer node subscribing a topic its selection matches; no connection links it.
    observed: bool = field(default=False, metadata={"omit_default": True})
    # QoS a node port declares, as its design writes it.
    qos: Optional[Dict[str, Any]] = field(default=None, metadata={"omit_none": True})

    # Roles a port of the class takes; the first is the role of a port created without one.
    ROLES: ClassVar[tuple] = PORT_ROLES

    __serde_computed__: ClassVar[tuple] = (
        ("get_topic", "topic"),
        ("unique_id", "unique_id"),
        ("port_path", "port_path"),
    )

    def __init__(
        self,
        name: str,
        msg_type: str,
        namespace: Optional[List[str]] = None,
        remap_target: Optional[str] = None,
        role: Optional[str] = None,
    ):
        role = role or self.ROLES[0]
        if role not in self.ROLES:
            raise ValidationError(f"Port '{name}' of role '{role}' is no {type(self).__name__}: {self.ROLES}")
        self.name = name
        self.msg_type = msg_type
        self.namespace = [] if namespace is None else namespace
        self.reference = []
        self._reference_ids: Set[int] = set()
        self.own_topic = []
        self.event = None
        self.is_global = False
        self.is_remapped = False
        self.remap_target = remap_target or default_remap_target(role, name)
        self.role = role
        self.debug = None
        self.idle = False
        self.observed = False
        self.qos = None

    @property
    def unique_id(self):
        return generate_unique_id(self.namespace, "port", self.name)

    @property
    def is_topic(self) -> bool:
        """A publisher or a subscriber; a server or a client is a service port and carries no event."""
        return self.role in TOPIC_ROLES

    @property
    def is_debug(self) -> bool:
        """A debug node port, or an interface port standing for debug node ports only."""
        if self.debug is not None:
            return self.debug
        node_ports = [port for port in self.get_reference_list() if port.debug is not None]
        return bool(node_ports) and all(port.is_debug for port in node_ports)

    @property
    def is_idle(self) -> bool:
        """An idle node port, or an interface port standing for idle node ports only."""
        return all(port.idle for port in self.get_reference_list())

    @property
    def port_path(self):
        return generate_port_path(self.namespace, self.name)

    def set_references(self, port_list: List["Port"]):
        added = _append_new(self.reference, self._reference_ids, port_list)
        # an interface port holds no topic of its own
        self.own_topic = []
        if added:
            logger.debug(f"Port '{self.port_path}' added references: {[p.port_path for p in added]}")

    def get_chain_list(self):
        """This port and every port below it in the reference chain."""
        ports = [self]
        for port in self.reference:
            ports.extend(port.get_chain_list())
        return ports

    def get_reference_list(self):
        """Node ports at the bottom of the reference chain; a node port stands for itself."""
        if self.reference == []:
            return [self]
        leaves = []
        for port in self.reference:
            leaves.extend(port.get_reference_list())
        return leaves

    @property
    def is_interface(self) -> bool:
        """True for a module interface port, which stands for the node ports it references."""
        return bool(self.reference)

    @property
    def topic(self) -> List[str]:
        return self.own_topic

    def set_topic(self, topic_namespace: List[str], topic_name: str):
        self.own_topic = topic_namespace + [topic_name]

    def get_topic(self) -> str:
        if self.topic == []:
            return ""
        return "/" + "/".join(self.topic)


@dataclass(init=False, eq=False, repr=False)
class InPort(Port):
    ROLES: ClassVar[tuple] = TARGET_ROLES

    # Servers list: ports that this port is subscribed to (for hierarchical port connections).
    # InPort (subscriber) can have multiple servers (one topic subscribed by multiple nodes).
    servers: List[Port] = field(default_factory=list, metadata={"ref": True, "alias": "connected_ids"})

    def __init__(
        self,
        name: str,
        msg_type: str,
        namespace: Optional[List[str]] = None,
        remap_target: Optional[str] = None,
        role: Optional[str] = None,
    ):
        super().__init__(name, msg_type, namespace, remap_target, role)
        self.servers = []
        self._server_ids: Set[int] = set()
        # Name of the topic in this port's communication domain when a domain bridge renames it.
        self.bridged_topic: List[str] = []
        if self.is_topic:
            self.event = PortEvent("input_" + name, self.namespace, "input", name)
            self.event.set_type("on_input")

    @property
    def unique_id(self):
        return generate_unique_id(self.namespace, "port", "input", self.name)

    @property
    def port_path(self):
        return generate_port_path(self.namespace, "input/" + self.name)

    def set_servers(self, port_list: List[Port]):
        added = _append_new(self.servers, self._server_ids, port_list)
        if added:
            logger.debug(f"InPort '{self.port_path}' added servers: {[p.port_path for p in added]}")

    @property
    def topic(self) -> List[str]:
        """The publisher's topic; a global node subscriber keeps its own, an unconnected interface port has none.

        A port fed across a domain bridge holds the name the bridge gives the topic in its domain.
        """
        if self.bridged_topic:
            return self.bridged_topic
        if self.servers and not (self.is_global and self.own_topic):
            return self.servers[0].topic
        return self.own_topic


@dataclass(init=False, eq=False, repr=False)
class OutPort(Port):
    ROLES: ClassVar[tuple] = SOURCE_ROLES

    # Users list: ports subscribed to this port (for hierarchical port connections).
    # OutPort (publisher) can have multiple users (one topic subscribed by multiple nodes).
    users: List[Port] = field(default_factory=list, metadata={"ref": True, "alias": "connected_ids"})

    def __init__(
        self,
        name: str,
        msg_type: str,
        namespace: Optional[List[str]] = None,
        remap_target: Optional[str] = None,
        role: Optional[str] = None,
    ):
        super().__init__(name, msg_type, namespace, remap_target, role)
        self.users = []
        self._user_ids: Set[int] = set()
        if self.is_topic:
            self.event = PortEvent("output_" + name, self.namespace, "output", name)
            self.event.set_type("to_output")

        # node-local default; a module output exposing the port renames it
        self.own_topic = self.namespace + [self.name]

    @property
    def unique_id(self):
        return generate_unique_id(self.namespace, "port", "output", self.name)

    @property
    def port_path(self):
        return generate_port_path(self.namespace, "output/" + self.name)

    def set_users(self, port_list: List[Port]):
        added = _append_new(self.users, self._user_ids, port_list)
        if added:
            logger.debug(f"OutPort '{self.port_path}' added users: {[p.port_path for p in added]}")

    @property
    def topic(self) -> List[str]:
        """The publishing node port's topic."""
        if self.is_interface:
            return self.reference[0].topic
        return self.own_topic

    def set_topic(self, topic_namespace: List[str], topic_name: str):
        """Set the topic on the publishing node port; subscribers and interface ports resolve it from there."""
        if self.is_interface:
            self.reference[0].set_topic(topic_namespace, topic_name)
            return
        super().set_topic(topic_namespace, topic_name)

    def set_references(self, port_list: List["Port"]):
        """
        Override to enforce that OutPort (upstream/publisher) can have at most one reference.
        This ensures one topic is published by one node (pub/sub system constraint).
        """
        super().set_references(port_list)
        if len(self.reference) > 1:
            ref_paths = [p.port_path for p in self.reference]
            raise ValidationError(
                f"OutPort '{self.port_path}' cannot have more than one reference. "
                f"This violates the pub/sub rule: one topic must be published by one node. "
                f"References: {ref_paths}"
            )
