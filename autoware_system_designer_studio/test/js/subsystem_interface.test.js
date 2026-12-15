// Unit tests for the subsystem interface sheet: the rows joining the declared
// interface ports with the structure's boundary ports, on a stub window.

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const JS_DIR = path.join(
  __dirname,
  "..",
  "..",
  "autoware_system_designer_studio",
  "web",
  "js",
);

let Module = null;
global.DiagramBase = class {};
global.window = {
  SD: {
    diagrams: { register: (_type, ModuleClass) => (Module = ModuleClass) },
  },
};
require(path.join(JS_DIR, "core", "structure.js"));
require(path.join(JS_DIR, "diagrams", "subsystem_interface.js"));

const port = (id, name, portPath, msgType = "") => ({
  unique_id: id,
  name,
  port_path: portPath,
  message_type: msgType,
});

test("port rows carry the boundary port and the instance ports linked to it", () => {
  const cloud = port("b1", "pointcloud", "/input/pointcloud", "pkg/msg/Cloud");
  const objects = port("b2", "objects", "/output/objects", "pkg/msg/Objects");
  const root = {
    in_ports: [cloud],
    out_ports: [objects],
    children: [
      {
        in_ports: [port("c1", "pointcloud", "/a/input/pointcloud")],
        out_ports: [port("c3", "objects", "/a/output/objects")],
      },
      { in_ports: [port("c2", "cloud", "/b/input/cloud")] },
    ],
    links: [
      { from_port_id: "b1", to_port_id: "c1" },
      { from_port_id: "b1", to_port_id: "c2" },
      { from_port_id: "c3", to_port_id: "b2" },
    ],
  };

  const inputs = Module.portRows(
    "input",
    [{ name: "pointcloud", topic: "/sensing/pointcloud" }],
    [cloud],
    root,
  );
  assert.deepEqual(inputs, [
    {
      name: "pointcloud",
      topic: "/sensing/pointcloud",
      data: cloud,
      msgType: "pkg/msg/Cloud",
      peers: ["/a/input/pointcloud", "/b/input/cloud"],
    },
  ]);

  const outputs = Module.portRows(
    "output",
    [{ name: "objects", topic: "/perception/objects" }],
    [objects],
    root,
  );
  assert.deepEqual(outputs[0].peers, ["/a/output/objects"]);
});

test("a declared port without a boundary port keeps its topic", () => {
  const rows = Module.portRows(
    "input",
    [{ name: "map", topic: "/map/vector_map" }],
    [],
    {},
  );
  assert.deepEqual(rows, [
    {
      name: "map",
      topic: "/map/vector_map",
      data: null,
      msgType: "",
      peers: [],
    },
  ]);
});

test("a system shows the stored component, else the first of the mode", () => {
  const records = [{ name: "sensing" }, { name: "perception" }];
  assert.equal(Module.componentRecord(records, "perception"), records[1]);
  assert.equal(Module.componentRecord(records, ""), records[0]);
  assert.equal(Module.componentRecord(records, "gone"), records[0]);
  assert.equal(Module.componentRecord([], "sensing"), null);
});
