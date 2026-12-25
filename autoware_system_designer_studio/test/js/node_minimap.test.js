// Unit tests for the size of the minimap of the node diagram, on a stub
// window.

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

global.window = { SD: {} };
require(
  path.join(
    __dirname,
    "..",
    "..",
    "autoware_system_designer_studio",
    "web",
    "js",
    "diagrams",
    "node_minimap.js",
  ),
);
const { fit } = global.window.SD.nodeMinimap;

const DRAWING = { x: 0, y: 0, width: 3000, height: 2000 };

test("the map grows in proportion to the surface", () => {
  const map = fit(DRAWING, { width: 1500, height: 1000 });
  const twice = fit(DRAWING, { width: 3000, height: 2000 });
  assert.equal(map.width, 330);
  assert.equal(map.height, 220);
  assert.equal(twice.width, 2 * map.width);
  assert.equal(twice.height, 2 * map.height);
});

test("the map keeps its least size on a small surface", () => {
  const map = fit(DRAWING, { width: 400, height: 300 });
  assert.deepEqual(map, fit(DRAWING, { width: 0, height: 0 }));
  assert.equal(map.width, 160);
});

test("the map keeps the proportions of the drawing", () => {
  const view = { width: 1500, height: 1000 };
  const wide = fit({ x: 0, y: 0, width: 4000, height: 1000 }, view);
  const tall = fit({ x: 0, y: 0, width: 1000, height: 4000 }, view);
  assert.equal(wide.width / wide.height, 330 / 83);
  assert.equal(tall.height, 220);
  assert.equal(tall.width, 55);
});
