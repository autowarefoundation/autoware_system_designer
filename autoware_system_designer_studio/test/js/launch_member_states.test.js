// Unit tests for the live member states the Launch maps draw: states keyed by
// node path with composables following their container, and restart counts
// read per launch.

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

const handlers = {};
global.window = {
  SD: {
    activities: {},
    on: (name, handler) => {
      handlers[name] = handler;
    },
    emit: () => {},
    daemon: { offers: () => false, rpc: async () => ({ sessions: [] }) },
  },
};
require(path.join(JS_DIR, "widgets", "namespace_tree.js"));
require(path.join(JS_DIR, "activities", "launch", "sessions.js"));
require(path.join(JS_DIR, "activities", "launch", "member_tree.js"));
const launch = global.window.SD.activities.launch;
const live = launch.scope("pkg:Sys", () => "default");

function node(name, namespace, launchState, extra = {}) {
  return {
    entity_type: "node",
    name,
    namespace,
    path: `${namespace}/${name}`,
    unique_id: `${namespace}/${name}`,
    launcher: { launch_state: launchState, ...extra },
  };
}

const ENTITIES = launch.nestComposables([
  node("alpha", "/a", "single_node"),
  node("container", "/a", "node_container"),
  node("comp", "/a", "composable_node", { container_target: "/a/container" }),
  node("beta", "/b", "single_node"),
]);

function session(unit, system, job = "job-1", mode = "default") {
  handlers["daemon.launch"]({
    compute_unit: unit,
    system,
    mode,
    job,
    state: "running",
    connected: true,
    member_count: 0,
  });
}

function member(
  unit,
  memberPath,
  state,
  detail = {},
  counts = {},
  system = "pkg:Sys",
) {
  handlers["daemon.member"]({
    compute_unit: unit,
    system,
    mode: "default",
    path: memberPath,
    state,
    detail,
    time: 1,
    ...counts,
  });
}

test("member states are keyed by node path for the system's own sessions", () => {
  session("main_ecu", "pkg:Sys");
  session("other", "pkg:Other");
  member("main_ecu", "/a/alpha", "running", { pid: 3 });
  member("main_ecu", "/a/container", "running", { pid: 4 });
  member("main_ecu", "/a/comp", "loaded", { node: "comp" });
  member("other", "/b/beta", "running", { pid: 9 }, {}, "pkg:Other");

  const states = launch.memberStates(ENTITIES, "pkg:Sys", "default");
  assert.deepEqual([...states.keys()].sort(), [
    "/a/alpha",
    "/a/comp",
    "/a/container",
  ]);
  assert.equal(states.get("/a/alpha").token, "running");
  assert.equal(states.get("/a/alpha").dead, null);
  assert.equal(states.get("/a/comp").token, "running");
});

test("member states stay with the mode their session launched", () => {
  session("main_ecu", "pkg:Sys", "job-1", "default");
  member("main_ecu", "/a/alpha", "stopped", { exit_code: 0 });
  assert.equal(launch.memberStates(ENTITIES, "pkg:Sys", "other").size, 0);
  assert.equal(
    launch.memberStates(ENTITIES, "pkg:Sys", "default").get("/a/alpha").token,
    "ok",
  );
  const scoped = launch.scope("pkg:Sys", () => "other");
  assert.equal(scoped.sessions.get("main_ecu"), undefined);
  assert.equal(scoped.members.get("/a/alpha"), undefined);
});

test("a stopped member is dead and a composable follows its container down", () => {
  member("main_ecu", "/a/alpha", "stopped", { exit_code: 1 });
  member("main_ecu", "/a/container", "stopped", { exit_code: 0 });

  const states = launch.memberStates(ENTITIES, "pkg:Sys", "default");
  assert.equal(states.get("/a/alpha").token, "warning");
  assert.equal(states.get("/a/alpha").dead, "stopped · exit 1");
  assert.equal(states.get("/a/container").token, "ok");
  assert.equal(states.get("/a/container").dead, "stopped · exit 0");
  assert.equal(states.get("/a/comp").token, "ok");
  assert.match(states.get("/a/comp").dead, /container stopped · exit 0/);
});

test("restart counts are read from the daemon's member record", () => {
  member("main_ecu", "/a/alpha", "running", { pid: 5 });
  assert.equal(live.restartsOf("/a/alpha"), null);
  member(
    "main_ecu",
    "/a/alpha",
    "running",
    { pid: 7 },
    { restarts: 3, respawns: 2 },
  );
  assert.deepEqual(live.restartsOf("/a/alpha"), {
    unit: "main_ecu",
    restarts: 3,
    respawns: 2,
  });
  assert.equal(
    launch.memberStates(ENTITIES, "pkg:Sys", "default").get("/a/alpha").restarts
      .restarts,
    3,
  );
  assert.equal(live.restartsOf("/b/beta"), null);
  // The record of a new launch carries its own counts.
  session("main_ecu", "pkg:Sys", "job-2");
  member(
    "main_ecu",
    "/a/alpha",
    "running",
    { pid: 8 },
    { restarts: 0, respawns: 0 },
  );
  assert.equal(live.restartsOf("/a/alpha"), null);
});

test("a mode without entities has no member state", () => {
  assert.equal(launch.memberStates([], "pkg:Sys", "default").size, 0);
});

test("a member on agnocast carries a note, a moved composable names its container", () => {
  handlers["daemon.launch"]({
    compute_unit: "main_ecu",
    system: "pkg:Sys",
    mode: "default",
    job: "job-2",
    state: "running",
    connected: true,
    control: {
      agnocast: {
        members: ["/a/alpha", "/a/comp"],
        moved: { "/a/comp": "/a/container" },
      },
    },
  });
  ["/a/alpha", "/a/comp", "/a/container"].forEach((path) =>
    member("main_ecu", path, "running"),
  );
  assert.deepEqual([...live.agnocast()], ["/a/alpha", "/a/comp"]);
  const states = launch.memberStates(ENTITIES, "pkg:Sys", "default");
  assert.equal(states.get("/a/alpha").agnocast, "on agnocast");
  assert.match(states.get("/a/comp").agnocast, /outside \/a\/container$/);
  assert.equal(states.get("/a/container").agnocast, "");
});
