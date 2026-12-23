// Unit tests for the link transports of a system measurement: the lookup by the
// ends of a drawn link and the share of agnocast in what it stands for.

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
    "link_transport.js",
  ),
);
const { byTopic, hasAgnocast, between, share } = window.SD.linkTransport;

const link = (topic, publisher, subscriber, transport) => ({
  topic,
  publisher,
  subscriber,
  transport,
});
const LINKS = [
  link("/x", "/a", "/b", "agnocast"),
  link("/x", "/a", "/c", "bridged"),
  link("/y", "/b", "/c", "ros"),
];

test("the transports of a drawn link are those between its ends", () => {
  const topics = byTopic(LINKS);
  assert.deepEqual(between(topics, "/x", "/a", "/b"), ["agnocast"]);
  assert.deepEqual(between(topics, "/x", null, "/c"), ["bridged"]);
  assert.deepEqual(between(topics, "/x", "/a", null), ["agnocast", "bridged"]);
  assert.deepEqual(between(topics, "/x", "/c", null), []);
  assert.deepEqual(between(topics, "/none", null, null), []);
});

test("a link is wholly or partly on agnocast, or not at all", () => {
  assert.equal(share(["agnocast"]), "full");
  assert.equal(share(["bridged"]), "partial");
  assert.equal(share(["agnocast", "ros"]), "partial");
  assert.equal(share(["ros"]), null);
  assert.equal(share([]), null);
});

test("a measurement of links on ROS alone holds none on agnocast", () => {
  assert.equal(hasAgnocast(LINKS), true);
  assert.equal(hasAgnocast(LINKS.slice(2)), false);
  assert.equal(hasAgnocast([]), false);
});
