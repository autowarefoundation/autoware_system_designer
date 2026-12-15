// Unit tests for the wiring model, layout, overlays and flow topology of the E/E activity,
// over the exported record of a vehicle with composite ECUs, switches, buses,
// hung sensors and chained time sync domains, and over records without wiring.

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const DIAGRAMS = path.join(
  __dirname,
  "..",
  "..",
  "autoware_system_designer_studio",
  "web",
  "js",
  "diagrams",
);

global.window = { SD: {} };
global.document = { createElementNS: () => ({}) };
require(path.join(DIAGRAMS, "link_load.js"));
require(path.join(DIAGRAMS, "wiring_model.js"));
require(path.join(DIAGRAMS, "wiring_layout.js"));
require(path.join(DIAGRAMS, "wiring_diagram.js"));
require(path.join(DIAGRAMS, "unit_diagram.js"));
const wiring = global.window.SD.wiring;
const linkLoad = global.window.SD.linkLoad;

const RECORD = require(
  path.join(__dirname, "..", "data", "multi_ecu_ee_architecture.json"),
);

// Record of the format without wiring: devices carry their networks.
const DECLARED = {
  name: "Bridge",
  main_environment: "ecu_a/host",
  networks: [{ name: "vehicle", subnet: "172.30.87.0/24" }],
  devices: ["ecu_a", "ecu_b", "ecu_c"].map((name, i) => ({
    name,
    hardware: "x86_64",
    interfaces: [
      { name: "eth0", network: "vehicle", address: `172.30.87.1${i + 1}` },
    ],
    environments: [{ name: "host", daemon_port: 8781 + i }],
  })),
  environments: [],
};

const box = (layout, id) => layout.devices.find((d) => d.id === id);
const overlaps = (a, b) =>
  a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

test("bit rates shorten to a capacity label", () => {
  assert.equal(wiring.formatBitrate(10e9), "10G");
  assert.equal(wiring.formatBitrate(2.5e9), "2.5G");
  assert.equal(wiring.formatBitrate(500000), "500k");
  assert.equal(wiring.formatBitrate(null), "");
});

test("the model resolves parts to the device they lie in", () => {
  const model = wiring.model(RECORD);
  assert.equal(model.logical, false);
  assert.equal(model.owner("ecu_1.switch"), "ecu_1");
  assert.equal(model.owner("lidar_rear_upper"), "lidar_rear_upper");
  assert.deepEqual(
    model.parts.get("ecu_1").map((p) => p.id),
    ["ecu_1.switch"],
  );
  assert.deepEqual(wiring.deviceEnvironments(model, model.byId.get("ecu_1")), [
    "ecu_1/host",
  ]);
});

test("a record without wiring joins its devices by their networks", () => {
  const model = wiring.model(DECLARED);
  assert.equal(model.logical, true);
  assert.equal(
    model.devices.every((d) => d.role === "ecu"),
    true,
  );
  assert.deepEqual(
    model.connections.map((c) => [c.kind, c.name, c.endpoints.length]),
    [[wiring.KIND_NETWORK, "vehicle", 3]],
  );
  const layout = wiring.layout(model);
  assert.equal(layout.devices.length, 3);
  assert.equal(layout.wires.length, 1);
  assert.equal(layout.wires[0].ends.length, 3);
});

test("an empty record lays out to nothing", () => {
  const layout = wiring.layout(wiring.model({}));
  assert.equal(layout.devices.length, 0);
  assert.equal(Number.isFinite(layout.width + layout.height), true);
});

test("hosting devices form the core column, shared switches rails, the rest hangs beside it or sits before the rails", () => {
  const layout = wiring.layout(wiring.model(RECORD));
  const rows = Object.fromEntries(layout.devices.map((d) => [d.id, d.row]));
  ["ecu_1", "ecu_2", "ecu_3", "ecu_4", "ecu_5", "ecu_6"].forEach((id) =>
    assert.equal(rows[id], "core", id),
  );
  assert.deepEqual(
    layout.rails.map((rail) => rail.id),
    ["hub_10g", "hub_1g"],
  );
  assert.equal(rows.gnss, "above");
  // A switch wired to one core device hangs beside it with the devices behind it under the switch.
  assert.equal(rows.radar_gateway, "below");
  assert.equal(rows.radar_front_center, "below");
  assert.equal(box(layout, "gnss").x < layout.rails[0].x, true);
  assert.equal(layout.rails[1].x < box(layout, "ecu_1").x, true);
  assert.equal(box(layout, "ecu_2").y > box(layout, "ecu_1").y, true);
  assert.equal(box(layout, "radar_gateway").x > box(layout, "ecu_1").x, true);
  assert.equal(
    box(layout, "radar_front_center").y > box(layout, "radar_gateway").y,
    true,
  );
  assert.deepEqual(
    layout.parts.map((p) => [p.id, p.parent, p.bar]),
    [
      ["ecu_1.switch", "ecu_1", true],
      ["ecu_2.switch", "ecu_2", true],
    ],
  );
});

test("boxes hold finite coordinates and do not overlap", () => {
  const layout = wiring.layout(wiring.model(RECORD));
  const text = JSON.stringify(layout, (key, value) =>
    typeof value === "number" && !Number.isFinite(value) ? "BAD" : value,
  );
  assert.equal(text.includes("BAD"), false);
  layout.devices.forEach((a, i) =>
    layout.devices.slice(i + 1).forEach((b) => {
      assert.equal(overlaps(a, b), false, `${a.id} over ${b.id}`);
    }),
  );
  layout.devices.forEach((d) => {
    assert.equal(d.x >= 0 && d.x + d.w <= layout.width, true, d.id);
    assert.equal(d.y >= 0 && d.y + d.h <= layout.height, true, d.id);
  });
});

test("every connection between devices is a wire of axis-aligned runs ending on its devices", () => {
  const model = wiring.model(RECORD);
  const layout = wiring.layout(model);
  const external = model.connections.filter((c) => !c.internal);
  assert.deepEqual(
    layout.wires.map((w) => w.id).sort(),
    external.map((c) => c.id).sort(),
  );
  layout.wires.forEach((wire) => {
    assert.equal(wire.segments.length > 0, true, wire.id);
    wire.segments.forEach((s) =>
      assert.equal(s.x1 === s.x2 || s.y1 === s.y2, true, wire.id),
    );
    assert.equal(wire.ends.length, wire.connection.endpoints.length, wire.id);
  });
  // A device hung by a link sits straight beside its port.
  const hung = layout.wires.find((w) => w.id === "c19");
  assert.equal(hung.segments.length, 1);
  assert.equal(hung.segments[0].y1, hung.segments[0].y2);
  // The wiring inside a composite device is drawn in its box.
  assert.deepEqual(layout.innerStubs.map((s) => s.connection).sort(), [
    "c0",
    "c1",
    "c2",
    "c3",
  ]);
});

test("each wire keeps a capacity label, filled where the bit rate is known", () => {
  const layout = wiring.layout(wiring.model(RECORD));
  const label = (id) => layout.wires.find((w) => w.id === id).label;
  assert.equal(label("c4").text, "10G");
  assert.equal(label("c10").text, "1G");
  assert.equal(label("c28").text, "");
  assert.equal(label("c34").text, "vcu_can_1 · can · 500k");
  layout.wires.forEach((wire) => assert.notEqual(wire.label, null, wire.id));
});

test("a run passing over a rail or another wire's run is a crossing", () => {
  const layout = wiring.layout(wiring.model(RECORD));
  const [outer, inner] = layout.rails;
  const stub = layout.wires.find((w) => w.id === "c5").segments[0];
  assert.equal(inner.x > outer.x, true);
  assert.equal(
    layout.crossings.some((c) => c.y === stub.y1 && c.x === inner.x),
    true,
  );
  assert.equal(
    layout.crossings.some((c) => c.y === stub.y1 && c.x === outer.x),
    false,
  );
});

