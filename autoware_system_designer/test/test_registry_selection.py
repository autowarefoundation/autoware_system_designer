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

from pathlib import Path

import pytest
from conftest import write_node, write_system

from autoware_system_designer.common.exceptions import NodeConfigurationError
from autoware_system_designer.common.path_utils import canonical_path
from autoware_system_designer.deploy import DeploymentBuilder
from autoware_system_designer.parser.deployment_parser import normalize_system_name
from autoware_system_designer.registry.config_registry import ConfigRegistry, _package_distance


def _registry(workspace, anchor_dir=None):
    return ConfigRegistry(
        workspace["file_paths"],
        file_package_map=workspace["file_package_map"],
        anchor_dir=anchor_dir,
    )


def test_anchor_proximity_selects_the_near_candidate(duplicate_workspace):
    registry = _registry(duplicate_workspace, anchor_dir=str(duplicate_workspace["pkg_b"]))
    node = registry.get_node("Demo")
    assert str(node.file_path) == str(duplicate_workspace["files"]["node_b"])


def test_preferred_package_beats_proximity(duplicate_workspace):
    registry = _registry(duplicate_workspace, anchor_dir=str(duplicate_workspace["pkg_b"]))
    registry.deployment_package_name = "pkg_a"
    node = registry.get_node("Demo")
    assert str(node.file_path) == str(duplicate_workspace["files"]["node_a"])


def test_symlinked_anchor_ranks_against_real_candidate_paths(duplicate_workspace):
    link = duplicate_workspace["root"] / "ws_link"
    link.symlink_to(duplicate_workspace["root"])
    registry = _registry(duplicate_workspace, anchor_dir=str(link / "pkg_b"))
    node = registry.get_node("Demo")
    assert str(node.file_path) == str(duplicate_workspace["files"]["node_b"])


def _make_package(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "package.xml").write_text("<package><name>x</name></package>")
    return root


def test_package_distance_ignores_intra_package_layout(tmp_path):
    pkg = _make_package(tmp_path / "src" / "launcher" / "pkg")
    anchor = pkg / "design" / "system"
    shallow = pkg / "design" / "a.node.yaml"
    deep = pkg / "design" / "system" / "deep" / "er" / "b.node.yaml"
    for path in (anchor, deep.parent):
        path.mkdir(parents=True, exist_ok=True)
    shallow.touch()
    deep.touch()
    assert _package_distance(anchor, shallow) == 0
    assert _package_distance(anchor, deep) == 0


def test_package_distance_follows_repository_layout(tmp_path):
    anchor_pkg = _make_package(tmp_path / "src" / "launcher" / "autoware_launch" / "designs")
    sibling = _make_package(tmp_path / "src" / "launcher" / "autoware_launch" / "other") / "design" / "x.node.yaml"
    far = _make_package(tmp_path / "src" / "universe" / "autoware_universe" / "perception" / "pkg") / "x.node.yaml"
    sibling.parent.mkdir(parents=True)
    sibling.touch()
    far.touch()
    anchor = anchor_pkg / "design" / "system"
    anchor.mkdir(parents=True)
    assert _package_distance(anchor, sibling) == 2
    assert _package_distance(anchor, far) == 7
    assert _package_distance(anchor, sibling) < _package_distance(anchor, far)


def test_iter_used_configs_yields_only_resolved_selections(duplicate_workspace):
    registry = _registry(duplicate_workspace, anchor_dir=str(duplicate_workspace["pkg_b"]))
    assert list(registry.iter_used_configs()) == []
    node_group = registry.entities["Demo.node"]
    node_group.choose(registry.selection_policy)
    assert list(registry.iter_used_configs()) == []
    registry.get_node("Demo")
    used = list(registry.iter_used_configs())
    assert [str(config.file_path) for config in used] == [str(duplicate_workspace["files"]["node_b"])]
    assert not registry.system_group("Tiny").used


def test_system_group_accepts_short_and_full_names(duplicate_workspace):
    registry = _registry(duplicate_workspace)
    assert registry.system_group("Tiny") is registry.system_group("Tiny.system")
    assert registry.system_group("Missing") is None


def test_finalize_selection_policy_pins_anchor_and_package_for_bare_names(duplicate_workspace):
    registry = _registry(duplicate_workspace)
    assert registry.anchor_dir is None
    DeploymentBuilder._finalize_selection_policy("Tiny.system", registry, duplicate_workspace["file_package_map"])
    assert registry.anchor_dir == str(Path(str(duplicate_workspace["files"]["system_a"])).parent)
    assert registry.deployment_package_name == "pkg_a"
    node = registry.get_node("Demo")
    assert str(node.file_path) == str(duplicate_workspace["files"]["node_a"])


def test_finalize_selection_policy_leaves_unknown_targets_untouched(duplicate_workspace):
    registry = _registry(duplicate_workspace)
    DeploymentBuilder._finalize_selection_policy("Missing.system", registry, duplicate_workspace["file_package_map"])
    assert registry.anchor_dir is None
    assert registry.deployment_package_name is None


def test_finalize_selection_policy_prefers_the_deployment_package_system(duplicate_workspace):
    system_b = write_system(duplicate_workspace["pkg_b"], "Tiny", "Demo")
    file_package_map = {**duplicate_workspace["file_package_map"], str(system_b): "pkg_b"}
    registry = ConfigRegistry(
        duplicate_workspace["file_paths"] + [str(system_b)],
        file_package_map=file_package_map,
    )
    registry.deployment_package_name = "pkg_b"
    DeploymentBuilder._finalize_selection_policy("Tiny.system", registry, file_package_map)
    assert registry.anchor_dir == str(Path(canonical_path(str(system_b))).parent)
    assert str(registry.get_system("Tiny").file_path) == str(system_b)


