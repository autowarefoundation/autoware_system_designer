// Unit tests for the Explore component list: the levels of a structure, the
// store value of the component levels, the unlinked direct nodes shown per
// compute unit, the grouping per compute unit and the values that draw a
// located entity, on a stub window.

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
    },
  },
};
require(path.join(JS_DIR, "activities", "explore", "depth_selector.js"));
const {
  levelLabel,
  structureDepth,
  parseDepths,
  formatDepths,
  levelOf,
  defaultLevel,
  unlinkedNodes,
  componentGroups,
  parseUnits,
  formatUnits,
  hiddenNodes,
  revealed,
} = global.window.SD.activities.explore.depthSelector;

test("a level is labelled by what its component shows", () => {
  assert.equal(levelLabel(1, 4), "Closed");
  assert.equal(levelLabel(2, 4), "Open 1 of 3 levels");
  assert.equal(levelLabel(4, 4), "Open to the nodes");
  assert.equal(levelLabel(2, 2), "Open to the nodes");
});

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

test("an observer and the outputs it observes are linked", () => {
  const publisher = { name: "p", out_ports: [{ unique_id: 1 }] };
  const recorder = {
    name: "recorder",
    in_ports: [{ unique_id: 2, observed: true, connected_ids: [1] }],
  };
  const idle = {
    name: "idle",
    in_ports: [{ unique_id: 3, observed: true, connected_ids: [] }],
  };
  const root = { children: [publisher, recorder, idle], links: [] };
  assert.deepEqual(unlinkedNodes(root), [idle]);
});

test("a domain bridge carrying a topic or service is linked", () => {
  const carrying = { name: "bridge", path: "/bridge" };
  const empty = { name: "idle_bridge", path: "/idle_bridge" };
  const root = {
    children: [carrying, empty],
    links: [],
    domain_bridges: [
      { node: "/bridge", topics: [], services: [{ service: "/s" }] },
      { node: "/idle_bridge", topics: [], services: [] },
    ],
  };
  assert.deepEqual(unlinkedNodes(root), [empty]);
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

test("unlinked direct nodes hide on the units the store leaves out", () => {
  const a = { name: "a", unique_id: 1, compute_unit: "main" };
  const b = { name: "b", unique_id: 2, compute_unit: "sub" };
  const c = { name: "c", unique_id: 3 };
  const root = { children: [a, b, c] };
  assert.deepEqual(hiddenNodes(root, parseUnits("")), [a, b, c]);
  assert.deepEqual(hiddenNodes(root, parseUnits("sub,-")), [a]);
  assert.equal(formatUnits(parseUnits("sub,-")), "sub,-");
  assert.deepEqual([...parseUnits("-")], [""]);
});

test("a located entity opens its component down to it", () => {
  const node = { name: "n", unique_id: 3 };
  const inner = { name: "inner", unique_id: 2, children: [node] };
  const component = { name: "comp", unique_id: 1, children: [inner] };
  const alone = { name: "alone", unique_id: 4, compute_unit: "main" };
  const root = { children: [component, alone] };
  assert.deepEqual(revealed(root, 3, "", ""), {
    depth: "comp:3",
    unlinked: "",
  });
  assert.deepEqual(revealed(root, 2, "other:2", ""), {
    depth: "other:2,comp:2",
    unlinked: "",
  });
  assert.deepEqual(revealed(root, 2, "comp:3", ""), {
    depth: "comp:3",
    unlinked: "",
  });
  assert.deepEqual(revealed(root, 1, "", ""), { depth: "", unlinked: "" });
  assert.deepEqual(revealed(root, 4, "", "sub"), {
    depth: "",
    unlinked: "sub,main",
  });
  assert.deepEqual(revealed(root, 9, "comp:2", "sub"), {
    depth: "comp:2",
    unlinked: "sub",
  });
});

test("a subsystem starts with every component at its deepest level", () => {
  const fallback = defaultLevel({ subsystem: {} });
  assert.equal(fallback, Infinity);
  assert.equal(defaultLevel({ subsystem: null }), 1);
  const depths = parseDepths("comp:1");
  assert.equal(levelOf(depths, { name: "comp" }, fallback), 1);
  assert.equal(levelOf(depths, { name: "other" }, fallback), Infinity);
  assert.equal(formatDepths(depths, fallback), "comp:1");
  const node = { name: "n", unique_id: 2 };
  const root = {
    children: [{ name: "other", unique_id: 1, children: [node] }],
  };
  assert.deepEqual(revealed(root, 2, "comp:1", "", fallback), {
    depth: "comp:1",
    unlinked: "",
  });
});
