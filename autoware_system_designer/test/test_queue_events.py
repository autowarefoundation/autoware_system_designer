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

"""Queue events: a `to_queue` outcome fills a node-owned queue, a `reads` entry binds a reader to it.

Filling is a trigger relation, so the filler's rate reaches the queue and stops
there; reading carries no rate, so the reader keeps the rate of its own trigger.
"""

import pytest
from pipeline_harness import run_pipeline, stage_case

from autoware_system_designer.common.exceptions import SystemDesignerError
from autoware_system_designer.model.events import Process, QueueEvent


def _node(structure, name):
    stack = [structure["data"]]
    while stack:
        item = stack.pop()
        if item.get("entity_type") == "node" and item.get("name") == name:
            return item
        stack.extend(item.get("children") or [])
    raise AssertionError(f"node {name} not exported")


def test_queue_read_keeps_reader_on_its_own_clock(tmp_path):
    workspace = stage_case("queue_reads", tmp_path)
    run = run_pipeline(workspace, "queue_pkg/Queued.system.yaml", tmp_path)
    corrector = _node(run.structure("default"), "corrector")
    events = {event["name"]: event for event in corrector["events"]}

    queue = events["imu"]
    assert queue["type"] == "queue"
    assert queue["trigger_ids"] == [events["queue_imu"]["unique_id"]]
    assert queue["action_ids"] == []
    assert queue["reader_ids"] == [events["undistort"]["unique_id"]]
    assert events["undistort"]["read_ids"] == [queue["unique_id"]]

    # The IMU chain paces the queue; the lidar chain alone paces the reader.
    assert events["queue_imu"]["frequency_hz"] == 100.0
    assert queue["frequency_hz"] == 100.0
    assert events["undistort"]["frequency_hz"] == 10.0


def test_from_queue_without_a_filler_is_rejected(tmp_path):
    workspace = stage_case("errors_unknown_queue", tmp_path)
    with pytest.raises(SystemDesignerError, match="Queue not found: twist"):
        run_pipeline(workspace, "queue_pkg/Unknown.system.yaml", tmp_path)


def test_queue_without_a_reader_is_reported(tmp_path, capfd, monkeypatch):
    # Warnings reach the terminal at the print level the package build runs with.
    monkeypatch.setenv("AUTOWARE_SYSTEM_DESIGNER_PRINT_LEVEL", "WARNING")
    workspace = stage_case("queue_reads", tmp_path)
    corrector = workspace / "queue_pkg" / "Corrector.node.yaml"
    corrector.write_text(corrector.read_text().replace("    reads:\n      - from_queue: imu\n", ""))
    run_pipeline(workspace, "queue_pkg/Queued.system.yaml", tmp_path)
    assert "Queue 'imu' of corrector is filled but read by no process" in capfd.readouterr().err


def test_queue_not_found_names_the_queues_filled():
    process = Process("run", ["ns"], {"reads": [{"from_queue": "imu"}]})
    with pytest.raises(ValueError, match="queues filled: imuu"):
        process.set_reads({"imuu": QueueEvent("imuu", ["ns"])})


def test_queue_is_not_a_trigger_condition():
    process = Process("run", ["ns"], {"trigger_conditions": [{"queue": "imu"}], "outcomes": []})
    with pytest.raises(ValueError, match="queue"):
        process.set_condition([process.event], [])


def test_reads_accepts_only_from_queue():
    process = Process("run", ["ns"], {"reads": [{"on_queue": "imu"}]})
    with pytest.raises(ValueError, match="Invalid read type: on_queue"):
        process.set_reads({"imu": QueueEvent("imu", ["ns"])})


def test_queue_id_is_distinct_from_a_process_of_the_same_name():
    filler = Process("imu", ["ns"], {"trigger_conditions": [], "outcomes": [{"to_queue": "imu"}]})
    queues = {}
    filler.set_outcomes([filler.event], [], queues)
    assert queues["imu"].unique_id != filler.event.unique_id
    assert filler.event.actions == [queues["imu"]]


def test_unknown_sole_trigger_condition_builds_with_a_warning(tmp_path, capfd, monkeypatch):
    monkeypatch.setenv("AUTOWARE_SYSTEM_DESIGNER_PRINT_LEVEL", "WARNING")
    workspace = stage_case("module_pipeline", tmp_path)
    source = workspace / "pipeline_pkg" / "Source.node.yaml"
    source.write_text(
        source.read_text().replace("trigger_conditions: []", "trigger_conditions:\n      - on_timer: true")
    )

    run_pipeline(workspace, "pipeline_pkg/Chain.system.yaml", tmp_path, strict=True)

    assert "Unknown trigger condition 'on_timer' of process 'capture'" in capfd.readouterr().err
