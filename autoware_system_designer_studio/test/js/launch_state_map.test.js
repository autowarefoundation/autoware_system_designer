// Unit tests for the launch map's loading: the nodes moved out of their
// containers while it loads.

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const PART = path.join(
  __dirname,
  "..",
  "..",
  "autoware_system_designer_studio",
  "web",
  "js",
  "activities",
  "launch",
  "state_map.js",
);

let moved = new Set();
const loads = [];
const handlers = {};

class Treemap {
  ready = Promise.resolve();
  setLiveStates() {}
  setUnitNotes() {}
  clearSelection() {}
  destroy() {}
}

const element = () => ({
  appendChild() {},
  replaceChildren() {},
  addEventListener() {},
});

global.window = {
  SD: {
    activities: {
      launch: {
        resourceUsage: {},
        scope: () => ({
          moved: () => moved,
          movedKey: () => [...moved].join("\n"),
        }),
        memberStates: () => new Map(),
        modeEntities: (_base, _mode, nodes) =>
          new Promise((resolve) => {
            loads.push({ nodes: [...nodes], resolve: () => resolve([]) });
          }),
      },
    },
    widgets: { element },
    diagrams: { get: () => Treemap },
    on: (name, handler) => {
      handlers[name] = handler;
    },
  },
};
require(PART);

const settle = () => new Promise((resolve) => setImmediate(resolve));

test("a map loads again for nodes moved while it loaded", async () => {
  const store = { get: () => "", onChange() {} };
  const map = window.SD.activities.launch.stateMap(
    element(),
    { systemId: "pkg:Sys", dataBase: "" },
    store,
  );
  map.show();
  moved = new Set(["/demo/talker"]);
  handlers["launch.sessions"]();
  assert.equal(loads.length, 1);
  loads[0].resolve();
  await settle();
  assert.deepEqual(loads[1]?.nodes, ["/demo/talker"]);
  loads[1].resolve();
  await settle();
  assert.equal(loads.length, 2);
});
