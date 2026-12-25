// Unit tests for the node scene: the marks of a laid-out graph in one
// coordinate space, the marks a view shows by position and least zoom, the
// mark under a point, the port bundles and labels of the far zooms, the
// restyling of a link, the fading by debug level, by a filter and by a
// selection, the shadow and the gauge of a box and the SVG document of a
// scene, on a stub window.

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
    "node_scene.js",
  ),
);
const {
  build,
  arrowOf,
  dotOf,
  boxLine,
  linkLine,
  liftOf,
  gaugeBars,
  dashAt,
  clipSegment,
  distanceToLine,
  toSvg,
  fadeIn,
  MIN_PX,
  LABEL_PX,
} = global.window.SD.nodeScene;

// A system holding a compute unit with one module of two linked nodes, the
// second with two inputs.
function graph() {
  const port = (id, x, y) => ({
    id,
    x,
    y,
    width: 4,
    height: 4,
    labels: [{ text: id, x: 6, y: 0, width: 20, height: 4 }],
  });
  return {
    id: "system",
    x: 0,
    y: 0,
    width: 1000,
    height: 600,
    children: [
      {
        id: "unit",
        x: 100,
        y: 50,
        width: 700,
        height: 400,
        children: [
          {
            id: "module",
            x: 50,
            y: 50,
            width: 500,
            height: 300,
            children: [
              {
                id: "a",
                x: 20,
                y: 40,
                width: 100,
                height: 50,
                ports: [port("a.out", 98, 20)],
              },
              {
                id: "b",
                x: 300,
                y: 140,
                width: 100,
                height: 50,
                ports: [port("b.in", -2, 20), port("b.in2", -2, 40)],
              },
            ],
            edges: [
              {
                id: "a>b",
                sections: [
                  {
                    startPoint: { x: 122, y: 62 },
                    bendPoints: [
                      { x: 200, y: 62 },
                      { x: 200, y: 162 },
                    ],
                    endPoint: { x: 298, y: 162 },
                  },
                ],
              },
              { id: "order only", sections: [] },
            ],
          },
        ],
      },
    ],
  };
}

const TYPES = {
  system: "system",
  unit: "compute_unit",
  module: "module",
  a: "node",
  b: "node",
};

// `data` gives extra data of the elements, by id.
function source(data = {}) {
  return {
    dataOf: (id) => ({ entity_type: TYPES[id], name: id, ...data[id] }),
    stepOf: (id) => (id === "a" || id === "b" ? 0 : 2),
    styleOf: (step) => ({ step }),
    boxPaint: (node, data) => ({
      fill: "#fff",
      stroke: "#000",
      line: 2,
      radius: 2,
      dash: null,
      hollow: data.entity_type === "compute_unit",
      tone: node.id === "b" ? { split: 40, fill: "#999" } : null,
      piers: node.id === "b" ? [10, 90] : null,
    }),
    labelOf: (node) => ({
      text: node.id,
      size: 8,
      y: 10,
      fill: "#000",
      halo: "#fff",
      bold: false,
    }),
    glyphMarks: (node) =>
      node.id === "a"
        ? [
            {
              x: 10,
              y: 30,
              w: 12,
              h: 12,
              line: 1,
              fill: "#fff",
              stroke: "#080",
              data: { peripherals: ["lidar"] },
            },
            {
              x: 40,
              y: 38,
              w: 20,
              h: 8,
              line: 1,
              fill: "#eee",
              stroke: "#888",
            },
          ]
        : [],
    textMarks: (node) => [
      {
        x: node.width / 2,
        y: 10,
        text: node.id,
        size: 8,
        fill: "#000",
        anchor: "middle",
        width: 30,
        title: true,
      },
    ],
    portMark: (port) => ({
      shape: "square",
      fill: "#ccc",
      stroke: "#333",
      data: { name: port.id, ...data[port.id] },
      labels: port.labels.map((label) => ({
        x: label.x,
        y: 2,
        text: label.text,
        size: 5,
        fill: "#000",
        anchor: "start",
        width: label.width,
      })),
    }),
    linkMark: (edge) =>
      edge.id === "order only"
        ? null
        : {
            width: 0.5,
            color: "#555",
            arrow: { length: 4, width: 3 },
            dash: null,
            data: { name: edge.id, ...data[edge.id] },
          },
  };
}

const viewOf = (k, x = 0, y = 0) => ({ k, x, y, width: 1000, height: 600 });
const ids = (scene, kind, shown) =>
  Array.from(shown[kind], (index) => scene[kind][index].id);

