// Unit tests for the Explore component list: the levels of a structure, the
// store value of the component levels, the unlinked direct nodes and the
// grouping per compute unit, on a stub window.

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

global.window = {
  SD: {
    activities: {},
    widgets: {
      element: () => ({}),
      section: () => ({}),
      segmented: () => ({}),
    },
  },
};
require(path.join(JS_DIR, "activities", "explore", "depth_selector.js"));
const {
  structureDepth,
  parseDepths,
  formatDepths,
  levelOf,
  unlinkedNodes,
  componentGroups,
} = global.window.SD.activities.explore.depthSelector;

test("structure depth counts the levels below the root", () => {
  const root = {
    children: [{ children: [{ children: [{}] }, {}] }, {}],
  };
  assert.equal(structureDepth(root), 3);
  assert.equal(structureDepth({ children: [{}] }), 1);
  assert.equal(structureDepth({}), 0);
  assert.equal(structureDepth(null), 0);
});

test("the store value names the component levels above the default", () => {
  const depths = parseDepths("perception:3,planning:2");
  assert.deepEqual(
    [...depths],
    [
      ["perception", 3],
      ["planning", 2],
    ],
  );
  assert.equal(formatDepths(depths), "perception:3,planning:2");
  depths.set("planning", 1);
  assert.equal(formatDepths(depths), "perception:3");
});

test("a component without a valid entry sits at level 1", () => {
  const depths = parseDepths("2,control:0,map:x,:4,sensing:2");
  assert.deepEqual([...depths], [["sensing", 2]]);
  assert.equal(levelOf(depths, { name: "sensing" }), 2);
  assert.equal(levelOf(depths, { name: "control" }), 1);
  assert.equal(parseDepths("").size, 0);
});

test("a direct node is unlinked when no link joins its ports", () => {
  const port = (id) => ({ unique_id: id });
  const linked = { name: "a", in_ports: [port(1)], out_ports: [port(2)] };
  const alone = { name: "b", out_ports: [port(3)] };
  const portless = { name: "c" };
  const module = { name: "m", in_ports: [port(4)], children: [{}] };
  const root = {
    children: [linked, alone, portless, module],
    links: [{ from_port: port(2), to_port: port(9) }],
  };
  assert.deepEqual(unlinkedNodes(root), [alone, portless]);
  assert.deepEqual(unlinkedNodes({}), []);
});

test("top-level entities group per compute unit, declared units first", () => {
  const a = { name: "a", compute_unit: "sub" };
  const b = { name: "b", compute_unit: "main" };
  const c = { name: "c" };
  const d = { name: "d", compute_unit: "extra" };
  const root = {
    compute_units: [{ name: "main" }, { name: "sub" }, { name: "spare" }],
    children: [a, b, c, d],
  };
  assert.deepEqual(componentGroups(root), [
    { unit: "main", members: [b] },
    { unit: "sub", members: [a] },
    { unit: "extra", members: [d] },
    { unit: "", members: [c] },
  ]);
  assert.deepEqual(componentGroups({ children: [c] }), [
    { unit: "", members: [c] },
  ]);
});
