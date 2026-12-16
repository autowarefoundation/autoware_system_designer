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

from autoware_system_designer.model.config import component_parameter_sets
from autoware_system_designer.schema.yaml_schema import get_semantic_checks, validate_against_schema


def _issues(entity_type, config):
    config = {"autoware_system_design_format": "0.5.0", **config}
    issues = validate_against_schema(config, entity_type=entity_type, format_version="0.5.0")
    for check in get_semantic_checks(entity_type):
        issues.extend(check(config))
    return [(issue.yaml_path, issue.message) for issue in issues]


def _system(**extra):
    return {"name": "A.system", "modes": [{"name": "Sim"}], "components": [], "connections": [], **extra}


def test_component_takes_parameter_sets():
    component = {"name": "a", "entity": "A.module", "parameter_sets": ["X.parameter_set", "Y.parameter_set"]}
    assert _issues("system", _system(components=[component])) == []
    assert component_parameter_sets(component) == ["X.parameter_set", "Y.parameter_set"]
    assert component_parameter_sets({"parameter_set": "X.parameter_set"}) == ["X.parameter_set"]


def test_component_takes_one_of_the_parameter_set_keys():
    component = {"name": "a", "entity": "A.module", "parameter_sets": [], "parameter_set": []}
    assert [path for path, _ in _issues("system", _system(components=[component]))] == ["/components/0"]