test("boxes come parents first, in the space of the root", () => {
  const scene = build(graph(), source());
  assert.deepEqual(
    scene.boxes.map((box) => [box.id, box.x, box.y, box.depth]),
    [
      ["system", 0, 0, 0],
      ["unit", 100, 50, 0],
      ["module", 150, 100, 1],
      ["a", 170, 140, 2],
      ["b", 450, 240, 2],
    ],
  );
  assert.deepEqual(
    scene.boxes.map((box) => box.parent),
    [-1, 0, 1, 2, 2],
  );
  assert.deepEqual(scene.bounds, { x: 0, y: 0, width: 1000, height: 600 });
});

test("ports, their labels and titles are placed from their box", () => {
  const scene = build(graph(), source());
  const out = scene.ports.find((port) => port.id === "a.out");
  assert.deepEqual([out.x, out.y, out.size], [268, 160, 4]);
  assert.equal(scene.boxes[out.box].id, "a");
  const label = scene.texts.find((text) => text.text === "a.out");
  assert.deepEqual([label.x, label.y], [274, 162]);
  const title = scene.texts.find((text) => text.text === "module");
  assert.deepEqual([title.x, title.y], [400, 110]);
});

test("glyphs and the tone and piers of a box are placed from the box", () => {
  const scene = build(graph(), source());
  assert.deepEqual(
    scene.glyphs.map((glyph) => [glyph.x, glyph.y, scene.boxes[glyph.box].id]),
    [
      [180, 170, "a"],
      [210, 178, "a"],
    ],
  );
  const bridge = scene.boxes.find((box) => box.id === "b");
  assert.deepEqual(bridge.tone, { split: 490, fill: "#999" });
  assert.deepEqual(bridge.piers, [460, 540]);
  assert.equal(scene.boxes[0].tone, null);
});

test("boxes, ports and links are found by the id of their element", () => {
  const scene = build(graph(), source());
  assert.equal(scene.boxes[scene.indexOf.boxes.get("module")].id, "module");
  assert.equal(scene.ports[scene.indexOf.ports.get("b.in")].id, "b.in");
  assert.equal(scene.links[scene.indexOf.links.get("a>b")].id, "a>b");
  assert.equal(scene.indexOf.links.get("order only"), undefined);
});

test("a link is placed from the box holding it, an undrawn edge left out", () => {
  const scene = build(graph(), source());
  assert.equal(scene.links.length, 1);
  const [link] = scene.links;
  assert.deepEqual(link.lines, [[272, 162, 350, 162, 350, 262, 448, 262]]);
  assert.deepEqual(
    [link.left, link.top, link.right, link.bottom],
    [272, 162, 448, 262],
  );
  assert.deepEqual(arrowOf(link), {
    x: 448,
    y: 262,
    ux: 1,
    uy: 0,
    length: 4,
    width: 3,
  });
  // An arrowhead of 4 needs 2 px.
  assert.equal(arrowOf(link, 0.4), null);
  assert.notEqual(arrowOf(link, 0.5), null);
});

test("a view shows the marks inside it that are large enough on screen", () => {
  const scene = build(graph(), source());
  const far = scene.visible(viewOf(0.02));
  assert.deepEqual(ids(scene, "boxes", far), [
    "system",
    "unit",
    "module",
    "a",
    "b",
  ]);
  // Ports of 4 need 1.5 px, their labels of 5 need 3 px, a link of 0.5 needs
  // 0.02 px, and a title of 8 is drawn from the size a label stands in to.
  assert.equal(far.ports.length, 0);
  assert.equal(far.texts.length, 0);
  assert.equal(far.links.length, 0);

  const ports = scene.visible(viewOf(MIN_PX.port / 4));
  assert.equal(ports.ports.length, 3);
  assert.equal(ports.texts.length, 0);
  assert.equal(ports.links.length, 1);

  const labels = scene.visible(viewOf(MIN_PX.text / 5));
  assert.deepEqual(
    Array.from(labels.texts, (index) => scene.texts[index].text),
    ["a.out", "b.in", "b.in2"],
  );
  const titles = scene.visible(viewOf(LABEL_PX / 8));
  assert.deepEqual(
    Array.from(titles.texts, (index) => scene.texts[index].text),
    ["system", "unit", "module", "a", "a.out", "b", "b.in", "b.in2"],
  );

  // A view of the scene around node a at zoom 4.
  const near = scene.visible({
    k: 4,
    x: -640,
    y: -520,
    width: 480,
    height: 280,
  });
  assert.deepEqual(ids(scene, "boxes", near), [
    "system",
    "unit",
    "module",
    "a",
  ]);
  assert.deepEqual(ids(scene, "ports", near), ["a.out"]);
  assert.deepEqual(ids(scene, "links", near), ["a>b"]);
});

