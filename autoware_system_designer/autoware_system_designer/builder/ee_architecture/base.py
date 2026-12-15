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

"""Names, types and value readers the E/E architecture modules share."""

from __future__ import annotations

import logging
from typing import Any, Callable, Iterable, List, Optional, Set, Tuple

from autoware_system_designer.common.quantity import parse_scaled
from autoware_system_designer.model.config import DeviceConfig

logger = logging.getLogger("autoware_system_designer.builder.ee_architecture")

NETWORK_HOST = "host"
NETWORK_OWN = "own"
KIND_ONBOARD = "onboard"
CARRIES_DAEMON = "daemon"
MAX_VLAN = 4094
# Keys of a device's computing hardware.
COMPUTE_KEYS = ("processor", "cores", "memory", "gpu", "gpu_memory")
DEFAULT_INTERFACE_TYPE = "ethernet"
FORWARDING_ROLES = ("switch", "router")
KIND_BUS = "bus"

# (device id, interface name); the interface is None for an unspecified port of a forwarding device.
Node = Tuple[str, Optional[str]]
DeviceLookup = Callable[[str], DeviceConfig]


def parse_bitrate(value: Any) -> Optional[int]:
    """Rate in bit/s of an integer or a suffixed number such as 500k or 10G."""
    return parse_scaled(value)


def duplicates(names: Iterable[Any]) -> List[Any]:
    seen: Set[Any] = set()
    repeated: List[Any] = []
    for name in names:
        if name in seen and name not in repeated:
            repeated.append(name)
        seen.add(name)
    return repeated
