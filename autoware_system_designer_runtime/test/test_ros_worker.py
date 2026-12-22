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

"""Executor and container calls of the ros worker on the installed ROS distribution."""

from __future__ import annotations

import asyncio
import os
import time

import pytest

rclpy = pytest.importorskip("rclpy")

from autoware_system_designer_runtime._impl.ros2.launchers.container import (  # noqa: E402
    ComponentMissing,
    RosWorker,
    make_executor,
)


@pytest.mark.timing
def test_executor_passes_message_info_of_a_latched_sample_to_two_argument_callbacks(ros_domain_id):
    from builtin_interfaces.msg import Time
    from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
    from rclpy.signals import SignalHandlerOptions

    context = rclpy.context.Context()
    rclpy.init(context=context, domain_id=ros_domain_id, signal_handler_options=SignalHandlerOptions.NO)
    try:
        node = rclpy.create_node("asd_test_executor", context=context)
        executor = make_executor(context)
        executor.add_node(node)
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        topic = f"/asd_test_executor_{os.getpid()}"
        node.create_publisher(Time, topic, qos).publish(Time(sec=1))
        published_before = time.time_ns()
        time.sleep(0.5)

        with_info, message_only = [], []
        node.create_subscription(Time, topic, lambda msg, info: with_info.append((msg, info)), qos)
        node.create_subscription(Time, topic, lambda msg: message_only.append(msg), qos)
        deadline = time.monotonic() + 5.0
        while (not with_info or not message_only) and time.monotonic() < deadline:
            executor.spin_once(timeout_sec=0.1)

        assert [m.sec for m in message_only] == [1]
        assert len(with_info) == 1
        msg, info = with_info[0]
        assert msg.sec == 1
        # The latched sample keeps its original publication time.
        assert 0 < info["source_timestamp"] <= published_before
        executor.shutdown()
        node.destroy_node()
    finally:
        rclpy.shutdown(context=context)


class _Client:
    """Service client whose requests are answered ``latency`` seconds later, unless cancelled before; the
    first ``lost`` requests get no answer."""

    def __init__(self, response, latency=0.0, lost=0):
        self.response, self.latency, self.lost = response, latency, lost
        self.futures = []

    def wait_for_service(self, timeout_sec):
        return True

    def call_async(self, request):
        future = rclpy.task.Future()
        self.futures.append(future)
        if len(self.futures) > self.lost:
            answer = lambda: None if future.cancelled() else future.set_result(self.response)  # noqa: E731
            asyncio.get_running_loop().call_later(self.latency, answer)
        return future


@pytest.mark.parametrize("latency, lost", [(0.25, 0), (0.0, 2)])
def test_the_wait_for_a_container_takes_a_late_answer_and_repeats_a_lost_request(monkeypatch, latency, lost):
    from composition_interfaces.srv import ListNodes

    monkeypatch.setattr("autoware_system_designer_runtime._impl.ros2.launchers.container.WAIT_POLL_S", 0.05)
    client = _Client(ListNodes.Response(), latency, lost)
    worker = RosWorker()
    monkeypatch.setattr(worker, "_client_for", lambda srv_type, name: client)

    asyncio.run(asyncio.wait_for(worker.wait_for_container("/c"), timeout=5))
    assert len(client.futures) > 1 and all(future.done() or future.cancelled() for future in client.futures)


@pytest.mark.parametrize(
    "message, missing",
    [
        ("Could not find requested resource in ament index", True),
        ("Failed to find class with the requested plugin name.", True),
        ("Failed to load library: libdemo.so: undefined symbol", True),
        ("Component constructor threw an exception: no device", False),
        ("Component constructor threw an exception: Failed to load library libplugin.so.", False),
    ],
)
def test_a_rejected_load_tells_a_missing_component_from_a_failing_one(monkeypatch, message, missing):
    from composition_interfaces.srv import LoadNode

    client = _Client(LoadNode.Response(success=False, error_message=message))
    worker = RosWorker()
    monkeypatch.setattr(worker, "_client_for", lambda srv_type, name: client)
    load = worker.load_node(
        container_fqn="/c",
        package="demo",
        plugin="demo::Node",
        node_name="a",
        node_namespace="/",
        remap_rules=[],
        parameters=[],
        extra_arguments=[],
    )

    with pytest.raises(RuntimeError, match=message) as error:
        asyncio.run(load)
    assert isinstance(error.value, ComponentMissing) == missing


def _load_with_missing_answers(monkeypatch, *, listed, load_latency=0.0, load_lost=0, list_lost=0):
    """The load of /a into a container that lists ``listed``, and the clients it calls."""
    from composition_interfaces.srv import ListNodes, LoadNode

    for name, seconds in (("WAIT_POLL_S", 0.01), ("PROBE_INTERVAL_MAX_S", 0.2)):
        monkeypatch.setattr(f"autoware_system_designer_runtime._impl.ros2.launchers.container.{name}", seconds)
    listing = ListNodes.Response(full_node_names=listed, unique_ids=[6, 7][: len(listed)])
    clients = {
        LoadNode: _Client(LoadNode.Response(success=True, unique_id=3), load_latency, load_lost),
        ListNodes: _Client(listing, lost=list_lost),
    }
    worker = RosWorker()
    monkeypatch.setattr(worker, "_client_for", lambda srv_type, name: clients[srv_type])
    load = worker.load_node(
        container_fqn="/c",
        package="demo",
        plugin="demo::Node",
        node_name="a",
        node_namespace="/",
        remap_rules=[],
        parameters=[],
        extra_arguments=[],
    )
    return asyncio.wait_for(load, timeout=5), clients[LoadNode], clients[ListNodes]


@pytest.mark.parametrize("list_lost", [0, 2])
def test_a_load_without_an_answer_ends_once_the_container_lists_the_component(monkeypatch, list_lost):
    load, load_client, list_client = _load_with_missing_answers(
        monkeypatch, listed=["/other", "/a"], load_lost=1, list_lost=list_lost
    )

    assert asyncio.run(load) == 7
    assert len(load_client.futures) == 1 and len(list_client.futures) > list_lost


def test_a_load_answered_after_a_listing_without_the_component_succeeds(monkeypatch):
    load, load_client, list_client = _load_with_missing_answers(monkeypatch, listed=["/other"], load_latency=0.3)

    assert asyncio.run(load) == 3
    assert len(load_client.futures) == 1 and list_client.futures


def test_a_load_fails_when_the_container_keeps_answering_without_the_component(monkeypatch):
    load, load_client, list_client = _load_with_missing_answers(monkeypatch, listed=["/other"], load_lost=1)

    with pytest.raises(RuntimeError, match="LoadNode request lost") as error:
        asyncio.run(load)
    assert not isinstance(error.value, ComponentMissing)
    assert len(load_client.futures) == 1 and len(list_client.futures) == 2