test("a link whose extent is a dot on screen is left out", () => {
  const scene = build(graph(), source());
  scene.styleLink(0, 200, null);
  // The extent of 176 needs 2 px.
  assert.equal(scene.visible(viewOf(0.011)).links.length, 0);
  assert.equal(scene.visible(viewOf(0.012)).links.length, 1);
});

test("the ports of a side are one bundle under the zoom they are drawn at", () => {
  const scene = build(graph(), source());
  assert.deepEqual(
    scene.bundles.map((b) => [scene.boxes[b.box].id, b.x, b.y, b.h, b.count]),
    [
      ["a", 268, 160, 4, 1],
      ["b", 448, 260, 24, 2],
    ],
  );
  // The bundle of 24 needs 2 px; the ports of 4 are drawn from 1.5 px.
  const shownAt = (k) =>
    Array.from(
      scene.visible(viewOf(k)).bundles,
      (index) => scene.boxes[scene.bundles[index].box].id,
    );
  assert.deepEqual(shownAt(0.05), []);
  assert.deepEqual(shownAt(0.2), ["b"]);
  assert.deepEqual(shownAt(MIN_PX.port / 4), []);
});

test("a box whose title is too small shows its name at a fixed size", () => {
  const scene = build(graph(), source());
  const widthOf = (text) => text.length * 0.5;
  const labelsAt = (view) =>
    scene.labels(view, scene.visible(view).boxes, widthOf);
  const half = (LABEL_PX * 1.2) / 2;

  const view = viewOf(0.5);
  const labels = labelsAt(view);
  assert.deepEqual(
    labels.map((label) => [label.text, label.x * 0.5, label.y * 0.5]),
    [
      ["system", 250, half + 1],
      ["unit", 225, 25 + half + 1],
      ["module", 200, 50 + half + 1],
      ["a", 110, 82.5],
      ["b", 250, 132.5],
    ],
  );
  assert.equal(labels[0].size, LABEL_PX / 0.5);

  // A title read at its laid-out size needs no label.
  assert.deepEqual(labelsAt(viewOf(LABEL_PX / 8)), []);
  // A box too low for a label has none.
  assert.deepEqual(
    labelsAt(viewOf(0.05)).map((label) => label.text),
    ["system"],
  );
  // A name is cut to the part of its box in the view.
  const narrow = { ...view, width: 26 };
  assert.deepEqual(
    labelsAt(narrow).map((label) => [label.text, label.x * 0.5]),
    [["sys…", 13]],
  );
  // A label that would cover the label of an outer box is left out.
  scene.boxes[1].x = 150;
  scene.boxes[1].y = 2;
  assert.deepEqual(
    labelsAt(view)
      .slice(0, 2)
      .map((label) => label.text),
    ["system", "module"],
  );
});

test("a mark comes in over a stretch above its least zoom", () => {
  assert.equal(fadeIn(2, 2), 0);
  assert.ok(Math.abs(fadeIn(2, 2.3) - 0.5) < 1e-9);
  assert.equal(fadeIn(2, 4), 1);
  assert.equal(fadeIn(0, 1), 1);
});

test("the mark under a point is a port, else a link, else the innermost box", () => {
  const scene = build(graph(), source());
  const at = (x, y, k = 4) => {
    const found = scene.hit(x, y, k);
    return found && [found.kind, found.mark.id];
  };
  assert.deepEqual(at(270, 162), ["port", "a.out"]);
  assert.deepEqual(at(350, 200), ["link", "a>b"]);
  assert.deepEqual(at(200, 150), ["box", "a"]);
  // A glyph is found when it carries data.
  assert.equal(scene.hit(185, 175, 4).kind, "glyph");
  assert.deepEqual(at(215, 180), ["box", "a"]);
  assert.deepEqual(at(185, 175, 0.2), ["box", "a"]);
  assert.deepEqual(at(600, 300), ["box", "module"]);
  // Inside the compute unit only its outline is its body.
  assert.deepEqual(at(120, 70), ["box", "system"]);
  assert.deepEqual(at(100, 200), ["box", "unit"]);
  assert.equal(at(2000, 2000), null);
  // A port too small to be drawn at a zoom is not found at it.
  assert.deepEqual(at(270, 162, 0.2), ["link", "a>b"]);
});

