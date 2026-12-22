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

"""Names a parameter set defines resolve inside that set only."""

from pathlib import Path

from pipeline_harness import run_pipeline

_NODE = """\
autoware_system_design_format: 0.4.0
name: Probe.node
description: Node with one parameter.
package:
  name: sc_pkg
  provider: dummy
launch:
  plugin: sc::Probe
  executable: probe_node
  node_output: screen
subscribers: []
publishers: []
param_files: []
param_values:
  - name: gain
    default: 0.0
processes: []
"""

_FIRST = """\
autoware_system_design_format: 0.4.0
name: First.parameter_set
description: Defines a value named like a system argument.
parameters:
  - node: /first
    param_files:
      - tuning_param_path: $(find-pkg-share sc_pkg)/config/tuning.param.yaml
    param_values:
      - name: shared
        value: 5
      - name: gain
        value: $(var shared)
"""

_LOCAL = """\
autoware_system_design_format: 0.4.0
name: Local.parameter_set
description: Defines a local variable named like a system argument.
local_variables:
  - name: local_gain
    value: $(var prefix)_1
parameters:
  - node: /first
    param_files: []
    param_values:
      - name: label
        value: $(var local_gain)
"""

_SECOND = """\
autoware_system_design_format: 0.4.0
name: Second.parameter_set
description: Refers to names another set defines.
parameters:
  - node: /second
    param_files: []
    param_values:
      - name: gain
        value: $(var shared)
      - name: label
        value: $(var local_gain)
"""

_SYSTEM = """\
autoware_system_design_format: 0.4.0
name: Scoped.system
description: Two probes with one parameter set each.
arguments:
  - name: shared
  - name: local_gain
variables:
  - name: prefix
    value: p
modes:
  - name: default
    description: Default mode
    default: true
components:
  - name: first
    entity: Probe.node
    compute_unit: main_ecu
    parameter_set: [First.parameter_set, Local.parameter_set]
  - name: second
    entity: Probe.node
    compute_unit: main_ecu
    parameter_set: [Second.parameter_set]
connections: []
"""


_TUNING = """\
/**:
  ros__parameters:
    from_file: $(var shared)
"""


def _stage(tmp_path: Path) -> Path:
    pkg = tmp_path / "ws" / "sc_pkg"
    (pkg / "config").mkdir(parents=True)
    (pkg / "config" / "tuning.param.yaml").write_text(_TUNING)
    (pkg / "Probe.node.yaml").write_text(_NODE)
    (pkg / "First.parameter_set.yaml").write_text(_FIRST)
    (pkg / "Local.parameter_set.yaml").write_text(_LOCAL)
    (pkg / "Second.parameter_set.yaml").write_text(_SECOND)
    (pkg / "Scoped.system.yaml").write_text(_SYSTEM)
    return pkg.parent


def _overrides(run, name: str) -> dict:
    node = next(child for child in run.structure("default")["data"]["children"] if child["name"] == name)
    return {p["name"]: p["value"] for p in node["parameters"] if p["parameter_type"] == "override"}


def test_set_values_and_local_variables_resolve_inside_the_set(tmp_path):
    run = run_pipeline(_stage(tmp_path), "sc_pkg/Scoped.system.yaml", tmp_path)
    assert _overrides(run, "first") == {"shared": 5, "gain": 5, "label": "p_1"}


def test_file_of_a_set_resolves_against_the_values_of_the_set(tmp_path):
    run = run_pipeline(_stage(tmp_path), "sc_pkg/Scoped.system.yaml", tmp_path)
    node = next(child for child in run.structure("default")["data"]["children"] if child["name"] == "first")
    from_file = next(p for p in node["parameters"] if p["name"] == "from_file")
    assert (from_file["value"], from_file["type"]) == (5, "int")


def test_names_of_one_set_are_unknown_to_another(tmp_path):
    run = run_pipeline(_stage(tmp_path), "sc_pkg/Scoped.system.yaml", tmp_path)
    assert _overrides(run, "second") == {"gain": "$(var shared)", "label": "$(var local_gain)"}