test("a time sync domain lights its paths and points at its members", () => {
  const model = wiring.model(RECORD);
  const layout = wiring.layout(model);
  const all = wiring.syncOverlay(model, layout, "");
  assert.deepEqual(
    all.badges.get("ecu_1").map((b) => b.text),
    ["GM ecus", "GM sensors_1"],
  );
  assert.deepEqual(
    all.badges.get("ecu_2").map((b) => b.text),
    ["GM sensors_2 ← ecus"],
  );
  assert.notEqual(all.lit.get("c10"), all.lit.get("c19"));

  const one = wiring.syncOverlay(model, layout, "sensors_2");
  assert.deepEqual([...one.lit.keys()].sort(), [
    "c23",
    "c24",
    "c25",
    "c26",
    "c3",
  ]);
  assert.equal(one.arrows.length, 4);
  const lidar = box(layout, "lidar_front_upper");
  assert.equal(
    one.arrows.some(
      (a) =>
        a.device === "lidar_front_upper" &&
        a.x === lidar.x &&
        a.dir === "right",
    ),
    true,
  );
  // A member behind a hung switch is entered from its side.
  const main = wiring.syncOverlay(model, layout, "sensors_1");
  assert.equal(
    main.arrows.find((a) => a.device === "radar_front_center").dir,
    "right",
  );
});

// Record of two ECUs with the analysis of one mode: a LiDAR feeding the main unit and
// topics both ways between the units, one of them without a rate.
const ANALYSED = {
  ...DECLARED,
  environments: [
    { id: "ecu_a/host", device: "ecu_a", compute_units: ["main"] },
    { id: "ecu_b/host", device: "ecu_b", compute_units: ["sub"] },
  ],
  peripherals: [
    {
      name: "lidar",
      device: "lidar",
      nodes: [
        {
          node: "/sensing/lidar",
          component: "sensing",
          compute_units: ["main"],
        },
      ],
      hosts: [],
      parameters: [],
    },
    {
      name: "vcu",
      device: "vcu",
      interface: "can1",
      nodes: [
        {
          node: "/vehicle/can/receiver",
          component: "vehicle",
          compute_units: ["sub"],
        },
        {
          node: "/vehicle/can/sender",
          component: "vehicle",
          compute_units: ["sub"],
        },
      ],
      hosts: [],
      parameters: [],
    },
  ],
  analysis: {
    default: {
      flows: [
        {
          id: "f0",
          kind: "peripheral",
          source: { kind: "peripheral", name: "lidar" },
          target: { kind: "compute_unit", name: "main" },
          nodes: ["/sensing/lidar"],
          bitrate: 2e8,
          unrated: 0,
          routes: [["c0"]],
        },
        {
          id: "f1",
          kind: "topics",
          source: { kind: "compute_unit", name: "main" },
          target: { kind: "compute_unit", name: "sub" },
          bitrate: 6.4e8,
          unrated: 0,
          routes: [["c1"]],
          topics: [
            {
              topic: "/points",
              frequency: 10,
              bitrate: 6.4e8,
            },
          ],
        },
        {
          id: "f2",
          kind: "topics",
          source: { kind: "compute_unit", name: "sub" },
          target: { kind: "compute_unit", name: "main" },
          bitrate: null,
          unrated: 1,
          routes: [["c1"]],
          topics: [{ topic: "/map" }],
        },
      ],
      loads: [
        {
          connection: "c1",
          load: 6.4e8,
          capacity: 1e9,
          utilization: 0.64,
          flows: ["f1"],
        },
      ],
      disconnected: ["vcu"],
    },
    can: {
      flows: [
        {
          id: "f0",
          kind: "peripheral",
          source: { kind: "peripheral", name: "vcu" },
          target: { kind: "compute_unit", name: "sub" },
          nodes: ["/vehicle/can/receiver", "/vehicle/can/sender"],
          bitrate: null,
          unrated: 1,
          routes: [],
        },
      ],
      loads: [],
      disconnected: ["lidar"],
    },
  },
};

test("a gateway node label keeps the last path segments that fit", () => {
  assert.equal(
    wiring.shortNode("/vehicle/j6/brake_can/socket_can_sender", 32),
    "j6/brake_can/socket_can_sender",
  );
  assert.equal(
    wiring.shortNode("/vehicle/j6/brake_can/socket_can_sender", 20),
    "socket_can_sender",
  );
  assert.equal(
    wiring.shortNode("/a/very_long_node_name_here", 10),
    "…name_here",
  );
});

const device = (id, role, extra = {}) => ({
  id,
  name: id,
  role,
  interfaces: [{ name: "e0" }, { name: "e1" }],
  environments: [],
  ...extra,
});

test("the environments of a device include those of parts at any depth", () => {
  const model = wiring.model({
    wiring: {
      devices: [
        device("ecu", "ecu", { environments: ["ecu/host"] }),
        device("board", "other", { parent: "ecu" }),
        device("soc", "other", { parent: "board", environments: ["soc/os"] }),
      ],
      connections: [],
    },
  });
  assert.deepEqual(wiring.deviceEnvironments(model, model.byId.get("ecu")), [
    "ecu/host",
    "soc/os",
  ]);
});

test("a bus with a rail among its ends ends on the rail", () => {
  const end = (id) => ({ device: id });
  const model = wiring.model({
    wiring: {
      devices: [device("a", "ecu"), device("b", "ecu"), device("sw", "switch")],
      connections: [
        { id: "l0", kind: "link", endpoints: [end("a"), end("sw")] },
        { id: "l1", kind: "link", endpoints: [end("b"), end("sw")] },
        { id: "can", kind: "bus", endpoints: [end("a"), end("sw")] },
      ],
    },
  });
  const layout = wiring.layout(model);
  const wire = layout.wires.find((w) => w.id === "can");
  assert.deepEqual(wire.ends.map((e) => e.owner).sort(), ["a", "sw"]);
  const rail = layout.rails.find((r) => r.id === "sw");
  const onRail = wire.ends.find((e) => e.owner === "sw");
  assert.equal(onRail.x, rail.x);
  assert.ok(rail.y1 <= onRail.y && onRail.y <= rail.y2);
  // The run from the rail to the bus passes under the core device, not through it.
  const core = box(layout, "a");
  assert.ok(onRail.y > core.y + core.h);
  wire.segments.forEach((s) => assert.ok(s.x1 === s.x2 || s.y1 === s.y2));
});

test("a link between two rails runs under the rails' runs to a bus", () => {
  const end = (id) => ({ device: id });
  const link = (id, a, b) => ({
    id,
    kind: "link",
    endpoints: [end(a), end(b)],
  });
  const model = wiring.model({
    wiring: {
      devices: [
        device("a", "ecu"),
        device("b", "ecu"),
        device("sw1", "switch"),
        device("sw2", "switch"),
      ],
      connections: [
        link("l0", "a", "sw1"),
        link("l1", "b", "sw1"),
        link("l2", "a", "sw2"),
        link("l3", "b", "sw2"),
        link("trunk", "sw1", "sw2"),
        {
          id: "can",
          kind: "bus",
          endpoints: [end("b"), end("sw1"), end("sw2")],
        },
      ],
    },
  });
  const layout = wiring.layout(model);
  const bus = layout.wires.find((w) => w.id === "can");
  const trunk = layout.wires.find((w) => w.id === "trunk");
  const onRails = bus.ends.filter((e) => e.owner.startsWith("sw"));
  const core = box(layout, "b");
  onRails.forEach((e) => assert.ok(e.y > core.y + core.h));
  const lowest = Math.max(...onRails.map((e) => e.y));
  trunk.ends.forEach((e) => assert.ok(e.y > lowest));
  assert.ok(layout.height > Math.max(...trunk.ends.map((e) => e.y)));
});

