// Unit tests for the system menu: which workspace systems it lists as not built.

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
  "shell",
  "system_menu.js",
);

global.window = { SD: {} };
require(PART);
const { unbuiltPackages } = global.window.SD.systemMenu;

const PACKAGES = [
  {
    package: "demo_systems",
    systems: [
      { name: "TypeAlpha", kind: "system", target: "type_alpha.deployments" },
    ],
  },
  {
    package: "sample_designs",
    systems: [
      { name: "Sample", kind: "system", target: "Sample.system" },
      { name: "perception", kind: "subsystem", target: "perception.subsystem" },
    ],
  },
];

test("exported systems are left out, and packages with none left are dropped", () => {
  const unbuilt = unbuiltPackages(
    PACKAGES,
    new Set(["demo_systems:TypeAlpha", "sample_designs:Sample"]),
  );
  assert.deepEqual(unbuilt, [
    {
      package: "sample_designs",
      systems: [
        {
          name: "perception",
          kind: "subsystem",
          target: "perception.subsystem",
        },
      ],
    },
  ]);
});

test("without exports every workspace system is unbuilt", () => {
  assert.deepEqual(unbuiltPackages(PACKAGES, new Set()), PACKAGES);
});
