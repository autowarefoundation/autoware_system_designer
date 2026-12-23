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

"""Launch of a system structure on the agnocast shared memory transport.

Agnocast is on for a launch when the switch variable of its environment is 1 or the launch asks for it.
The launchers of a loaded structure are then set, in place, to the form each node runs in:

- a node registered as built with agnocast runs on it as a process of its own, a composable one too:
  its node class cannot run in a component container;
- a container is replaced by its agnocast counterpart where that is installed, or not launched when no
  member is left in it;
- a pinned node stays on rclcpp, a pinned composable node with its whole container and a pinned launch
  file with all its processes;
- any other node stays on rclcpp, and the processes of any other launch file inherit the switch.

Plain Python with no ROS import beside the ament index.
"""

from __future__ import annotations

import logging
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Collection, Mapping, MutableMapping, Optional

from .structure import launched_nodes
from .user_home import cached_config

logger = logging.getLogger(__name__)

AGNOCAST_CONFIG_NAME = "agnocast.yaml"
PRELOAD_VARIABLE = "LD_PRELOAD"
PREFLIGHT_TIMEOUT_S = 10.0
_NAMES = ("switch_variable", "heaphook", "registration_index", "bridge_node_prefix")
_MAPPINGS = ("preflight_environment", "containers")


class AgnocastError(ValueError):
    """The launch cannot run on agnocast as asked."""


@dataclass(frozen=True)
class AgnocastConfig:
    switch_variable: str
    heaphook: str
    registration_index: str
    bridge_node_prefix: str
    preflight_environment: Mapping[str, str] = field(default_factory=dict)
    # `<package>/<executable>` of a container to that of its agnocast counterpart.
    containers: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> "AgnocastConfig":
        unknown = set(payload) - {*_NAMES, *_MAPPINGS}
        if unknown:
            raise AgnocastError(f"unknown key(s) {sorted(unknown)}")
        for key in _NAMES:
            if not isinstance(payload.get(key), str) or not payload[key]:
                raise AgnocastError(f"{key}: expected a name")
        for key in _MAPPINGS:
            value = payload.get(key) or {}
            if not isinstance(value, Mapping) or not all(isinstance(t, str) for item in value.items() for t in item):
                raise AgnocastError(f"{key}: expected a mapping of names to strings")
        for pair in (payload.get("containers") or {}).items():
            if any(len(name.split("/")) != 2 for name in pair):
                raise AgnocastError(f"containers: expected <package>/<executable>, got {' -> '.join(pair)}")
        return cls(**{key: payload[key] for key in _NAMES}, **{key: dict(payload.get(key) or {}) for key in _MAPPINGS})

    def heaphook_path(self, environment: Mapping[str, str]) -> str:
        return self.heaphook.replace("{distro}", environment.get("ROS_DISTRO", ""))


def agnocast_config() -> AgnocastConfig:
    """The names of the package's config/agnocast.yaml layered with the user's file."""
    return cached_config(AGNOCAST_CONFIG_NAME, AgnocastConfig.from_mapping, AgnocastError)


def is_bridge_node(fqn: str) -> bool:
    """Whether a node of this fully qualified name is agnocast's bridge to ROS."""
    return fqn.rpartition("/")[2].startswith(agnocast_config().bridge_node_prefix)


@dataclass
class AgnocastLaunch:
    """What of a launch runs on agnocast."""

    # Members on agnocast: nodes and containers, by path.
    members: list[str] = field(default_factory=list)
    # Composable nodes that run as processes of their own, with the container the design puts them in.
    moved: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"members": list(self.members), "moved": dict(self.moved)}


# ---- environment ------------------------------------------------------------


def _preloads(environment: Mapping[str, str]) -> list[str]:
    return [entry for entry in environment.get(PRELOAD_VARIABLE, "").replace(" ", ":").split(":") if entry]


def _without_heaphook(preloads: Collection[str], heaphook: str) -> list[str]:
    name = os.path.basename(heaphook)
    return [entry for entry in preloads if os.path.basename(entry) != name]


