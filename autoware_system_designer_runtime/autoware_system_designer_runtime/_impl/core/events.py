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

"""Control and state event types exchanged between coordinator and actors.

Mirrors ``src/play_launch/src/member_actor/events.rs``.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Optional

_logger = logging.getLogger(__name__)

# ---- Control events (coordinator → actor) -------------------------------


@dataclass
class Stop:
    pass


@dataclass
class Restart:
    pass


@dataclass
class KillSignal:
    signum: int


@dataclass
class ToggleRespawn:
    enabled: bool


# ---- State events (actor → coordinator) ---------------------------------


@dataclass
class Started:
    name: str
    pid: int


@dataclass
class Exited:
    name: str
    exit_code: Optional[int]


@dataclass
class Respawning:
    name: str
    attempt: int
    delay: float


@dataclass
class Terminated:
    name: str


@dataclass
class Failed:
    name: str
    error: str


@dataclass
class LoadStarted:
    name: str


@dataclass
class LoadSucceeded:
    name: str
    full_node_name: str
    unique_id: int


@dataclass
class LoadFailed:
    """``delay`` is the time until the next attempt, None when the load is given up."""

    name: str
    error: str
    attempt: int = 1
    delay: Optional[float] = None


@dataclass
class Unloaded:
    """The container run that held the component, or was loading it, has ended."""

    name: str


@dataclass
class TaskFinished:
    """A task registered through ``schedule_task`` has ended."""

    name: str


# ---- Shared emit helper --------------------------------------------------


async def emit_event(state_tx: asyncio.Queue, name: str, event) -> None:
    """Put *event* on *state_tx*; log a warning if the queue put fails."""
    try:
        await state_tx.put(event)
    except Exception as e:  # noqa: BLE001
        _logger.warning("[%s] state emit failed: %s", name, e)