test("the runs of two rails to their buses keep a step apart", () => {
  const end = (id) => ({ device: id });
  const link = (id, a, b) => ({
    id,
    kind: "link",
    endpoints: [end(a), end(b)],
  });
  const model = wiring.model({
    wiring: {
      devices: [
        device("a", "ecu"),
        device("b", "ecu"),
        device("sw1", "switch"),
        device("sw2", "switch"),
      ],
      connections: [
        link("l0", "a", "sw1"),
        link("l1", "b", "sw1"),
        link("l2", "a", "sw2"),
        link("l3", "b", "sw2"),
        { id: "can1", kind: "bus", endpoints: [end("b"), end("sw1")] },
        { id: "can2", kind: "bus", endpoints: [end("b"), end("sw2")] },
      ],
    },
  });
  const layout = wiring.layout(model);
  const [y1, y2] = ["can1", "can2"].map(
    (id) =>
      layout.wires
        .find((w) => w.id === id)
        .ends.find((e) => e.owner.startsWith("sw")).y,
  );
  assert.ok(Math.abs(y1 - y2) >= 14);
  [y1, y2].forEach((y) =>
    layout.devices
      .filter((d) => d.id === "a" || d.id === "b")
      .forEach((d) => assert.ok(y < d.y || y > d.y + d.h)),
  );
});

test("devices hung by a bus with two ends on one device are placed once", () => {
  const model = wiring.model({
    wiring: {
      devices: [
        device("a", "ecu"),
        device("s1", "sensor"),
        device("s2", "sensor"),
      ],
      connections: [
        {
          id: "can",
          kind: "bus",
          endpoints: [
            { device: "a", interface: "e0" },
            { device: "a", interface: "e1" },
            { device: "s1" },
            { device: "s2" },
          ],
        },
      ],
    },
  });
  const layout = wiring.layout(model);
  const sensors = box(layout, "s1").w + box(layout, "s2").w;
  assert.ok(box(layout, "a").w < 2 * sensors);
});

// The vehicle's record with an analysis: a peripheral flow that loads c0 and
// a topic flow over c0 and c1.
const MEASURED = {
  ...RECORD,
  analysis: {
    default: {
      flows: [
        {
          id: "f0",
          kind: "peripheral",
          source: { kind: "peripheral", name: "lidar" },
          target: { kind: "compute_unit", name: "main" },
          bitrate: 1e8,
          unrated: 0,
          routes: [["c0"]],
        },
        {
          id: "f1",
          kind: "topics",
          source: { kind: "compute_unit", name: "main" },
          target: { kind: "compute_unit", name: "sub" },
          bitrate: null,
          unrated: 2,
          routes: [["c0", "c1"]],
          hops: [
            { connection: "c0", from: "ecu_1" },
            { connection: "c1", from: null },
          ],
          topics: [
            {
              topic: "/cloud",
              message_type: "T",
              frequency: 10,
              bitrate: null,
              publishers: ["/a", "/b"],
            },
            {
              topic: "/state",
              message_type: "T",
              frequency: 50,
              bitrate: null,
              publishers: ["/a"],
            },
          ],
        },
      ],
      loads: [
        {
          connection: "c0",
          load: 1e8,
          capacity: 1e10,
          utilization: 0.01,
          directions: [{ from: "lidar", load: 1e8 }],
          flows: ["f0"],
        },
      ],
      disconnected: [],
    },
  },
};

test("the bit rate of an output is its load in a measurement", () => {
  const bitrates = linkLoad.outputBitrates({
    sizes: new Map([
      ["/a|/cloud", { count: 20, mean_bytes: 100, bytes_per_s: 1000 }],
      ["/b|/cloud", { count: 5, mean_bytes: 50, bytes_per_s: 250.4 }],
      // A record without loads: the mean size at the output's rate.
      ["/a|/state", { count: 9, mean_bytes: 30 }],
      ["/a|/unrated", { count: 9, mean_bytes: 30 }],
    ]),
    outputRates: new Map([["/a|/state", 10]]),
  });
  assert.deepEqual(
    [...bitrates],
    [
      ["/a|/cloud", 8000],
      ["/b|/cloud", 2003],
      ["/a|/state", 2400],
    ],
  );
});

test("the peak of an output is the peak load of its record", () => {
  const peaks = linkLoad.outputPeaks({
    sizes: new Map([
      [
        "/a|/cloud",
        {
          count: 20,
          mean_bytes: 100,
          bytes_per_s: 1000,
          peak_bytes_per_s: 1500,
        },
      ],
      ["/a|/state", { count: 9, mean_bytes: 30, bytes_per_s: 10 }],
    ]),
    outputRates: new Map(),
  });
  assert.deepEqual([...peaks], [["/a|/cloud", 12000]]);
});

test("a measurement rates the topic flows and adds them to the loads of their hops", () => {
  const model = wiring.model(MEASURED);
  const capacity = model.connections.find((c) => c.id === "c1").bitrate;
  const rated = wiring.measuredAnalysis(
    model,
    "default",
    new Map([
      ["/a|/cloud", 3e8],
      ["/b|/cloud", 1e8],
      // Publishers of the topics on another unit stay out of the flow.
      ["/other|/cloud", 5e8],
      ["/other|/state", 5e8],
    ]),
  );
  const [declared, flow] = rated.flows;
  assert.equal(declared.bitrate, 1e8);
  assert.deepEqual([flow.bitrate, flow.unrated], [4e8, 1]);
  assert.deepEqual(
    flow.topics.map((t) => [t.topic, t.bitrate, !!t.measured]),
    [
      ["/cloud", 4e8, true],
      ["/state", null, false],
    ],
  );
  assert.deepEqual(rated.measured, { topics: 2, rated: 1 });
  assert.deepEqual([flow.peak, flow.topics[0].peak], [null, null]);
  // A peak of one publisher bounds the peak of its topic and flow, the others at their load.
  const peaked = wiring.measuredAnalysis(
    model,
    "default",
    new Map([
      ["/a|/cloud", 3e8],
      ["/b|/cloud", 1e8],
    ]),
    new Map([["/a|/cloud", 5e8]]),
  ).flows[1];
  assert.deepEqual(
    [peaked.bitrate, peaked.peak, peaked.topics[0].peak],
    [4e8, 6e8, 6e8],
  );
  // A link carries each sender on its own; the busiest gives its load.
  const link = rated.loads.get("c0");
  assert.equal(link.load, 4e8);
  assert.deepEqual(link.directions, [
    { from: "lidar", load: 1e8 },
    { from: "ecu_1", load: 4e8 },
  ]);
  assert.deepEqual(link.flows, ["f0", "f1"]);
  const second = rated.loads.get("c1");
  assert.deepEqual([second.load, second.flows], [4e8, ["f1"]]);
  assert.equal(second.utilization, capacity ? 4e8 / capacity : null);
  // The exported analysis keeps its values.
  assert.equal(model.analysis.get("default").loads.get("c0").load, 1e8);
  assert.equal(wiring.measuredAnalysis(model, "other", new Map()), null);
});

test("a measurement without the topics of a flow leaves the flow and the loads as exported", () => {
  const model = wiring.model(MEASURED);
  const rated = wiring.measuredAnalysis(model, "default", new Map());
  assert.deepEqual([rated.flows[1].bitrate, rated.flows[1].unrated], [null, 2]);
  assert.deepEqual([...rated.loads.keys()], ["c0"]);
  assert.deepEqual(rated.measured, { topics: 2, rated: 0 });
});

test("the width of a line grows by the decade of its bit rate", () => {
  assert.equal(linkLoad.width(null, 1.2, 1), 1.2);
  assert.equal(linkLoad.width(0, 1.2, 1), 1.2);
  assert.equal(linkLoad.width(1e4, 1.2, 1), 1.2);
  assert.equal(linkLoad.width(1e6, 1.2, 1), 3.2);
  assert.equal(linkLoad.width(1e12, 1.2, 1), 7.2);
  assert.equal(linkLoad.level(null), null);
  assert.equal(linkLoad.level(500), 0);
});

