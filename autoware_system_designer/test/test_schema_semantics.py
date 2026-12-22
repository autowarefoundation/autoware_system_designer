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


def test_section_of_a_declared_mode_is_a_root_key():
    assert _issues("system", _system(Sim={"override": {"components": []}})) == []


@pytest.mark.parametrize("key", ["Other", "componets"])
def test_root_key_outside_the_fields_and_the_declared_modes_is_reported(key):
    issues = _issues("system", _system(**{key: {"override": {}}}))
    assert [path for path, _ in issues] == [f"/{key}"]
    assert "no declared mode" in issues[0][1]


def test_variant_takes_no_mode_section_at_its_root():
    issues = _issues("system", {"name": "B.system", "base": "A.system", "Sim": {"override": {}}})
    assert [path for path, _ in issues] == ["/Sim"]


@pytest.mark.parametrize("field", ["subscribers", "publishers", "servers", "clients", "debug"])
def test_node_variant_sets_its_ports_under_override(field):
    issues = _issues("node", {"name": "B.node", "base": "A.node", field: True if field == "debug" else []})
    assert [path for path, _ in issues] == [f"/{field}"]


@pytest.mark.parametrize("section", ["", "override", "remove"])
def test_node_variant_sets_no_package(section):
    package = {"package": {"name": "other_pkg", "provider": "dummy"}}
    issues = _issues("node", {"name": "B.node", "base": "A.node", **({section: package} if section else package)})
    assert [path for path, _ in issues] == [f"/{section}/package" if section else "/package"]
    assert "package of its base" in issues[0][1]


def test_component_takes_parameter_sets():
    component = {"name": "a", "entity": "A.module", "parameter_sets": ["X.parameter_set", "Y.parameter_set"]}
    assert _issues("system", _system(components=[component])) == []
    assert component_parameter_sets(component) == ["X.parameter_set", "Y.parameter_set"]
    assert component_parameter_sets({"parameter_set": "X.parameter_set"}) == ["X.parameter_set"]


def test_parameter_sets_wins_over_parameter_set(capfd):
    component = {"name": "a", "entity": "A.module", "parameter_sets": [], "parameter_set": ["X.parameter_set"]}
    assert _issues("system", _system(components=[component])) == []
    assert Component.from_dict(component).parameter_sets == []
    assert "Component 'a' gives both 'parameter_sets' and 'parameter_set'" in capfd.readouterr().err


def test_launch_takes_the_declared_keys():
    assert _issues("node", _node(plugin="a::A", node_output="log", args="--x", ros2_launch_file="a.launch.xml")) == []


@pytest.mark.parametrize(
    "extra", [{"type": "composable_node"}, {"container_name": "c"}, {"launch_state": "single_node"}]
)
def test_launch_rejects_other_keys_and_states(extra):
    assert [path.split("/")[1] for path, _ in _issues("node", _node(**extra))] == ["launch"]


@pytest.mark.parametrize(
    "ports, path",
    [
        ({"subscribers": [{"name": "x", "message_type": "a/msg/A"}] * 2}, "/subscribers/1/name"),
        (
            {
                "subscribers": [{"name": "x", "message_type": "a/msg/A"}],
                "clients": [{"name": "x", "message_type": "a/srv/A"}],
            },
            "/clients/0/name",
        ),
        (
            {
                "publishers": [{"name": "x", "message_type": "a/msg/A"}],
                "servers": [{"name": "x", "message_type": "a/srv/A"}],
            },
            "/servers/0/name",
        ),
    ],
)
def test_port_name_is_unique_on_its_side(ports, path):
    assert [issue_path for issue_path, _ in _issues("node", {**_node(), **ports})] == [path]


def test_port_name_is_shared_across_the_sides():
    ports = {
        "subscribers": [{"name": "x", "message_type": "a/msg/A"}],
        "publishers": [{"name": "x", "message_type": "a/msg/A"}],
        "servers": [{"name": "y", "message_type": "a/srv/A"}],
        "clients": [{"name": "y", "message_type": "a/srv/A"}],
    }
    assert _issues("node", {**_node(), **ports}) == []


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


def test_system_variant_overrides_and_removes_arguments():
    from autoware_system_designer.model.config import SystemConfig
    from autoware_system_designer.registry.variant_resolver import SystemVariantResolver

    config = SystemConfig(
        name="A",
        full_name="A.system",
        entity_type="system",
        config={},
        file_path=None,
        arguments=[{"name": "vehicle_id"}, {"name": "map_path"}],
        variable_files=[{"name": "info", "value": "a.yaml"}],
    )
    SystemVariantResolver().resolve(
        config,
        {
            "override": {"arguments": [{"name": "sensor_model"}]},
            "remove": {"arguments": [{"name": "map_path"}], "variable_files": [{"name": "info"}]},
        },
    )
    assert [argument["name"] for argument in config.arguments] == ["vehicle_id", "sensor_model"]
    assert config.variable_files == []


@pytest.mark.parametrize("section", ["override", "remove"])
def test_mode_does_not_change_arguments(section):
    from autoware_system_designer.builder.modes import apply_mode_configuration
    from autoware_system_designer.common.exceptions import ValidationError
    from autoware_system_designer.model.config import SystemConfig

    config = SystemConfig(
        name="A",
        full_name="A.system",
        entity_type="system",
        config={},
        file_path=None,
        arguments=[{"name": "vehicle_id"}],
        modes=[{"name": "Sim"}],
        mode_configs={"Sim": {section: {"arguments": [{"name": "vehicle_id"}]}}},
    )
    with pytest.raises(ValidationError, match="same in every mode"):
        apply_mode_configuration(config, "Sim")