def set_switch(environment: MutableMapping[str, str], enabled: Optional[bool]) -> bool:
    """Sets the switch of *environment*, unless *enabled* is None, and returns it.

    The heaphook is taken out of its preloads: it registers any process with agnocast, so only the members
    that run on agnocast get it.
    """
    config = agnocast_config()
    if enabled is None:
        enabled = environment.get(config.switch_variable) == "1"
    else:
        environment[config.switch_variable] = "1" if enabled else "0"
    preloads = _preloads(environment)
    kept = _without_heaphook(preloads, config.heaphook)
    if kept != preloads:
        environment[PRELOAD_VARIABLE] = ":".join(kept)
    return enabled


def _agnocast_environment(environment: Mapping[str, str], config: AgnocastConfig) -> dict[str, str]:
    heaphook = config.heaphook_path(environment)
    preload = [heaphook, *_without_heaphook(_preloads(environment), heaphook)]
    return {config.switch_variable: "1", PRELOAD_VARIABLE: ":".join(preload)}


def preflight(environment: Mapping[str, str]) -> None:
    """Raises AgnocastError when a process of *environment* cannot start on agnocast.

    A process that preloads the heaphook has agnocast check its device and the versions of the kernel
    module, the heaphook and the library before it runs.
    """
    config = agnocast_config()
    heaphook = config.heaphook_path(environment)
    # The dynamic linker only warns about a preload it cannot find.
    if not Path(heaphook).is_file():
        raise AgnocastError(f"agnocast is on and its heaphook {heaphook} does not exist")
    env = {**environment, **config.preflight_environment, **_agnocast_environment(environment, config)}
    try:
        done = subprocess.run(["/bin/true"], env=env, capture_output=True, text=True, timeout=PREFLIGHT_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AgnocastError(f"agnocast is on and its preflight did not run: {exc}") from exc
    if done.returncode != 0:
        reason = (done.stderr or done.stdout).strip() or f"exit code {done.returncode}"
        raise AgnocastError(f"agnocast is on and a process cannot start on it: {reason}")


# ---- registered nodes ---------------------------------------------------------


@dataclass(frozen=True)
class _Registry:
    """Nodes built with agnocast, as (package, executable) and by (package, component class)."""

    executables: Collection[tuple[str, str]]
    components: Mapping[tuple[str, str], str]


def _registry(index: str) -> _Registry:
    from ament_index_python.resources import get_resource, get_resources

    executables: set[tuple[str, str]] = set()
    components: dict[tuple[str, str], str] = {}
    for name in sorted(get_resources(index)):
        package, _, executable = name.partition("__")
        component, _, built = get_resource(index, name)[0].strip().partition(";")
        if built != "1":
            continue
        executables.add((package, executable))
        first = components.setdefault((package, component), executable)
        if first != executable:
            logger.warning("agnocast: %s of %s is run by %s, not by %s", component, package, first, executable)
    return _Registry(executables, components)


def _executable_installed(package: str, executable: str) -> bool:
    from ament_index_python.packages import PackageNotFoundError, get_package_prefix

    try:
        prefix = get_package_prefix(package)
    except (PackageNotFoundError, ValueError):
        return False
    return os.access(Path(prefix) / "lib" / package / executable, os.X_OK)


# ---- structure --------------------------------------------------------------------


def apply_agnocast(
    data: dict[str, Any], environment: Mapping[str, str], *, ecu: Optional[str] = None, pinned: Collection[str] = ()
) -> AgnocastLaunch:
    """Sets the launchers of a loaded system structure, in place, to run on agnocast; see the module."""
    config = agnocast_config()
    launch = AgnocastLaunch()
    registry = _registry(config.registration_index)
    on = _agnocast_environment(environment, config)
    off = {config.switch_variable: "0"}
    nodes = list(launched_nodes(data["data"], ecu))
    for node in nodes:
        if _state(node) == "ros2_launch_file" and node["path"] in pinned:
            _run_on(node, off, launch)
    if not registry.executables:
        logger.warning("agnocast is on and no installed node is built with it: every node runs on rclcpp")
        for node in nodes:
            if _state(node) in ("single_node", "node_container"):
                _run_on(node, off, launch)
        return launch
    containers = _containers(nodes)
    pinned_containers = {node["path"] for node in nodes if node["path"] in pinned and _state(node) == "node_container"}
    pinned_containers |= {
        containers[target]["path"]
        for node in nodes
        if node["path"] in pinned and (target := node["launcher"].get("container_target")) in containers
    }

    left: dict[str, int] = {}
    held: set[str] = set()
    for node in nodes:
        launcher, state = node["launcher"], _state(node)
        if state == "single_node":
            capable = (launcher.get("package"), launcher.get("executable")) in registry.executables
            _run_on(node, on if capable and node["path"] not in pinned else off, launch)
        elif state == "composable_node":
            container = containers.get(launcher.get("container_target"))
            if container is None:
                continue
            held.add(container["path"])
            executable = registry.components.get((launcher.get("package"), launcher.get("plugin")))
            if executable is None or container["path"] in pinned_containers:
                left[container["path"]] = left.get(container["path"], 0) + 1
                continue
            launch.moved[node["path"]] = container["path"]
            _to_process(launcher)
            launcher["executable"] = executable
            _run_on(node, on, launch)

    for node in nodes:
        if _state(node) != "node_container":
            continue
        path, launcher = node["path"], node["launcher"]
        if path in held and not left.get(path):
            logger.info("agnocast: container %s is not launched, its nodes run as processes of their own", path)
            _leave_out(node)
            continue
        counterpart = config.containers.get(f"{launcher.get('package')}/{launcher.get('executable')}")
        if path in pinned_containers:
            counterpart = None
        elif counterpart is None:
            logger.warning(
                "agnocast: container %s stays on rclcpp, %s/%s has no agnocast counterpart",
                path,
                launcher.get("package"),
                launcher.get("executable"),
            )
        elif not _executable_installed(*counterpart.split("/")):
            logger.warning("agnocast: container %s stays on rclcpp, %s is not installed", path, counterpart)
            counterpart = None
        if counterpart is not None:
            launcher["package"], launcher["executable"] = counterpart.split("/")
        _run_on(node, off if counterpart is None else on, launch)
    logger.info(
        "agnocast: %d member(s) run on it, %d of them composable nodes in processes of their own",
        len(launch.members),
        len(launch.moved),
    )
    return launch


def apply_moved(data: dict[str, Any], moved: Mapping[str, str]) -> None:
    """Sets the processes of a loaded system structure, in place, to those of a past launch, by the
    ``AgnocastLaunch.moved`` it recorded; the moved nodes get no executable."""
    nodes = list(launched_nodes(data["data"]))
    for node in nodes:
        if node["path"] in moved and _state(node) == "composable_node":
            _to_process(node["launcher"])
    containers = _containers(nodes)
    targets = {node["launcher"].get("container_target") for node in nodes}
    emptied = set(moved.values()) - {containers[target]["path"] for target in targets if target in containers}
    for node in nodes:
        if _state(node) == "node_container" and node["path"] in emptied:
            _leave_out(node)


def check_pinned(data: Mapping[str, Any], pinned: Collection[str]) -> None:
    """Raises AgnocastError for a pinned path that names no launched node of the system."""
    unknown = sorted(set(pinned) - {node["path"] for node in launched_nodes(data["data"])})
    if unknown:
        raise AgnocastError(f"node(s) pinned to rclcpp are not launched by the system: {', '.join(unknown)}")


def _state(node: Mapping[str, Any]) -> str:
    return node["launcher"].get("launch_state", "")


def _containers(nodes: Collection[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Containers by each name a composable node targets them with: the path and the ROS name."""
    from ._impl.ros2.common.namespace import node_fqn

    found: dict[str, dict[str, Any]] = {}
    for node in nodes:
        if _state(node) == "node_container":
            found[node_fqn(node.get("name", ""), node.get("namespace"))] = node
            found.setdefault(node["path"], node)
    return found


def _to_process(launcher: dict[str, Any]) -> None:
    launcher["launch_state"] = "single_node"
    for key in ("plugin", "container_target", "use_intra_process_comms"):
        launcher.pop(key, None)


def _leave_out(container: dict[str, Any]) -> None:
    del container["launcher"]
    container["launched"] = False


def _run_on(node: dict[str, Any], environment: Mapping[str, str], launch: AgnocastLaunch) -> None:
    """Sets the variables of the node's process; the heaphook among them puts it on agnocast."""
    node["launcher"]["environment"] = dict(environment)
    if PRELOAD_VARIABLE in environment:
        launch.members.append(node["path"])