def test_package_qualified_reference_overrides_ranking(duplicate_workspace):
    registry = _registry(duplicate_workspace, anchor_dir=str(duplicate_workspace["pkg_b"]))
    assert str(registry.get_node("pkg_a/Demo").file_path) == str(duplicate_workspace["files"]["node_a"])
    assert str(registry.get_node("pkg_a/Demo.node").file_path) == str(duplicate_workspace["files"]["node_a"])
    assert str(registry.get_node("Demo").file_path) == str(duplicate_workspace["files"]["node_b"])
    used = sorted(str(config.file_path) for config in registry.iter_used_configs())
    assert used == sorted(str(duplicate_workspace["files"][key]) for key in ("node_a", "node_b"))


def test_package_qualified_reference_is_not_a_used_duplicate(duplicate_workspace):
    registry = _registry(duplicate_workspace)
    registry.get_node("pkg_a/Demo.node")
    assert registry.used_duplicates() == []
    registry.get_node("Demo.node")
    assert [group.full_name for group in registry.used_duplicates()] == ["Demo.node"]


def test_name_declared_by_the_deployment_package_is_not_a_used_duplicate(duplicate_workspace, caplog):
    registry = _registry(duplicate_workspace, anchor_dir=str(duplicate_workspace["pkg_b"]))
    registry.deployment_package_name = "pkg_a"
    with caplog.at_level("WARNING"):
        node = registry.get_node("Demo")
    assert str(node.file_path) == str(duplicate_workspace["files"]["node_a"])
    assert registry.used_duplicates() == []
    assert "Duplicate entity" not in caplog.text


def test_name_declared_twice_by_the_deployment_package_stays_a_used_duplicate(duplicate_workspace):
    extra = write_node(duplicate_workspace["pkg_a"] / "extra", "Demo", "pkg_a")
    registry = ConfigRegistry(
        [*duplicate_workspace["file_paths"], str(extra)],
        file_package_map={**duplicate_workspace["file_package_map"], str(extra): "pkg_a"},
    )
    registry.deployment_package_name = "pkg_a"
    registry.get_node("Demo")
    assert [group.full_name for group in registry.used_duplicates()] == ["Demo.node"]


def test_name_the_deployment_package_does_not_declare_stays_a_used_duplicate(duplicate_workspace):
    registry = _registry(duplicate_workspace, anchor_dir=str(duplicate_workspace["pkg_b"]))
    registry.deployment_package_name = "pkg_c"
    registry.get_node("Demo")
    assert [group.full_name for group in registry.used_duplicates()] == ["Demo.node"]


def test_bare_reference_from_a_declaring_package_names_its_own_definition(duplicate_workspace, caplog):
    registry = _registry(duplicate_workspace, anchor_dir=str(duplicate_workspace["pkg_b"]))
    with caplog.at_level("WARNING"):
        node = registry.get_node("Demo", "pkg_a")
    assert str(node.file_path) == str(duplicate_workspace["files"]["node_a"])
    assert registry.used_duplicates() == []
    assert "Duplicate entity" not in caplog.text


def test_deployment_package_definition_beats_the_referring_package(duplicate_workspace):
    registry = _registry(duplicate_workspace)
    registry.deployment_package_name = "pkg_b"
    node = registry.get_node("Demo", "pkg_a")
    assert str(node.file_path) == str(duplicate_workspace["files"]["node_b"])


def test_bare_reference_from_an_undeclaring_package_stays_a_used_duplicate(duplicate_workspace):
    registry = _registry(duplicate_workspace, anchor_dir=str(duplicate_workspace["pkg_b"]))
    node = registry.get_node("Demo", "pkg_c")
    assert str(node.file_path) == str(duplicate_workspace["files"]["node_b"])
    assert [group.full_name for group in registry.used_duplicates()] == ["Demo.node"]


def test_package_qualified_reference_to_undeclaring_package_fails(duplicate_workspace):
    registry = _registry(duplicate_workspace)
    with pytest.raises(NodeConfigurationError, match="pkg_a"):
        registry.get_node("pkg_c/Demo.node")


def test_finalize_selection_policy_follows_a_package_qualified_target(duplicate_workspace):
    system_b = write_system(duplicate_workspace["pkg_b"], "Tiny", "Demo")
    file_package_map = {**duplicate_workspace["file_package_map"], str(system_b): "pkg_b"}
    registry = ConfigRegistry(duplicate_workspace["file_paths"] + [str(system_b)], file_package_map=file_package_map)
    DeploymentBuilder._finalize_selection_policy("pkg_b/Tiny.system", registry, file_package_map)
    assert registry.deployment_package_name == "pkg_b"
    assert str(registry.get_system("pkg_b/Tiny").file_path) == str(system_b)


def test_normalize_system_name_keeps_the_package_qualifier():
    assert normalize_system_name("pkg_b/Tiny.system") == "pkg_b/Tiny"
    assert normalize_system_name("Tiny.system") == "Tiny"
    assert normalize_system_name("/abs/design/Tiny.system.yaml") == "Tiny"
    assert normalize_system_name("design/Tiny.system.yaml") == "Tiny"
