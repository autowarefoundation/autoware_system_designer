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

import pytest

from autoware_system_designer_studio.pages import system_icon
from autoware_system_designer_studio.serve import sources

from .test_serve import UNITS, _install_tree, _Running


def _package(root, name, *targets, files=None):
    root.mkdir(parents=True)
    (root / "package.xml").write_text(f"<package><name>{name}</name></package>")
    calls = "".join(f"autoware_system_designer_build_deploy(${{PROJECT_NAME}} {t} STRICT=ON)\n" for t in targets)
    (root / "CMakeLists.txt").write_text(f"project({name})\n{calls}")
    for path, text in (files or {}).items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)


OWN_ICON = '<svg xmlns="http://www.w3.org/2000/svg"/>'


@pytest.fixture
def workspace(tmp_path):
    src = tmp_path / "src"
    _package(
        src / "launcher" / "samples",
        "sample_designs",
        "Sample.system",
        "perception.subsystem",
        files={
            "design/system/Sample.system.yaml": "format: 0.4.0\n",
            "design/system/Sample.icon.svg": OWN_ICON,
            "design/subsystem/perception.subsystem.yaml": "format: 0.4.0\n",
        },
    )
    _package(
        src / "core" / "demo",
        sources.DEMO_PACKAGE,
        "type_alpha.deployments",
        files={"deployment/type_alpha.deployments.yaml": "format: 0.4.0\nbase: TypeAlpha.system\n"},
    )
    _package(src / "core" / "plain", "plain_package")
    _package(src / "ignored" / "hidden", "hidden_designs", "Hidden.system")
    (src / "ignored" / "COLCON_IGNORE").write_text("")
    return tmp_path


def test_system_packages_lists_packages_exporting_systems_demo_first(workspace):
    packages = sources.system_packages(workspace)
    assert [(p["package"], [(s["name"], s["kind"], s["target"]) for s in p["systems"]]) for p in packages] == [
        (sources.DEMO_PACKAGE, [("TypeAlpha", "system", "type_alpha.deployments")]),
        (
            "sample_designs",
            [("Sample", "system", "Sample.system"), ("perception", "subsystem", "perception.subsystem")],
        ),
    ]


def test_system_icons_are_those_shown_once_exported(workspace):
    demo, samples = sources.system_packages(workspace)
    assert demo["systems"][0]["icon"] == system_icon.default_icon(f"{sources.DEMO_PACKAGE}:TypeAlpha", "TypeAlpha")
    assert samples["systems"][0]["icon"] == OWN_ICON


def test_system_sources_endpoint_answers_with_and_without_a_workspace(tmp_path, workspace):
    with_workspace = _Running(
        _install_tree(tmp_path / "with", compute_units=UNITS), workspace=workspace, heartbeat_s=60
    )
    try:
        status, body = with_workspace.json("GET", "/api/system_sources")
        assert status == 200
        assert [p["package"] for p in body["result"]["packages"]] == [sources.DEMO_PACKAGE, "sample_designs"]
    finally:
        with_workspace.close()
    without = _Running(_install_tree(tmp_path / "without", compute_units=UNITS), heartbeat_s=60)
    try:
        assert without.json("GET", "/api/system_sources")[1]["result"] == {"workspace": None, "packages": []}
    finally:
        without.close()
