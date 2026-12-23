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

"""A launch's system measurement is one: the units' parts merged, listed among the mode's records by time."""

import json

import pytest

from autoware_system_designer_runtime import records
from autoware_system_designer_runtime.latency_merge import merge_latency_parts, read_latency_record

SCHEMA = "autoware_system_designer/latency/2"


def _part(unit, nodes, *, links=(), chains=(), unobserved=(), unmatched=(), start="05:00:00", end="05:02:00"):
    return {
        "schema": SCHEMA,
        "mode": "Logging",
        "run": {
            "launch": "20261208_141846-ab12",
            "compute_unit": unit,
            "started": f"2026-12-08T{start}+00:00",
            "window_start": f"2026-12-08T{start}+00:00",
            "window_end": f"2026-12-08T{end}+00:00",
            "window_s": 12.0,
            "clock": {"base": "ros", "rate": 0.1, "samples": 100 if unit == "main" else 10},
            "probe": True,
            "processes": 10,
        },
        "summary": {
            "design_nodes": len(nodes) + len(unobserved),
            "observed_nodes": len(nodes),
            "unobserved_nodes": len(unobserved),
            "outputs_by_status": {"match": len(nodes)},
        },
        "nodes": [{"node_path": path, "outputs": []} for path in nodes],
        "links": list(links),
        "chains": list(chains),
        "unobserved_nodes": list(unobserved),
        "unmatched_nodes": list(unmatched),
    }


def _link(topic, count):
    return {"topic": topic, "publisher": "/a", "subscriber": "/b", "count": count, "min_ms": 1, "max_ms": 2}


def test_parts_merge_into_one_record():
    main = _part(
        "main",
        ["/a", "/b"],
        links=[_link("/t", 5)],
        unmatched=[{"node": "/x/stray"}],
        start="05:00:01",
    )
    side = _part(
        "side",
        ["/c"],
        links=[_link("/t", 9), _link("/u", 3)],
        unobserved=["/d", "/a"],
        unmatched=[{"node": "/b"}, {"node": "/x/stray"}],
        end="05:02:05",
    )
    merged = merge_latency_parts([main, side])
    assert [n["node_path"] for n in merged["nodes"]] == ["/a", "/b", "/c"]
    # A node another unit observed is neither unobserved nor unmatched.
    assert merged["unobserved_nodes"] == ["/d"]
    assert merged["unmatched_nodes"] == [{"node": "/x/stray"}]
    # A link two parts share keeps the one with more samples.
    assert sorted((link["topic"], link["count"]) for link in merged["links"]) == [("/t", 9), ("/u", 3)]
    assert merged["summary"] == {
        "design_nodes": 5,
        "observed_nodes": 3,
        "unobserved_nodes": 1,
        "outputs_by_status": {"match": 3},
    }
    run = merged["run"]
    assert run["launch"] == "20261208_141846-ab12"
    assert run["window_start"] == "2026-12-08T05:00:00+00:00"
    assert run["window_end"] == "2026-12-08T05:02:05+00:00"
    assert run["clock"]["samples"] == 100
    assert run["processes"] == 20
    assert [unit["compute_unit"] for unit in run["units"]] == ["main", "side"]


def test_parts_of_different_schemas_do_not_merge():
    other = _part("side", ["/c"])
    other["schema"] = "autoware_system_designer/latency/1"
    with pytest.raises(ValueError, match="different schemas"):
        merge_latency_parts([_part("main", ["/a"]), other])


def test_a_launch_directory_is_one_record_ordered_by_time(tmp_path):
    directory = records.latency_record_dir("pkg", "Sys", "Logging", tmp_path)
    directory.mkdir(parents=True)
    (directory / "20261208-141847.json").write_text(json.dumps(_part("main", ["/z"])))
    launch = records.launch_record_part(directory, "20261208_141900-ab12", "main").parent
    launch.mkdir()
    (launch / "main.json").write_text(json.dumps(_part("main", ["/a"])))
    (launch / "side.json").write_text(json.dumps(_part("side", ["/c"])))
    (launch / ".side.json.part").write_text("{")
    # A launch directory without a part yet is no record.
    (directory / "20261208_142000-cd34").mkdir()

    listed = records.latency_records("pkg", "Sys", "Logging", tmp_path)
    assert [p.name for p in listed] == ["20261208_141900-ab12", "20261208-141847.json"]
    merged = read_latency_record(listed[0])
    assert [n["node_path"] for n in merged["nodes"]] == ["/a", "/c"]
    # A single file reads as written.
    assert read_latency_record(listed[1])["nodes"] == [{"node_path": "/z", "outputs": []}]


