// Node scene: a laid-out node diagram as flat lists of marks (boxes, links,
// ports, glyphs and texts) in one coordinate space, parents before the boxes
// they hold. Each mark carries the least zoom it is drawn at, so a renderer draws
// the marks `visible` gives for a view and `hit` finds the mark under a
// point; both read the same rule. Under the zoom its ports are drawn at, a
// box shows them gathered into one bundle per side, and under the zoom its
// title is read at, its name as a label of a fixed size on screen (`labels`). A scene holds no DOM: the `source` of
// `build` gives the data, sizes and paint of each laid-out element.
(function () {
  const SD = window.SD;

  // Least on-screen size of a mark, in pixels: the longer side of a box or a
  // glyph, the side of a port, the font size of a text, the width of a link
  // and the longer side of its extent, the length of an arrowhead, the period
  // of a dash pattern, the length of a port bundle, and the shorter side of a
  // box that casts a shadow and the height of one that shows its gauge.
  const MIN_PX = {
    box: 1,
    glyph: 3,
    port: 1.5,
    text: 3,
    link: 0.02,
    span: 2,
    arrow: 2,
    dash: 3,
    bundle: 2,
    shadow: 12,
    gauge: 14,
  };
  // Size of a label on screen, in pixels: the least size the laid-out title
  // of a box is read at, and the size its name is drawn at under it.
  const LABEL_PX = 9;
  // Room a label keeps to the sides of its box, in pixels, the least count of
  // characters a cut name keeps, and the height of a box over the size of
  // its label: a box that holds others, and one that holds none.
  const LABEL_PAD_PX = 3;
  const LABEL_MIN_CHARS = 3;
  const LABEL_ROOM = { holder: 2.5, leaf: 1.3 };
  // Height of the line of a label over its size.
  const LABEL_LINE = 1.2;
  // A mark comes in over this share of its least zoom.
  const FADE_IN = 0.3;
  // Width of the line of a mark lit wide over its own.
  const LIT_WIDTH = 2;
  // Margin around an exported drawing, as a fraction of its longer side.
  const EXPORT_MARGIN_RATIO = 0.01;
  // Opacity of a mark the debug level does not run.
  const FADED = 0.2;
  // Opacity of a mark outside the selection while there is one.
  const SUNK = 0.45;
  // Shadow a box drawn without an inside casts, in pixels: plain, and lit.
  const LIFT_PX = [2, 5];
  // Gauge of a box: its height as a share of the box's and at most, and its
  // distance to the outline as a share of the box's shorter side.
  const GAUGE_HEIGHT = 0.08;
  const GAUGE_MOST = 6;
  const GAUGE_PAD = 0.05;
  // Kinds of marks, in the order they are drawn.
  const KINDS = ["boxes", "glyphs", "bundles", "links", "ports", "texts"];
  // Reach of a click around a port or a link, in pixels.
  const HIT_REACH_PX = 3;

  const minScale = (kind, size) => (size > 0 ? MIN_PX[kind] / size : Infinity);

  // Least zoom of a link of `width` whose extent is `across` by `down`.
  const linkMin = (width, across, down) =>
    Math.max(minScale("link", width), minScale("span", Math.max(across, down)));

  const debugOf = (data) => (data?.debug_bridged ? 2 : data?.debug ? 1 : 0);

  // Points of a link section, in the space of the box holding the link.
  const sectionPoints = (section) => [
    section.startPoint,
    ...(section.bendPoints || []),
    section.endPoint,
  ];

  // Marks of `graph`, a laid-out ELK graph. `source` gives, for the elements
  // of the graph: `dataOf(id)`, `stepOf(id)`, `styleOf(step)`,
  // `boxPaint(node, data, depth, style)`, `textMarks(node, data, depth,
  // style)`, `glyphMarks(node, data, style)`, `portMark(port, node, data,
  // style)`, and `linkMark(edge, step, style)`, which is null for an edge that
  // is not drawn. Texts, glyphs and the `tone` and `piers` of a box are placed
  // from the corner of the box, a port label from the corner of its port; a
  // text mark carries its `width` and `anchor` (start, middle or end). `debug`
  // of a mark is 1 for one the debug level "off" does not run, 2 for one
  // "local" does not run either, by the data of its element; what a box holds
  // takes the mark of the box. `labelOf(node, data, depth, style)` gives the
  // name of a box with its laid-out size, the height `y` of its middle under
  // the top of the box and its paint, or null; the text marks of the box with
  // `title` set are the laid-out title the label stands in for.
  function build(graph, source) {
    const boxes = [];
    const links = [];
    const ports = [];
    const glyphs = [];
    const bundles = [];
    const texts = [];

    // A laid-out title is drawn from the zoom its name is read at.
    const addText = (mark, box, ox, oy, debug) => {
      const label = mark.title && boxes[box].label;
      texts.push({
        ...mark,
        x: ox + mark.x,
        y: oy + mark.y,
        box,
        debug,
        min: Math.max(
          minScale("text", mark.size),
          label ? LABEL_PX / label.size : 0,
        ),
      });
    };

    // One bundle per side of a box for the ports on it, from the first to
    // the last, drawn under the zoom the ports are.
    const addBundles = (index, debug) => {
      const box = boxes[index];
      const sides = [[], []];
      for (let i = ports.length - 1; i >= 0 && ports[i].box === index; i -= 1) {
        const port = ports[i];
        sides[port.x + port.size / 2 - box.x > box.w / 2 ? 1 : 0].push(port);
      }
      sides.forEach((side) => {
        if (!side.length) return;
        const top = Math.min(...side.map((port) => port.y));
        const bottom = Math.max(...side.map((port) => port.y + port.size));
        const size = side[0].size;
        bundles.push({
          x: Math.min(...side.map((port) => port.x)),
          y: top,
          w: size,
          h: bottom - top,
          count: side.length,
          fill: side[0].stroke,
          box: index,
          debug,
          min: minScale("bundle", bottom - top),
          max: minScale("port", size),
        });
      });
    };

    const walk = (node, depth, originX, originY, parent, held) => {
      const data = source.dataOf(node.id) || {};
      const step = source.stepOf(node.id);
      const style = source.styleOf(step);
      const x = originX + (node.x || 0);
      const y = originY + (node.y || 0);
      const w = node.width || 0;
      const h = node.height || 0;
      const index = boxes.length;
      const debug = Math.max(held, debugOf(data));
      const paint = source.boxPaint(node, data, depth, style);
      boxes.push({
        id: node.id,
        x,
        y,
        w,
        h,
        depth,
        step,
        parent,
        data,
        debug,
        min: minScale("box", Math.max(w, h)),
        ...paint,
        tone: paint.tone && { ...paint.tone, split: x + paint.tone.split },
        piers: paint.piers && paint.piers.map((pier) => x + pier),
        label: source.labelOf(node, data, depth, style),
        holds: !!node.children?.length,
        gauge: null,
      });
      (source.textMarks(node, data, depth, style) || []).forEach((mark) =>
        addText(mark, index, x, y, debug),
      );
      (source.glyphMarks(node, data, style) || []).forEach((mark) =>
        glyphs.push({
          ...mark,
          x: x + mark.x,
          y: y + mark.y,
          box: index,
          debug,
          min: minScale("glyph", Math.max(mark.w, mark.h)),
        }),
      );

      (node.ports || []).forEach((port) => {
        const mark = source.portMark(port, node, data, style);
        const size = port.width || 0;
        const own = debugOf(mark.data);
        ports.push({
          id: port.id,
          x: x + (port.x || 0),
          y: y + (port.y || 0),
          size,
          box: index,
          shape: mark.shape,
          fill: mark.fill,
          stroke: mark.stroke,
          data: mark.data,
          debug: Math.max(debug, own),
          min: minScale("port", size),
        });
        (mark.labels || []).forEach((label) =>
          addText(
            label,
            index,
            x + (port.x || 0),
            y + (port.y || 0),
            Math.max(debug, own === 2 ? 2 : 0),
          ),
        );
      });

      addBundles(index, debug);

      // A compute unit cluster is not a design level.
      (node.children || []).forEach((child) => {
        const cluster =
          (source.dataOf(child.id) || {}).entity_type === "compute_unit";
        walk(child, cluster ? depth : depth + 1, x, y, index, debug);
      });

      (node.edges || []).forEach((edge) => {
        if (!edge.sections) return;
        const mark = source.linkMark(edge, step, style);
        if (!mark) return;
        const lines = edge.sections.map((section) =>
          sectionPoints(section).flatMap((point) => [x + point.x, y + point.y]),
        );
        let left = Infinity;
        let top = Infinity;
        let right = -Infinity;
        let bottom = -Infinity;
        lines.forEach((line) => {
          for (let i = 0; i < line.length; i += 2) {
            left = Math.min(left, line[i]);
            right = Math.max(right, line[i]);
            top = Math.min(top, line[i + 1]);
            bottom = Math.max(bottom, line[i + 1]);
          }
        });
        links.push({
          id: edge.id,
          lines,
          left,
          top,
          right,
          bottom,
          box: index,
          step,
          ...mark,
          debug: Math.max(debug, debugOf(mark.data)),
          baseWidth: mark.width,
          baseColor: mark.color,
          min: linkMin(mark.width, right - left, bottom - top),
        });
      });
    };
    walk(graph, 0, 0, 0, -1, 0);

    const root = boxes[0];
    return sceneOf({
      boxes,
      links,
      ports,
      glyphs,
      bundles,
      texts,
      bounds: { x: root.x, y: root.y, width: root.w, height: root.h },
    });
  }

  // Bounding boxes of `count` marks, four numbers each, filled by `boundsOf`.
  function extents(marks, boundsOf) {
    const box = new Float64Array(marks.length * 4);
    marks.forEach((mark, i) => box.set(boundsOf(mark), i * 4));
    return box;
  }

  function sceneOf(scene) {
    const { boxes, links, ports, glyphs, bundles, texts } = scene;
    const extent = {
      boxes: extents(boxes, (b) => [b.x, b.y, b.x + b.w, b.y + b.h]),
      links: extents(links, (l) => [l.left, l.top, l.right, l.bottom]),
      ports: extents(ports, (p) => [p.x, p.y, p.x + p.size, p.y + p.size]),
      glyphs: extents(glyphs, (g) => [g.x, g.y, g.x + g.w, g.y + g.h]),
      bundles: extents(bundles, (b) => [b.x, b.y, b.x + b.w, b.y + b.h]),
      texts: extents(texts, (t) => {
        const left =
          t.anchor === "middle"
            ? t.x - t.width / 2
            : t.anchor === "end"
              ? t.x - t.width
              : t.x;
        return [left, t.y - t.size, left + t.width, t.y + t.size];
      }),
    };
    const lists = { boxes, links, ports, glyphs, bundles, texts };
    // Index of each box, port and link by the id of its element.
    const byId = (marks) =>
      new Map(marks.map((mark, index) => [mark.id, index]));
    const indexOf = {
      boxes: byId(boxes),
      ports: byId(ports),
      links: byId(links),
    };
    const shown = Object.fromEntries(
      KINDS.map((kind) => [kind, new Int32Array(lists[kind].length)]),
    );

    // Indices of the marks drawn in `view` ({x, y, k} of the transform and
    // the width and height of the viewport), per kind in scene order: the
    // marks inside it from their least zoom, and under their `max` zoom for
    // the ones that have one. The arrays are reused by the next call.
    function visible(view) {
      const k = view.k;
      const left = -view.x / k;
      const top = -view.y / k;
      const right = left + view.width / k;
      const bottom = top + view.height / k;
      const result = {};
      for (const kind of KINDS) {
        const marks = lists[kind];
        const box = extent[kind];
        const out = shown[kind];
        let count = 0;
        for (let i = 0, o = 0; i < marks.length; i += 1, o += 4) {
          if (
            marks[i].min <= k &&
            !(marks[i].max <= k) &&
            box[o] <= right &&
            box[o + 2] >= left &&
            box[o + 1] <= bottom &&
            box[o + 3] >= top
          )
            out[count++] = i;
        }
        result[kind] = out.subarray(0, count);
      }
      return result;
    }

    // Mark drawn at zoom `k` under the point (x, y) of the scene: a port, else
    // a glyph that carries data, else a link, else the innermost box; null
    // over none. The outline of a hollow box is its only body.
    function hit(x, y, k) {
      const reach = HIT_REACH_PX / k;
      for (let i = ports.length - 1; i >= 0; i -= 1) {
        const p = ports[i];
        if (
          p.min <= k &&
          x >= p.x - reach &&
          x <= p.x + p.size + reach &&
          y >= p.y - reach &&
          y <= p.y + p.size + reach
        )
          return { kind: "port", index: i, mark: p };
      }
      for (let i = glyphs.length - 1; i >= 0; i -= 1) {
        const g = glyphs[i];
        if (
          g.data &&
          g.min <= k &&
          x >= g.x &&
          x <= g.x + g.w &&
          y >= g.y &&
          y <= g.y + g.h
        )
          return { kind: "glyph", index: i, mark: g };
      }
      for (let i = links.length - 1; i >= 0; i -= 1) {
        const l = links[i];
        const near = Math.max(reach, l.width / 2);
        if (
          l.min > k ||
          x < l.left - near ||
          x > l.right + near ||
          y < l.top - near ||
          y > l.bottom + near
        )
          continue;
        if (l.lines.some((line) => distanceToLine(line, x, y) <= near))
          return { kind: "link", index: i, mark: l };
      }
      for (let i = boxes.length - 1; i >= 0; i -= 1) {
        const b = boxes[i];
        if (b.min > k) continue;
        const inside = x >= b.x && x <= b.x + b.w && y >= b.y && y <= b.y + b.h;
        if (!b.hollow) {
          if (inside) return { kind: "box", index: i, mark: b };
          continue;
        }
        const edge = Math.max(reach, b.line / 2);
        const outer =
          x >= b.x - edge &&
          x <= b.x + b.w + edge &&
          y >= b.y - edge &&
          y <= b.y + b.h + edge;
        const inner =
          x > b.x + edge &&
          x < b.x + b.w - edge &&
          y > b.y + edge &&
          y < b.y + b.h - edge;
        if (outer && !inner) return { kind: "box", index: i, mark: b };
      }
      return null;
    }

    // Width and colour of a link; null for either restores the one it was
    // built with.
    function styleLink(index, width, color) {
      const link = links[index];
      link.width = width ?? link.baseWidth;
      link.color = color ?? link.baseColor;
      link.min = linkMin(
        link.width,
        link.right - link.left,
        link.bottom - link.top,
      );
    }

    // Names drawn at a fixed size on screen in `view`, for the boxes among
    // `shownBoxes` whose laid-out title is under the size it is read at: the
    // name of a box that holds others at the top of the box, of one that
    // holds none in its middle, across the part of the box in the view, cut
    // to it. `widthOf(text, bold)` is the width of a text over its font
    // size. An outer box places its label first, and a label that would
    // cover one already placed is left out. Each label carries its place and
    // size in the scene.
    function labels(view, shownBoxes, widthOf) {
      const { k } = view;
      const order = Array.from(shownBoxes)
        .filter((index) => {
          const { label } = boxes[index];
          return label && label.size * k < LABEL_PX;
        })
        .sort(
          (a, b) =>
            boxes[a].depth - boxes[b].depth ||
            boxes[b].w * boxes[b].h - boxes[a].w * boxes[a].h,
        );
      const placed = [];
      const out = [];
      const half = (LABEL_PX * LABEL_LINE) / 2;
      for (const index of order) {
        const box = boxes[index];
        const { label } = box;
        const room = LABEL_ROOM[box.holds ? "holder" : "leaf"];
        if (box.h * k < LABEL_PX * room) continue;
        const left = Math.max(box.x * k + view.x, 0);
        const right = Math.min((box.x + box.w) * k + view.x, view.width);
        const text = cutTo(
          label.text,
          (right - left - LABEL_PAD_PX * 2) / LABEL_PX,
          (piece) => widthOf(piece, label.bold),
        );
        if (!text) continue;
        const width = widthOf(text, label.bold) * LABEL_PX;
        const x = (left + right) / 2;
        const y =
          view.y +
          box.y * k +
          (box.holds ? Math.max(half + 1, label.y * k) : (box.h * k) / 2);
        const rect = [x - width / 2, y - half, x + width / 2, y + half];
        if (rect[3] < 0 || rect[1] > view.height) continue;
        if (
          placed.some(
            (other) =>
              rect[0] < other[2] &&
              rect[2] > other[0] &&
              rect[1] < other[3] &&
              rect[3] > other[1],
          )
        )
          continue;
        placed.push(rect);
        out.push({
          text,
          x: (x - view.x) / k,
          y: (y - view.y) / k,
          size: LABEL_PX / k,
          fill: label.fill,
          halo: label.halo,
          bold: label.bold,
          opacity: (label.opacity ?? 1) * box.alpha,
          box: index,
        });
      }
      return out;
    }

    // A mark is faded while the debug level does not run it or the filter
    // leaves it out.
    const settle = () =>
      KINDS.forEach((kind) =>
        lists[kind].forEach((mark) => {
          mark.alpha = mark.off || mark.dimmed ? FADED : mark.sunk ? SUNK : 1;
        }),
      );

    // Fades the marks the debug `level` does not run.
    function fade(level) {
      KINDS.forEach((kind) =>
        lists[kind].forEach((mark) => {
          mark.off =
            (level === "off" && mark.debug > 0) ||
            (level === "local" && mark.debug === 2);
        }),
      );
      settle();
    }

    // Fades the marks outside `kept`, the sets of the indices of the boxes,
    // ports and links to keep; the glyphs, bundles and texts of a box follow
    // it. Null fades none.
    function dim(kept) {
      KINDS.forEach((kind) =>
        lists[kind].forEach((mark, index) => {
          mark.dimmed =
            !!kept &&
            !(kept[kind] ? kept[kind].has(index) : kept.boxes.has(mark.box));
        }),
      );
      settle();
    }

    // Sinks the marks outside the selection while `on`: the boxes, ports and
    // links not lit, and the glyphs, bundles and texts of a box not lit. The
    // outermost box stays.
    function sink(on) {
      KINDS.forEach((kind) =>
        lists[kind].forEach((mark) => {
          const lit =
            kind === "boxes" || kind === "ports" || kind === "links"
              ? mark.lit || mark.depth === 0
              : boxes[mark.box]?.lit;
          mark.sunk = !!on && !lit;
        }),
      );
      settle();
    }
    fade(null);

    return {
      ...scene,
      indexOf,
      visible,
      labels,
      hit,
      styleLink,
      fade,
      dim,
      sink,
    };
  }

  // `text` cut to `room`, an ellipsis standing for the cut; null when fewer
  // than the least count of its characters fit. `widthOf(piece)` measures.
  function cutTo(text, room, widthOf) {
    if (widthOf(text) <= room) return text;
    let low = 0;
    let high = text.length - 1;
    while (low < high) {
      const middle = Math.ceil((low + high) / 2);
      if (widthOf(`${text.slice(0, middle)}…`) <= room) low = middle;
      else high = middle - 1;
    }
    return low >= LABEL_MIN_CHARS ? `${text.slice(0, low)}…` : null;
  }

  // Opacity a mark of least zoom `min` comes in with at zoom `k`.
  const fadeIn = (min, k) =>
    min > 0 ? Math.min(1, Math.max(0, (k / min - 1) / FADE_IN)) : 1;

  // Distance of (x, y) to the polyline `line`, a flat list of coordinates.
  function distanceToLine(line, x, y) {
    let best = Infinity;
    for (let i = 0; i + 3 < line.length; i += 2) {
      const ax = line[i];
      const ay = line[i + 1];
      const dx = line[i + 2] - ax;
      const dy = line[i + 3] - ay;
      const length = dx * dx + dy * dy;
      const t = length
        ? Math.min(1, Math.max(0, ((x - ax) * dx + (y - ay) * dy) / length))
        : 0;
      best = Math.min(best, Math.hypot(x - ax - t * dx, y - ay - t * dy));
    }
    return best;
  }

  // Tip, direction and size of the arrowhead of a link at zoom `k`; null
  // without one and under its least length.
  function arrowOf(link, k = Infinity) {
    if (!link.arrow || link.arrow.length * k < MIN_PX.arrow) return null;
    const line = link.lines[link.lines.length - 1];
    const n = line.length;
    if (n < 4) return null;
    const dx = line[n - 2] - line[n - 4];
    const dy = line[n - 1] - line[n - 3];
    const length = Math.hypot(dx, dy) || 1;
    return {
      x: line[n - 2],
      y: line[n - 1],
      ux: dx / length,
      uy: dy / length,
      length: link.arrow.length,
      width: link.arrow.width,
    };
  }

  // Dash pattern of a line at zoom `k`, as [dash, gap], and the opacity of
  // the line: a pattern under its least period is a solid line as faint as
  // the share of its length the dashes cover.
  function dashAt(dash, k) {
    if (!dash) return { dash: null, alpha: 1 };
    const period = dash[0] + dash[1];
    return period * k >= MIN_PX.dash
      ? { dash, alpha: 1 }
      : { dash: null, alpha: dash[0] / period };
  }

  // Stretch of the segment from (ax, ay) to (bx, by) inside the rectangle
  // `box` ({left, top, right, bottom}), as its start and end shares of the
  // segment; null for a segment outside.
  function clipSegment(ax, ay, bx, by, box) {
    let from = 0;
    let to = 1;
    const dx = bx - ax;
    const dy = by - ay;
    const edges = [
      [-dx, ax - box.left],
      [dx, box.right - ax],
      [-dy, ay - box.top],
      [dy, box.bottom - ay],
    ];
    for (const [p, q] of edges) {
      if (p === 0) {
        if (q < 0) return null;
      } else if (p < 0) from = Math.max(from, q / p);
      else to = Math.min(to, q / p);
    }
    return from <= to ? [from, to] : null;
  }

  // Colour and width of the outline of a box and of a link as drawn: a lit
  // mark takes the colour it is lit in, and twice its width when lit wide.
  const boxLine = (box) => ({
    color: box.lit || box.stroke,
    width: box.lit && box.litWide ? box.line * LIT_WIDTH : box.line,
  });
  const linkLine = (link) => ({
    color: link.lit || link.color,
    width: link.lit && link.litWide ? link.width * LIT_WIDTH : link.width,
  });

  // Corners of an arrowhead, tip first, and of a diamond port, as a flat list.
  function arrowCorners({ x, y, ux, uy, length, width }) {
    const half = width / 2;
    const bx = x - ux * length;
    const by = y - uy * length;
    return [
      x,
      y,
      bx - uy * half,
      by + ux * half,
      bx + uy * half,
      by - ux * half,
    ];
  }
  function diamondCorners({ x, y, size }) {
    const half = size / 2;
    const reach = half * 0.4;
    return [
      x + half,
      y - reach,
      x + size + reach,
      y + half,
      x + half,
      y + size + reach,
      x - reach,
      y + half,
    ];
  }

  // Circle of the dot at the start of a link that carries one (`dot` of the
  // link: its size, colour and fill): its centre, radius and line width.
  function dotOf(link) {
    if (!link.dot) return null;
    const line = link.lines[0];
    const dx = line[2] - line[0];
    const dy = line[3] - line[1];
    const length = Math.hypot(dx, dy) || 1;
    const { size } = link.dot;
    return {
      x: line[0] + (dx / length) * (size / 2),
      y: line[1] + (dy / length) * (size / 2),
      r: size * 0.425,
      line: size * 0.15,
      color: link.dot.color,
      fill: link.dot.fill,
    };
  }

  const escaped = (value) =>
    String(value).replace(
      /[&<>"]/g,
      (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c],
    );
  const tag = (name, attributes, body) => {
    const text = Object.entries(attributes)
      .filter(([, value]) => value !== null && value !== undefined)
      .map(([key, value]) => ` ${key}="${escaped(value)}"`)
      .join("");
    return body === undefined
      ? `<${name}${text}/>`
      : `<${name}${text}>${body}</${name}>`;
  };
  const points = (flat) => {
    let d = `M${flat[0]} ${flat[1]}`;
    for (let i = 2; i < flat.length; i += 2) d += `L${flat[i]} ${flat[i + 1]}`;
    return d;
  };
  const dimmed = (alpha) => (alpha === 1 || alpha === undefined ? null : alpha);

  // The whole scene as a standalone SVG document in scene units, every mark
  // drawn whatever its size, on `background`; `over` is SVG markup drawn over
  // the marks. Returns the text of the document and its width and height.
  // Offset in pixels of the shadow of `box`, 0 for a box that casts none: one
  // that holds others or is an outline only.
  const liftOf = (box) =>
    box.holds || box.hollow || !box.fill ? 0 : LIFT_PX[box.lit ? 1 : 0];

  // Bars of the gauge of a box ({in, out} as shares of the scale, null for a
  // side without a value, with `inColor`, `outColor` and the `track`
  // colour), along the bottom of the box: the input side on the left half,
  // the output side on the right, each a track with its share filled.
  function gaugeBars(box) {
    const gauge = box.gauge;
    if (!gauge) return [];
    const pad = Math.min(box.w, box.h) * GAUGE_PAD;
    const h = Math.min(box.h * GAUGE_HEIGHT, GAUGE_MOST);
    const w = (box.w - pad * 3) / 2;
    const y = box.y + box.h - pad - h;
    return [
      ["in", box.x + pad],
      ["out", box.x + pad * 2 + w],
    ].flatMap(([side, x]) =>
      gauge[side] === null || gauge[side] === undefined
        ? []
        : [
            { x, y, w, h, fill: gauge.track },
            { x, y, w: w * gauge[side], h, fill: gauge[`${side}Color`] },
          ],
    );
  }

  function toSvg(scene, { fontFamily, background, over = "" }) {
    const { bounds } = scene;
    const margin = Math.max(bounds.width, bounds.height) * EXPORT_MARGIN_RATIO;
    const x = bounds.x - margin;
    const y = bounds.y - margin;
    const width = bounds.width + margin * 2;
    const height = bounds.height + margin * 2;
    const out = [tag("rect", { x, y, width, height, fill: background })];

    scene.boxes.forEach((box) => {
      const { color, width: line } = boxLine(box);
      const shape = {
        x: box.x,
        y: box.y,
        width: box.w,
        height: box.h,
        rx: box.radius || null,
      };
      const parts = [
        tag("rect", {
          ...shape,
          fill: box.hollow || !box.fill ? "none" : box.fill,
        }),
      ];
      if (box.tone)
        parts.push(
          tag("rect", {
            x: box.tone.split,
            y: box.y,
            width: box.x + box.w - box.tone.split,
            height: box.h,
            fill: box.tone.fill,
          }),
        );
      gaugeBars(box).forEach((bar) =>
        parts.push(
          tag("rect", {
            x: bar.x,
            y: bar.y,
            width: bar.w,
            height: bar.h,
            fill: bar.fill,
          }),
        ),
      );
      if (box.piers)
        parts.push(
          tag("path", {
            d: box.piers
              .map((pier) => points([pier, box.y, pier, box.y + box.h]))
              .join(""),
            stroke: color,
            "stroke-width": line,
          }),
        );
      parts.push(
        tag("rect", {
          ...shape,
          fill: "none",
          stroke: color,
          "stroke-width": line,
          "stroke-dasharray": box.dash ? box.dash.join(" ") : null,
        }),
      );
      out.push(tag("g", { opacity: dimmed(box.alpha) }, parts.join("")));
    });

    scene.glyphs.forEach((glyph) => {
      const parts = [
        tag("rect", {
          x: glyph.x,
          y: glyph.y,
          width: glyph.w,
          height: glyph.h,
          rx: glyph.radius || null,
          fill: glyph.fill,
          stroke: glyph.stroke,
          "stroke-width": glyph.line,
        }),
      ];
      if (glyph.path)
        parts.push(
          tag("path", {
            d: glyph.path,
            transform: `translate(${glyph.x},${glyph.y}) scale(${glyph.pathScale})`,
            fill: "none",
            stroke: glyph.pathStroke,
            "stroke-width": glyph.line / glyph.pathScale,
            "stroke-linecap": "round",
          }),
        );
      out.push(tag("g", { opacity: dimmed(glyph.alpha) }, parts.join("")));
    });

    scene.links.forEach((link) => {
      const { color, width: line } = linkLine(link);
      const parts = [
        tag("path", {
          d: link.lines.map(points).join(""),
          fill: "none",
          stroke: color,
          "stroke-width": line,
          "stroke-dasharray": link.dash ? link.dash.join(" ") : null,
          "stroke-linecap": link.dash && link.cap === "round" ? "round" : null,
        }),
      ];
      const arrow = arrowOf(link);
      if (arrow)
        parts.push(
          tag("path", { d: `${points(arrowCorners(arrow))}Z`, fill: color }),
        );
      const dot = dotOf(link);
      if (dot)
        parts.push(
          tag("circle", {
            cx: dot.x,
            cy: dot.y,
            r: dot.r,
            fill: dot.fill,
            stroke: dot.color,
            "stroke-width": dot.line,
          }),
        );
      out.push(tag("g", { opacity: dimmed(link.alpha) }, parts.join("")));
    });

    scene.ports.forEach((port) => {
      const paint = {
        fill: port.lit || port.fill,
        stroke: port.lit || port.stroke,
        "stroke-width": 1,
        opacity: dimmed(port.alpha),
      };
      const half = port.size / 2;
      if (port.shape === "circle")
        out.push(
          tag("circle", {
            cx: port.x + half,
            cy: port.y + half,
            r: half,
            ...paint,
          }),
        );
      else if (port.shape === "diamond")
        out.push(
          tag("path", { d: `${points(diamondCorners(port))}Z`, ...paint }),
        );
      else
        out.push(
          tag("rect", {
            x: port.x,
            y: port.y,
            width: port.size,
            height: port.size,
            ...paint,
          }),
        );
    });

    scene.texts.forEach((text) => {
      const opacity = (text.opacity ?? 1) * (text.alpha ?? 1);
      out.push(
        tag(
          "text",
          {
            x: text.x,
            y: text.y,
            "font-size": text.size,
            "font-weight": text.bold ? "bold" : null,
            "text-anchor": text.anchor === "start" ? null : text.anchor,
            "dominant-baseline": "middle",
            fill: text.fill,
            "fill-opacity": dimmed(opacity),
          },
          escaped(text.text),
        ),
      );
    });

    return {
      text: tag(
        "svg",
        {
          xmlns: "http://www.w3.org/2000/svg",
          viewBox: `${x} ${y} ${width} ${height}`,
          width,
          height,
          "font-family": fontFamily,
        },
        out.join("") + over,
      ),
      width,
      height,
    };
  }

  SD.nodeScene = {
    MIN_PX,
    LABEL_PX,
    LIT_WIDTH,
    fadeIn,
    build,
    arrowOf,
    arrowCorners,
    diamondCorners,
    dotOf,
    boxLine,
    linkLine,
    liftOf,
    gaugeBars,
    dashAt,
    clipSegment,
    distanceToLine,
    toSvg,
  };
})();
