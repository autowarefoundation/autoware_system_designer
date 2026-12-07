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

"""Communication domain of a launch, for tools beside the runtime.

Plain Python with no ROS import.
"""

from __future__ import annotations

from ._impl.replay.middleware import replay_middleware


def domain_id_variable() -> str:
    """Environment variable that carries the identifier of a communication domain; empty when none is configured."""
    return replay_middleware().domain_id_variable
