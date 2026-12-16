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

"""Names and values the runtime hands to ROS must survive rcl and stay unique."""

import pytest
import yaml

from autoware_system_designer_runtime._impl.core.config import ActorConfig
from autoware_system_designer_runtime._impl.ros2.builder import populate_builder
from autoware_system_designer_runtime._impl.ros2.common.params import write_parameter_files
from autoware_system_designer_runtime._impl.ros2.launchers.composable import container_component_spec

_GLOG = {"package": "autoware_glog_component", "plugin": "autoware::glog_component::GlogComponent"}


def test_container_component_loads_in_the_container_namespace():
    spec = container_component_spec({**_GLOG, "name": "glog_component_control_container"}, "/control/control_container")

    assert spec.namespace == "/control"
    assert spec.node_name == "glog_component_control_container"
    assert spec.name == "/control/glog_component_control_container"
    assert spec.target_container_fqn == "/control/control_container"


def test_container_component_of_a_root_namespace_container():
    spec = container_component_spec({**_GLOG, "name": "glog_component_solo_container"}, "/solo_container")

    assert spec.namespace == "/"
    assert spec.name == "/glog_component_solo_container"


def _written(values, directory):
    files = write_parameter_files([values], directory)
    return [yaml.safe_load(open(f))["/**"]["ros__parameters"] for f in files]


def test_empty_list_param_is_omitted_so_the_node_default_applies(tmp_path):
    assert _written({"launch.perception": [], "launch.planning": ()}, tmp_path) == []


def test_populated_list_param_is_rendered(tmp_path):
    assert _written({"launch.map": ["a", "b"], "launch.sensing": ("c",)}, tmp_path) == [
        {"launch.map": ["a", "b"], "launch.sensing": ["c"]}
    ]


def _single_node(path, value):
    return {
        "entity_type": "node",
        "launched": True,
        "name": "gate",
        "path": path,
        "launcher": {"launch_state": "single_node", "package": "pkg", "executable": "gate"},
        "parameters": [{"name": "rate", "value": value}],
    }


def test_members_sharing_a_directory_are_rejected(tmp_path):
    system = {"children": [_single_node("a/b_c", 1.0), _single_node("a_b/c", 2.0)]}
    with pytest.raises(ValueError, match="share the directory"):
        populate_builder(system, config=ActorConfig(output_dir=tmp_path))
