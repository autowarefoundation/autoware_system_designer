// Unit tests for the label of a launch session's measurement.

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

global.window = {
  SD: { activities: {}, widgets: { element: () => ({}) } },
};
require(
  path.join(
    __dirname,
    "..",
    "..",
    "autoware_system_designer_studio",
    "web",
    "js",
    "activities",
    "launch",
    "launch_control.js",
  ),
);
const { measureLabel } = global.window.SD.activities.launch;

const clock = (t) =>
  new Date(t * 1000).toLocaleTimeString([], { hour12: false });

test("a measurement label says what it waits for, its record times and its analysis", () => {
  const from = 1765172361;
  const to = from + 30;
  assert.equal(measureLabel({ state: "armed", auto_open: false }), null);
  assert.equal(
    measureLabel({ state: "armed", auto_open: true }),
    "measure: waiting for a stable system",
  );
  assert.equal(
    measureLabel({ state: "running", records_from: from, closes_at: null }),
    `measure: recording from ${clock(from)}`,
  );
  assert.equal(
    measureLabel({ state: "running", records_from: from, closes_at: to }),
    `measure: recording from ${clock(from)} to ${clock(to)}`,
  );
  const recorded = { records_from: from, closed_at: to };
  assert.equal(
    measureLabel({ state: "analyzing", ...recorded }),
    `measure: analyzing ${clock(from)}–${clock(to)}…`,
  );
  assert.equal(
    measureLabel({ state: "done", ...recorded }),
    `measure: analyzed ${clock(from)}–${clock(to)}`,
  );
  assert.equal(
    measureLabel({ state: "failed", ...recorded }),
    "measure: analysis failed",
  );
});
