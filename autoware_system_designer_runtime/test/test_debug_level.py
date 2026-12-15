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

import copy

import pytest
import yaml

from autoware_system_designer_runtime.debug_level import apply_debug_level, launch_debug_levels


def _node(path, launcher=None, **fields):
    node = {"entity_type": "node", "path": path, "name": path.rsplit("/", 1)[-1], **fields}
    node["launched"] = launcher is not None
    if launcher is not None:
        node["launcher"] = launcher
    return node


STRUCTURE = {
    "metadata": {
        "debug_level": "full",
        "domain_bridges": [
            {
                "name": "sub_bridge",
                "node": "/sub_bridge",
                "config_file": "sub_bridge.yaml",
                "topics": [
                    {"topic": "/planner/markers", "message_type": "m", "from": "main", "to": "sub", "debug": True},
                    {"topic": "/planner/trajectory", "message_type": "m", "from": "main", "to": "sub"},
                ],
                "services": [],
            }
        ],
    },
    "data": {
        "entity_type": "system",
        "children": [
            _node(
                "/planner",
                {"launch_state": "single_node"},
                parameters=[
                    {
                        "name": "publish_markers",
                        "value": True,
                        "type": "bool",
                        "parameter_type": "DEFAULT",
                        "debug_switch": {"off": False, "local": False, "full": True},
                    }
                ],
            ),
            _node("/viz", {"launch_state": "composable_node", "container_target": "/viz_container"}, debug=True),
            _node("/viz_container", {"launch_state": "node_container"}),
            _node("/sub_bridge", {"launch_state": "single_node", "args": "unused"}),
        ],
    },
}


@pytest.fixture
def export(tmp_path):
    """A structure beside the bridge config of its mode, as an export lays them out."""
    (tmp_path / "system_structure").mkdir()
    json_path = tmp_path / "system_structure" / "Runtime.json"
    json_path.write_text("{}")
    bridge_dir = tmp_path / "domain_bridge" / "Runtime"
    bridge_dir.mkdir(parents=True)
    (bridge_dir / "sub_bridge.yaml").write_text(
        yaml.safe_dump(
            {
                "name": "sub_bridge",
                "from_domain": 1,
                "to_domain": 2,
                "topics": {"/planner/markers": {"type": "m"}, "/planner/trajectory": {"type": "m"}},
            }
        )
    )
    return json_path


def _nodes(data):
    return {node["path"]: node for node in data["data"]["children"]}


def test_the_built_level_launches_unchanged(export, tmp_path):
    data = copy.deepcopy(STRUCTURE)
    apply_debug_level(data, "full", str(export), tmp_path / "run")
    assert data == STRUCTURE


def test_local_keeps_debug_topics_off_the_bridges(export, tmp_path):
    data = copy.deepcopy(STRUCTURE)
    apply_debug_level(data, "local", str(export), tmp_path / "run")
    nodes = _nodes(data)

    assert nodes["/planner"]["parameters"][0]["value"] is False
    assert "launcher" in nodes["/viz"] and "launcher" in nodes["/viz_container"]
    config_path = nodes["/sub_bridge"]["launcher"]["args"]
    assert config_path == str(tmp_path / "run" / "domain_bridge" / "sub_bridge.yaml")
    with open(config_path) as f:
        assert list(yaml.safe_load(f)["topics"]) == ["/planner/trajectory"]
    assert [t["topic"] for t in data["metadata"]["domain_bridges"][0]["topics"]] == ["/planner/trajectory"]
    assert data["metadata"]["debug_level"] == "local"


def test_off_launches_no_debug_node_nor_a_container_of_debug_nodes_only(export, tmp_path):
    data = copy.deepcopy(STRUCTURE)
    apply_debug_level(data, "off", str(export), tmp_path / "run")
    nodes = _nodes(data)

    assert "launcher" not in nodes["/viz"] and "launcher" not in nodes["/viz_container"]
    assert nodes["/viz"]["launched"] is False and nodes["/planner"]["launched"] is True
    assert "launcher" in nodes["/planner"] and nodes["/planner"]["parameters"][0]["value"] is False


def test_a_launch_cannot_raise_the_built_level(export, tmp_path):
    data = copy.deepcopy(STRUCTURE)
    data["metadata"]["debug_level"] = "local"
    assert launch_debug_levels(data) == ["off", "local"]
    with pytest.raises(ValueError, match="above 'local'"):
        apply_debug_level(data, "full", str(export), tmp_path / "run")
