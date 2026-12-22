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
import yaml

from autoware_system_designer_runtime._impl.ros2.common.params import (
    _ros_args,
    matching_sections,
    parameter_layers,
    params_dict,
    resolve_value,
    write_parameter_files,
)


def test_command_substitution_runs_without_a_shell():
    assert resolve_value("$(command 'echo hello')") == "hello"
    assert resolve_value("$(command 'echo a; echo b')") == "a; echo b"
    assert resolve_value("$(command 'echo $HOME')") == "$HOME"


def test_command_substitution_falls_back_when_the_command_fails():
    assert resolve_value("$(command 'definitely-missing-binary-asd' 'fallback')") == "fallback"


def test_command_substitution_is_text_without_allow_substs():
    text = "$(command 'echo hello')"
    assert resolve_value(text, "string", allow_substs=False) == text
    assert params_dict([{"name": "cmd", "value": text, "type": "string", "allow_substs": False}]) == {"cmd": text}


def _layered_spec():
    return {
        "parameters": [
            {"name": "global_value", "value": "1", "type": "int", "parameter_type": "global"},
            {"name": "default_value", "value": "2", "type": "int", "parameter_type": "default"},
            {"name": "override_value", "value": "3", "type": "int", "parameter_type": "override"},
        ],
        "parameter_files": [
            {"path": "/cfg/expanded.param.yaml", "parameter_type": "default_file"},
            {"path": "/cfg/car_a/description.param.yaml", "parameter_type": "default_file"},
            {"path": "/cfg/car_a/override.param.yaml", "parameter_type": "override_file"},
        ],
        "launcher": {
            "launch_time_param_files": [
                {"path": "/cfg/car_a/description.param.yaml", "parameter_type": "default_file"},
                {"path": "/cfg/car_a/override.param.yaml", "parameter_type": "override_file"},
            ]
        },
    }


def test_parameter_layers_follow_the_launcher_tiers():
    assert parameter_layers(_layered_spec(), ["/cfg/vehicle_info.param.yaml"]) == [
        "/cfg/vehicle_info.param.yaml",
        {"global_value": 1},
        "/cfg/car_a/description.param.yaml",
        {"default_value": 2},
        "/cfg/car_a/override.param.yaml",
        {"override_value": 3},
    ]


def test_an_expanded_value_replaces_the_substitution_in_its_file(tmp_path):
    first = tmp_path / "first.param.yaml"
    first.write_text("/**:\n  ros__parameters:\n    map: {path: $(var map_dir)/a.csv, other: $(var x)}\n    rate: 5\n")
    second = tmp_path / "second.param.yaml"
    second.write_text("/**:\n  ros__parameters:\n    map.other: plain\n")

    def expanded(name, value, type_):
        return {"name": name, "value": value, "type": type_, "parameter_type": "override_file"}

    spec = {
        "parameters": [
            expanded("map.path", "/maps/a.csv", "string"),
            expanded("map.other", "plain", "string"),
            expanded("rate", "4", "int"),
            {"name": "map.path", "value": "/direct.csv", "type": "string", "parameter_type": "override"},
        ],
        "parameter_files": [{"path": str(f), "parameter_type": "override_file"} for f in (first, second)],
    }
    assert parameter_layers(spec) == [
        {"map.path": "/maps/a.csv", "map.other": "plain", "rate": 4},
        str(first),
        str(second),
        {"map.path": "/maps/a.csv"},
        {"map.path": "/direct.csv"},
    ]


def test_sections_of_a_node_follow_the_rclcpp_wildcards():
    applying = ["/**", "/**/me", "/*/*/me", "/ns/**", "/**/sub/*", "/ns/**/me", "/ns/sub/me/**", "/ns/sub/me"]
    others = ["/*/me", "/ns/*", "/ns", "/other/**", "/ns/su/me", "me"]
    assert matching_sections("/ns/sub/me", [*reversed(applying), *others]) == [
        "/**",
        "/**/sub/*",
        "/ns/**",
        "/*/*/me",
        "/**/me",
        "/ns/**/me",
        "/ns/sub/me/**",
        "/ns/sub/me",
    ]


