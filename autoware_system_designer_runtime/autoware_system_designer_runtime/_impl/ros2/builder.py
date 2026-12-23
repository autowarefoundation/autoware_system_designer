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

"""Translation from system_structure JSON to a populated CoordinatorBuilder.

Entry point is :func:`populate_builder`.
"""

from __future__ import annotations

import functools
import logging
import os
from collections import defaultdict
from pathlib import Path
from typing import Any, Mapping, Optional

from ...run_log import member_dir_name
from ...structure import is_launched
from ..core.config import ActorConfig
from ..core.coordinator import Coordinator, CoordinatorBuilder, _MemberEntry
from ..core.regular_actor import NodeSpec
from .common.namespace import node_fqn, unique_node_name
from .common.params import parameter_layers, params_dict, write_parameter_files
from .launchers.composable import ComposableSpec, ContainerLoader, composable_spec, container_component_spec
from .launchers.container import RosWorker, container_cmdline
from .launchers.launch_file import include_cmdline, is_global_parameter_loader
from .launchers.single_node import node_cmdline

logger = logging.getLogger(__name__)


# ---- system_structure traversal -----------------------------------------


def collect_nodes(entity: Mapping[str, Any], *, ecu: Optional[str] = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    _collect(entity, out, ecu)
    return out


def _collect(entity: Mapping[str, Any], out: list[dict[str, Any]], ecu: Optional[str]) -> None:
    if is_launched(entity):
        if ecu is None or entity.get("compute_unit") == ecu:
            out.append(
                {
                    "name": entity.get("name", ""),
                    "namespace": entity.get("namespace", "/"),
                    "path": entity.get("path", ""),
                    "launcher": entity["launcher"],
                    "parameters": entity.get("parameters", []),
                    "parameter_files": entity.get("parameter_files", []),
                }
            )
    for child in entity.get("children", []):
        _collect(child, out, ecu)


# ---- Global param file resolution ----------------------------------------


@functools.lru_cache(maxsize=None)
def _package_installed(package: str) -> bool:
    """Return True if *package* is installed in the ament index."""
    try:
        from ament_index_python.packages import get_package_share_directory

        get_package_share_directory(package)
        return True
    except Exception:  # noqa: BLE001
        return False


def _global_param_files(nodes: list[dict[str, Any]]) -> list[str]:
    """Find the vehicle_info YAML for each global_parameter_loader node.

    SetParameter from ros2 launch doesn't cross subprocess boundaries, so
    we pass the YAML via --params-file to every node instead.
    """
    files: list[str] = []
    for n in nodes:
        if not is_global_parameter_loader(n["launcher"]):
            continue
        if n["launcher"].get("launch_state") != "ros2_launch_file":
            continue
        vehicle_model = params_dict(n.get("parameters", [])).get("vehicle_model")
        if not vehicle_model:
            continue
        try:
            from ament_index_python.packages import get_package_share_directory

            pkg_share = get_package_share_directory(f"{vehicle_model}_description")
            yaml_path = Path(pkg_share) / "config" / "vehicle_info.param.yaml"
            if yaml_path.exists():
                logger.info("global vehicle_info params: %s (model=%s)", yaml_path, vehicle_model)
                files.append(str(yaml_path))
            else:
                logger.warning("vehicle_info.param.yaml not found at %s", yaml_path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("cannot resolve vehicle_info for model %r: %s", vehicle_model, exc)
    return files


def _member_environment(launcher: Mapping[str, Any]) -> Optional[dict[str, str]]:
    """Environment of a member whose launcher sets variables of its own; None inherits the runtime's."""
    own = launcher.get("environment")
    return {**os.environ, **own} if own else None


# ---- Top-level orchestration --------------------------------------------


def populate_builder(
    system_data: Mapping[str, Any],
    *,
    ecu: Optional[str] = None,
    config: Optional[ActorConfig] = None,
) -> tuple[CoordinatorBuilder, RosWorker]:
    """Translate *system_data* into a CoordinatorBuilder ready to ``build()``.

    Returns ``(builder, worker)``; caller must ``await worker.start()`` before
    ``coord.run()`` and ``await worker.stop()`` in the finally block.
    """
    nodes = collect_nodes(system_data, ecu=ecu)
    config = config or ActorConfig()
    builder = CoordinatorBuilder(default_config=config)
    worker = RosWorker(ecu)
    global_files = _global_param_files(nodes)

    # Each member owns one directory for its logs and parameter files.
    member_dirs: dict[str, str] = {}

    def member_dir(member: str) -> Path:
        dir_name = member_dir_name(member)
        other = member_dirs.setdefault(dir_name, member)
        if other != member:
            raise ValueError(f"members {other!r} and {member!r} share the directory {dir_name!r}")
        return config.output_dir / dir_name

    composables_by_target: dict[str, list[dict[str, Any]]] = defaultdict(list)
    container_entries: dict[str, _MemberEntry] = {}
    # Components each container loads before its members; those of uninstalled packages are left out.
    container_components: dict[str, list[ComposableSpec]] = {}

    for n in nodes:
        state = n["launcher"]["launch_state"]
        if state == "composable_node":
            target = n["launcher"].get("container_target", "")
            if target:
                composables_by_target[target].append(n)

    for n in nodes:
        state = n["launcher"]["launch_state"]
        name = n.get("name", "")

        if state == "single_node":
            if not name or not n["launcher"].get("executable"):
                continue
            member = unique_node_name(n)
            # Inline parameters are written as files beside the member's logs.
            files = write_parameter_files(parameter_layers(n, global_files), member_dir(member))
            spec = NodeSpec(name=member, cmd=node_cmdline(n, files), env=_member_environment(n["launcher"]))
            builder.add_node(spec)

        elif state == "node_container":
            if not name:
                continue
            member = unique_node_name(n)
            member_dir(member)
            spec = NodeSpec(name=member, cmd=container_cmdline(n), env=_member_environment(n["launcher"]))
            entry = builder.add_node(spec)
            target_fqn = node_fqn(name, n.get("namespace"))
            container_entries[target_fqn] = entry
            container_components[target_fqn] = [
                container_component_spec(c, target_fqn)
                for c in n["launcher"].get("container_components", [])
                if _package_installed(c["package"])
            ]

        elif state == "ros2_launch_file":
            is_global_loader = is_global_parameter_loader(n["launcher"])
            extra_files = [] if is_global_loader else global_files
            cmd = include_cmdline(n, global_files=extra_files)
            member = unique_node_name(n)
            member_dir(member)
            spec = NodeSpec(name=member, cmd=cmd, env=_member_environment(n["launcher"]))
            builder.add_node(spec)

        # composable_node: handled below by the container hook

    for target_fqn, members in composables_by_target.items():
        if target_fqn not in container_entries:
            logger.warning(
                "composable nodes target missing container %r; skipping %d members",
                target_fqn,
                len(members),
            )

    for target_fqn, entry in container_entries.items():
        load_specs = list(container_components[target_fqn])
        for m in composables_by_target.get(target_fqn, []):
            load_specs.append(composable_spec(m, extra_param_files=global_files))
        if not load_specs:
            continue

        async def _hook(coord: Coordinator, *, fqn=target_fqn, specs=load_specs, ce=entry) -> None:
            loader = ContainerLoader(
                fqn,
                specs,
                runs=ce.spec.runs,
                ros_worker=worker,
                config=ce.config,
                state_tx=coord.state_queue,
                shutdown=coord.shutdown_event,
            )
            coord.schedule_task(loader.run())

        builder.add_post_start_hook(_hook)

    return builder, worker
