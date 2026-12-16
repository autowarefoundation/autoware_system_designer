// Unit tests for the namespace tree built from a mode's system structure.
// Run with: node --test test/js/*.test.js

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const WIDGET = path.join(
  __dirname,
  "..",
  "..",
  "autoware_system_designer_studio",
  "web",
  "js",
  "widgets",
  "namespace_tree.js",
);

global.window = { SD: {} };
require(WIDGET);
const { NamespaceTree } = global.window.SD;

const structure = {
  name: "system",
  children: [
    {
      name: "perception",
      path: "/perception",
      unique_id: 1,
      entity_type: "module",
      children: [
        {
          name: "detector",
          path: "/perception/detector",
          unique_id: 2,
          entity_type: "node",
          children: [],
        },
        {
          name: "tracker",
          path: "/perception/tracker",
          unique_id: 3,
          entity_type: "node",
          children: [],
        },
      ],
    },
    {
      name: "planner",
      path: "/planning/planner",
      unique_id: 4,
      entity_type: "node",
      children: [],
    },
    { name: "unplaced", children: [] },
  ],
};

test("entities lists every child with a path and id, in design order, without the root", () => {
  const ids = NamespaceTree.entities(structure).map((e) => e.unique_id);
  assert.deepEqual(ids, [1, 2, 3, 4]);
  assert.deepEqual(NamespaceTree.entities(null), []);
});

test("build makes one entry per path segment and attaches entities at their path", () => {
  const root = NamespaceTree.build(NamespaceTree.entities(structure));
  assert.deepEqual([...root.children.keys()], ["perception", "planning"]);
  const perception = root.children.get("perception");
  assert.equal(perception.path, "/perception");
  assert.deepEqual(
    perception.entities.map((e) => e.unique_id),
    [1],
  );
  assert.deepEqual([...perception.children.keys()], ["detector", "tracker"]);
  const planning = root.children.get("planning");
  assert.deepEqual(planning.entities, []);
  assert.equal(planning.children.get("planner").entities[0].unique_id, 4);
});

test("entityKey is the path, plus a node's name when the path ends elsewhere", () => {
  const module = {
    entity_type: "module",
    name: "detection",
    path: "/detection",
  };
  const own = { entity_type: "node", name: "lidar", path: "/sensing/lidar" };
  const placed = { entity_type: "node", name: "replay", path: "/detection" };
  assert.equal(NamespaceTree.entityKey(module), "/detection");
  assert.equal(NamespaceTree.entityKey(own), "/sensing/lidar");
  assert.equal(NamespaceTree.entityKey(placed), "/detection/replay");
});

test("entityKey adds the compute unit to a path several entities share", async () => {
  const shared = {
    name: "system",
    children: [
      {
        name: "perception_main",
        path: "/perception",
        unique_id: "a",
        entity_type: "module",
        compute_unit: "main_ecu",
        children: [
          {
            name: "detection",
            path: "/perception/detection",
            unique_id: "a1",
            entity_type: "module",
          },
        ],
      },
      {
        name: "perception_1",
        path: "/perception",
        unique_id: "b",
        entity_type: "module",
        compute_unit: "perception_ecu_1",
        children: [
          {
            name: "detection",
            path: "/perception/detection",
            unique_id: "b1",
            entity_type: "module",
          },
        ],
      },
      {
        name: "planning",
        path: "/planning",
        unique_id: "c",
        entity_type: "module",
        compute_unit: "main_ecu",
      },
    ],
  };
  global.DiagramBase = { DATA_GLOBAL: "structureData" };
  global.window.structureData = { Shared: shared };
  const root = await NamespaceTree.loadStructure("", "Shared");
  const [main, ecu1, planning] = root.children;
  assert.equal(NamespaceTree.entityKey(main), "/perception@main_ecu");
  assert.equal(NamespaceTree.entityKey(ecu1), "/perception@perception_ecu_1");
  assert.equal(
    NamespaceTree.entityKey(ecu1.children[0]),
    "/perception/detection@perception_ecu_1",
  );
  assert.equal(NamespaceTree.entityKey(planning), "/planning");
  // A copy of the entity, as a diagram hands back, keeps the key.
  assert.equal(
    NamespaceTree.entityKey({ ...main.children[0] }),
    "/perception/detection@main_ecu",
  );
  assert.equal(NamespaceTree.entityPath(main), "/perception");
  assert.equal(NamespaceTree.entityUnit(ecu1.children[0]), "perception_ecu_1");
  assert.equal(NamespaceTree.entityUnit(planning), "main_ecu");

  // A mode where the path is no longer shared keys the same entity by path.
  global.window.structureData.Single = {
    name: "system",
    children: [shared.children[0], shared.children[2]],
  };
  await NamespaceTree.loadStructure("", "Single");
  assert.equal(NamespaceTree.entityKey(main), "/perception");
  assert.equal(NamespaceTree.entityKey(main, "Single"), "/perception");
  assert.equal(NamespaceTree.entityKey(main, "Shared"), "/perception@main_ecu");
});

function tree(paths) {
  return NamespaceTree.build(paths.map((path) => ({ path, name: path })));
}

test("several top entries start closed with everything beneath them open", () => {
  const expanded = new Set(["/stale"]);
  NamespaceTree.expandInitial(
    tree(["/sensing/lidar/top/driver", "/perception/detector"]),
    expanded,
  );
  assert.deepEqual([...expanded].sort(), [
    "/perception/detector",
    "/sensing/lidar",
    "/sensing/lidar/top",
    "/sensing/lidar/top/driver",
  ]);
});

test("a lone top entry starts open, its children closed and the rest open", () => {
  const expanded = new Set();
  NamespaceTree.expandInitial(
    tree(["/perception/detection/lidar/detector", "/perception/tracker"]),
    expanded,
  );
  assert.deepEqual([...expanded].sort(), [
    "/perception",
    "/perception/detection/lidar",
    "/perception/detection/lidar/detector",
  ]);
});

test("the launching side of a subsystem is no top entry of its design", () => {
  const expanded = new Set();
  NamespaceTree.expandInitial(
    NamespaceTree.build([
      { path: "/perception/detection/detector", name: "detector" },
      { path: "/perception/tracker", name: "tracker" },
      {
        path: "/pointcloud_container",
        name: "pointcloud_container",
        unique_id: "external_container:/pointcloud_container",
      },
      { path: "/pointcloud_container/filter", name: "filter" },
      {
        path: "/global_params",
        name: "global_params",
        unique_id: "system_launch:loader/launch/global_params.launch.py",
      },
    ]),
    expanded,
  );
  assert.deepEqual([...expanded].sort(), [
    "/perception",
    "/perception/detection/detector",
    "/pointcloud_container/filter",
  ]);
});

test("a structure the studio could not load is no structure", async () => {
  global.DiagramBase = { DATA_GLOBAL: "structureData" };
  global.window.structureData = { Stale: { load_error: "schema version" } };
  assert.equal(await NamespaceTree.loadStructure("", "Stale"), null);
});
