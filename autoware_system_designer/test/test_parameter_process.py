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

"""Parameter file generated from a JSON schema: reference resolution and the output name."""

import importlib.util
import json
from pathlib import Path
from typing import Optional

import yaml

_SCRIPT = Path(__file__).resolve().parent.parent / "script" / "parameter_process.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("parameter_process", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _schema(properties: dict, **extra) -> dict:
    return {
        "properties": {"/**": {"properties": {"ros__parameters": {"type": "object", "properties": properties}}}},
        **extra,
    }


class _Log:
    """Logger stand-in collecting warning messages."""

    def __init__(self):
        self.warnings = []

    def warning(self, message):
        self.warnings.append(message)

    def info(self, message):
        pass

    error = warning


def _generate(tmp_path: Path, schema: dict, name: str = "probe.schema.json", log: Optional[_Log] = None) -> dict:
    schema_path = tmp_path / "schema" / name
    schema_path.parent.mkdir(exist_ok=True)
    schema_path.write_text(json.dumps(schema))
    converter = _load_script().SchemaToRosParamConverter(schema_path, tmp_path / "config", "probe_pkg")
    if log is not None:
        converter.logger = log
    assert converter.process()
    output = tmp_path / "config" / (name[: -len(".schema.json")] + ".param.yaml")
    return yaml.safe_load(output.read_text())["/**"]["ros__parameters"]


def test_refs_resolve_under_definitions_and_defs(tmp_path):
    schema = _schema(
        {"old": {"$ref": "#/definitions/gain"}, "new": {"$ref": "#/$defs/limits/properties/upper"}},
        definitions={"gain": {"type": "number", "default": 0.5}},
        **{"$defs": {"limits": {"type": "object", "properties": {"upper": {"type": "integer", "default": 3}}}}},
    )
    assert _generate(tmp_path, schema) == {"old": 0.5, "new": 3}


def test_ref_to_an_object_yields_nested_defaults(tmp_path):
    schema = _schema(
        {"filter": {"$ref": "#/$defs/filter"}},
        **{"$defs": {"filter": {"type": "object", "properties": {"rate": {"type": "number", "default": 10.0}}}}},
    )
    assert _generate(tmp_path, schema) == {"filter": {"rate": 10.0}}


def test_keys_beside_a_ref_override_the_target(tmp_path):
    schema = _schema(
        {"gain": {"$ref": "#/$defs/gain", "default": 2.0}},
        **{"$defs": {"gain": {"type": "number", "default": 0.5}}},
    )
    assert _generate(tmp_path, schema) == {"gain": 2.0}


def test_ref_into_another_file(tmp_path):
    (tmp_path / "schema").mkdir()
    (tmp_path / "schema" / "common.json").write_text(
        json.dumps({"$defs": {"a/b": {"type": "string", "default": "frame"}, "inner": {"$ref": "#/$defs/a~1b"}}})
    )
    schema = _schema({"direct": {"$ref": "common.json#/$defs/a~1b"}, "chained": {"$ref": "common.json#/$defs/inner"}})
    assert _generate(tmp_path, schema) == {"direct": "frame", "chained": "frame"}


def test_unresolved_ref_is_warned(tmp_path):
    log = _Log()
    schema = _schema({"gain": {"$ref": "#/$defs/missing"}, "kept": {"type": "integer", "default": 1}})
    assert _generate(tmp_path, schema, log=log) == {"kept": 1}
    assert len(log.warnings) == 1 and "#/$defs/missing" in log.warnings[0]


def test_self_reference_is_warned(tmp_path):
    log = _Log()
    schema = _schema({"loop": {"$ref": "#/$defs/loop"}}, **{"$defs": {"loop": {"$ref": "#/$defs/loop"}}})
    assert _generate(tmp_path, schema, log=log) == {}
    assert any("refers to itself" in message for message in log.warnings)


def test_reference_loop_through_a_subdirectory_file_is_warned(tmp_path):
    log = _Log()
    (tmp_path / "schema" / "sub").mkdir(parents=True)
    (tmp_path / "schema" / "sub" / "a.json").write_text(
        json.dumps({"definitions": {"a": {"$ref": "../sub/a.json#/definitions/a"}}})
    )
    schema = _schema({"loop": {"$ref": "sub/a.json#/definitions/a"}})
    assert _generate(tmp_path, schema, log=log) == {}
    assert any("refers to itself" in message for message in log.warnings)


def test_array_default_is_written(tmp_path):
    schema = _schema({"scales": {"type": "array", "default": [1.0, 2.5]}})
    assert _generate(tmp_path, schema) == {"scales": [1.0, 2.5]}


def test_output_name_drops_only_the_schema_suffix(tmp_path):
    schema = _schema({"gain": {"type": "number", "default": 0.5}})
    assert _generate(tmp_path, schema, name="probe.front.schema.json") == {"gain": 0.5}
    assert (tmp_path / "config" / "probe.front.param.yaml").exists()


def test_cmake_names_the_output_like_the_script():
    text = (_SCRIPT.parent.parent / "cmake" / "autoware_system_designer_parameter.cmake").read_text()
    assert "NAME_WE" not in text
    assert r'string(REGEX REPLACE "\\.schema\\.json$" "" SCHEMA_NAME "${SCHEMA_NAME}")' in text
