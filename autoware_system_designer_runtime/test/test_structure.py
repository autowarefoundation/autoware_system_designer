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

import json

import pytest

from autoware_system_designer_runtime import structure
from autoware_system_designer_runtime.structure import (
    SCHEMA_VERSION,
    StructureVersionError,
    check_schema_version,
    launched_nodes,
    load_structure,
)

MAJOR = SCHEMA_VERSION.split(".")[0]


def _payload(version):
    nodes = [
        {"entity_type": "node", "path": "/a", "launched": True, "compute_unit": "main", "launcher": {}},
        {"entity_type": "node", "path": "/tool", "launched": False, "compute_unit": "main"},
        {"entity_type": "node", "path": "/b", "launched": True, "compute_unit": "sub", "launcher": {}},
    ]
    return {"schema_version": version, "metadata": {}, "data": {"entity_type": "system", "children": nodes}}


def test_structure_of_the_reader_version_loads(tmp_path):
    path = tmp_path / "Runtime.json"
    path.write_text(json.dumps(_payload(SCHEMA_VERSION)))
    assert load_structure(str(path)) == _payload(SCHEMA_VERSION)


@pytest.mark.parametrize("version", ["1.7", f"{int(MAJOR) + 1}.0", "x", None])
def test_another_major_version_is_refused_with_both_versions(version):
    with pytest.raises(StructureVersionError) as raised:
        check_schema_version(_payload(version), "Runtime.json")
    assert repr(version) in str(raised.value) and SCHEMA_VERSION in str(raised.value)


def test_payload_without_the_envelope_is_refused():
    with pytest.raises(StructureVersionError):
        check_schema_version({"entity_type": "system", "children": []})


def test_newer_minor_version_warns(monkeypatch):
    warnings = []
    monkeypatch.setattr(structure.logger, "warning", lambda message, *args: warnings.append(message % args))
    check_schema_version(_payload(f"{MAJOR}.99"), "Runtime.json")
    assert len(warnings) == 1 and "newer" in warnings[0]


def test_launched_nodes_are_those_flagged_of_the_unit():
    data = _payload(SCHEMA_VERSION)["data"]
    assert [node["path"] for node in launched_nodes(data)] == ["/a", "/b"]
    assert [node["path"] for node in launched_nodes(data, "sub")] == ["/b"]
