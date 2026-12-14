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

"""Value of a `${debug [output ...]}` substitution: whether the named debug outputs of a node are read.

The outputs are all debug outputs of the node when none is named. The value is false at debug level
"off". At "full" it is true when a node reads one of the outputs, a design-only node included; at "local" only a reader of
the node's own communication domain counts. In a subsystem build, a boundary output the subsystem
file marks `debug_read` stands for the readers outside the subsystem.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Dict, List, Optional

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.source_location import SourceLocation, format_source

if TYPE_CHECKING:
    from autoware_system_designer.builder.instances.instances import Instance
    from autoware_system_designer.model.ports import OutPort


def debug_switch(
    node: "Instance", names: List[str], source: Optional[SourceLocation] = None, level: Optional[str] = None
) -> bool:
    outputs = node.link_manager.out_ports
    if names:
        unknown = [name for name in names if name not in outputs or not outputs[name].is_debug]
        if unknown:
            raise ValidationError(
                f"[E_DEBUG_SUBSTITUTION] '${{debug {' '.join(names)}}}' of node '{node.path}' names "
                f"{unknown}, which are no debug outputs of the node{format_source(source)}"
            )
        ports = [outputs[name] for name in names]
    else:
        ports = [port for port in outputs.values() if port.is_debug]
        if not ports:
            raise ValidationError(
                f"[E_DEBUG_SUBSTITUTION] '${{debug}}' of node '{node.path}' switches no debug output; "
                f"the node has none{format_source(source)}"
            )
    level = level or node.debug_level
    if level == "off":
        return False
    owners = _in_port_owners(node)
    outside = _boundary_reads(node)
    for port in ports:
        read = outside.get(id(port))
        if read is not None and (level == "full" or read == "local"):
            return True
        for user in port.users:
            reader = owners.get(id(user))
            if reader is None:
                continue
            if level == "full" or reader.communication_domain == node.communication_domain:
                return True
    return False


def debug_read(node: "Instance", port: "OutPort", scope: "Instance") -> Optional[str]:
    """Lowest debug level at which a node outside *scope* reads the output *port* of *node*.

    A debug node its debug level turns off reads nothing; a design-only node reads.

    "local" for a reader in the communication domain of *node*, "full" for readers in other domains
    only, None when none reads it.
    """
    owners = _in_port_owners(node)
    prefix = scope.path.rstrip("/") + "/"
    readers = [owners.get(id(user)) for user in port.users]
    readers = [r for r in readers if r is not None and not r.debug_off and not (r.path + "/").startswith(prefix)]
    if not readers:
        return None
    return "local" if any(r.communication_domain == node.communication_domain for r in readers) else "full"


def _root(node: "Instance") -> "Instance":
    root = node
    while root.parent is not None:
        root = root.parent
    return root


def _boundary_reads(node: "Instance") -> Dict[int, str]:
    """`debug_read` of each boundary output of a subsystem build, by the node port it stands for."""
    root = _root(node)
    reads = getattr(root.configuration, "debug_reads", None) or {}
    return {
        id(port.get_reference_list()[0]): reads[name]
        for name, port in root.link_manager.out_ports.items()
        if name in reads
    }


def _in_port_owners(node: "Instance") -> Dict[int, "Instance"]:
    """Node owning each input port of the tree, kept on the root."""
    root = _root(node)
    owners = getattr(root, "_debug_in_port_owners", None)
    if owners is None:
        owners = {
            id(port): instance
            for instance in root.iter_tree()
            if instance.entity_type == "node"
            for port in instance.link_manager.in_ports.values()
        }
        root._debug_in_port_owners = owners
    return owners
