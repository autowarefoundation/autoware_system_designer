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

from autoware_system_designer.linter import lint_files
from autoware_system_designer.schema import format_version
from autoware_system_designer.schema.format_version import check_format_version, parse_format_version


@pytest.fixture
def supported_0_4_1(monkeypatch):
    monkeypatch.setattr(format_version, "_SUPPORTED", parse_format_version("0.4.1"))


@pytest.mark.parametrize(
    "declared, compatible, newer",
    [
        ("0.3.0", True, False),
        ("0.4.0", True, False),
        ("0.4.1", True, False),
        ("0.4.2", True, True),
        ("0.5.0", True, True),
        ("1.0.0", False, False),
        ("v0.4.1", True, False),
        ("V0.4.2", True, True),
        (" 0.4.1 ", True, False),
    ],
)
def test_newer_minor_or_patch_is_flagged(supported_0_4_1, declared, compatible, newer):
    result = check_format_version(declared)

    assert (result.compatible, result.newer) == (compatible, newer)


def _node(tmp_path, version, extra=""):
    path = tmp_path / "Probe.node.yaml"
    path.write_text(
        f"autoware_system_design_format: {version}\n"
        "name: Probe.node\n"
        "package:\n  name: probe_pkg\n  provider: dummy\n"
        "launch:\n  executable: probe_node\n"
        "subscribers: []\npublishers: []\nparam_files: []\nparam_values: []\nprocesses: []\n" + extra
    )
    return path


def test_schema_errors_of_a_newer_file_carry_the_upgrade_hint(tmp_path, supported_0_4_1):
    (result,) = lint_files([_node(tmp_path, "0.4.2", "unknown_field: 1\n")])

    messages = [error["message"] for error in result.errors]
    assert messages and all("upgrade autoware_system_designer" in message for message in messages)
    assert any("newer than the supported" in warning["message"] for warning in result.warnings)


def test_schema_errors_of_a_supported_file_carry_no_upgrade_hint(tmp_path, supported_0_4_1):
    (result,) = lint_files([_node(tmp_path, "0.4.1", "unknown_field: 1\n")])

    messages = [error["message"] for error in result.errors]
    assert messages and not any("upgrade autoware_system_designer" in message for message in messages)


def test_schema_of_a_v_prefixed_version_is_the_canonical_one(tmp_path, supported_0_4_1):
    (result,) = lint_files([_node(tmp_path, "v0.4.1")])

    assert result.errors == []
