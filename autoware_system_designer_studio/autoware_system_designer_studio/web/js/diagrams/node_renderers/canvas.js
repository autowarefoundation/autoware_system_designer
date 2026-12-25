// Node scene renderer on a 2D canvas: every frame draws the marks the scene
// gives for the view, boxes first, then glyphs, port bundles, links, ports
// and texts, the lit links over the others, and last the labels of the boxes
// whose title is too small to read. Marks of one paint share a path, and
// texts of one font a font setting. A port and a text come in over a stretch
// of zoom above their least one. A line under a pixel wide is drawn a pixel wide and
// as faint as its width, a dash pattern too short to see as a faint solid
// line, and a dashed link only where the view shows it.
(function () {
  const SD = window.SD;
  const renderers = (SD.nodeRenderers ||= {});
  const scenes = SD.nodeScene;

  // Opacity of a port bundle over the ports it stands for.
  const BUNDLE_ALPHA = 0.7;
  // Flow marks on the lit links: the period of the marks on screen in
  // pixels, the share of it a mark takes, its width as a share of the
  // link's, its opacity, the pixels a mark moves in a second at flow 1, and
  // the most links in view the marks are drawn on.
  const FLOW_PERIOD_PX = 18;
  const FLOW_MARK = 0.35;
  const FLOW_WIDTH = 0.6;
  const FLOW_ALPHA = 0.8;
  const FLOW_PX_S = 30;
  const FLOW_MOST = 600;
  // Colour and opacity of the shadow of a box.
  const SHADOW = "#000";
  const SHADOW_ALPHA = 0.22;
  // Steps of opacity a mark comes in by.
  const FADE_STEPS = 8;
  // Width of the halo of a label over its font size.
  const HALO_WIDTH = 0.35;
  // Font size texts are measured at.
  const MEASURE_PX = 100;

  // Sizes `canvas` to `view` and returns its pixels per CSS pixel.
  function fit(canvas, view) {
    const ratio = window.devicePixelRatio || 1;
    const width = Math.max(1, Math.round(view.width * ratio));
    const height = Math.max(1, Math.round(view.height * ratio));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    return ratio;
  }

  // Indices of `shown` gathered under the key `keyOf` gives each mark.
  function grouped(marks, shown, keyOf) {
    const groups = new Map();
    for (let n = 0; n < shown.length; n += 1) {
      const key = keyOf(marks[shown[n]]);
      let group = groups.get(key);
      if (!group) groups.set(key, (group = []));
      group.push(shown[n]);
    }
    return groups;
  }

  // Width and opacity a line of `width` is stroked with where a scene unit is
  // `scale` pixels.
  const stroked = (width, scale) =>
    width * scale >= 1 ? [width, 1] : [1 / scale, width * scale];

  const trace = (ctx, flat) => {
    ctx.moveTo(flat[0], flat[1]);
    for (let i = 2; i < flat.length; i += 2) ctx.lineTo(flat[i], flat[i + 1]);
  };

  function paintBoxes(ctx, scene, shown, k, scale) {
    for (let n = 0; n < shown.length; n += 1) {
      const box = scene.boxes[shown[n]];
      const outline = (shift = 0) => {
        ctx.beginPath();
        if (box.radius)
          ctx.roundRect(box.x + shift, box.y + shift, box.w, box.h, box.radius);
        else ctx.rect(box.x + shift, box.y + shift, box.w, box.h);
      };
      const lift = scenes.liftOf(box);
      if (lift && Math.min(box.w, box.h) * k >= scenes.MIN_PX.shadow) {
        outline(lift / k);
        ctx.globalAlpha = box.alpha * SHADOW_ALPHA;
        ctx.fillStyle = SHADOW;
        ctx.fill();
      }
      outline();
      ctx.globalAlpha = box.alpha;
      if (box.fill && !box.hollow) {
        ctx.fillStyle = box.fill;
        ctx.fill();
      }
      if (box.tone) {
        ctx.fillStyle = box.tone.fill;
        ctx.fillRect(
          box.tone.split,
          box.y,
          box.x + box.w - box.tone.split,
          box.h,
        );
      }
      if (box.gauge && box.h * k >= scenes.MIN_PX.gauge)
        scenes.gaugeBars(box).forEach((bar) => {
          ctx.fillStyle = bar.fill;
          ctx.fillRect(bar.x, bar.y, bar.w, bar.h);
        });
      const { color, width } = scenes.boxLine(box);
      const { dash, alpha } = scenes.dashAt(box.dash, k);
      const [line, faint] = stroked(width, scale);
      ctx.setLineDash(dash || []);
      ctx.strokeStyle = color;
      ctx.lineWidth = line;
      ctx.globalAlpha = box.alpha * alpha * faint;
      if (box.piers) {
        ctx.beginPath();
        box.piers.forEach((pier) =>
          trace(ctx, [pier, box.y, pier, box.y + box.h]),
        );
        ctx.stroke();
        outline();
      }
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
    ctx.setLineDash([]);
  }

  function paintGlyphs(ctx, scene, shown, scale) {
    for (let n = 0; n < shown.length; n += 1) {
      const glyph = scene.glyphs[shown[n]];
      const [line, faint] = stroked(glyph.line, scale);
      ctx.globalAlpha = glyph.alpha;
      ctx.beginPath();
      ctx.roundRect(glyph.x, glyph.y, glyph.w, glyph.h, glyph.radius || 0);
      ctx.fillStyle = glyph.fill;
      ctx.fill();
      ctx.lineWidth = line;
      ctx.globalAlpha = glyph.alpha * faint;
      ctx.strokeStyle = glyph.stroke;
      ctx.stroke();
      if (!glyph.path) continue;
      ctx.save();
      ctx.translate(glyph.x, glyph.y);
      ctx.scale(glyph.pathScale, glyph.pathScale);
      ctx.lineWidth = line / glyph.pathScale;
      ctx.lineCap = "round";
      ctx.strokeStyle = glyph.pathStroke;
      ctx.stroke(new Path2D(glyph.path));
      ctx.restore();
    }
    ctx.globalAlpha = 1;
  }

  // Strokes the part of the dashed polyline `line` inside `box`, each segment
  // from its place in the dash pattern of the whole line, the pattern
  // starting `phase` into its period.
  function strokeDashed(ctx, line, box, phase = 0) {
    let before = 0;
    for (let i = 0; i + 3 < line.length; i += 2) {
      const ax = line[i];
      const ay = line[i + 1];
      const dx = line[i + 2] - ax;
      const dy = line[i + 3] - ay;
      const length = Math.hypot(dx, dy);
      const part = scenes.clipSegment(ax, ay, ax + dx, ay + dy, box);
      if (part && length) {
        ctx.lineDashOffset = phase + before + part[0] * length;
        ctx.beginPath();
        ctx.moveTo(ax + dx * part[0], ay + dy * part[0]);
        ctx.lineTo(ax + dx * part[1], ay + dy * part[1]);
        ctx.stroke();
      }
      before += length;
    }
    ctx.lineDashOffset = 0;
  }

  // Draws the links `shown` that are lit, or the ones that are not.
  function paintLinks(ctx, scene, shown, view, scale, lit) {
    const { links } = scene;
    const { k } = view;
    const styleOf = (link) => {
      const { color, width } = scenes.linkLine(link);
      const { dash, alpha } = scenes.dashAt(link.dash, k);
      const [line, faint] = stroked(width, scale);
      const cap = dash && link.cap === "round" ? "round" : "butt";
      return { color, line, dash, cap, base: link.alpha, alpha: alpha * faint };
    };
    const picked = [];
    for (let n = 0; n < shown.length; n += 1)
      if (!!links[shown[n]].lit === lit) picked.push(shown[n]);
    grouped(links, picked, (link) => {
      const { color, line, dash, cap, base, alpha } = styleOf(link);
      return `${color}|${line}|${base}|${alpha}|${cap}|${dash ? dash.join(" ") : ""}`;
    }).forEach((indices) => {
      const { color, line, dash, cap, base, alpha } = styleOf(
        links[indices[0]],
      );
      ctx.strokeStyle = ctx.fillStyle = color;
      ctx.lineWidth = line;
      ctx.globalAlpha = base * alpha;
      if (dash) {
        const reach = line + dash[0];
        const box = {
          left: -view.x / k - reach,
          top: -view.y / k - reach,
          right: (view.width - view.x) / k + reach,
          bottom: (view.height - view.y) / k + reach,
        };
        ctx.setLineDash(dash);
        ctx.lineCap = cap;
        indices.forEach((index) =>
          links[index].lines.forEach((path) => strokeDashed(ctx, path, box)),
        );
        ctx.setLineDash([]);
        ctx.lineCap = "butt";
      } else {
        ctx.beginPath();
        indices.forEach((index) =>
          links[index].lines.forEach((path) => trace(ctx, path)),
        );
        ctx.stroke();
      }
      ctx.globalAlpha = base;
      ctx.beginPath();
      indices.forEach((index) => {
        const arrow = scenes.arrowOf(links[index], k);
        if (!arrow) return;
        trace(ctx, scenes.arrowCorners(arrow));
        ctx.closePath();
      });
      ctx.fill();
      indices.forEach((index) => {
        const dot = scenes.dotOf(links[index]);
        if (!dot || dot.r * 2 * k < scenes.MIN_PX.arrow) return;
        ctx.beginPath();
        ctx.arc(dot.x, dot.y, dot.r, 0, Math.PI * 2);
        ctx.fillStyle = dot.fill;
        ctx.strokeStyle = dot.color;
        ctx.lineWidth = dot.line;
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = ctx.strokeStyle = color;
        ctx.lineWidth = line;
      });
    });
    ctx.globalAlpha = 1;
  }

  // Marks moving along the lit links of `shown` towards their ends, where
  // they are at `view.flow` seconds: a link of a higher `flow` moves its
  // marks faster, and one drawn dashed shows none. Returns whether a link
  // shows marks.
  function paintFlow(ctx, scene, shown, view, scale, color) {
    const { links } = scene;
    const { k } = view;
    const picked = [];
    for (let n = 0; n < shown.length; n += 1) {
      const link = links[shown[n]];
      if (link.lit && !link.dash) picked.push(link);
    }
    if (!picked.length || picked.length > FLOW_MOST) return false;
    const period = FLOW_PERIOD_PX / k;
    const box = {
      left: -view.x / k - period,
      top: -view.y / k - period,
      right: (view.width - view.x) / k + period,
      bottom: (view.height - view.y) / k + period,
    };
    ctx.strokeStyle = color;
    ctx.setLineDash([period * FLOW_MARK, period * (1 - FLOW_MARK)]);
    picked.forEach((link) => {
      const [line] = stroked(scenes.linkLine(link).width, scale);
      const moved = (view.flow * FLOW_PX_S * (link.flow ?? 1)) / k;
      ctx.lineWidth = line * FLOW_WIDTH;
      ctx.globalAlpha = link.alpha * FLOW_ALPHA;
      link.lines.forEach((path) =>
        strokeDashed(ctx, path, box, -(moved % period)),
      );
    });
    ctx.setLineDash([]);
    ctx.lineDashOffset = 0;
    ctx.globalAlpha = 1;
    return true;
  }

  function paintBundles(ctx, scene, shown, scale) {
    for (let n = 0; n < shown.length; n += 1) {
      const bundle = scene.bundles[shown[n]];
      const [width, faint] = stroked(bundle.w, scale);
      ctx.globalAlpha = bundle.alpha * faint * BUNDLE_ALPHA;
      ctx.fillStyle = bundle.fill;
      ctx.fillRect(
        bundle.x + (bundle.w - width) / 2,
        bundle.y,
        width,
        bundle.h,
      );
    }
    ctx.globalAlpha = 1;
  }

  // Opacity of a mark coming in at zoom `k`, in steps coarse enough for the
  // marks of one size to share a path.
  const comeIn = (mark, k) =>
    Math.round(scenes.fadeIn(mark.min, k) * FADE_STEPS) / FADE_STEPS;

  function paintPorts(ctx, scene, shown, k) {
    const { ports } = scene;
    ctx.lineWidth = 1;
    const alphaOf = (port) => port.alpha * (port.lit ? 1 : comeIn(port, k));
    grouped(
      ports,
      shown,
      (port) =>
        `${port.lit || port.fill}|${port.lit || port.stroke}|${alphaOf(port)}`,
    ).forEach((indices) => {
      const first = ports[indices[0]];
      ctx.fillStyle = first.lit || first.fill;
      ctx.strokeStyle = first.lit || first.stroke;
      ctx.globalAlpha = alphaOf(first);
      ctx.beginPath();
      indices.forEach((index) => {
        const port = ports[index];
        const { x, y, size } = port;
        const half = size / 2;
        if (port.shape === "circle") {
          ctx.moveTo(x + size, y + half);
          ctx.arc(x + half, y + half, half, 0, Math.PI * 2);
        } else if (port.shape === "diamond") {
          trace(ctx, scenes.diamondCorners(port));
          ctx.closePath();
        } else ctx.rect(x, y, size, size);
      });
      ctx.fill();
      ctx.stroke();
    });
    ctx.globalAlpha = 1;
  }

  // A laid-out title comes in whole where the label of its box goes out.
  function paintTexts(ctx, scene, shown, k, fontFamily) {
    ctx.textBaseline = "middle";
    grouped(
      scene.texts,
      shown,
      (text) => `${text.bold ? "bold " : ""}${text.size}px ${fontFamily}`,
    ).forEach((indices, font) => {
      ctx.font = font;
      indices.forEach((index) => {
        const text = scene.texts[index];
        ctx.textAlign =
          text.anchor === "middle" ? "center" : text.anchor || "start";
        ctx.globalAlpha =
          (text.opacity ?? 1) * text.alpha * (text.title ? 1 : comeIn(text, k));
        ctx.fillStyle = text.fill;
        ctx.fillText(text.text, text.x, text.y);
      });
    });
    ctx.globalAlpha = 1;
  }

  // Labels over the drawing, each on a halo of the fill under it.
  function paintLabels(ctx, labels, fontFamily) {
    ctx.textBaseline = "middle";
    ctx.textAlign = "center";
    ctx.lineJoin = "round";
    labels.forEach((label) => {
      ctx.font = `${label.bold ? "bold " : ""}${label.size}px ${fontFamily}`;
      ctx.globalAlpha = label.opacity;
      if (label.halo) {
        ctx.lineWidth = label.size * HALO_WIDTH;
        ctx.strokeStyle = label.halo;
        ctx.strokeText(label.text, label.x, label.y);
      }
      ctx.fillStyle = label.fill;
      ctx.fillText(label.text, label.x, label.y);
    });
    ctx.globalAlpha = 1;
  }

  // Renderer of `scene` on a canvas of its own in `surface`. Without
  // `labels` the names of screen size are left out; `flowColor` is the
  // colour of the flow marks.
  function canvasRenderer(
    surface,
    scene,
    { fontFamily, labels = true, flowColor = "#fff" },
  ) {
    const canvas = document.createElement("canvas");
    surface.appendChild(canvas);
    const ctx = canvas.getContext("2d");

    // Width of a text over its font size.
    const widths = new Map();
    const widthOf = (text, bold) => {
      const key = `${bold ? "b" : "r"}${text}`;
      if (!widths.has(key)) {
        ctx.font = `${bold ? "bold " : ""}${MEASURE_PX}px ${fontFamily}`;
        widths.set(key, ctx.measureText(text).width / MEASURE_PX);
      }
      return widths.get(key);
    };

    return {
      // Whether the last frame drew flow marks.
      flowed: false,
      // Draws the frame of `view` ({x, y, k} of the transform and the width
      // and height of the viewport, with `flow`, the seconds the flow marks
      // have moved, to draw them) and returns the count of its marks.
      draw(view) {
        const ratio = fit(canvas, view);
        const scale = view.k * ratio;
        ctx.setTransform(1, 0, 0, 1, 0, 0);
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        ctx.setTransform(scale, 0, 0, scale, ratio * view.x, ratio * view.y);
        const shown = scene.visible(view);
        const names = labels ? scene.labels(view, shown.boxes, widthOf) : [];
        paintBoxes(ctx, scene, shown.boxes, view.k, scale);
        paintGlyphs(ctx, scene, shown.glyphs, scale);
        paintBundles(ctx, scene, shown.bundles, scale);
        paintLinks(ctx, scene, shown.links, view, scale, false);
        paintPorts(ctx, scene, shown.ports, view.k);
        paintTexts(ctx, scene, shown.texts, view.k, fontFamily);
        paintLinks(ctx, scene, shown.links, view, scale, true);
        this.flowed =
          view.flow !== undefined &&
          paintFlow(ctx, scene, shown.links, view, scale, flowColor);
        paintLabels(ctx, names, fontFamily);
        return (
          shown.boxes.length +
          shown.glyphs.length +
          shown.bundles.length +
          shown.links.length +
          shown.ports.length +
          shown.texts.length +
          names.length
        );
      },
      // Returns once the frame drawn last is rasterized.
      finish() {
        ctx.getImageData(0, 0, 1, 1);
      },
      destroy() {
        canvas.remove();
      },
    };
  }

  renderers.canvas = canvasRenderer;
})();