_SHARED = "/**:\n  ros__parameters:\n    path: $(var d)/a\n"


def _substituted_spec(tmp_path, *texts, launch_time=()):
    """Node /ns/me with override files of *texts*; the build read those not in *launch_time* as path=/data/a."""
    files = []
    for index, text in enumerate(texts):
        file = tmp_path / f"{index}.param.yaml"
        file.write_text(text)
        files.append({"path": str(file), "parameter_type": "override_file"})
    return {
        "name": "me",
        "namespace": "/ns/me",
        "parameters": [{"name": "path", "value": "/data/a", "type": "string", "parameter_type": "override_file"}],
        "parameter_files": files,
        "launcher": {"launch_time_param_files": [files[index] for index in launch_time]},
    }


@pytest.mark.parametrize(
    "other, value",
    [
        ("/other:\n  ros__parameters:\n    path: /x\n", "/data/a"),
        ("/ns/me:\n  ros__parameters:\n    path: /mine\n", "/mine"),
        ("/ns/**:\n  ros__parameters:\n    path: /mine\n", "/mine"),
        ("/**/me:\n  ros__parameters:\n    path: /mine\n", "/mine"),
        ("/*/me:\n  ros__parameters:\n    path: /mine\n", "/mine"),
        ("/ns/*:\n  ros__parameters:\n    path: /mine\n", "/mine"),
        ("ns/me:\n  ros__parameters:\n    path: /mine\n", "/mine"),
        ("/*:\n  ros__parameters:\n    path: /x\n", "/data/a"),
    ],
)
@pytest.mark.parametrize("shared_first", [True, False])
def test_an_expanded_value_yields_only_to_a_section_of_the_node(tmp_path, other, value, shared_first):
    text = _SHARED + other if shared_first else other + _SHARED
    assert parameter_layers(_substituted_spec(tmp_path, text))[-1] == {"path": value}


def test_an_expanded_value_yields_to_a_later_file_the_build_did_not_read(tmp_path):
    later = _SHARED.replace("/a", "/b")
    spec = _substituted_spec(tmp_path, _SHARED, later, launch_time=[1])
    assert parameter_layers(spec)[-1] == spec["parameter_files"][1]["path"]

    spec = _substituted_spec(tmp_path, later, _SHARED, launch_time=[0])
    assert parameter_layers(spec)[-1] == {"path": "/data/a"}


def _file_values(path):
    with open(path) as f:
        return yaml.safe_load(f)["/**"]["ros__parameters"]


def test_parameter_files_keep_the_layer_order(tmp_path):
    files = write_parameter_files(parameter_layers(_layered_spec()), tmp_path)
    args = _ros_args(name="node", namespace="/", parameter_files=files, remaps=[])
    assert [value for flag, value in zip(args, args[1:]) if flag == "--params-file"] == files
    assert "-p" not in args
    assert [f if f.startswith("/cfg/") else _file_values(f) for f in files] == [
        {"global_value": 1},
        "/cfg/car_a/description.param.yaml",
        {"default_value": 2},
        "/cfg/car_a/override.param.yaml",
        {"override_value": 3},
    ]
    assert all(f.startswith(str(tmp_path)) for f in files if not f.startswith("/cfg/"))


def test_parameter_files_take_names_rcl_rejects_as_arguments(tmp_path):
    layer = {"rate": 10.0, "inputs_names.11": "stop", "source.101.name": "main", "empty": []}
    (path,) = write_parameter_files([layer], tmp_path)
    assert _file_values(path) == {"rate": 10.0, "inputs_names.11": "stop", "source.101.name": "main"}


def test_parameter_files_take_nested_tuples(tmp_path):
    (path,) = write_parameter_files([{"polygon": ((0.0, 1.0), (2.0, 3.0))}], tmp_path)
    assert _file_values(path) == {"polygon": [[0.0, 1.0], [2.0, 3.0]]}
