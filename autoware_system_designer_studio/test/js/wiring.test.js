// Unit tests for the wiring model, layout and overlays of the E/E activity,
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

test("a peripheral lights the paths to its hosts and marks both ends", () => {
  const model = wiring.model(RECORD);
  const one = wiring.peripheralOverlay(model, "lidar_rear_upper");
  assert.deepEqual([...one.lit.keys()].sort(), ["c0", "c19"]);
  assert.deepEqual([...one.devices].sort(), ["ecu_1", "lidar_rear_upper"]);
  const all = wiring.peripheralOverlay(model, "");
  assert.equal(all.devices.size > 2, true);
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

test("units view: one line per peripheral and unit and per pair of units, an arc per direction", () => {
  const model = wiring.model(ANALYSED);
  const lines = wiring.unitLines(model.analysis.get("default").flows);
  assert.deepEqual(
    lines.map((l) => [l.id, l.forward?.id, l.backward?.id ?? null]),
    [
      ["p:lidar|main", "f0", null],
      ["u:main|sub", "f1", "f2"],
    ],
  );
  const flows = wiring.unitFlows(model.analysis.get("default").flows, "main");
  assert.deepEqual(
    flows.inputs.map((f) => f.id),
    ["f0", "f2"],
  );
  assert.deepEqual(
    flows.outputs.map((f) => f.id),
    ["f1"],
  );

  const shape = wiring.unitLayout(model, "default");
  assert.deepEqual(
    shape.units.map((u) => [u.id, u.device]),
    [
      ["main", "ecu_a"],
      ["sub", "ecu_b"],
    ],
  );
  // The arc down inside the arc up, each with its own width and arrow.
  const [down, up] = shape.lines.filter((l) => l.id === "u:main|sub");
  assert.deepEqual(down.label.lines, []);
  assert.deepEqual(up.label.lines, ["↓ 640M", "↑ +1?"]);
  assert.deepEqual([down.unrated, up.unrated], [false, true]);
  assert.ok(down.width > up.width);
  assert.ok(down.arrow.y > up.arrow.y);
  // The peripheral sits beside the gateway port of the node that talks to it.
  const lidar = shape.peripherals.find((p) => p.id === "lidar");
  const main = shape.units[0];
  assert.deepEqual(
    main.ports.map((p) => [p.peripheral, p.node]),
    [["lidar", "/sensing/lidar"]],
  );
  assert.equal(lidar.y + lidar.h / 2, main.ports[0].y);
  assert.ok(main.h > shape.units[1].h);
  const line = shape.lines.find((l) => l.id === "p:lidar|main");
  assert.equal(line.arrow.y, main.ports[0].y);
  assert.ok(line.arrow.x < main.x);
});

test("units view: a peripheral line forks to each gateway port and one with none in the mode is disconnected", () => {
  const model = wiring.model(ANALYSED);
  assert.equal(model.peripherals[1].interface, "can1");
  assert.deepEqual(
    model.peripherals[1].nodes.map((g) => [g.node, g.computeUnits]),
    [
      ["/vehicle/can/receiver", ["sub"]],
      ["/vehicle/can/sender", ["sub"]],
    ],
  );
  const shape = wiring.unitLayout(model, "can");
  const sub = shape.units.find((u) => u.id === "sub");
  assert.deepEqual(
    sub.ports.map((p) => p.node),
    ["/vehicle/can/receiver", "/vehicle/can/sender"],
  );
  const forks = shape.lines.filter((l) => l.id === "p:vcu|sub");
  assert.equal(forks.length, 2);
  assert.deepEqual(
    forks.map((l) => l.label.lines.length),
    [1, 0],
  );
  assert.deepEqual(
    shape.peripherals.map((p) => [p.id, p.device, p.disconnected]),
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

test("a mode without analysis draws the units and no line", () => {
  const shape = wiring.unitLayout(wiring.model(ANALYSED), "simulation");
  assert.equal(shape.units.length, 2);
  assert.equal(shape.lines.length, 0);
});

test("a loaded connection shows its load over its capacity and is marked by utilization", () => {
  assert.deepEqual(wiring.loadOf("1G", { load: 6.4e8, utilization: 0.64 }), {
    cls: "used",
    text: "640M/1G",
  });
  assert.equal(
    wiring.loadOf("1G", { load: 8e8, utilization: 0.8 }).cls,
    "busy",
  );
  assert.equal(wiring.loadOf("1G", { load: 2e9, utilization: 2 }).cls, "over");
  assert.deepEqual(
    wiring.loadOf("can · 500k", { load: 2e5, utilization: 0.4 }, true).text,
    "can · 500k · 200k used",
  );
  assert.deepEqual(wiring.loadOf("1G", undefined), { cls: "", text: "1G" });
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
              msg_type: "T",
              frequency: 10,
              bitrate: null,
              publishers: ["/a", "/b"],
            },
            {
              topic: "/state",
              msg_type: "T",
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
  const bitrates = wiring.outputBitrates({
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
  const peaks = wiring.outputPeaks({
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
  assert.equal(linkLoad.width(1e12, 1.2, 1), 6.2);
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

test("a line of the units view without a known rate is marked unrated", () => {
  const model = wiring.model({
    ...MEASURED,
    analysis: {
      default: {
        ...MEASURED.analysis.default,
        flows: MEASURED.analysis.default.flows.map((flow) => ({
          ...flow,
          source: {
            ...flow.source,
            name: flow.source.name === "main" ? "main_ecu" : flow.source.name,
          },
          target: {
            ...flow.target,
            name: { main: "main_ecu", sub: "camera_ecu_1" }[flow.target.name],
          },
        })),
      },
    },
  });
  const layout = wiring.unitLayout(model, "default");
  const arc = layout.lines.find((line) => line.line.kind === "topics");
  assert.equal(arc.unrated, true);
  assert.equal(arc.width, wiring.unitLineScale.base);
  assert.match(arc.title, /main_ecu → camera_ecu_1: \+2\?, via c0 → c1/);
});

test("a flow is keyed by its ends and lights the connections of its hops", () => {
  const model = wiring.model(MEASURED);
  const [peripheral, topics] = model.analysis.get("default").flows;
  assert.equal(wiring.flowKey(peripheral), "p:lidar>main");
  assert.equal(wiring.flowKey(topics), "u:main>sub");
  assert.deepEqual(wiring.flowConnections(peripheral), ["c0"]);
  assert.deepEqual(wiring.flowConnections(topics), ["c0", "c1"]);
  const layout = wiring.layout(model);
  const flows = model.analysis.get("default").flows;
  const one = wiring.flowOverlay(model, layout, flows, "u:main>sub");
  assert.deepEqual([...one.lit.keys()], ["c0", "c1"]);
  const all = wiring.flowOverlay(model, layout, flows, "");
  assert.deepEqual([...all.lit.keys()], ["c0", "c1"]);
  assert.equal(all.arrows.length, 0);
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
