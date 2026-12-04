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

"""Communication domain of a launch: derived from the compute units, applied to the environment."""

import pytest

from autoware_system_designer_runtime._impl.core.domain import (
    LaunchDomain,
    apply_domain_id,
    launch_domain,
    unit_domains,
)

VARIABLE = "DOMAIN_VARIABLE"


def _node(name, unit):
    return {"entity_type": "node", "name": name, "compute_unit": unit, "launcher": {"launch_state": "single_node"}}


def _structure(units, nodes):
    return {
        "metadata": {"compute_units": units},
        "data": {"entity_type": "system", "children": [{"entity_type": "module", "children": nodes}]},
    }


UNITS = [
    {"name": "main", "communication_domain": "main", "domain_id": 1},
    {"name": "main_mrm", "communication_domain": "mrm", "domain_id": 3},
    {"name": "perception", "communication_domain": "main", "domain_id": 1},
    {"name": "logging"},
    {"name": "tools", "communication_domain": "free"},
]


def test_unit_domains_skip_units_in_none_and_identifiers_that_are_no_integer():
    structure = _structure([*UNITS, {"name": "odd", "communication_domain": "odd", "domain_id": True}], [])
    assert unit_domains(structure) == {
        "main": LaunchDomain("main", 1),
        "main_mrm": LaunchDomain("mrm", 3),
        "perception": LaunchDomain("main", 1),
        "tools": LaunchDomain("free"),
        "odd": LaunchDomain("odd"),
    }
    assert unit_domains({}) == {}


def test_selected_unit_gives_its_domain():
    structure = _structure(UNITS, [_node("a", "main"), _node("b", "main_mrm")])
    assert launch_domain(structure, "main_mrm") == LaunchDomain("mrm", 3)
    assert launch_domain(structure, "logging") == LaunchDomain()


def test_units_launched_together_share_one_domain():
    structure = _structure(UNITS, [_node("a", "main"), _node("b", "perception")])
    assert launch_domain(structure, None) == LaunchDomain("main", 1)


@pytest.mark.parametrize("other", ["main_mrm", "logging", "tools"])
def test_units_of_different_domains_are_not_launched_together(other):
    structure = _structure(UNITS, [_node("a", "main"), _node("b", other)])
    with pytest.raises(RuntimeError) as excinfo:
        launch_domain(structure, None)
    assert "main=main" in str(excinfo.value) and "--compute-unit" in str(excinfo.value)


def test_a_design_without_domains_leaves_the_environment():
    structure = _structure([{"name": "main"}, {"name": "sub"}], [_node("a", "main"), _node("b", "sub")])
    assert launch_domain(structure, None) == LaunchDomain()
    environment = {VARIABLE: "7"}
    assert apply_domain_id(LaunchDomain(), environment, VARIABLE) is None
    assert apply_domain_id(LaunchDomain("free"), environment, VARIABLE) is None
    assert environment == {VARIABLE: "7"}


def test_apply_sets_the_variable_and_reports_a_replaced_value():
    environment = {VARIABLE: "7"}
    assert apply_domain_id(LaunchDomain("mrm", 3), environment, VARIABLE) == "7"
    assert environment[VARIABLE] == "3"
    assert apply_domain_id(LaunchDomain("mrm", 3), environment, VARIABLE) is None
    assert apply_domain_id(LaunchDomain("mrm", 3), {}, VARIABLE) is None
    unnamed = {}
    assert apply_domain_id(LaunchDomain("mrm", 3), unnamed, "") is None and unnamed == {}


def test_node_arguments_take_the_domain_identifier_of_the_launch_environment(monkeypatch):
    from autoware_system_designer_runtime._impl.ros2.launchers import single_node

    monkeypatch.setattr(single_node, "build_cmd", lambda launcher: ["bridge"])
    spec = {
        "name": "mrm_bridge",
        "namespace": "/",
        "launcher": {"args": "--from $(env ASD_TEST_DOMAIN_ID 0) /cfg/mrm_bridge.yaml", "ports": []},
    }
    monkeypatch.delenv("ASD_TEST_DOMAIN_ID", raising=False)
    assert single_node.node_cmdline(spec)[:4] == ["bridge", "--from", "0", "/cfg/mrm_bridge.yaml"]
    monkeypatch.setenv("ASD_TEST_DOMAIN_ID", "87")
    assert single_node.node_cmdline(spec)[:4] == ["bridge", "--from", "87", "/cfg/mrm_bridge.yaml"]