test("a restyled link takes the least zoom of its width and is restored", () => {
  const scene = build(graph(), source());
  const [link] = scene.links;
  const least = link.min;
  scene.styleLink(0, 1, "#f00");
  assert.deepEqual([link.width, link.color], [1, "#f00"]);
  assert.equal(link.min, least / 2);
  scene.styleLink(0, null, null);
  assert.deepEqual([link.width, link.color, link.min], [0.5, "#555", least]);
});

test("a lit mark takes the colour it is lit in, and twice its line lit wide", () => {
  const scene = build(graph(), source());
  const [link] = scene.links;
  const box = scene.boxes[3];
  assert.deepEqual(linkLine(link), { color: "#555", width: 0.5 });
  assert.deepEqual(boxLine(box), { color: "#000", width: 2 });
  link.lit = box.lit = "#00f";
  assert.deepEqual(linkLine(link), { color: "#00f", width: 0.5 });
  link.litWide = box.litWide = true;
  assert.deepEqual(linkLine(link), { color: "#00f", width: 1 });
  assert.deepEqual(boxLine(box), { color: "#00f", width: 4 });
});

test("the dot of a link sits at its start, along its first segment", () => {
  const scene = build(graph(), source());
  const [link] = scene.links;
  assert.equal(dotOf(link), null);
  link.dot = { size: 10, color: "#088", fill: "#fff" };
  assert.deepEqual(dotOf(link), {
    x: 277,
    y: 162,
    r: 4.25,
    line: 1.5,
    color: "#088",
    fill: "#fff",
  });
});

test("a debug level fades what it does not run", () => {
  const scene = build(
    graph(),
    source({
      a: { debug: true },
      "b.in": { debug_bridged: true },
      "a>b": { debug: true },
    }),
  );
  const alphas = () => ({
    a: scene.boxes[3].alpha,
    b: scene.boxes[4].alpha,
    out: scene.ports[0].alpha,
    in: scene.ports[1].alpha,
    link: scene.links[0].alpha,
    glyph: scene.glyphs[0].alpha,
    title: scene.texts.find((text) => text.text === "a").alpha,
    label: scene.texts.find((text) => text.text === "b.in").alpha,
  });
  const full = { a: 1, b: 1, out: 1, in: 1, link: 1, glyph: 1, title: 1 };
  assert.deepEqual(alphas(), { ...full, label: 1 });
  // What a debug box holds fades with it; a bridge entry carrying debug
  // connections only fades with its label.
  scene.fade("off");
  assert.deepEqual(alphas(), {
    a: 0.2,
    b: 1,
    out: 0.2,
    in: 0.2,
    link: 0.2,
    glyph: 0.2,
    title: 0.2,
    label: 0.2,
  });
  scene.fade("local");
  assert.deepEqual(alphas(), { ...full, in: 0.2, label: 0.2 });
  scene.fade(null);
  assert.deepEqual(alphas(), { ...full, label: 1 });
});

test("a selection sinks the marks that are not lit", () => {
  const scene = build(graph(), source());
  scene.boxes[3].lit = "#f00";
  scene.ports[0].lit = "#f00";
  scene.sink(true);
  const title = (name) => scene.texts.find((text) => text.text === name);
  assert.deepEqual(
    [
      scene.boxes[0].alpha,
      scene.boxes[3].alpha,
      scene.boxes[4].alpha,
      scene.ports[0].alpha,
      scene.ports[1].alpha,
      scene.links[0].alpha,
      scene.glyphs[0].alpha,
      title("a").alpha,
      title("b").alpha,
    ],
    [1, 1, 0.45, 1, 0.45, 0.45, 1, 1, 0.45],
  );
  // A mark the debug level does not run stays fainter than a sunk one.
  scene.dim({ boxes: new Set(), ports: new Set(), links: new Set() });
  assert.equal(scene.boxes[4].alpha, 0.2);
  scene.dim(null);
  scene.sink(false);
  assert.equal(scene.boxes[4].alpha, 1);
});

test("a box without an inside casts a shadow, deeper when lit", () => {
  const scene = build(graph(), source());
  assert.equal(liftOf(scene.boxes[0]), 0);
  assert.equal(liftOf(scene.boxes[3]), 2);
  assert.equal(liftOf({ ...scene.boxes[3], lit: "#f00" }), 5);
  assert.equal(liftOf({ ...scene.boxes[3], hollow: true }), 0);
});

