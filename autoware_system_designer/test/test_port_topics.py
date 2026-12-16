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

"""Topic propagation across module interface ports."""

import pytest
from pipeline_harness import run_pipeline, stage_case

from autoware_system_designer.common.exceptions import ValidationError
from autoware_system_designer.model.links import Link
from autoware_system_designer.model.ports import InPort, OutPort

MSG = "sensor_msgs/msg/PointCloud2"


def test_nested_input_chain_shares_topic():
    node_in = InPort("pointcloud", MSG, ["perception", "pipeline", "inner", "filter"])
    inner_in = InPort("pointcloud", MSG, ["perception", "pipeline", "inner"])
    outer_in = InPort("pointcloud", MSG, ["perception", "pipeline"])
    source = OutPort("pointcloud", MSG, ["sensing", "lidar"])

    Link(MSG, inner_in, node_in)
    Link(MSG, outer_in, inner_in)
    Link(MSG, source, outer_in)

    assert outer_in.get_reference_list() == [node_in]
    for port in (source, outer_in, inner_in, node_in):
        assert port.get_topic() == "/sensing/lidar/pointcloud"
    for port in (outer_in, inner_in, node_in):
        assert port.servers == [source]
    assert set(source.users) == {outer_in, inner_in, node_in}


def test_nested_output_chain_shares_topic():
    node_out = OutPort("objects", MSG, ["perception", "pipeline", "inner", "merger"])
    inner_out = OutPort("objects", MSG, ["perception", "pipeline", "inner"])
    outer_out = OutPort("objects", MSG, ["perception", "pipeline"])
    sink = InPort("objects", MSG, ["sink"])

    Link(MSG, node_out, inner_out)
    Link(MSG, inner_out, outer_out)
    Link(MSG, outer_out, sink)

    assert outer_out.get_reference_list() == [node_out]
    for port in (node_out, inner_out, outer_out, sink):
        assert port.get_topic() == "/perception/pipeline/objects"
    for port in (node_out, inner_out, outer_out):
        assert port.users == [sink]
    assert sink.servers == [node_out]


def test_nested_output_keeps_node_global_topic():
    node_out = OutPort("objects", MSG, ["perception", "pipeline", "inner", "merger"])
    node_out.is_global = True
    node_out.set_topic(["global"], "objects")
    inner_out = OutPort("objects", MSG, ["perception", "pipeline", "inner"])
    outer_out = OutPort("objects", MSG, ["perception", "pipeline"])
    inner_out.set_references([node_out])

    Link(MSG, inner_out, outer_out)

    assert outer_out.is_global
    for port in (node_out, inner_out, outer_out):
        assert port.get_topic() == "/global/objects"


def test_input_reference_added_late_takes_topic():
    node_a = InPort("pointcloud", MSG, ["perception", "pipeline", "a"])
    node_b = InPort("pointcloud", MSG, ["perception", "pipeline", "b"])
    shared_in = InPort("pointcloud", MSG, ["perception", "pipeline"])
    source = OutPort("pointcloud", MSG, ["sensing", "lidar"])

    Link(MSG, shared_in, node_a)
    Link(MSG, source, shared_in)
    Link(MSG, shared_in, node_b)

    for port in (shared_in, node_a, node_b):
        assert port.get_topic() == "/sensing/lidar/pointcloud"


def test_module_output_names_topic_regardless_of_link_order():
    publisher = OutPort("status", MSG, ["vehicle", "interface"])
    consumer = InPort("status", MSG, ["vehicle", "converter"])
    module_out = OutPort("status", MSG, ["vehicle"])

    Link(MSG, publisher, consumer)
    Link(MSG, publisher, module_out)

    for port in (publisher, consumer, module_out):
        assert port.get_topic() == "/vehicle/status"


def test_interface_ports_hold_no_topic():
    node_in = InPort("pointcloud", MSG, ["perception", "filter"])
    module_in = InPort("pointcloud", MSG, ["perception"])
    node_out = OutPort("objects", MSG, ["perception", "merger"])
    module_out = OutPort("objects", MSG, ["perception"])

    Link(MSG, module_in, node_in)
    Link(MSG, node_out, module_out)

    assert module_in.own_topic == [] and module_out.own_topic == []
    assert module_in.topic == [] and node_in.topic == []
    assert module_out.topic is node_out.topic


def _ports(value, found):
    if isinstance(value, dict):
        if "port_path" in value:
            found.append(value)
        for item in value.values():
            _ports(item, found)
    elif isinstance(value, list):
        for item in value:
            _ports(item, found)
    return found


def test_shared_external_input_is_one_port(tmp_path):
    workspace = stage_case("module_pipeline", tmp_path)
    run = run_pipeline(workspace, "pipeline_pkg/Chain.system.yaml", tmp_path)

    topics = {}
    for port in _ports(run.structure("default"), []):
        assert port["topic"], f"{port['port_path']} has no topic"
        topics.setdefault(port["unique_id"], set()).add(tuple(port["topic"]))
    assert all(len(seen) == 1 for seen in topics.values())


def test_port_takes_a_role_of_its_side():
    assert InPort("a", "p/msg/A").role == "subscriber"
    assert OutPort("a", "p/msg/A").role == "publisher"
    with pytest.raises(ValidationError):
        InPort("a", "p/srv/A", role="server")
    with pytest.raises(ValidationError):
        OutPort("a", "p/msg/A", role="subscriber")


@pytest.mark.parametrize(
    "port_cls, role, event_type, remap_target",
    [
        (InPort, "subscriber", "on_input", "~/input/a"),
        (OutPort, "publisher", "to_output", "~/output/a"),
        (InPort, "client", None, "~/input/a"),
        (OutPort, "server", None, "~/output/a"),
    ],
)
def test_service_port_carries_no_event_and_the_default_remap_of_its_side(port_cls, role, event_type, remap_target):
    port = port_cls("a", "p/msg/A", ["n"], role=role)
    assert (port.event.type if port.event else None) == event_type
    assert port.remap_target == remap_target
    assert port_cls("a", "p/msg/A", ["n"], remap_target="~/b", role=role).remap_target == "~/b"


def test_service_ports_of_a_build_have_no_event_and_a_process_cannot_name_them(tmp_path):
    workspace = stage_case("module_services", tmp_path)
    run = run_pipeline(workspace, "services_pkg/Hub.system.yaml", tmp_path)

    def ports(instance):
        yield from instance.get("in_ports", []) + instance.get("out_ports", [])
        for child in instance.get("children", []):
            yield from ports(child)

    services = [port for port in ports(run.structure("default")["data"]) if port["role"] in ("server", "client")]
    assert services and all("event" not in port for port in services)

    consumer = workspace / "services_pkg" / "Consumer.node.yaml"
    consumer.write_text(consumer.read_text().replace("          - on_input: status", "          - on_input: set_mode"))
    with pytest.raises(Exception, match="Input event not found: set_mode"):
        run_pipeline(workspace, "services_pkg/Hub.system.yaml", tmp_path / "second")
