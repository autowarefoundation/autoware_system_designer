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
"off". At "full" it is true when a launched node reads one of the outputs; at "local" only a reader of
the node's own communication domain counts.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Dict, List, Optional

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.common.source_location import SourceLocation, format_source

if TYPE_CHECKING:
    from autoware_system_designer.builder.instances.instances import Instance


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
    for port in ports:
        for user in port.users:
            reader = owners.get(id(user))
            if reader is None or not reader.launched:
                continue
            if level == "full" or reader.communication_domain == node.communication_domain:
                return True
    return False


def _in_port_owners(node: "Instance") -> Dict[int, "Instance"]:
    """Node owning each input port of the tree, kept on the root."""
    root = node
    while root.parent is not None:
        root = root.parent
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