test("the gauge of a box is a track and its share per rated side", () => {
  const box = { x: 100, y: 50, w: 200, h: 50 };
  assert.deepEqual(gaugeBars(box), []);
  const gauge = { inColor: "#0a0", outColor: "#f80", track: "#ccc" };
  const bars = gaugeBars({ ...box, gauge: { ...gauge, in: 0.5, out: null } });
  // Pad 2.5, height 4, each half (200 - 7.5) / 2 wide.
  assert.deepEqual(bars, [
    { x: 102.5, y: 93.5, w: 96.25, h: 4, fill: "#ccc" },
    { x: 102.5, y: 93.5, w: 48.125, h: 4, fill: "#0a0" },
  ]);
  const both = gaugeBars({ ...box, gauge: { ...gauge, in: 0, out: 1 } });
  assert.equal(both.length, 4);
  assert.deepEqual(both[3], {
    x: 201.25,
    y: 93.5,
    w: 96.25,
    h: 4,
    fill: "#f80",
  });
});

test("a filter fades the marks outside the kept ones, on top of the debug fade", () => {
  const scene = build(graph(), source({ "b.in": { debug_bridged: true } }));
  const alphas = () => ({
    a: scene.boxes[3].alpha,
    b: scene.boxes[4].alpha,
    out: scene.ports[0].alpha,
    in: scene.ports[1].alpha,
    link: scene.links[0].alpha,
    glyph: scene.glyphs[0].alpha,
    title: scene.texts.find((text) => text.text === "a").alpha,
  });
  const full = { a: 1, b: 1, out: 1, in: 1, link: 1, glyph: 1, title: 1 };
  // The glyph and the title of the box `a` follow it.
  scene.dim({ boxes: new Set([3]), ports: new Set([0]), links: new Set() });
  assert.deepEqual(alphas(), { ...full, b: 0.2, in: 0.2, link: 0.2 });
  scene.dim({ boxes: new Set([4]), ports: new Set([1]), links: new Set([0]) });
  assert.deepEqual(alphas(), {
    ...full,
    a: 0.2,
    out: 0.2,
    glyph: 0.2,
    title: 0.2,
  });
  // A kept mark the debug level does not run stays faded.
  scene.fade("local");
  assert.equal(scene.ports[1].alpha, 0.2);
  scene.dim(null);
  assert.deepEqual(alphas(), { ...full, in: 0.2 });
  scene.fade(null);
  assert.deepEqual(alphas(), full);
});

test("the SVG document of a scene holds every mark, with a margin", () => {
  const scene = build(graph(), source());
  scene.links[0].lit = "#00f";
  const { text, width, height } = toSvg(scene, {
    fontFamily: "sans-serif",
    background: "#fafafa",
    over: '<g id="over"/>',
  });
  assert.deepEqual([width, height], [1020, 620]);
  assert.match(text, /^<svg xmlns="http:\/\/www.w3.org\/2000\/svg"/);
  assert.match(text, /viewBox="-10 -10 1020 620"/);
  const count = (pattern) => (text.match(pattern) || []).length;
  // The background, five boxes with the tone of one, two glyphs, three ports.
  assert.equal(count(/<rect /g), 1 + 5 * 2 + 1 + 2 + 3);
  assert.equal(count(/<text /g), scene.texts.length);
  assert.match(text, /d="M272 162L350 162L350 262L448 262"[^>]*stroke="#00f"/);
  assert.match(text, /<g id="over"\/><\/svg>$/);
});

test("distance to a polyline is the distance to its nearest segment", () => {
  const line = [0, 0, 10, 0, 10, 10];
  assert.equal(distanceToLine(line, 5, 3), 3);
  assert.equal(distanceToLine(line, 13, 5), 3);
  assert.equal(distanceToLine(line, -4, 3), 5);
});

test("a dash pattern too short on screen is a faint solid line", () => {
  assert.deepEqual(dashAt(null, 1), { dash: null, alpha: 1 });
  assert.deepEqual(dashAt([1, 3], 1), { dash: [1, 3], alpha: 1 });
  assert.deepEqual(dashAt([1, 3], 0.5), { dash: null, alpha: 0.25 });
});

test("a segment is cut to the stretch inside a rectangle", () => {
  const box = { left: 0, top: 0, right: 10, bottom: 10 };
  assert.deepEqual(clipSegment(-10, 5, 30, 5, box), [0.25, 0.5]);
  assert.deepEqual(clipSegment(2, 2, 8, 8, box), [0, 1]);
  assert.deepEqual(clipSegment(5, -5, 5, 5, box), [0.5, 1]);
  assert.equal(clipSegment(-10, 20, 30, 20, box), null);
  assert.equal(clipSegment(20, 0, 20, 10, box), null);
});
