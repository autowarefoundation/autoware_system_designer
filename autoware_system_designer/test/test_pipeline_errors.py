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

"""End-to-end error-path tests over broken fixture designs."""

import pytest
from pipeline_harness import run_pipeline, stage_case

from autoware_system_designer.common.exceptions import SystemDesignerError


def test_missing_entity_fails_with_entity_name(tmp_path):
    workspace = stage_case("errors_missing_entity", tmp_path)
    with pytest.raises(SystemDesignerError) as excinfo:
        run_pipeline(workspace, "broken_pkg/Broken.system.yaml", tmp_path)
    assert "Ghost" in str(excinfo.value)


def test_circular_module_fails(tmp_path):
    workspace = stage_case("errors_circular", tmp_path)
    with pytest.raises(SystemDesignerError) as excinfo:
        run_pipeline(workspace, "loop_pkg/Loopy.system.yaml", tmp_path)
    message = str(excinfo.value).lower()
    assert "circular" in message or "too deep" in message


def test_duplicate_entity_strict_fails(tmp_path):
    workspace = stage_case("errors_duplicate", tmp_path)
    with pytest.raises(SystemDesignerError) as excinfo:
        run_pipeline(workspace, "pkg_c/Foreign.system.yaml", tmp_path, strict=True)
    assert "duplicated" in str(excinfo.value).lower()
    assert "Echo" in str(excinfo.value)


def test_duplicate_entity_non_strict_builds(tmp_path):
    workspace = stage_case("errors_duplicate", tmp_path)
    run = run_pipeline(workspace, "pkg_c/Foreign.system.yaml", tmp_path, strict=False)
    assert (run.exports_dir / "system_structure" / "default.json").is_file()


def test_duplicate_entity_declared_by_the_deployment_package_builds_strict(tmp_path):
    workspace = stage_case("errors_duplicate", tmp_path)
    run = run_pipeline(workspace, "pkg_a/Dup.system.yaml", tmp_path, strict=True)
    assert (run.exports_dir / "system_structure" / "default.json").is_file()


def test_unresolved_rate_fails(tmp_path):
    """A trigger rate that does not resolve to a number is rejected with its field named."""
    workspace = stage_case("errors_bad_rate", tmp_path)
    with pytest.raises(SystemDesignerError) as excinfo:
        run_pipeline(workspace, "rate_pkg/Rate.system.yaml", tmp_path)
    message = str(excinfo.value)
    assert "periodic" in message
    assert "${parameter missing_rate}" in message
    assert "Ticker.node.yaml" in message


def test_unknown_queue_fails(tmp_path):
    """A `from_queue` naming a queue no process of the node fills is rejected with the queue named."""
    workspace = stage_case("errors_unknown_queue", tmp_path)
    with pytest.raises(SystemDesignerError) as excinfo:
        run_pipeline(workspace, "queue_pkg/Unknown.system.yaml", tmp_path)
    message = str(excinfo.value)
    assert "Queue not found: twist" in message
    assert "Corrector.node.yaml" in message


def test_undeclared_compute_unit_fails(tmp_path):
    """A component bound to a unit outside the declaration is rejected with both names."""
    workspace = stage_case("errors_unknown_compute_unit", tmp_path)
    with pytest.raises(SystemDesignerError) as excinfo:
        run_pipeline(workspace, "unit_pkg/Unknown.system.yaml", tmp_path)
    message = str(excinfo.value)
    assert "ghost_ecu" in message
    assert "main_ecu" in message
    assert "Unknown.system.yaml" in message


def test_variant_component_on_undeclared_compute_unit_fails(tmp_path):
    """The binding rule applies to the resolved system, so a variant override cannot bypass it."""
    workspace = stage_case("errors_variant_compute_unit", tmp_path)
    with pytest.raises(SystemDesignerError) as excinfo:
        run_pipeline(workspace, "variant_pkg/Variant.system.yaml", tmp_path)
    message = str(excinfo.value)
    assert "listener" in message
    assert "ghost_ecu" in message


def test_bad_major_version_fails(tmp_path):
    workspace = stage_case("errors_bad_major", tmp_path)
    with pytest.raises(SystemDesignerError) as excinfo:
        run_pipeline(workspace, "major_pkg/Major.system.yaml", tmp_path)
    assert "format version" in str(excinfo.value).lower()


def test_newer_version_hint_surfaces_on_failure(tmp_path, capfd):
    workspace = stage_case("errors_minor_hint", tmp_path)
    with pytest.raises(SystemDesignerError):
        run_pipeline(workspace, "hint_pkg/Hint.system.yaml", tmp_path)
    stderr = capfd.readouterr().err
    assert "newer format version" in stderr, "expected the newer-version hint on stderr"


def test_error_reported_once_with_context_frames(tmp_path):
    """The leaf message appears exactly once; enclosing layers add frames, not re-wraps."""
    from autoware_system_designer.common.exceptions import render_error

    workspace = stage_case("errors_circular", tmp_path)
    with pytest.raises(SystemDesignerError) as excinfo:
        run_pipeline(workspace, "loop_pkg/Loopy.system.yaml", tmp_path)
    exc = excinfo.value

    leaf = "avoid circular reference"
    assert str(exc).count(leaf) == 1
    rendered = render_error(exc)
    assert rendered.count(leaf) == 1
    assert rendered.count("while:") == 1
    # system -> component -> module -> child recursion leaves at least four frames
    assert len(exc.context) >= 4


def test_newer_version_hint_attached_as_data(tmp_path):
    workspace = stage_case("errors_minor_hint", tmp_path)
    with pytest.raises(SystemDesignerError) as excinfo:
        run_pipeline(workspace, "hint_pkg/Hint.system.yaml", tmp_path)
    hints = "\n".join(excinfo.value.hints)
    assert "newer format version" in hints
