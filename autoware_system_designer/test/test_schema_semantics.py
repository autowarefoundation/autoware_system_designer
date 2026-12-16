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

from autoware_system_designer.model.config import Component, component_parameter_sets
from autoware_system_designer.schema.yaml_schema import get_semantic_checks, validate_against_schema


def _issues(entity_type, config):
    config = {"autoware_system_design_format": "0.5.0", **config}
    issues = validate_against_schema(config, entity_type=entity_type, format_version="0.5.0")
    for check in get_semantic_checks(entity_type):
        issues.extend(check(config))
    return [(issue.yaml_path, issue.message) for issue in issues]


def _system(**extra):
    return {"name": "A.system", "modes": [{"name": "Sim"}], "components": [], "connections": [], **extra}


def _node(**launch):
    return {
        "name": "A.node",
        "package": {"name": "a_pkg", "provider": "dummy"},
        "launch": {"executable": "a_node", **launch},
        "subscribers": [],
        "publishers": [],
        "param_files": [],
        "param_values": [],
        "processes": [],
    }


def test_component_takes_parameter_sets():
    component = {"name": "a", "entity": "A.module", "parameter_sets": ["X.parameter_set", "Y.parameter_set"]}
    assert _issues("system", _system(components=[component])) == []
    assert component_parameter_sets(component) == ["X.parameter_set", "Y.parameter_set"]
    assert component_parameter_sets({"parameter_set": "X.parameter_set"}) == ["X.parameter_set"]


def test_parameter_sets_wins_over_its_older_name(capfd):
    component = {"name": "a", "entity": "A.module", "parameter_sets": [], "parameter_set": ["X.parameter_set"]}
    assert _issues("system", _system(components=[component])) == []
    assert Component.from_dict(component).parameter_sets == []
    assert "Component 'a' gives 'parameter_sets' and its older name 'parameter_set'" in capfd.readouterr().err


def _process(*conditions):
    node = _node()
    node["processes"] = [{"name": "run", "trigger_conditions": list(conditions), "outcomes": [{"terminal": None}]}]
    return node


@pytest.mark.parametrize(
    "conditions",
    [
        [],
        [{"on_input": "a"}, {"periodic": 10.0}],
        [{"periodic": "${parameter rate}", "warn_rate": 5, "error_rate": 1.0, "timeout": 1.0}],
        [{"once": None}],
        [{"or": [{"and": [{"on_trigger": "p"}, {"once": "a"}]}, {"periodic": 10}]}],
        [{"on_timer": True}],
    ],
)
def test_trigger_conditions_take_the_declared_shapes(conditions):
    assert _issues("node", _process(*conditions)) == []


@pytest.mark.parametrize(
    "condition",
    [
        "on_input",
        {},
        {"on_input": ["a"]},
        {"on_trigger": 1},
        {"periodic": True},
        {"periodic": 10.0, "timeout": [1.0]},
        {"and": []},
        {"or": {"on_input": "a"}},
        {"and": [{"on_input": None}]},
    ],
)
def test_trigger_condition_of_another_shape_is_reported(condition):
    paths = [path for path, _ in _issues("node", _process(condition))]
    assert paths and all(path.startswith("/processes/0/trigger_conditions/0") for path in paths)