def test_an_entry_without_a_node_is_reported_once_for_its_set(tmp_path, capfd):
    workspace = _stage(tmp_path)
    shared = "  - node: /{}\n    param_values:\n      - name: gain\n        value: 1.0\n"
    (workspace / "sc_pkg" / "Shared.parameter_set.yaml").write_text(
        "autoware_system_design_format: 0.4.0\nname: Shared.parameter_set\nparameters:\n"
        + "".join(shared.format(node) for node in ("first", "second", "third"))
    )
    system = workspace / "sc_pkg" / "Scoped.system.yaml"
    system.write_text(
        system.read_text()
        .replace("Local.parameter_set]", "Local.parameter_set, Shared.parameter_set]")
        .replace("[Second.parameter_set]", "[Second.parameter_set, Shared.parameter_set]")
    )
    run_pipeline(workspace, "sc_pkg/Scoped.system.yaml", tmp_path)
    reported = [line for line in capfd.readouterr().err.splitlines() if "no node matches" in line]
    assert len(reported) == 1
    assert "Parameter set 'Shared': no node matches '/third'" in reported[0]


def test_applying_a_set_leaves_its_definition_and_the_owner_scope_untouched():
    from types import SimpleNamespace

    from autoware_system_designer.builder.parameters.parameter_resolver import ParameterResolver
    from autoware_system_designer.builder.parameters.parameter_set_applier import apply_parameter_set

    local_variables = [{"name": "local_gain", "value": "$(var prefix)_1"}]
    parameters = [{"node": "/first", "param_values": [{"name": "shared", "value": 5}]}]
    cfg = SimpleNamespace(parameters=parameters, local_variables=local_variables, file_path=None, source_map=None)
    registry = SimpleNamespace(get_parameter_set=lambda name, referrer_package=None: cfg)
    resolver = ParameterResolver([{"name": "prefix", "value": "p"}], {})
    applied = []
    manager = SimpleNamespace(
        find_matching_nodes=lambda path: [object()],
        apply_node_parameters=lambda node, files, values, *args, **kwargs: applied.append(values),
    )
    owner = SimpleNamespace(parameter_resolver=resolver, configuration=SimpleNamespace(file_path=None, package=None))
    target = SimpleNamespace(name="first", path="/first", resolved_path="/first", parameter_manager=manager)

    apply_parameter_set(owner, target, ["Any.parameter_set"], registry)

    assert applied == [[{"name": "shared", "value": 5}]]
    assert cfg.local_variables == [{"name": "local_gain", "value": "$(var prefix)_1"}]
    assert resolver.variable_map == {"prefix": "p"}


def test_local_variable_text_reads_back_as_its_value():
    from types import SimpleNamespace

    from autoware_system_designer.builder.parameters.parameter_resolver import ParameterResolver
    from autoware_system_designer.builder.parameters.parameter_set_applier import apply_parameter_set

    local_variables = [{"name": "flag", "value": True}, {"name": "gain", "value": 1e-05}]
    values = [{"name": "enabled", "value": "$(var flag)"}, {"name": "scale", "value": "$(var gain)"}]
    cfg = SimpleNamespace(
        parameters=[{"node": "/first", "param_values": values}],
        local_variables=local_variables,
        file_path=None,
        source_map=None,
    )
    registry = SimpleNamespace(get_parameter_set=lambda name, referrer_package=None: cfg)
    applied = []
    manager = SimpleNamespace(
        find_matching_nodes=lambda path: [object()],
        apply_node_parameters=lambda node, files, values, *args, **kwargs: applied.append(values),
    )
    owner = SimpleNamespace(
        parameter_resolver=ParameterResolver([], {}), configuration=SimpleNamespace(file_path=None, package=None)
    )
    target = SimpleNamespace(name="first", path="/first", resolved_path="/first", parameter_manager=manager)

    apply_parameter_set(owner, target, ["Any.parameter_set"], registry)

    assert applied == [[{"name": "enabled", "value": "true"}, {"name": "scale", "value": "0.00001"}]]


def test_set_for_every_node_keeps_its_source_locations():
    from types import SimpleNamespace

    from autoware_system_designer.builder.parameters.parameter_manager import ParameterManager

    leaf = SimpleNamespace(entity_type="node", children={})
    root = SimpleNamespace(entity_type="module", children={"leaf": leaf}, parent=None)
    leaf.parent = root
    manager = ParameterManager(root)
    seen = []
    manager._apply_parameters_to_instance = lambda instance, *args, **kwargs: seen.append((instance, kwargs))
    file_sources, value_sources = ["file_source"], ["value_source"]

    manager.apply_node_parameters(
        "/",
        [{"param": "a.yaml"}],
        [{"name": "rate", "value": 1}],
        parameter_file_sources=file_sources,
        parameter_sources=value_sources,
    )

    assert [instance for instance, _ in seen] == [leaf]
    assert seen[0][1]["parameter_file_sources"] is file_sources
    assert seen[0][1]["parameter_sources"] is value_sources
