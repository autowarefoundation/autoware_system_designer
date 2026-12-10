// Units diagram: the compute units of an E/E architecture inside the devices
// they are bound to, the peripherals on the left joined to the gateway ports of
// the units, one port per node that talks to a peripheral's hardware, and one
// line per pair of units that exchange topics, an arc per direction with its
// arrow. An arc carries the rate of its flow, its width the bit rate; the
// topics behind it are the inspector's. A line without a known
// rate and the selection differ by colour. A peripheral none of whose gateway
// nodes is in the mode is drawn disconnected.
(function () {
  const SD = window.SD;
  const wiring = (SD.wiring ||= {});
  const NS = "http://www.w3.org/2000/svg";

  const G = {
    pad: 24,
    charW: 6.6,
    peripheralH: 34,
    peripheralGap: 8,
    // Room between the peripheral column and the devices for their lines.
    gutter: 150,
    deviceHead: 24,
    devicePad: 10,
    deviceGap: 24,
    unitW: 190,
    unitH: 40,
    unitGap: 12,
    // Gateway port rows below a unit's name.
    portH: 16,
    portSize: 7,
    // Path segments a gateway port label keeps, and the widest a unit grows for them.
    portSegments: 2,
    unitMaxW: 340,
    // Bulge of a unit-to-unit arc: a base, a share of its height and a step per stacked arc.
    bulge: 46,
    bulgeShare: 0.3,
    bulgeStep: 34,
    // Room between the two arcs of a pair, and the length of an arrow head.
    pairGap: 14,
    arrow: 7,
    labelRoom: 120,
  };
  // Width of a line at the floor of the load scale, and its growth per decade of bit rate.
  const LINE_BASE = 1.2;
  const LINE_STEP = 1;
  const MIN_ZOOM = 0.3;
  const MAX_ZOOM = 2;

  const textW = (value) => Math.ceil((value || "").length * G.charW);

  function svg(tag, attributes = {}, className = "") {
    const node = document.createElementNS(NS, tag);
    if (className) node.setAttribute("class", className);
    Object.entries(attributes).forEach(([key, value]) =>
      node.setAttribute(key, value),
    );
    return node;
  }

  // Rate label of a flow: its bit rate, and the count of its topics without a rate.
  function rateLabel(flow) {
    if (!flow) return "";
    const known = wiring.formatBitrate(flow.bitrate);
    const unrated = flow.unrated ? `+${flow.unrated}?` : "";
    return [known || (unrated ? "" : "0"), unrated].filter(Boolean).join(" ");
  }

  // Bit rate of a flow; null without a known rate.
  const known = (flow) =>
    typeof flow?.bitrate === "number" ? flow.bitrate : null;

  // Stroke width of a flow on the load scale.
  function weight(flow) {
    return SD.linkLoad.width(known(flow), LINE_BASE, LINE_STEP);
  }

  // Tooltip of a line: each direction with its rate and the connections it goes over.
  function lineTitle(model, line) {
    const named = (id) =>
      model.connections.find((c) => c.id === id)?.name || id;
    return [line.forward, line.backward]
      .filter(Boolean)
      .map((flow) => {
        const via = wiring.flowConnections(flow).map(named).join(" → ");
        const way = flow.local ? "inside one device" : via && `via ${via}`;
        return [
          `${flow.source.name} → ${flow.target.name}: ${rateLabel(flow)}`,
          flow.peak && `peak up to ${wiring.formatBitrate(flow.peak)}`,
          way,
        ]
          .filter(Boolean)
          .join(", ");
      })
      .join("\n");
  }

  function layout(model, mode) {
    const analysis = model.analysis.get(mode) || {
      flows: [],
      loads: new Map(),
      disconnected: [],
    };
    const lines = wiring.unitLines(analysis.flows);
    const disconnected = new Set(analysis.disconnected || []);

    // Gateway ports of each unit: one per gateway node of a peripheral line ending there.
    const portsOf = new Map();
    lines
      .filter((line) => line.kind === "peripheral")
      .forEach((line) => {
        const unit = line.ends[1];
        if (!portsOf.has(unit)) portsOf.set(unit, []);
        (line.forward?.nodes || []).forEach((node) =>
          portsOf.get(unit).push({ peripheral: line.ends[0], node, line }),
        );
      });
    const unitHeight = (unit) => {
      const count = (portsOf.get(unit) || []).length;
      return G.unitH + (count ? count * G.portH + 4 : 0);
    };

    // Devices with bound units, the main environment's first, in record order.
    const order = new Map(
      model.devices.map((device, index) => [device.id, index]),
    );
    const hosting = new Map();
    [...model.environments.values()]
      .filter((e) => (e.compute_units || []).length)
      .forEach((environment) => {
        const device = model.owner(environment.device);
        if (!hosting.has(device)) hosting.set(device, []);
        environment.compute_units.forEach((unit) =>
          hosting.get(device).push({ unit, environment: environment.id }),
        );
      });
    const mainDevice = model.mainEnvironment
      ? model.owner(model.environments.get(model.mainEnvironment)?.device || "")
      : null;
    const deviceIds = [...hosting.keys()].sort(
      (a, b) =>
        (b === mainDevice) - (a === mainDevice) ||
        (order.get(a) ?? 0) - (order.get(b) ?? 0),
    );

    const peripherals = model.peripherals.filter((p) => p.name);
    const peripheralW = Math.max(
      110,
      ...peripherals.map(
        (p) => Math.max(textW(p.name) + 8, textW(p.device) + 4) + 20,
      ),
    );
    const deviceX = G.pad + (peripherals.length ? peripheralW + G.gutter : 0);
    // Units widen for their gateway port labels, all to one width.
    const portLabel = (node) =>
      String(node).split("/").filter(Boolean).slice(-G.portSegments).join("/");
    const unitW = Math.min(
      G.unitMaxW,
      Math.max(
        G.unitW,
        ...[...portsOf.values()]
          .flat()
          .map((p) => textW(portLabel(p.node)) + 24),
      ),
    );
    const deviceW = unitW + 2 * G.devicePad;

    const devices = [];
    const units = new Map();
    let y = G.pad;
    deviceIds.forEach((id) => {
      const hosted = hosting.get(id);
      const h =
        G.deviceHead +
        G.devicePad +
        hosted.reduce(
          (sum, { unit }) => sum + unitHeight(unit) + G.unitGap,
          0,
        ) -
        G.unitGap +
        G.devicePad;
      const device = model.byId.get(id);
      devices.push({
        id,
        x: deviceX,
        y,
        w: deviceW,
        h,
        label: id,
        sub: device?.hardware || "",
      });
      let top = y + G.deviceHead + G.devicePad;
      hosted.forEach(({ unit, environment }) => {
        const x = deviceX + G.devicePad;
        units.set(unit, {
          id: unit,
          environment,
          device: id,
          x,
          y: top,
          w: unitW,
          h: unitHeight(unit),
          ports: (portsOf.get(unit) || []).map((port, index) => ({
            ...port,
            x,
            y: top + G.unitH + index * G.portH + G.portH / 2,
          })),
        });
        top += unitHeight(unit) + G.unitGap;
      });
      y += h + G.deviceGap;
    });
    const devicesBottom = y - G.deviceGap;

    // Peripherals beside the unit they feed, pushed down to keep their order without overlap.
    const target = (p) =>
      lines.find(
        (line) => line.kind === "peripheral" && line.ends[0] === p.name,
      )?.ends[1];
    const centre = (unit, name) => {
      const box = units.get(unit);
      if (!box) return Infinity;
      const port = box.ports.find((p) => p.peripheral === name);
      return port ? port.y : box.y + G.unitH / 2;
    };
    const placed = [];
    let bottom = G.pad - G.peripheralGap;
    peripherals
      .map((p, index) => ({ p, index, want: centre(target(p), p.name) }))
      .sort((a, b) => a.want - b.want || a.index - b.index)
      .forEach(({ p, want }) => {
        const top = Math.max(
          bottom + G.peripheralGap,
          Number.isFinite(want)
            ? want - G.peripheralH / 2
            : bottom + G.peripheralGap,
        );
        placed.push({
          id: p.name,
          device: p.interface ? `${p.device}.${p.interface}` : p.device,
          disconnected: disconnected.has(p.name),
          x: G.pad,
          y: top,
          w: peripheralW,
          h: G.peripheralH,
        });
        bottom = top + G.peripheralH;
      });
    const peripheralBoxes = new Map(placed.map((box) => [box.id, box]));

    // Arcs right of the units, shorter ones inside the longer ones.
    const rightX = deviceX + deviceW;
    const arcs = lines
      .filter((line) => line.kind !== "peripheral")
      .filter((line) => units.has(line.ends[0]) && units.has(line.ends[1]))
      .map((line) => {
        const [a, b] = line.ends.map((unit) => units.get(unit));
        const [upper, lower] = a.y <= b.y ? [a, b] : [b, a];
        return { line, upper, lower, span: lower.y - upper.y };
      })
      .sort((p, q) => p.span - q.span || p.line.id.localeCompare(q.line.id));
    let widest = 0;
    let slot = 0;
    const drawn = [];
    arcs.forEach((arc) => {
      const upperY = arc.upper.y + G.unitH / 2;
      const lowerY = arc.lower.y + G.unitH / 2;
      const x1 = rightX - G.devicePad;
      const forwardDown = arc.line.ends[0] === arc.upper.id;
      const down = forwardDown ? arc.line.forward : arc.line.backward;
      const up = forwardDown ? arc.line.backward : arc.line.forward;
      // The arc down inside the arc up, each ending in its arrow.
      const directions = [
        down && { flow: down, from: upperY + 10, to: lowerY - 10 },
        up && {
          flow: up,
          from: lowerY + (down ? -3 : -10),
          to: upperY + (down ? 3 : 10),
        },
      ].filter(Boolean);
      let bulge = 0;
      directions.forEach(({ flow, from, to }, index) => {
        bulge =
          G.bulge +
          arc.span * G.bulgeShare +
          slot * G.bulgeStep * 0.5 +
          index * G.pairGap;
        widest = Math.max(widest, bulge);
        drawn.push({
          id: arc.line.id,
          line: arc.line,
          d: `M${x1} ${from} C${x1 + bulge} ${from}, ${x1 + bulge} ${to}, ${x1 + G.arrow} ${to}`,
          width: weight(flow),
          unrated: known(flow) === null,
          title: lineTitle(model, arc.line),
          arrow: { x: x1, y: to, sign: 1 },
          label: {
            x: x1 + bulge * 0.75 + 6,
            y: (upperY + lowerY) / 2,
            lines:
              index === directions.length - 1
                ? [
                    down && `↓ ${rateLabel(down)}`,
                    up && `↑ ${rateLabel(up)}`,
                  ].filter(Boolean)
                : [],
          },
        });
      });
      slot += directions.length;
    });
    // A peripheral line forks to each gateway port; one without gateway nodes ends at the unit.
    lines
      .filter((line) => line.kind === "peripheral")
      .forEach((line) => {
        const from = peripheralBoxes.get(line.ends[0]);
        const to = units.get(line.ends[1]);
        if (!from || !to) return;
        const x1 = from.x + from.w;
        const y1 = from.y + from.h / 2;
        const ports = to.ports.filter((p) => p.line === line);
        const ends = ports.length
          ? ports.map((p) => p.y)
          : [to.y + Math.min(to.h, G.unitH) / 2];
        const x2 = to.x;
        const mid = (x1 + x2) / 2;
        ends.forEach((y2, index) =>
          drawn.push({
            id: line.id,
            line,
            peripheral: line.ends[0],
            d: `M${x1} ${y1} C${mid} ${y1}, ${mid} ${y2}, ${x2 - G.arrow} ${y2}`,
            width: weight(line.forward),
            unrated: known(line.forward) === null,
            title: lineTitle(model, line),
            arrow: { x: x2 - G.portSize / 2, y: y2, sign: -1 },
            label: {
              x: x1 + 8,
              y: y1 - 5,
              lines: index ? [] : [rateLabel(line.forward)],
            },
          }),
        );
      });

    return {
      devices,
      units: [...units.values()],
      peripherals: placed,
      lines: drawn,
      width: rightX + widest + G.labelRoom + G.pad,
      height: Math.max(devicesBottom, bottom) + G.pad,
    };
  }

  function unitDiagram(container, { onSelect } = {}) {
    const scroller = document.createElement("div");
    scroller.className = "wiring-scroll";
    container.appendChild(scroller);
    let shape = null;
    let root = null;
    let zoom = 1;
    let selection = null;
    let focus = "";

    function applyZoom() {
      if (!root) return;
      root.setAttribute("width", shape.width * zoom);
      root.setAttribute("height", shape.height * zoom);
    }

    function pick(target, event) {
      event.stopPropagation();
      onSelect?.(target);
    }

    function text(layer, x, y, value, cls, anchor = "start") {
      const node = svg(
        "text",
        { x, y, "text-anchor": anchor },
        `wiring-text ${cls}`,
      );
      node.textContent = value;
      layer.appendChild(node);
    }

    function draw() {
      scroller.replaceChildren();
      root = svg(
        "svg",
        { viewBox: `0 0 ${shape.width} ${shape.height}` },
        "wiring-diagram unit-diagram",
      );
      root.addEventListener("click", () => onSelect?.(null));
      const boxes = svg("g");
      const wires = svg("g");
      const texts = svg("g");
      root.append(boxes, wires, texts);

      shape.devices.forEach((box) => {
        const rect = svg(
          "rect",
          { x: box.x, y: box.y, width: box.w, height: box.h, rx: 3 },
          "wiring-device row-core",
        );
        rect.dataset.device = box.id;
        rect.addEventListener("click", (e) =>
          pick({ type: "device", id: box.id }, e),
        );
        boxes.appendChild(rect);
        text(texts, box.x + 8, box.y + 16, box.label, "name");
        if (box.sub)
          text(texts, box.x + box.w - 8, box.y + 16, box.sub, "sub", "end");
      });
      shape.units.forEach((box) => {
        const rect = svg(
          "rect",
          { x: box.x, y: box.y, width: box.w, height: box.h, rx: 3 },
          "wiring-device unit-box",
        );
        rect.dataset.unit = box.id;
        rect.addEventListener("click", (e) =>
          pick({ type: "unit", id: box.id }, e),
        );
        boxes.appendChild(rect);
        text(texts, box.x + 8, box.y + 16, box.id, "name");
        text(texts, box.x + 8, box.y + 31, box.environment, "sub");
        box.ports.forEach((port) => {
          const size = G.portSize;
          const mark = svg(
            "rect",
            {
              x: port.x - size / 2,
              y: port.y - size / 2,
              width: size,
              height: size,
            },
            "unit-port",
          );
          mark.dataset.peripheral = port.peripheral;
          mark.dataset.gateway = port.node;
          const title = svg("title");
          title.textContent = `${port.node} (gateway of ${port.peripheral})`;
          mark.appendChild(title);
          const hit = svg(
            "rect",
            {
              x: port.x - size / 2,
              y: port.y - G.portH / 2,
              width: box.w,
              height: G.portH,
            },
            "unit-port-hit",
          );
          hit.dataset.gateway = port.node;
          hit.appendChild(title.cloneNode(true));
          hit.addEventListener("click", (e) =>
            pick(
              { type: "gateway", id: port.node, peripheral: port.peripheral },
              e,
            ),
          );
          boxes.append(hit, mark);
          text(
            texts,
            port.x + size,
            port.y + 3.5,
            wiring.shortNode(port.node, Math.floor((box.w - 16) / G.charW)),
            "sub gateway-label",
          );
        });
      });
      shape.peripherals.forEach((box) => {
        const rect = svg(
          "rect",
          { x: box.x, y: box.y, width: box.w, height: box.h, rx: 3 },
          `wiring-device role-sensor${box.disconnected ? " disconnected" : ""}`,
        );
        rect.dataset.peripheral = box.id;
        rect.addEventListener("click", (e) =>
          pick({ type: "peripheral", id: box.id }, e),
        );
        const title = svg("title");
        title.textContent = box.disconnected
          ? `${box.id}: no gateway node in this mode`
          : box.id;
        rect.appendChild(title);
        boxes.appendChild(rect);
        text(texts, box.x + 8, box.y + 14, box.id, "name peripheral");
        text(
          texts,
          box.x + 8,
          box.y + 27,
          box.disconnected ? `${box.device} · not connected` : box.device,
          "sub",
        );
      });
      shape.lines.forEach((line) => {
        const cls = `unit-line kind-${line.line.kind}${line.line.local ? " local" : ""}${line.unrated ? " unrated" : ""}`;
        const path = svg(
          "path",
          { d: line.d, "stroke-width": line.width },
          cls,
        );
        path.dataset.line = line.id;
        if (line.peripheral) path.dataset.peripheral = line.peripheral;
        wires.appendChild(path);
        // Head of the arc, its tip on the unit the flow enters.
        const { x, y, sign } = line.arrow;
        const reach = sign * (G.arrow + 1);
        const half = Math.max(3.5, line.width);
        const head = svg(
          "path",
          { d: `M${x} ${y} l${reach} ${-half} v${2 * half} z` },
          cls.replace("unit-line", "unit-arrow"),
        );
        head.dataset.line = line.id;
        if (line.peripheral) head.dataset.peripheral = line.peripheral;
        wires.appendChild(head);
        const hit = svg("path", { d: line.d }, "wiring-hit unit-hit");
        const tip = svg("title");
        tip.textContent = line.title;
        hit.appendChild(tip);
        hit.addEventListener("click", (e) =>
          pick({ type: "line", id: line.id }, e),
        );
        wires.appendChild(hit);
        line.label.lines.forEach((value, index) => {
          const label = svg(
            "text",
            {
              x: line.label.x,
              y:
                line.label.y +
                (index - (line.label.lines.length - 1) / 2) * 12 +
                3,
            },
            "wiring-capacity named unit-rate",
          );
          label.textContent = value;
          texts.appendChild(label);
        });
      });

      scroller.appendChild(root);
      applyZoom();
      applySelection();
    }

    function applySelection() {
      if (!root) return;
      root
        .querySelectorAll(".selected")
        .forEach((node) => node.classList.remove("selected"));
      // The focused peripheral: its box, lines and gateway ports.
      if (focus) {
        root.querySelectorAll("[data-peripheral]").forEach((node) => {
          if (node.dataset.peripheral === focus) node.classList.add("selected");
        });
      }
      root.classList.toggle("picked", selection?.type === "line");
      if (!selection) return;
      const attribute = {
        device: "data-device",
        unit: "data-unit",
        line: "data-line",
        peripheral: "data-peripheral",
        gateway: "data-gateway",
      }[selection.type];
      if (!attribute) return;
      root.querySelectorAll(`[${attribute}]`).forEach((node) => {
        if (node.getAttribute(attribute) === selection.id)
          node.classList.add("selected");
      });
    }

    return {
      show(model, mode) {
        shape = layout(model, mode);
        draw();
      },
      select(next) {
        selection = next;
        applySelection();
      },
      // Peripheral kept in focus across selections and activities.
      focus(name) {
        focus = name || "";
        applySelection();
      },
      zoomBy(factor) {
        zoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, zoom * factor));
        applyZoom();
      },
      fit() {
        if (!shape || !scroller.clientWidth) return;
        zoom = Math.min(
          1,
          Math.max(MIN_ZOOM, scroller.clientWidth / shape.width),
        );
        applyZoom();
      },
      element: scroller,
    };
  }

  wiring.unitLayout = layout;
  wiring.unitLineScale = { base: LINE_BASE, step: LINE_STEP };
  wiring.rateLabel = rateLabel;
  wiring.unitDiagram = unitDiagram;
})();
