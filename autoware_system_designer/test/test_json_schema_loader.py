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
from pathlib import Path

import jsonschema
import pytest

from autoware_system_designer.schema import json_schema_loader as loader

SCHEMA_DIR = Path(loader.__file__).parent
SCHEMA_FILES = sorted(SCHEMA_DIR.glob("*/*.json"))


@pytest.fixture(autouse=True)
def _fresh_cache():
    loader.clear_cache()
    yield
    loader.clear_cache()


@pytest.mark.parametrize("path", SCHEMA_FILES, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_every_schema_file_composes_to_a_valid_schema(path):
    schema = loader.load_schema(path.stem, path.parent.name)

    assert loader.BASE_KEY not in json.dumps(schema)
    jsonschema.validators.validator_for(schema).check_schema(schema)


@pytest.mark.parametrize("path", SCHEMA_FILES, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_patch_files_name_an_earlier_existing_base(path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    base = raw.get(loader.BASE_KEY)
    if base is None:
        return

    assert loader._version_key(base) < loader._version_key(path.parent.name)
    assert (SCHEMA_DIR / base / path.name).is_file()


# Subschemas that apply to the same instance as their parent; their required keys may be declared by the parent.
_SAME_INSTANCE_KEYWORDS = ("if", "then", "else", "not", "allOf", "anyOf", "oneOf")


def _required_without_property(schema, declared=frozenset(), path=""):
    if isinstance(schema, list):
        for index, item in enumerate(schema):
            yield from _required_without_property(item, declared, f"{path}[{index}]")
        return
    if not isinstance(schema, dict):
        return
    known = declared | set(schema.get("properties", {}))
    missing = [key for key in schema.get("required", []) if key not in known]
    if missing:
        yield f"{path or '/'}: {missing}"
    for key, value in schema.items():
        yield from _required_without_property(
            value, known if key in _SAME_INSTANCE_KEYWORDS else frozenset(), f"{path}/{key}"
        )


def _removals_of_absent_keys(base, patch, path=""):
    for key, value in patch.items():
        here = f"{path}/{key}"
        if value is None:
            if not isinstance(base, dict) or key not in base:
                yield here
        elif isinstance(value, dict) and isinstance(base, dict) and isinstance(base.get(key), dict):
            yield from _removals_of_absent_keys(base[key], value, here)


@pytest.mark.parametrize("path", SCHEMA_FILES, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_required_keys_are_declared_properties(path):
    schema = loader.load_schema(path.stem, path.parent.name)

    assert list(_required_without_property(schema)) == []


@pytest.mark.parametrize("path", SCHEMA_FILES, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_patch_removes_only_keys_of_its_base(path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    base_version = raw.pop(loader.BASE_KEY, None)
    if base_version is None:
        return

    base = loader.load_schema(path.stem, base_version)
    assert list(_removals_of_absent_keys(base, raw)) == []


def test_guards_report_inconsistent_schemas():
    base = loader.load_schema("system", "0.5.0")

    dropped_required = loader.merge_patch(base, {"properties": {"name": None}})
    assert list(_required_without_property(dropped_required)) == ["/: ['name']"]
    assert list(_removals_of_absent_keys(base, {"properties": {"no_such_key": None}})) == ["/properties/no_such_key"]


def test_patch_keeps_the_base_and_adds_its_own_properties():
    base = loader.load_schema("system", "0.4.0")
    patched = loader.load_schema("system", "0.5.0")

    patch = json.loads((SCHEMA_DIR / "0.5.0" / "system.json").read_text(encoding="utf-8"))

    assert set(base["properties"]) < set(patched["properties"])
    for key, value in base["properties"].items():
        if key not in patch["properties"]:
            assert patched["properties"][key] == value
    for key, value in base["additionalProperties"].items():
        if key != "properties":
            assert patched["additionalProperties"][key] == value
    assert patched["title"].endswith("0.5.0")


def test_composed_schema_does_not_alter_the_cached_base():
    before = json.dumps(loader.load_schema("system", "0.4.0"))
    loader.load_schema("system", "0.5.0")

    assert json.dumps(loader.load_schema("system", "0.4.0")) == before


def test_merge_patch_follows_rfc7386():
    target = {"a": {"b": 1, "c": [1, 2]}, "d": "keep", "e": 0}
    patch = {"a": {"b": 2, "c": [3]}, "e": None, "f": {"g": True}}

    assert loader.merge_patch(target, patch) == {"a": {"b": 2, "c": [3]}, "d": "keep", "f": {"g": True}}
    assert target == {"a": {"b": 1, "c": [1, 2]}, "d": "keep", "e": 0}


@pytest.mark.parametrize("base", ["0.5.0", "0.6.0", "0.4", "not-a-version", 5])
def test_patch_base_must_be_an_earlier_version(tmp_path, monkeypatch, base):
    (tmp_path / "0.5.0").mkdir()
    (tmp_path / "0.5.0" / "system.json").write_text(json.dumps({loader.BASE_KEY: base}))
    monkeypatch.setattr(loader, "get_schema_path", lambda entity, version: tmp_path / version / f"{entity}.json")

    with pytest.raises(ValueError, match="must name an earlier version"):
        loader._composed_schema("system", "0.5.0")


def test_schema_file_must_be_an_object(tmp_path, monkeypatch):
    (tmp_path / "0.5.0").mkdir()
    (tmp_path / "0.5.0" / "system.json").write_text("[]")
    monkeypatch.setattr(loader, "get_schema_path", lambda entity, version: tmp_path / version / f"{entity}.json")

    with pytest.raises(ValueError, match="must be a JSON object"):
        loader._composed_schema("system", "0.5.0")


def test_patch_base_in_another_spelling_names_the_canonical_folder(tmp_path, monkeypatch):
    for version, schema in (("0.4.0", {"type": "object"}), ("0.5.0", {loader.BASE_KEY: "v0.4.0", "title": "patched"})):
        (tmp_path / version).mkdir()
        (tmp_path / version / "system.json").write_text(json.dumps(schema))
    monkeypatch.setattr(loader, "get_schema_path", lambda entity, version: tmp_path / version / f"{entity}.json")
    monkeypatch.setattr(loader, "_SCHEMA_CACHE", {})

    assert loader._composed_schema("system", "0.5.0") == {"type": "object", "title": "patched"}


def test_patch_base_must_exist(tmp_path, monkeypatch):
    (tmp_path / "0.5.0").mkdir()
    (tmp_path / "0.5.0" / "system.json").write_text(json.dumps({loader.BASE_KEY: "0.4.0"}))
    monkeypatch.setattr(loader, "get_schema_path", lambda entity, version: tmp_path / version / f"{entity}.json")

    with pytest.raises(ValueError, match="does not exist"):
        loader._composed_schema("system", "0.5.0")


@pytest.mark.parametrize(
    "entity, declared, resolved",
    [
        # exact file
        ("system", "0.3.2", "0.3.2"),
        ("node", "0.4.1", "0.4.1"),
        ("node", "0.5.0", "0.5.0"),
        # no file at the declared version: closest older version
        ("node", "0.3.1", "0.3.0"),
        ("module", "0.4.1", "0.4.0"),
        ("parameter_set", "0.4.1", "0.4.0"),
        ("module", "0.5.0", "0.5.0"),
        ("parameter_set", "0.5.0", "0.5.0"),
        ("node", "0.9.0", "0.5.0"),
        # declared version older than any file: oldest available
        ("node", "0.1.0", "0.2.1"),
        # other spellings of a version resolve as its canonical form
        ("system", "v0.5.0", "0.5.0"),
        ("system", "V0.4.0", "0.4.0"),
        ("node", " v0.4.0 ", "0.4.0"),
        ("node", "0.4.1 ", "0.4.1"),
        ("module", "v0.4.1", "0.4.0"),
    ],
)
def test_version_resolution(entity, declared, resolved):
    assert loader.resolve_schema_version(entity, declared) == resolved


@pytest.mark.parametrize(
    "declared, resolved",
    [
        ("0.4.0", "0.3.0"),
        ("0.5.0", "0.4.1"),
        ("0.5.3", "0.4.1"),
        ("0.6.0", "0.6.0"),
        ("0.7.0", "0.6.0"),
        ("0.2.0", "0.3.0"),
        ("v0.6.0", "0.6.0"),
    ],
)
def test_version_resolution_skips_newer_versions(tmp_path, monkeypatch, declared, resolved):
    for version in ("0.3.0", "0.4.1", "0.6.0"):
        (tmp_path / version).mkdir()
        (tmp_path / version / "node.json").write_text("{}")
    monkeypatch.setattr(loader, "SCHEMA_DIR", tmp_path)

    assert loader.resolve_schema_version("node", declared) == resolved


def test_version_resolution_ignores_folders_of_another_spelling(tmp_path, monkeypatch):
    for version in ("0.3.0", "v0.4.0"):
        (tmp_path / version).mkdir()
        (tmp_path / version / "node.json").write_text("{}")
    monkeypatch.setattr(loader, "SCHEMA_DIR", tmp_path)

    assert loader.resolve_schema_version("node", "0.4.0") == "0.3.0"