test("the bit rate of a topic is the sum of its outputs", () => {
  const topics = linkLoad.topicBitrates(
    new Map([
      ["/a|/cloud", 8000],
      ["/b|/cloud", 2000],
      ["/a|/state", 2400],
    ]),
  );
  assert.deepEqual(
    [...topics],
    [
      ["/cloud", 10000],
      ["/state", 2400],
    ],
  );
});

test("a connection carries the networks of its endpoint interfaces", () => {
  const model = wiring.model(RECORD);
  const carried = model.connections
    .map((c) => [c.id, wiring.connectionNetworks(model, c)])
    .filter(([, networks]) => networks.length);
  assert.ok(carried.length > 0);
  const [id, networks] = carried[0];
  const overlay = wiring.networkOverlay(model, networks[0]);
  assert.equal(overlay.lit.has(id), true);
  const members = wiring.networkMembers(model, networks[0]);
  assert.ok(members.length > 0);
  members.forEach((member) =>
    assert.equal(overlay.devices.has(model.owner(member.device)), true),
  );
  // Every network lit: each carrying connection takes one colour.
  const all = wiring.networkOverlay(model, "");
  carried.forEach(([connection]) =>
    assert.equal(all.lit.has(connection), true),
  );
});

// Flows over the vehicle's wiring: a LiDAR behind the switches of two ECUs, a
// radar behind a gateway, a controller on a bus, and topics both ways over a hub.
const ROUTED = {
  ...RECORD,
  peripherals: [
    { name: "lidar", device: "lidar_front_upper", nodes: [], hosts: [] },
    { name: "radar", device: "radar_front_left", nodes: [], hosts: [] },
    { name: "vcu", device: "vcu", interface: "can1", nodes: [], hosts: [] },
  ],
  analysis: {
    default: {
      flows: [
        {
          id: "f0",
          kind: "peripheral",
          source: { kind: "peripheral", name: "lidar" },
          target: { kind: "compute_unit", name: "main_ecu" },
          nodes: ["/sensing/lidar"],
          bitrate: 2e8,
          routes: [["c0", "c18", "c23"]],
        },
        {
          id: "f1",
          kind: "peripheral",
          source: { kind: "peripheral", name: "radar" },
          target: { kind: "compute_unit", name: "main_ecu" },
          nodes: ["/sensing/radar"],
          bitrate: 1e6,
          routes: [["c0", "c27", "c29"]],
        },
        {
          id: "f2",
          kind: "peripheral",
          source: { kind: "peripheral", name: "vcu" },
          target: { kind: "compute_unit", name: "vehicle_ecu" },
          nodes: ["/vehicle/receiver", "/vehicle/sender"],
          bitrate: null,
          routes: [["c34"]],
        },
        {
          id: "f3",
          kind: "topics",
          source: { kind: "compute_unit", name: "main_ecu" },
          target: { kind: "compute_unit", name: "camera_ecu_1" },
          bitrate: 3e6,
          hops: [
            { connection: "c4", from: "ecu_1" },
            { connection: "c6", from: "hub_10g" },
          ],
          topics: [],
        },
        {
          id: "f4",
          kind: "topics",
          source: { kind: "compute_unit", name: "vehicle_ecu" },
          target: { kind: "compute_unit", name: "camera_ecu_1" },
          bitrate: 1e6,
          hops: [
            { connection: "c4", from: "ecu_1" },
            { connection: "c6", from: "hub_10g" },
          ],
          topics: [],
        },
        {
          id: "f5",
          kind: "topics",
          source: { kind: "compute_unit", name: "camera_ecu_1" },
          target: { kind: "compute_unit", name: "main_ecu" },
          bitrate: null,
          hops: [
            { connection: "c6", from: "ecu_3" },
            { connection: "c4", from: "hub_10g" },
          ],
          topics: [],
        },
        {
          id: "f6",
          kind: "topics",
          source: { kind: "compute_unit", name: "main_ecu" },
          target: { kind: "compute_unit", name: "vehicle_ecu" },
          bitrate: 5e5,
          local: true,
          routes: [[]],
          topics: [],
        },
      ],
      loads: [],
      disconnected: [],
    },
  },
};

const routed = () => {
  const model = wiring.model(ROUTED);
  const flows = model.analysis.get("default").flows;
  return { model, flows, topology: wiring.flowTopology(model, flows) };
};
const way = (topology, key) =>
  topology.paths
    .get(key)
    .map(
      (step) =>
        `${topology.segments.get(step.segment).kind}:${wiring.anchorName(topology, step.to)}`,
    );

test("a flow goes over the ports, switches and buses of its route", () => {
  const { topology } = routed();
  // A peripheral's route is listed from its host and walked from the peripheral.
  assert.deepEqual(way(topology, "p:lidar>main_ecu"), [
    "link:ecu_2.switch.p1",
    "through:ecu_2.switch.link",
    "link:ecu_1.switch.link",
    "through:ecu_1.switch.cpu0",
    "link:ecu_1.eth4",
    "inside:/sensing/lidar",
  ]);
  assert.deepEqual(way(topology, "p:radar>main_ecu").slice(0, 3), [
    "link:radar_gateway",
    "through:radar_gateway",
    "link:ecu_1.switch.p5",
  ]);
  // A bus is met by a tap each side, and the flow forks to its gateway nodes.
  assert.deepEqual(way(topology, "p:vcu>vehicle_ecu"), [
    "tap:vcu_can_1",
    "tap:ecu_1.can10",
    "inside:/vehicle/receiver",
    "inside:/vehicle/sender",
  ]);
  assert.deepEqual(way(topology, "u:main_ecu>camera_ecu_1"), [
    "inside:ecu_1.eth6",
    "link:hub_10g",
    "through:hub_10g",
    "link:ecu_3.eth11",
    "inside:camera_ecu_1",
  ]);
  assert.deepEqual(way(topology, "u:main_ecu>vehicle_ecu"), [
    "local:vehicle_ecu",
  ]);
  const held = topology.nodes.get("switch:ecu_1.switch");
  assert.equal(held.inside, "ecu_1");
  assert.equal(topology.nodes.get("switch:hub_10g").inside, null);
  assert.equal(topology.nodes.get("switch:hub_10g").topics, true);
  assert.equal(held.topics, undefined);
});

// The routed record with its flows replaced, and extra devices, connections and peripherals.
const rerouted = ({ flows, devices = [], connections = [], peripherals }) =>
  wiring.model({
    ...ROUTED,
    wiring: {
      ...RECORD.wiring,
      devices: [...RECORD.wiring.devices, ...devices],
      connections: [
        ...RECORD.wiring.connections.map(
          (c) => connections.find((changed) => changed.id === c.id) || c,
        ),
        ...connections.filter(
          (added) => !RECORD.wiring.connections.some((c) => c.id === added.id),
        ),
      ],
    },
    peripherals: peripherals || ROUTED.peripherals,
    analysis: { default: { flows, loads: [], disconnected: [] } },
  });
const peripheralFlow = (id, name, target, extra) => ({
  id,
  kind: "peripheral",
  source: { kind: "peripheral", name },
  target: { kind: "compute_unit", name: target },
  nodes: [],
  ...extra,
});

