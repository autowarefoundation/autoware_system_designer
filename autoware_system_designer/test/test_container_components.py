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

import xml.etree.ElementTree as ET

import pytest
from pipeline_harness import run_pipeline, stage_case

from autoware_system_designer.builder.config import launch_manager


def _run(tmp_path):
    workspace = stage_case("design_only", tmp_path)
    return run_pipeline(
        workspace, "app_pkg/Tool.system.yaml", tmp_path, strict=True, workspace_yaml=str(workspace / "workspace.yaml")
    )


def _container(run):
    (container,) = [c for c in run.structure("default")["data"]["children"] if c["name"] == "all_nodes"]
    (launch,) = run.launcher_dir("default").rglob("all_nodes/*.launch.xml")
    return container, ET.parse(launch).getroot().find(".//node_container")


@pytest.fixture
def components_file(tmp_path, monkeypatch):
    path = tmp_path / "container_components.yaml"
    monkeypatch.setattr(launch_manager, "CONTAINER_COMPONENTS_FILE", path)
    launch_manager.container_components.cache_clear()
    yield path
    launch_manager.container_components.cache_clear()


def test_container_loads_the_configured_components_named_after_it(tmp_path):
    container, xml = _container(_run(tmp_path))

    assert container["launcher"]["container_components"] == [
        {
            "package": "autoware_glog_component",
            "plugin": "autoware::glog_component::GlogComponent",
            "name": "glog_component_all_nodes",
        }
    ]
    assert [(c.get("pkg"), c.get("name")) for c in xml.findall("composable_node")] == [
        ("autoware_glog_component", "glog_component_all_nodes")
    ]


def test_container_loads_nothing_without_configured_components(tmp_path, components_file):
    components_file.write_text("[]\n")

    container, xml = _container(_run(tmp_path / "run"))

    assert container["launcher"]["container_components"] == []
    assert xml.findall("composable_node") == []


def test_container_component_entries_need_package_plugin_and_name(components_file):
    components_file.write_text("- package: pkg\n  name: comp\n")

    with pytest.raises(Exception, match="needs 'package', 'plugin' and 'name'"):
        launch_manager.container_components()


def test_container_rejects_a_node_without_a_plugin(tmp_path):
    workspace = stage_case("module_pipeline", tmp_path)
    for design in workspace.rglob("*.node.yaml"):
        text = design.read_text()
        design.write_text("\n".join(line for line in text.splitlines() if not line.startswith("  plugin:")) + "\n")

    with pytest.raises(Exception, match="nodes without a component plugin.*perception/pipeline"):
        run_pipeline(workspace, "pipeline_pkg/Chain.system.yaml", tmp_path)