def _chain(source, target, mean, *, hops=1, path=(), from_take=False):
    chain = {"from": source, "to": target, "hops": hops, "count": 10}
    if from_take:
        chain["from_take"] = True
    chain.update({"min_ms": mean - 1, "mean_ms": mean, "max_ms": mean + 1, "sd_ms": 0.3, "path": list(path)})
    return chain


def test_units_are_matched_across_their_links_and_stamp_chains():
    main = _part("main", ["/a"])
    main["nodes"][0]["outputs"] = [{"topic": "/x", "rate_hz": 10.0}]
    main["stamp_chains"] = [_chain("/s:/raw", "/a:/x", 20.0, path=["/s", "/a"])]
    side = _part("side", ["/b", "/c"])
    side["links"] = [{"topic": "/x", "subscriber": "/b", "count": 10, "min_ms": 0.5, "mean_ms": 1.0, "max_ms": 2.0}]
    side["stamp_chains"] = [_chain("/b:/x", "/c:/y", 5.0, path=["/b", "/c"], from_take=True)]
    merged = merge_latency_parts([main, side])

    assert {n["node_path"]: n["compute_unit"] for n in merged["nodes"]} == {"/a": "main", "/b": "side", "/c": "side"}
    (link,) = merged["links"]
    assert link["publisher"] == "/a" and link["publisher_unit"] == "main" and link["compute_unit"] == "side"
    joined = next(c for c in merged["stamp_chains"] if c.get("joined"))
    assert (joined["from"], joined["to"]) == ("/s:/raw", "/c:/y")
    assert joined["mean_ms"] == 26.0 and joined["min_ms"] == 23.5 and joined["max_ms"] == 29.0
    assert joined["hops"] == 3 and joined["path"] == ["/s", "/a", "/b", "/c"]
    assert joined["units"] == ["main", "side"] and "from_take" not in joined
    assert len(merged["stamp_chains"]) == 3


def test_a_chain_from_a_take_of_the_units_own_publisher_is_not_joined():
    """/b takes /x from /a of its own unit; the other unit republishes /x."""
    main = _part("main", ["/a", "/b"])
    main["links"] = [{"topic": "/x", "publisher": "/a", "subscriber": "/b", "count": 10, "mean_ms": 1.0}]
    main["stamp_chains"] = [_chain("/b:/x", "/b:/y", 5.0, path=["/b"], from_take=True)]
    side = _part("side", ["/relay"])
    side["nodes"][0]["outputs"] = [{"topic": "/x", "rate_hz": 10.0}]
    side["stamp_chains"] = [_chain("/s:/raw", "/relay:/x", 20.0, path=["/s", "/relay"])]
    merged = merge_latency_parts([main, side])
    assert not any(chain.get("joined") for chain in merged["stamp_chains"])


def test_a_link_without_a_time_names_its_publisher_and_joins_no_chain():
    main = _part("main", ["/a"])
    main["nodes"][0]["outputs"] = [{"topic": "/x", "rate_hz": 10.0}]
    side = _part("side", ["/b"])
    side["links"] = [{"topic": "/x", "subscriber": "/b", "untimed_takes": 10}]
    side["stamp_chains"] = [_chain("/b:/x", "/b:/y", 5.0, path=["/b"], from_take=True)]
    merged = merge_latency_parts([main, side])
    (link,) = merged["links"]
    assert (link["publisher"], link["publisher_unit"], link["untimed_takes"]) == ("/a", "main", 10)
    assert not any(chain.get("joined") for chain in merged["stamp_chains"])