test("a peripheral flow goes each of its routes at the rate of the interface sending on it", () => {
  const model = rerouted({
    peripherals: [{ name: "vcu", device: "vcu", nodes: [], hosts: [] }],
    flows: [
      peripheralFlow("f0", "vcu", "vehicle_ecu", {
        bitrate: 4e5,
        routes: [["c34"], ["c35"]],
        route_rates: [1e5, 3e5],
      }),
    ],
  });
  const shape = wiring.unitLayout(model, "default");
  const { topology } = shape;
  const tapOf = (name) =>
    [...topology.segments.values()].find(
      (segment) =>
        segment.kind === "tap" &&
        [segment.a.node, segment.b.node].includes(`peripheral:vcu.${name}`),
    );
  const sent = (tap) =>
    ["ab", "ba"].map((lane) => tap.lanes[lane].rate).find((rate) => rate);
  assert.equal(sent(tapOf("can1")), 1e5);
  assert.equal(sent(tapOf("can2")), 3e5);
  assert.deepEqual(
    way(topology, "p:vcu>vehicle_ecu").filter((step) => step.startsWith("tap")),
    ["tap:vcu_can_1", "tap:ecu_1.can10", "tap:vcu_can_2", "tap:ecu_1.can20"],
  );
  // Each interface is a row of the device's box with a line of its own.
  const box = shape.peripherals.find((item) => item.id === "vcu");
  assert.deepEqual(box.rows.map((row) => `${row.id}.${row.interface}`).sort(), [
    "vcu.can1",
    "vcu.can2",
  ]);
  ["can1", "can2"].forEach((name) =>
    assert.equal(
      shape.lines.filter((line) => line.id === tapOf(name).id).length,
      1,
    ),
  );
  // A bus lights the way over it alone.
  const tones = wiring.flowTones(topology, { type: "connection", id: "c34" });
  const steps = topology.paths.get("p:vcu>vehicle_ecu");
  assert.deepEqual(
    tones.get("p:vcu>vehicle_ecu").map((tone) => tone !== null),
    steps.map((step) => step.way === 0),
  );
  const lit = [...wiring.litRates(topology, tones).keys()];
  assert.equal(
    lit.some((lane) => lane.startsWith(tapOf("can1").id)),
    true,
  );
  assert.equal(
    lit.some((lane) => lane.startsWith(tapOf("can2").id)),
    false,
  );
});

test("the taps of a bus are marked by the load of all its senders", () => {
  const model = rerouted({
    devices: [
      {
        id: "brake",
        name: "brake",
        role: "actuator",
        interfaces: [{ name: "can", type: "can" }],
        environments: [],
      },
    ],
    connections: [
      {
        ...RECORD.wiring.connections.find((c) => c.id === "c34"),
        endpoints: [
          { device: "ecu_1", interface: "can10" },
          { device: "vcu", interface: "can1" },
          { device: "brake", interface: "can" },
        ],
      },
    ],
    peripherals: [
      { name: "vcu", device: "vcu", interface: "can1", nodes: [], hosts: [] },
      { name: "brake", device: "brake", nodes: [], hosts: [] },
    ],
    flows: [
      peripheralFlow("f0", "vcu", "vehicle_ecu", {
        bitrate: 3e5,
        routes: [["c34"]],
      }),
      peripheralFlow("f1", "brake", "main_ecu", {
        bitrate: 3e5,
        routes: [["c34"]],
      }),
    ],
  });
  const shape = wiring.unitLayout(model, "default");
  // Each sender is at 0.6 of the bus, the two together over it.
  assert.equal(shape.topology.busLoads.get("c34"), 6e5);
  const taps = shape.lines.filter((line) => line.kind === "tap");
  assert.equal(taps.length, 3);
  assert.deepEqual([...new Set(taps.map((line) => line.load))], ["over"]);
});

test("a peripheral on a part of its unit's device sends from the part", () => {
  const model = rerouted({
    devices: [
      {
        id: "ecu_1.imu",
        name: "imu",
        parent: "ecu_1",
        role: "sensor",
        interfaces: [{ name: "eth" }],
        environments: [],
      },
    ],
    connections: [
      {
        id: "c90",
        kind: "link",
        type: "ethernet",
        endpoints: [
          { device: "ecu_1.switch", interface: "p6" },
          { device: "ecu_1.imu", interface: "eth" },
        ],
      },
    ],
    peripherals: [{ name: "imu", device: "ecu_1.imu", nodes: [], hosts: [] }],
    flows: [
      peripheralFlow("f0", "imu", "main_ecu", {
        bitrate: 1e6,
        routes: [["c0", "c90"]],
      }),
    ],
  });
  const flows = model.analysis.get("default").flows;
  const topology = wiring.flowTopology(model, flows);
  assert.equal(
    topology.paths.get("p:imu>main_ecu")[0].from.node,
    "peripheral:ecu_1.imu.eth",
  );
  assert.deepEqual(way(topology, "p:imu>main_ecu"), [
    "link:ecu_1.switch.p6",
    "through:ecu_1.switch.cpu0",
    "link:ecu_1.eth4",
    "inside:main_ecu",
  ]);
});

test("a segment sums the flows of each direction", () => {
  const { topology } = routed();
  const link = [...topology.segments.values()].find(
    (segment) => segment.connection === "c4",
  );
  const out = link.a.node === "port:ecu_1.eth6" ? "ab" : "ba";
  const back = out === "ab" ? "ba" : "ab";
  assert.equal(link.lanes[out].rate, 4e6);
  assert.deepEqual(
    link.lanes[out].flows.map((flow) => flow.id),
    ["f3", "f4"],
  );
  assert.equal(link.lanes[back].rate, null);
  assert.equal(link.lanes[back].unrated, 1);
  // The flows of a selection and the rate they take of each line.
  const one = wiring.flowTones(topology, {
    type: "flow",
    id: "u:vehicle_ecu>camera_ecu_1",
  });
  assert.equal(wiring.litRates(topology, one).get(`${link.id}|${out}`), 1e6);
  assert.equal(wiring.litRates(topology, one).has(`${link.id}|${back}`), false);
  const unit = wiring.flowTones(topology, { type: "unit", id: "camera_ecu_1" });
  assert.deepEqual([...unit.keys()].sort(), [
    "u:camera_ecu_1>main_ecu",
    "u:main_ecu>camera_ecu_1",
    "u:vehicle_ecu>camera_ecu_1",
  ]);
  const rates = wiring.litRates(topology, unit);
  assert.equal(rates.get(`${link.id}|${out}`), 4e6);
  assert.equal(rates.get(`${link.id}|${back}`), null);
  const carried = wiring.flowTones(topology, { type: "connection", id: "c34" });
  assert.deepEqual([...carried.keys()], ["p:vcu>vehicle_ecu"]);
  assert.equal(
    wiring.flowTones(topology, { type: "segment", id: link.id }).size,
    3,
  );
});

test("a selection lights its flows in the tone of their direction", () => {
  const { model, topology } = routed();
  const tones = (selection) =>
    new Map(
      [...wiring.flowTones(topology, selection)].map(([key, steps]) => [
        key,
        [...new Set(steps)].join(">"),
      ]),
    );
  // A unit: the flows from it go out, those to it come in.
  assert.deepEqual([...tones({ type: "unit", id: "camera_ecu_1" })].sort(), [
    ["u:camera_ecu_1>main_ecu", "out"],
    ["u:main_ecu>camera_ecu_1", "in"],
    ["u:vehicle_ecu>camera_ecu_1", "in"],
  ]);
  // A device with units takes the flows of its units, a peripheral's device those it sends.
  const device = tones({ type: "device", id: "ecu_1" });
  assert.equal(device.get("u:main_ecu>camera_ecu_1"), "out");
  assert.equal(device.get("u:camera_ecu_1>main_ecu"), "in");
  assert.equal(device.get("p:lidar>main_ecu"), "in");
  assert.equal(
    tones({ type: "device", id: "vcu" }).get("p:vcu>vehicle_ecu"),
    "out",
  );
  // A switch and a bus: every flow through them comes in up to them and goes out after.
  const hub = tones({ type: "device", id: "hub_10g" });
  assert.equal(hub.get("u:main_ecu>camera_ecu_1"), "in>out");
  assert.equal(hub.has("p:vcu>vehicle_ecu"), false);
  const hubSteps = wiring
    .flowTones(topology, { type: "device", id: "hub_10g" })
    .get("u:main_ecu>camera_ecu_1");
  const arrival = topology.paths
    .get("u:main_ecu>camera_ecu_1")
    .findIndex((step) => step.to.node === "switch:hub_10g");
  assert.deepEqual(
    hubSteps.map((tone) => tone === "in"),
    hubSteps.map((_, index) => index <= arrival),
  );
  assert.equal(
    tones({ type: "connection", id: "c34" }).get("p:vcu>vehicle_ecu"),
    "in>out",
  );
  // A link names its directions from its device port: out away from it, in towards it.
  const link = [...topology.segments.values()].find(
    (segment) => segment.connection === "c4",
  );
  const leaving = link.a.node === "port:ecu_1.eth6" ? "ab" : "ba";
  assert.equal(wiring.laneTones(topology, link)[leaving], "out");
  const over = tones({ type: "segment", id: link.id });
  assert.equal(over.get("u:main_ecu>camera_ecu_1"), "out");
  assert.equal(over.get("u:camera_ecu_1>main_ecu"), "in");
  assert.deepEqual(
    wiring.toneNames(topology, { type: "segment", id: link.id }),
    {
      out: "ecu_1.eth6 → hub_10g",
      in: "hub_10g → ecu_1.eth6",
    },
  );
  // A port: out of its device and into it.
  const port = tones({ type: "port", id: "port:ecu_1.eth6" });
  assert.deepEqual([...over].sort(), [...port].sort());
  assert.deepEqual(
    wiring.toneNames(topology, { type: "port", id: "port:ecu_1.eth6" }),
    { out: "out of ecu_1", in: "into ecu_1" },
  );
  // Each tone takes its own width of a line.
  const { scale, lines } = wiring.unitLayout(model, "default");
  const widths = wiring.toneWidths(
    topology,
    wiring.flowTones(topology, { type: "unit", id: "camera_ecu_1" }),
    scale,
  );
  const back = leaving === "ab" ? "ba" : "ab";
  // Both flows that leave the device by the link head for the unit.
  assert.deepEqual(widths.get(`${link.id}|${leaving}`), {
    in: lines.find((line) => line.id === link.id && line.lane === leaving)
      .width,
    out: 0,
  });
  assert.equal(widths.get(`${link.id}|${back}`).in, 0);
  assert.ok(widths.get(`${link.id}|${back}`).out > 0);
  assert.equal(wiring.flowTones(topology, null).size, 0);
});

test("the share of a line is the width of the sources of its lit flows", () => {
  const { model, topology } = routed();
  const { scale, lines } = wiring.unitLayout(model, "default");
  const link = [...topology.segments.values()].find(
    (segment) => segment.connection === "c4",
  );
  const widthOf = (lane) =>
    lines.find((line) => line.id === link.id && line.lane === lane).width;
  const out = ["ab", "ba"].find((lane) => link.lanes[lane].rate === 4e6);
  const back = out === "ab" ? "ba" : "ab";
  const one = wiring.flowTones(topology, {
    type: "flow",
    id: "u:vehicle_ecu>camera_ecu_1",
  });
  const total = (widths, lane) => {
    const held = widths.get(`${link.id}|${lane}`);
    return held.in + held.out;
  };
  const share = total(wiring.toneWidths(topology, one, scale), out);
  assert.equal(share, scale.width(1e6));
  assert.ok(share <= widthOf(out));
  // All flows of a line take its whole width, an unrated one the least.
  const all = wiring.flowTones(topology, { type: "segment", id: link.id });
  const widths = wiring.toneWidths(topology, all, scale);
  assert.equal(total(widths, out), widthOf(out));
  assert.equal(total(widths, back), scale.width(null));
});

test("flows diagram: devices hold their units, ports and switches, with the switches and buses between them beside", () => {
  const { model } = routed();
  const shape = wiring.unitLayout(model, "default");
  const main = shape.devices.find((d) => d.id === "ecu_1");
  const unit = shape.units.find((u) => u.id === "main_ecu");
  assert.deepEqual(
    unit.ports.map((p) => p.node),
    ["/sensing/lidar", "/sensing/radar"],
  );
  // Hardware traffic enters on the left edge, topics leave on the right.
  const port = (id) => shape.ports.find((p) => p.id === id);
  assert.equal(port("port:ecu_1.can10").x, main.x);
  assert.equal(port("port:ecu_1.eth6").x, main.x + main.w);
  const held = shape.parts.find((p) => p.id === "ecu_1.switch");
  assert.equal(held.x, main.x);
  assert.deepEqual(held.ports.map((p) => p.name).sort(), [
    "cpu0",
    "link",
    "p5",
  ]);
  // The device's own port to its switch lies between the switch and the units.
  const inner = port("port:ecu_1.eth4");
  assert.ok(inner.x > held.x + held.w && inner.x < unit.x);
  const node = (label) => shape.infra.find((i) => i.label === label);
  assert.ok(node("radar_gateway").x + node("radar_gateway").w < main.x);
  assert.ok(node("vcu_can_1").x < main.x);
  assert.equal(node("vcu_can_1").kind, "bus");
  assert.ok(node("hub_10g").x > main.x + main.w);
  // A peripheral lies level with the port it reaches the devices by.
  const box = (id) => shape.peripherals.find((p) => p.id === id);
  assert.equal(box("vcu").y + box("vcu").h / 2, port("port:ecu_1.can10").y);
  // The switch of a device without units stands between the devices as any other.
  assert.ok(node("ecu_2.switch").x + node("ecu_2.switch").w < main.x);
  const link = held.ports.find((p) => p.name === "link");
  assert.equal(box("lidar").y + box("lidar").h / 2, link.y);
  [...shape.devices, ...shape.units, ...shape.parts, ...shape.infra].forEach(
    (item) =>
      [item.x, item.y, item.w, item.h].forEach((value) =>
        assert.ok(Number.isFinite(value)),
      ),
  );
  shape.lines.forEach((line) => assert.doesNotMatch(line.d, /NaN|undefined/));
});

test("flows diagram: peripherals bound to one device are rows of its box, with one line per interface", () => {
  const extra = (id, name, connection, target) => ({
    id,
    kind: "peripheral",
    source: { kind: "peripheral", name },
    target: { kind: "compute_unit", name: target },
    nodes: [],
    bitrate: 2e5,
    routes: [[connection]],
  });
  const model = wiring.model({
    ...ROUTED,
    peripherals: [
      ...ROUTED.peripherals,
      { name: "vcu_backup", device: "vcu", interface: "can2", nodes: [] },
      { name: "vcu_mirror", device: "vcu", interface: "can1", nodes: [] },
    ],
    analysis: {
      default: {
        ...ROUTED.analysis.default,
        flows: [
          ...ROUTED.analysis.default.flows.map((flow) =>
            flow.id === "f2" ? { ...flow, bitrate: 2e5 } : flow,
          ),
          extra("f7", "vcu_backup", "c35", "vehicle_ecu"),
          extra("f8", "vcu_mirror", "c34", "main_ecu"),
        ],
      },
    },
  });
  const shape = wiring.unitLayout(model, "default");
  const shared = shape.peripherals.find((p) => p.id === "vcu");
  assert.equal(shared.shared, true);
  assert.deepEqual(
    shared.rows.map((row) => `${row.id}.${row.interface}`).sort(),
    ["vcu.can1", "vcu_backup.can2", "vcu_mirror.can1"],
  );
  // The interface two peripherals send by is one node with one line, its rate counted once.
  const { topology } = shape;
  assert.deepEqual(topology.nodes.get("peripheral:vcu.can1").peripherals, [
    "vcu",
    "vcu_mirror",
  ]);
  assert.deepEqual(shared.senders.map((span) => span.id).sort(), [
    "peripheral:vcu.can1",
    "peripheral:vcu.can2",
  ]);
  const tap = [...topology.segments.values()].find(
    (segment) =>
      segment.kind === "tap" &&
      [segment.a.node, segment.b.node].includes("peripheral:vcu.can1"),
  );
  const lane = ["ab", "ba"].find((l) => tap.lanes[l].flows.length);
  assert.equal(tap.lanes[lane].flows.length, 2);
  assert.equal(tap.lanes[lane].rate, 2e5);
  const both = wiring.flowTones(topology, { type: "segment", id: tap.id });
  assert.equal(wiring.litRates(topology, both).get(`${tap.id}|${lane}`), 2e5);
  assert.equal(shape.lines.filter((line) => line.id === tap.id).length, 1);
  assert.ok(
    shared.rows.every((row) => row.y > shared.y && row.y < shared.y + shared.h),
  );
  assert.equal(shape.peripherals.filter((p) => p.shared).length, 1);
  // Boxes of one side keep clear of each other.
  const boxes = [...shape.peripherals].sort((a, b) => a.y - b.y);
  boxes
    .slice(1)
    .forEach((item, index) =>
      assert.ok(item.y >= boxes[index].y + boxes[index].h),
    );
});

test("flows diagram: a line per direction with its width from the rate and its load from the capacity", () => {
  const { model, topology } = routed();
  const shape = wiring.unitLayout(model, "default");
  const link = [...topology.segments.values()].find(
    (segment) => segment.connection === "c4",
  );
  const lanes = shape.lines.filter((line) => line.id === link.id);
  assert.equal(lanes.length, 2);
  const rated = lanes.find((line) => !line.unrated);
  const unrated = lanes.find((line) => line.unrated);
  assert.equal(rated.rate, 4e6);
  assert.equal(unrated.width, shape.scale.least);
  assert.ok(rated.width >= unrated.width);
  assert.notEqual(rated.shape.y2, unrated.shape.y1);
  assert.match(
    rated.title,
    /^ecu_1\.eth6 → hub_10g: 4M\n.*capacity 10G\n2 flows$/,
  );
  const label = shape.labels.find((item) => item.id === link.id);
  assert.deepEqual(
    label.parts.map((part) => `${part.arrow} ${part.text}`).sort(),
    ["← +1?", "→ 4M"],
  );
  // A bus near its capacity marks the lines of its taps.
  const busy = wiring.model({
    ...ROUTED,
    analysis: {
      default: {
        ...ROUTED.analysis.default,
        flows: ROUTED.analysis.default.flows.map((flow) =>
          flow.id === "f2" ? { ...flow, bitrate: 4e5 } : flow,
        ),
      },
    },
  });
  const taps = wiring
    .unitLayout(busy, "default")
    .lines.filter((line) => line.kind === "tap");
  assert.deepEqual(
    taps.map((line) => line.load),
    ["busy", "busy"],
  );
});

test("flows diagram: a line is as wide as the rates of its sources together on the scale", () => {
  const { model, topology } = routed();
  const shape = wiring.unitLayout(model, "default");
  // The busiest line carries the LiDAR and the radar into the device's own port.
  assert.equal(shape.scale.most, 2.01e8);
  const widthOf = (test) => {
    const segment = [...topology.segments.values()].find(test);
    return shape.lines.find((line) => line.id === segment.id).width;
  };
  const lidar = widthOf((segment) => segment.connection === "c18");
  const radar = widthOf((segment) => segment.connection === "c27");
  const merged = widthOf((segment) => segment.connection === "c0");
  // The rate nine in ten of the rated lines stay within takes the reference width.
  const rates = shape.lines
    .map((line) => line.rate)
    .filter((rate) => rate > 0)
    .sort((a, b) => a - b);
  assert.equal(shape.scale.reference, rates[Math.ceil(0.9 * rates.length) - 1]);
  assert.equal(shape.scale.span(shape.scale.reference), 16);
  assert.equal(shape.scale.span(2 * shape.scale.reference), 32);
  assert.equal(lidar, shape.scale.width(2e8));
  assert.equal(merged, shape.scale.width(2.01e8));
  assert.ok(Math.abs(merged - (lidar * 2.01) / 2) < 1e-9);
  // A small or unknown rate keeps a least width.
  assert.equal(radar, shape.scale.width(null));
  assert.ok(radar > shape.scale.width(2.01e8) / 201);
  // A source takes the share of its rate of its line.
  const c0 = [...topology.segments.values()].find((s) => s.connection === "c0");
  const bands = [
    ...shape.lines.find((line) => line.id === c0.id).bands.values(),
  ].map((band) => band.width);
  assert.ok(Math.abs(Math.max(...bands) - (merged * 200) / 201) < 1e-9);
  assert.deepEqual(linkLoad.roundRates(2.57e9, 4), [2e9, 1e9, 5e8, 2e8]);
  assert.deepEqual(linkLoad.roundRates(0, 4), []);
});

test("flows diagram: the ends of the lines at a point stack side by side and turns keep their own channels", () => {
  const { model } = routed();
  {
    const { lines } = wiring.unitLayout(model, "default");
    // Ends by the point and the side they leave it to.
    const stacks = new Map();
    const hold = (x, y, side, half) => {
      const id = `${Math.round(x)}|${side}`;
      if (!stacks.has(id)) stacks.set(id, []);
      stacks.get(id).push([y - half, y + half]);
    };
    lines.forEach((line) => {
      const { shape, span: width } = line;
      const side = (from, to) => shape.facing || Math.sign(to - from);
      hold(shape.x1, shape.y1, side(shape.x1, shape.x2), width / 2);
      hold(shape.x2, shape.y2, side(shape.x2, shape.x1), width / 2);
    });
    stacks.forEach((ends) => {
      ends.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
      ends
        .slice(1)
        .forEach(([top], index) => assert.ok(top >= ends[index][1] - 1e-6));
    });
    const turns = lines.filter((line) => line.shape.turn);
    assert.ok(turns.length > 1);
    turns.forEach((a, index) =>
      turns.slice(index + 1).forEach((b) => {
        const span = ({ shape, width }) => [
          Math.min(shape.y1, shape.y2) - width / 2,
          Math.max(shape.y1, shape.y2) + width / 2,
        ];
        const [aTop, aBottom] = span(a);
        const [bTop, bBottom] = span(b);
        const beside =
          a.shape.x1 === b.shape.x1 && a.shape.facing === b.shape.facing;
        if (!beside || aBottom <= bTop + 1e-6 || bBottom <= aTop + 1e-6) return;
        assert.ok(
          Math.abs(a.shape.x - b.shape.x) >= (a.width + b.width) / 2 - 1e-6,
        );
      }),
    );
  }
});

test("flows diagram: a source keeps a band of its own in every line, where the lines before it bring it", () => {
  const { model } = routed();
  const { lines, topology, scale } = wiring.unitLayout(model, "default");
  const lineOf = new Map(lines.map((l) => [`${l.id}|${l.lane}`, l]));
  // Height of a band at an end of its line; along a turn its outer side is up at the
  // start of a line that falls.
  const at = (line, band, end) => {
    const { shape } = line;
    const falls = shape.y2 > shape.y1 ? 1 : -1;
    const sign = !shape.turn ? 1 : end === "start" ? -falls : falls;
    return (end === "start" ? shape.y1 : shape.y2) + sign * band.offset;
  };
  let merged = 0;
  lines.forEach((line) => {
    const lane = topology.segments.get(line.id).lanes[line.lane];
    assert.deepEqual(
      [...line.bands.keys()].sort(),
      [...lane.sources.keys()].sort(),
    );
    const bands = [...line.bands.values()].sort((a, b) => a.offset - b.offset);
    let edge = -line.span / 2;
    bands.forEach((band) => {
      assert.ok(Math.abs(band.offset - band.width / 2 - edge) < 1e-6);
      edge += band.width;
    });
    assert.ok(Math.abs(edge - line.span / 2) < 1e-6);
    if (bands.length > 1) merged += 1;
  });
  assert.ok(merged > 0);
  // The band of a source starts where the band of the line before ends.
  let joined = 0;
  topology.paths.forEach((path) =>
    path.forEach((step) => {
      const before = path.find(
        (item) =>
          item.way === step.way &&
          wiring.anchorKey(item.to) === wiring.anchorKey(step.from),
      );
      const bus = [step.from, step.to, before?.from]
        .filter(Boolean)
        .some((anchor) => topology.nodes.get(anchor.node).kind === "bus");
      if (!before || bus) return;
      const line = lineOf.get(`${step.segment}|${step.lane}`);
      const feeder = lineOf.get(`${before.segment}|${before.lane}`);
      const sent = topology.segments.get(before.segment).lanes[before.lane];
      const taken = topology.segments.get(step.segment).lanes[step.lane];
      // Lines of the same sources, so their stacks at the point are level.
      if (sent.sources.size !== taken.sources.size) return;
      joined += 1;
      assert.ok(
        Math.abs(
          at(feeder, feeder.bands.get(step.source), "end") -
            at(line, line.bands.get(step.source), "start"),
        ) < 1e-6,
      );
    }),
  );
  assert.ok(joined > 0);

  // The lit sources fill their own bands, neighbours of one tone as one run.
  const wide = lines.find((line) => line.bands.size > 1);
  const [first, second] = [...wide.bands]
    .sort(([, a], [, b]) => a.offset - b.offset)
    .map(([source]) => source);
  const none = new Set();
  const [run] = wiring.litRuns(wide.bands, {
    in: none,
    out: new Set([second]),
  });
  assert.equal(run.tone, "out");
  assert.ok(Math.abs(run.offset - wide.bands.get(second).offset) < 1e-9);
  assert.ok(Math.abs(run.width - wide.bands.get(second).width) < 1e-9);
  const both = wiring.litRuns(wide.bands, {
    in: none,
    out: new Set([first, second]),
  });
  assert.equal(both.length, 1);
  assert.ok(
    Math.abs(
      both[0].width -
        wide.bands.get(first).width -
        wide.bands.get(second).width,
    ) < 1e-6,
  );
  const split = wiring.litRuns(wide.bands, {
    in: new Set([first]),
    out: new Set([first]),
  });
  assert.deepEqual(
    split.map((item) => item.tone),
    ["in", "out"],
  );
  assert.ok(scale.width(1) > 0);
});

test("flows diagram: a point stacks the lines into its box apart from those out of it, and the ways through a switch keep apart", () => {
  const { model } = routed();
  const { lines, topology } = wiring.unitLayout(model, "default");
  const hub = "switch:hub_10g";
  const through = lines.filter(
    (line) =>
      line.kind === "through" && topology.segments.get(line.id).a.node === hub,
  );
  assert.ok(through.length > 1);
  // Ends of the ways at each port of the switch: those that start there lie apart from those that end there.
  const ports = new Map();
  through.forEach((line) => {
    const segment = topology.segments.get(line.id);
    const [from, to] =
      line.lane === "ab" ? [segment.a, segment.b] : [segment.b, segment.a];
    const hold = (anchor, y, starts) => {
      const id = wiring.anchorKey(anchor);
      if (!ports.has(id)) ports.set(id, { starts: [], ends: [] });
      ports.get(id)[starts ? "starts" : "ends"].push(y);
    };
    hold(from, line.shape.y1, true);
    hold(to, line.shape.y2, false);
  });
  let both = 0;
  ports.forEach(({ starts, ends }) => {
    if (!starts.length || !ends.length) return;
    both += 1;
    assert.ok(
      Math.max(...starts) < Math.min(...ends) ||
        Math.max(...ends) < Math.min(...starts),
    );
  });
  assert.ok(both > 0);
  const turns = through.filter((line) => line.shape.turn);
  turns.forEach((a, index) =>
    turns.slice(index + 1).forEach((b) => {
      const span = ({ shape, width }) => [
        Math.min(shape.y1, shape.y2) - width / 2,
        Math.max(shape.y1, shape.y2) + width / 2,
      ];
      const [aTop, aBottom] = span(a);
      const [bTop, bBottom] = span(b);
      if (aBottom <= bTop + 1e-6 || bBottom <= aTop + 1e-6) return;
      assert.ok(
        Math.abs(a.shape.x - b.shape.x) >= (a.width + b.width) / 2 + 8 - 1e-6,
      );
    }),
  );
});

test("flows diagram: the legend lies under the diagram with sample lines at the widths of the scale", () => {
  const { model } = routed();
  {
    const shape = wiring.unitLayout(model, "default");
    const { legend, scale } = shape;
    assert.ok(legend.rows.length > 1);
    const boxes = [...shape.devices, ...shape.peripherals, ...shape.infra];
    assert.ok(legend.y >= Math.max(...boxes.map((box) => box.y + box.h)));
    legend.rows.forEach((row, index) => {
      assert.equal(row.width, scale.width(row.rate));
      assert.ok(row.y + row.width / 2 <= shape.height);
      if (!index) return;
      const above = legend.rows[index - 1];
      assert.ok(above.rate > row.rate);
      assert.ok(above.y + above.width / 2 <= row.y - row.width / 2);
    });
  }
  assert.equal(
    wiring.unitLayout(wiring.model(DECLARED), "default").legend,
    null,
  );
});

test("flows diagram: a flow without a route joins its ends by ports without a name", () => {
  const model = wiring.model(ANALYSED);
  const shape = wiring.unitLayout(model, "default");
  assert.deepEqual(
    shape.units.map((u) => [u.id, u.device]),
    [
      ["main", "ecu_a"],
      ["sub", "ecu_b"],
    ],
  );
  assert.deepEqual(way(shape.topology, "p:lidar>main"), [
    "direct:ecu_a",
    "inside:/sensing/lidar",
  ]);
  assert.deepEqual(way(shape.topology, "u:main>sub"), [
    "inside:ecu_a",
    "direct:ecu_b",
    "inside:sub",
  ]);
  assert.ok(shape.ports.every((port) => port.virtual));
  assert.deepEqual(
    shape.peripherals.map((p) => [p.id, p.disconnected]),
    [
      ["lidar", false],
      ["vcu", true],
    ],
  );
  // A flow to several gateway nodes forks to each.
  const can = wiring.unitLayout(model, "can");
  const sub = can.units.find((u) => u.id === "sub");
  assert.deepEqual(
    sub.ports.map((p) => p.node),
    ["/vehicle/can/receiver", "/vehicle/can/sender"],
  );
  assert.deepEqual(
    can.peripherals.map((p) => [p.id, p.device, p.disconnected]),
    [
      ["vcu", "vcu.can1", false],
      ["lidar", "lidar", true],
    ],
  );
  assert.deepEqual(
    wiring
      .peripheralsOfNode(model.peripherals, "/vehicle/can/sender")
      .map((p) => p.name),
    ["vcu"],
  );
});

test("a mode without analysis draws the units and no line", () => {
  const shape = wiring.unitLayout(wiring.model(ANALYSED), "simulation");
  assert.equal(shape.units.length, 2);
  assert.equal(shape.lines.length, 0);
});

test("a flow is keyed by its kind and its ends", () => {
  const model = wiring.model(MEASURED);
  const [peripheral, topics] = model.analysis.get("default").flows;
  assert.equal(wiring.flowKey(peripheral), "p:lidar>main");
  assert.equal(wiring.flowKey(topics), "u:main>sub");
});
