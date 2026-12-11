// Flows diagram: the flows of a mode over the wiring they take. The compute
// units sit inside the devices they are bound to, each device with the ports
// (interfaces) its flows leave and enter by on its edges and the switches it
// holds; the switches and buses between devices stand beside them, the
// peripheral hardware beyond, on the left for hardware traffic and on the
// right for the topics between units. A peripheral's device is one box, with
// a row per peripheral and interface it sends by when it has several, and one
// line per interface. Every stretch of a flow's way is a line per direction:
// a link, a tap of a bus, the way inside a device or through a switch. The diagram reads as a Sankey diagram: a line is the bundle of
// its sources, as wide as their bit rates together on a linear scale, each
// source a band of the share of its rate, so the lines that merge at a point add up to the line that leaves it. A line
// takes the room of its rate where it stacks and is drawn at a least width. The
// ends of the lines at a point stack side by side in the order of their far
// ends. A line between two columns is a band of its width in height; a line
// between two points of one edge turns in a channel of its own beside the
// edge. The flows of the selection fill their share of each line they go
// over, the rest dims. A line without a known rate is pale; a link near or
// over its capacity in one direction is marked, and so are the taps of a bus
// whose senders together are. A peripheral none of whose gateway nodes is in
// the mode is drawn disconnected. The legend of the width scale lies under the
// diagram, its sample lines at the widths the diagram draws their rates at.
(function () {
  const SD = window.SD;
  const wiring = (SD.wiring ||= {});
  const NS = "http://www.w3.org/2000/svg";

  const G = {
    pad: 24,
    charW: 6.6,
    // Height of the slot of one port or peripheral.
    slot: 34,
    peripheralH: 26,
    peripheralGap: 8,
    // Box of a device several peripherals are bound to: its name and a row per peripheral.
    peripheralHead: 20,
    peripheralRow: 18,
    // Room between the columns of peripherals, of switches and buses, and of devices.
    zoneGap: 150,
    columnGap: 26,
    deviceHead: 24,
    devicePad: 10,
    deviceGap: 28,
    unitW: 190,
    unitH: 40,
    unitGap: 12,
    // Gateway port rows below a unit's name.
    portH: 16,
    portSize: 7,
    portSegments: 2,
    unitMaxW: 340,
    // Room inside a device between its edge and its units for the lines to them: its least
    // and most, and the share of the tallest unit it takes.
    fan: 84,
    fanMax: 150,
    fanShare: 0.3,
    // Switch held by a device: its least width on the device's edge and the link to the device's own port.
    partW: 64,
    partPad: 6,
    partLink: 64,
    itemGap: 8,
    // Switch: its least width and the room of the ways across it, a share of the height they span.
    switchW: 44,
    span: 0.25,
    spanMin: 40,
    spanMax: 170,
    busW: 8,
    // Room around the stack of line ends at a point.
    stackPad: 12,
    // Line between two points of one edge: the corner of its turn, the room between two
    // channels, from an edge to its first channel, and beside a device column without a neighbour.
    turnRadius: 10,
    turnGap: 2,
    turnPad: 10,
    turnRoom: 84,
    // Way through a switch between two ports of one edge: the most of its corner, which
    // grows with its channel, the room between two channels and before the first.
    throughRadius: 36,
    throughGap: 8,
    throughPad: 18,
    // Room of the port names inside a switch held by a device.
    partLabel: 24,
    // Room between a point and the rates beside it.
    rateGap: 11,
    // Legend of the width scale under the diagram: the room above it, its title, the
    // length of a sample and the least height of its row.
    legendGap: 28,
    legendHead: 18,
    legendW: 96,
    legendRow: 14,
    labelRoom: 60,
  };
  // Width scale: the width of the line at the reference share of the lines by rate,
  // which the lines busier than it pass, and the least width a line keeps.
  const REFERENCE_WIDTH = 16;
  const REFERENCE_SHARE = 0.9;
  const LINEAR_LEAST = 1.5;
  // Utilization from which a line is marked busy.
  const BUSY = 0.7;
  const MIN_ZOOM = 0.3;
  const MAX_ZOOM = 2;
  const LEFT = -1;
  const RIGHT = 1;
  // Segments that leave their boxes at points on one edge, against those that stay inside.
  const OUTSIDE = new Set(["link", "tap", "direct"]);

  const textW = (value) => Math.ceil((value || "").length * G.charW);

  function svg(tag, attributes = {}, className = "") {
    const node = document.createElementNS(NS, tag);
    if (className) node.setAttribute("class", className);
    Object.entries(attributes).forEach(([key, value]) =>
      node.setAttribute(key, value),
    );
    return node;
  }

  // Shape of a line moved sideways by `by`, a turn to the channel beside its own.
  function shifted(shape, by) {
    if (!by) return shape;
    if (!shape.turn) return { ...shape, y1: shape.y1 + by, y2: shape.y2 + by };
    const down = shape.y2 > shape.y1 ? 1 : -1;
    return {
      ...shape,
      y1: shape.y1 - down * by,
      y2: shape.y2 + down * by,
      x: shape.x + shape.facing * by,
      r: shape.r + by,
    };
  }

  // Rate label of a flow or a line: its bit rate, and the count of its flows or topics without a rate.
  function rateLabel(rated) {
    if (!rated) return "";
    const known = wiring.formatBitrate(rated.bitrate ?? rated.rate);
    const unrated = rated.unrated ? `+${rated.unrated}?` : "";
    return [known || (unrated ? "" : "0"), unrated].filter(Boolean).join(" ");
  }

  // Width scale of a diagram, linear in the bit rate: the share of the `reference`
  // rate, the rate the reference share of the rated lines stay within, so a few busy
  // lines leave the others their width; `most` is the highest rate on a line. `span` is the room a bit rate takes where lines stack, none for an
  // unknown rate, so the lines that merge there add up; `width` is what it is drawn at,
  // at least the least width. `line` and `lineSpan` give those of the rate of the
  // sources of a line together.
  function widthScale(rates) {
    const rated = rates.filter((rate) => rate > 0).sort((a, b) => a - b);
    const most = rated.length ? rated[rated.length - 1] : 0;
    const reference = rated.length
      ? rated[Math.ceil(REFERENCE_SHARE * rated.length) - 1]
      : 0;
    const span = (rate) =>
      typeof rate === "number" && reference
        ? (rate / reference) * REFERENCE_WIDTH
        : 0;
    const width = (rate) => Math.max(LINEAR_LEAST, span(rate));
    const total = (rates) => {
      const known = rates.filter((rate) => typeof rate === "number");
      return known.length ? known.reduce((sum, rate) => sum + rate, 0) : null;
    };
    return {
      most,
      reference,
      least: LINEAR_LEAST,
      width,
      span,
      line: (rates) => width(total(rates)),
      lineSpan: (rates) => span(total(rates)),
    };
  }

  // Outline of a band between two ends at different x: `width` in height all along a
  // curve that is level at both ends, so bands stacked at an end keep clear of each other.
  function bandPath({ x1, y1, x2, y2 }, width) {
    const half = width / 2;
    const mid = (x1 + x2) / 2;
    return [
      `M${x1} ${y1 - half}`,
      `C${mid} ${y1 - half}, ${mid} ${y2 - half}, ${x2} ${y2 - half}`,
      `V${y2 + half}`,
      `C${mid} ${y2 + half}, ${mid} ${y1 + half}, ${x1} ${y1 + half}`,
      "Z",
    ].join(" ");
  }

  // Centre line of a band.
  function bandLine({ x1, y1, x2, y2 }) {
    const mid = (x1 + x2) / 2;
    return `M${x1} ${y1} C${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}`;
  }

  // Centre line between two points of one edge: out to its channel at `x`, along it and back.
  function turnPath({ x1, y1, x2, y2, x, facing, r: most }) {
    const down = y2 > y1 ? 1 : -1;
    const r = Math.max(
      0,
      Math.min(most, Math.abs(y2 - y1) / 2, Math.abs(x - x1), Math.abs(x - x2)),
    );
    const corner = `A${r} ${r} 0 0 ${facing * down > 0 ? 1 : 0}`;
    return [
      `M${x1} ${y1}`,
      `H${x - facing * r}`,
      `${corner} ${x} ${y1 + down * r}`,
      `V${y2 - down * r}`,
      `${corner} ${x - facing * r} ${y2}`,
      `H${x2}`,
    ].join(" ");
  }

  // Name of a segment's end: a unit, a gateway node, a peripheral, a port or a bus.
  function anchorName(topology, anchor) {
    const node = topology.nodes.get(anchor.node);
    if (!node) return anchor.node;
    if (node.kind === "port")
      return node.virtual ? node.device : `${node.holder}.${node.name}`;
    if (node.kind === "switch" && anchor.port && !anchor.port.startsWith("@"))
      return `${node.name}.${anchor.port}`;
    return node.name;
  }

  // End of a segment its directions are named from: its unit or gateway node, else its
  // device port, else its peripheral, else its first end.
  function referenceEnd(topology, segment) {
    const rank = (anchor) =>
      ({ unit: 0, gateway: 0, port: 1, peripheral: 2 })[
        topology.nodes.get(anchor.node).kind
      ] ?? 3;
    return rank(segment.b) < rank(segment.a) ? segment.b : segment.a;
  }

  // Tone of each direction of a segment: `out`, away from its reference end, `in`, towards it.
  function laneTones(topology, segment) {
    const first = referenceEnd(topology, segment) === segment.a;
    return { ab: first ? "out" : "in", ba: first ? "in" : "out" };
  }

  // Tones of the flows a selection lights, per flow key one for each step of its path:
  // `out`, away from the selection, `in`, towards it, or null on a way the selection is
  // not on. A flow of a unit, a peripheral, a gateway node or a device with units keeps
  // the tone of the end it has there. A flow through a switch or over a bus comes in up
  // to it and goes out from it. A flow through a port keeps the tone of its direction
  // there, into or out of the device, and a flow over a segment or a link that of its
  // direction there, named from the reference end.
  function flowTones(topology, selection) {
    const tones = new Map();
    if (!selection) return tones;
    const { nodes, segments, paths, flows } = topology;
    const { type, id } = selection;
    const whole = (path, tone) => path.map(() => tone);
    // Tones of a path from those `toned` gives the steps of each of its ways.
    const byWay = (path, toned) => {
      const ways = new Map();
      path.forEach((step, index) => {
        if (!ways.has(step.way)) ways.set(step.way, []);
        ways.get(step.way).push(index);
      });
      const found = path.map(() => null);
      ways.forEach((indexes) => {
        const steps = toned(indexes.map((index) => path[index]));
        if (steps) indexes.forEach((index, at) => (found[index] = steps[at]));
      });
      return found.some(Boolean) && found;
    };
    const through = (node) => (flow, path) =>
      byWay(path, (steps) => {
        const arrival = steps.findIndex(
          (step) => step.to.node === node && step.from.node !== node,
        );
        return arrival < 0
          ? null
          : steps.map((_, index) => (index <= arrival ? "in" : "out"));
      });
    const over = (chosen) => (flow, path) =>
      byWay(path, (steps) => {
        const step = steps.find((item) => chosen(segments.get(item.segment)));
        return (
          step &&
          whole(
            steps,
            laneTones(topology, segments.get(step.segment))[step.lane],
          )
        );
      });
    // Device of a flow's end; a gateway node is on the device of the point before it.
    const deviceAt = (anchor, before) => {
      const node = nodes.get(anchor.node);
      if (node.kind !== "gateway") return node.device;
      const via = nodes.get(before.node);
      return via.inside || via.device;
    };
    const ended = (step) =>
      ["unit", "gateway"].includes(nodes.get(step.to.node).kind);
    const rule = {
      flow: (flow, path, key) => key === id && whole(path, "out"),
      unit: (flow, path) =>
        flow.target.name === id
          ? whole(path, "in")
          : flow.kind !== "peripheral" &&
            flow.source.name === id &&
            whole(path, "out"),
      peripheral: (flow, path) =>
        flow.kind === "peripheral" &&
        flow.source.name === id &&
        whole(path, "out"),
      gateway: (flow, path) =>
        flow.kind === "peripheral" &&
        flow.source.name === selection.peripheral &&
        flow.nodes.includes(id) &&
        whole(path, "in"),
      device: nodes.has(`switch:${id}`)
        ? through(`switch:${id}`)
        : (flow, path) =>
            deviceAt(path[0].from) === id
              ? whole(path, "out")
              : path.some(
                  (step) => ended(step) && deviceAt(step.to, step.from) === id,
                ) && whole(path, "in"),
      connection: nodes.has(`bus:${id}`)
        ? through(`bus:${id}`)
        : over((segment) => segment.connection === id),
      segment: over((segment) => segment.id === id),
      port: (flow, path) =>
        byWay(path, (steps) => {
          const step = steps.find(
            (item) =>
              OUTSIDE.has(segments.get(item.segment).kind) &&
              [item.from.node, item.to.node].includes(id),
          );
          return step && whole(steps, step.to.node === id ? "in" : "out");
        }),
    }[type];
    if (!rule) return tones;
    paths.forEach((path, key) => {
      const found = rule(flows.get(key), path, key);
      if (found) tones.set(key, found);
    });
    return tones;
  }

  // What the tones of a selection stand for; null for a selection of one direction.
  function toneNames(topology, selection) {
    if (!selection) return null;
    const { type, id } = selection;
    const ends = (name) => ({ out: `from ${name}`, in: `to ${name}` });
    const sides = (segment) => {
      if (!segment) return null;
      const from = referenceEnd(topology, segment);
      const to = from === segment.a ? segment.b : segment.a;
      const name = (anchor) => anchorName(topology, anchor);
      return {
        out: `${name(from)} → ${name(to)}`,
        in: `${name(to)} → ${name(from)}`,
      };
    };
    if (["unit", "peripheral", "gateway", "device"].includes(type))
      return ends(id);
    if (type === "port") {
      const node = topology.nodes.get(id);
      return (
        node && { out: `out of ${node.device}`, in: `into ${node.device}` }
      );
    }
    if (type === "segment") return sides(topology.segments.get(id));
    if (type === "connection") {
      const bus = topology.nodes.get(`bus:${id}`);
      return bus
        ? ends(bus.name)
        : sides(
            [...topology.segments.values()].find(
              (segment) => segment.connection === id,
            ),
          );
    }
    return null;
  }

  // Flows of each tone on each line (`<segment>|<lane>`) the tones light.
  function litLanes(topology, tones) {
    const lanes = new Map();
    tones.forEach((steps, key) =>
      topology.paths.get(key).forEach((step, index) => {
        if (!steps[index]) return;
        const id = `${step.segment}|${step.lane}`;
        if (!lanes.has(id)) lanes.set(id, { in: new Set(), out: new Set() });
        lanes.get(id)[steps[index]].add(key);
      }),
    );
    return lanes;
  }

  // Direction of a segment a line id (`<segment>|<lane>`) names.
  function laneOf(topology, id) {
    const cut = id.lastIndexOf("|");
    return topology.segments.get(id.slice(0, cut)).lanes[id.slice(cut + 1)];
  }

  // Rates of the sources the flows `keys` carry on a line, each source once; null for a
  // source without a rate.
  function sourceRates(lane, keys) {
    const sent = new Map();
    lane.carried.forEach((sources, key) => {
      if (!keys.has(key)) return;
      sources.forEach((rate, source) => {
        const held = sent.get(source) ?? null;
        sent.set(source, rate === null ? held : Math.max(held ?? 0, rate));
      });
    });
    return [...sent.values()];
  }

  // Rate of the lit flows on each line; null where none of their sources is rated.
  function litRates(topology, tones) {
    const rates = new Map();
    litLanes(topology, tones).forEach((keys, id) => {
      const known = sourceRates(
        laneOf(topology, id),
        new Set([...keys.in, ...keys.out]),
      ).filter((rate) => rate !== null);
      rates.set(
        id,
        known.length ? known.reduce((sum, value) => sum + value, 0) : null,
      );
    });
    return rates;
  }

  // Width the lit flows of each tone take of each line: that of their sources on the scale.
  function toneWidths(topology, tones, scale) {
    const widths = new Map();
    litLanes(topology, tones).forEach((keys, id) => {
      const lane = laneOf(topology, id);
      const width = (lit) =>
        lit.size ? scale.line(sourceRates(lane, lit)) : 0;
      widths.set(id, { in: width(keys.in), out: width(keys.out) });
    });
    return widths;
  }

  // Sources the lit flows of each tone carry on each line.
  function toneSources(topology, tones) {
    const sources = new Map();
    litLanes(topology, tones).forEach((keys, id) => {
      const { carried } = laneOf(topology, id);
      const sent = (lit) =>
        new Set([...lit].flatMap((key) => [...carried.get(key).keys()]));
      sources.set(id, { in: sent(keys.in), out: sent(keys.out) });
    });
    return sources;
  }

  // Runs of the bands of a line its lit sources fill, each the offset from the centre
  // line, the width and the tone of neighbouring bands of one tone. A source lit in
  // both tones gives each a half of its band.
  function litRuns(bands, lit) {
    const runs = [];
    [...bands]
      .sort(([, a], [, b]) => a.offset - b.offset)
      .forEach(([source, band]) => {
        const held = ["in", "out"].filter((tone) => lit[tone].has(source));
        const width = band.width / held.length;
        held.forEach((tone, index) => {
          const top = band.offset - band.width / 2 + index * width;
          const last = runs[runs.length - 1];
          if (last && last.tone === tone && Math.abs(last.bottom - top) < 1e-6)
            last.bottom = top + width;
          else runs.push({ tone, top, bottom: top + width });
        });
      });
    return runs.map(({ tone, top, bottom }) => ({
      tone,
      offset: (top + bottom) / 2,
      width: bottom - top,
    }));
  }

  // Boxes, points and lines of the diagram. `wants` gives the room the lines between
  // points of one edge take, by switch, by fan and by zone beside the devices; the
  // result names in `wants` the room its own lines take.
  function arrange(model, mode, wants = new Map()) {
    const analysis = model.analysis.get(mode) || {
      flows: [],
      loads: new Map(),
      disconnected: [],
    };
    const topology = wiring.flowTopology(model, analysis.flows);
    const { nodes, segments, paths } = topology;
    const key = wiring.anchorKey;
    const disconnected = new Set(analysis.disconnected || []);
    const touching = new Map();
    segments.forEach((segment) =>
      [segment.a, segment.b].forEach((anchor) => {
        if (!touching.has(anchor.node)) touching.set(anchor.node, []);
        touching.get(anchor.node).push(segment);
      }),
    );
    const other = (segment, id) =>
      segment.a.node === id ? segment.b : segment.a;

    // Room of each line where it stacks and the width it is drawn at, and the height
    // its end takes at a point per face: `out` for the lines that leave the box of the
    // point, `in` for those inside it.
    const scale = widthScale(
      [...segments.values()].flatMap((segment) =>
        ["ab", "ba"].map((lane) => segment.lanes[lane].rate || 0),
      ),
    );
    const faceOf = (segment) => (OUTSIDE.has(segment.kind) ? "out" : "in");
    const widthOf = new Map();
    const drawnOf = new Map();
    const stacked = new Map();
    segments.forEach((segment) =>
      ["ab", "ba"].forEach((lane) => {
        const data = segment.lanes[lane];
        if (!data.flows.length) return;
        const width = scale.lineSpan([...data.sources.values()]);
        widthOf.set(`${segment.id}|${lane}`, width);
        drawnOf.set(
          `${segment.id}|${lane}`,
          scale.line([...data.sources.values()]),
        );
        const to = lane === "ab" ? segment.b : segment.a;
        [segment.a, segment.b].forEach((anchor) => {
          const into = (anchor === to) === OUTSIDE.has(segment.kind);
          const id = `${key(anchor)}|${faceOf(segment)}|${into}`;
          stacked.set(id, (stacked.get(id) ?? 0) + width);
        });
      }),
    );
    // A point holds the lines into its box and those out of it, each the taller of its faces.
    const stackH = (anchorId) =>
      [true, false].reduce(
        (sum, into) =>
          sum +
          Math.max(
            stacked.get(`${anchorId}|out|${into}`) ?? 0,
            stacked.get(`${anchorId}|in|${into}`) ?? 0,
          ),
        0,
      );
    const nodeKey = (id) => key({ node: id, port: null });

    // Side of a node: right with topics between units, else left; a peripheral and a gateway node follow their neighbour.
    const sideOf = (id, seen = new Set()) => {
      const node = nodes.get(id);
      if (["port", "switch", "bus"].includes(node.kind) || seen.has(id))
        return node.topics ? RIGHT : LEFT;
      seen.add(id);
      const next = (touching.get(id) || [])
        .map((segment) => nodes.get(other(segment, id).node))
        .find((n) => ["port", "switch", "bus"].includes(n.kind));
      return next ? sideOf(next.id, seen) : LEFT;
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

    // Gateway ports of each unit, in flow order.
    const gateways = new Map();
    nodes.forEach((node) => {
      if (node.kind !== "gateway") return;
      if (!gateways.has(node.unit)) gateways.set(node.unit, []);
      gateways.get(node.unit).push(node);
    });
    // A unit's head holds the stack of its own lines, each gateway row that of its node.
    const headH = (unit) =>
      Math.max(G.unitH, stackH(nodeKey(`unit:${unit}`)) + G.stackPad);
    const rowH = (gateway) =>
      Math.max(G.portH, stackH(nodeKey(gateway.id)) + 2);
    const unitHeight = (unit) => {
      const rows = gateways.get(unit) || [];
      return (
        headH(unit) +
        (rows.length ? rows.reduce((sum, row) => sum + rowH(row), 0) + 4 : 0)
      );
    };
    const portLabel = (path) =>
      String(path).split("/").filter(Boolean).slice(-G.portSegments).join("/");
    const unitW = Math.min(
      G.unitMaxW,
      Math.max(
        G.unitW,
        ...[...gateways.values()]
          .flat()
          .map((gateway) => textW(portLabel(gateway.name)) + 24),
      ),
    );

    // Order of a unit or gateway node inside its device, for the ports that lead to it.
    const rank = new Map();
    const deviceOfUnit = new Map();
    deviceIds.forEach((id) =>
      hosting.get(id).forEach(({ unit }, index) => {
        deviceOfUnit.set(unit, id);
        rank.set(`unit:${unit}`, index * 1000);
        (gateways.get(unit) || []).forEach((gateway, row) =>
          rank.set(gateway.id, index * 1000 + row + 1),
        );
      }),
    );
    // Per anchor on a device, the lowest rank its flows end at in that device, and the
    // peripherals, each with the interface it sends by, that reach the devices through it first.
    const reach = new Map();
    const leaves = new Map();
    const sentBy = (name, senderId) => `${name}|${senderId ?? ""}`;
    const columnOf = (anchor) => {
      const node = nodes.get(anchor.node);
      if (node.kind === "port") return node.device;
      return node.kind === "switch" ? node.inside : null;
    };
    paths.forEach((path, flowId) => {
      const ends = [path[0].from, ...path.slice(-1).map((step) => step.to)];
      const forks = path.filter((step) => rank.has(step.to.node));
      const ranks = [...ends, ...forks.map((step) => step.to)]
        .filter((anchor) => rank.has(anchor.node))
        .map((anchor) => [
          deviceOfUnit.get(
            nodes.get(anchor.node).unit || nodes.get(anchor.node).name,
          ),
          rank.get(anchor.node),
        ]);
      path
        .flatMap((step) => [step.from, step.to])
        .filter((anchor) => columnOf(anchor))
        .forEach((anchor) => {
          const best = Math.min(
            reach.get(key(anchor)) ?? Infinity,
            ...ranks
              .filter(([device]) => device === columnOf(anchor))
              .map(([, value]) => value),
          );
          reach.set(key(anchor), best);
        });
      const name = topology.flows.get(flowId).source.name;
      new Set(path.map((step) => step.way)).forEach((way) => {
        const steps = path.filter((step) => step.way === way);
        const source = nodes.get(steps[0].from.node);
        if (source.kind !== "peripheral") return;
        const first = steps.map((step) => step.to).find(columnOf);
        if (!first) return;
        const sent = sentBy(name, source.id);
        if (!leaves.has(key(first))) leaves.set(key(first), []);
        if (!leaves.get(key(first)).includes(sent))
          leaves.get(key(first)).push(sent);
      });
    });
    const slots = (anchorId) =>
      Math.max(
        G.slot * Math.max(1, (leaves.get(anchorId) || []).length),
        stackH(anchorId) + G.stackPad,
      );
    // Ports in the order of the unit or gateway node they lead to, then as declared.
    const declared = (device, name) => {
      const index = (model.byId.get(device)?.interfaces || []).findIndex(
        (i) => i.name === name,
      );
      return index < 0 ? Infinity : index;
    };
    const ordered = (a, b) => a.rank - b.rank || a.declared - b.declared;

    // Ports and held switches of each device per side. A port linked to a switch of its device is an inner one.
    const edgeItems = new Map(
      deviceIds.map((id) => [id, { [LEFT]: [], [RIGHT]: [] }]),
    );
    const innerPorts = new Map();
    nodes.forEach((node) => {
      if (node.kind === "port" && edgeItems.has(node.device)) {
        const held = (touching.get(node.id) || [])
          .filter((segment) => OUTSIDE.has(segment.kind))
          .map((segment) => other(segment, node.id))
          .find((anchor) => nodes.get(anchor.node).inside === node.device);
        if (held) innerPorts.set(node.id, held);
        else
          edgeItems.get(node.device)[sideOf(node.id)].push({
            node,
            rank: reach.get(nodeKey(node.id)) ?? Infinity,
            declared: declared(node.holder, node.name),
            h: slots(nodeKey(node.id)),
          });
      }
      if (node.kind === "switch" && edgeItems.has(node.inside)) {
        const anchors = new Map();
        (touching.get(node.id) || [])
          .filter((segment) => OUTSIDE.has(segment.kind))
          .forEach((segment) => {
            const anchor = segment.a.node === node.id ? segment.a : segment.b;
            const far = nodes.get(other(segment, node.id).node);
            const inner = far.kind === "port" && far.device === node.inside;
            anchors.set(anchor.port, {
              anchor,
              inner,
              rank: reach.get(key(anchor)) ?? Infinity,
              declared: declared(node.device, anchor.port),
              // An inner port is level with the device's own port it is linked to.
              h: Math.max(
                slots(key(anchor)),
                inner ? slots(nodeKey(far.id)) : 0,
              ),
            });
          });
        const sorted = [...anchors.values()].sort(ordered);
        const outer = sorted.filter((a) => !a.inner);
        const inner = sorted.filter((a) => a.inner);
        edgeItems.get(node.inside)[sideOf(node.id)].push({
          node,
          outer,
          inner,
          rank: Math.min(Infinity, ...sorted.map((a) => a.rank)),
          declared: -1,
          h:
            Math.max(
              outer.reduce((sum, a) => sum + a.h, 0),
              inner.reduce((sum, a) => sum + a.h, 0),
              G.slot,
            ) +
            2 * G.partPad,
        });
      }
    });
    const itemsH = (items) =>
      items.reduce((sum, item) => sum + item.h + G.itemGap, 0) -
      (items.length ? G.itemGap : 0);
    const sided = (side) =>
      [...edgeItems.values()].some((items) => items[side].length);
    // Room of the ways across a box, by the height they span.
    const spanRoom = (span) =>
      Math.min(G.spanMax, Math.max(G.spanMin, span * G.span));
    // Held switches share one width: that of the longest of their names, of the ways
    // across the tallest and of the turns inside any.
    const heldItems = [...edgeItems.values()].flatMap((items) =>
      [...items[LEFT], ...items[RIGHT]].filter((item) => item.outer),
    );
    const partW = Math.max(
      G.partW,
      ...heldItems.map((item) =>
        Math.max(
          textW(item.node.name.split(".").pop()) + 10,
          spanRoom(item.h),
          wants.get(item.node.id) ?? 0,
        ),
      ),
    );
    const holds = (side) =>
      [...edgeItems.values()].some((items) =>
        items[side].some((item) => item.outer),
      );
    const tallest = Math.max(
      0,
      ...deviceIds.flatMap((id) =>
        hosting.get(id).map(({ unit }) => unitHeight(unit)),
      ),
    );
    const fan = (side) =>
      Math.max(
        Math.min(G.fanMax, Math.max(G.fan, tallest * G.fanShare)),
        wants.get(`fan|${side}`) ?? 0,
      );
    const room = (side) =>
      !sided(side)
        ? G.devicePad
        : fan(side) + (holds(side) ? partW + G.partLink : 0);

    // Columns from the left: peripherals, switches and buses, devices, and the same mirrored.
    // Each peripheral with an interface of its device it sends by; with none for one without a flow.
    const senders = new Map();
    nodes.forEach((node) =>
      (node.peripherals || []).forEach((name) => {
        if (!senders.has(name)) senders.set(name, []);
        senders.get(name).push(node);
      }),
    );
    const sending = model.peripherals
      .filter((p) => p.name)
      .flatMap((peripheral) =>
        (senders.get(peripheral.name) || [null]).map((sender) => ({
          peripheral,
          sender,
          key: sentBy(peripheral.name, sender?.id),
          interface: peripheral.interface || sender?.interface || "",
        })),
      );
    const peripheralW = Math.max(
      110,
      ...sending.map(
        ({ peripheral: p, interface: name }) =>
          Math.max(
            textW(p.name) + 8,
            textW(p.device) + 4,
            textW(`${p.name} · ${name}`),
          ) + 20,
      ),
    );
    const between = { [LEFT]: [], [RIGHT]: [] };
    nodes.forEach((node) => {
      if (node.kind === "bus" || (node.kind === "switch" && !node.inside))
        between[sideOf(node.id)].push(node);
    });

    // Devices with their units, ports and held switches, the device column at x 0 for now.
    const at = new Map();
    const devices = [];
    const units = new Map();
    const ports = [];
    const parts = [];
    const deviceW = room(LEFT) + unitW + room(RIGHT);
    let y = G.pad;
    deviceIds.forEach((id) => {
      const hosted = hosting.get(id);
      const items = edgeItems.get(id);
      [LEFT, RIGHT].forEach((side) => items[side].sort(ordered));
      const unitsH =
        hosted.reduce(
          (sum, { unit }) => sum + unitHeight(unit) + G.unitGap,
          0,
        ) - G.unitGap;
      const h =
        G.deviceHead +
        G.devicePad +
        Math.max(unitsH, itemsH(items[LEFT]), itemsH(items[RIGHT])) +
        G.devicePad;
      const device = model.byId.get(id);
      devices.push({
        id,
        x: 0,
        y,
        w: deviceW,
        h,
        label: id,
        sub: device?.hardware || "",
      });
      let top = y + G.deviceHead + G.devicePad;
      hosted.forEach(({ unit, environment }) => {
        const x = room(LEFT);
        let rowTop = top + headH(unit);
        const rows = (gateways.get(unit) || []).map((gateway) => {
          const side = sideOf(gateway.id);
          const h = rowH(gateway);
          const row = {
            id: gateway.id,
            node: gateway.name,
            peripheral: gateway.peripheral,
            side,
            x: side === LEFT ? x : x + unitW,
            y: rowTop + h / 2,
            h,
          };
          rowTop += h;
          at.set(nodeKey(gateway.id), {
            x: row.x,
            y: row.y,
            inward: -side,
          });
          return row;
        });
        units.set(unit, {
          id: unit,
          environment,
          device: id,
          x,
          y: top,
          w: unitW,
          h: unitHeight(unit),
          head: headH(unit),
          ports: rows,
        });
        top += unitHeight(unit) + G.unitGap;
      });
      [LEFT, RIGHT].forEach((side) => {
        const edge = side === LEFT ? 0 : deviceW;
        let cursor = y + G.deviceHead + G.devicePad;
        items[side].forEach((item) => {
          if (!item.outer) {
            const point = { x: edge, y: cursor + item.h / 2, inward: -side };
            at.set(nodeKey(item.node.id), point);
            ports.push({
              id: item.node.id,
              device: id,
              name: item.node.name,
              virtual: !!item.node.virtual,
              side,
              ...point,
            });
          } else {
            const box = {
              id: item.node.device,
              node: item.node.id,
              label: item.node.name.split(".").pop(),
              x: side === LEFT ? edge : edge - partW,
              y: cursor,
              w: partW,
              h: item.h,
              ports: [],
            };
            let slot = cursor + G.partPad;
            item.outer.forEach((entry) => {
              const point = { x: edge, y: slot + entry.h / 2, inward: -side };
              at.set(key(entry.anchor), point);
              box.ports.push({
                key: key(entry.anchor),
                name: entry.anchor.port,
                side,
                ...point,
              });
              slot += entry.h;
            });
            let innerTop =
              cursor +
              (item.h - item.inner.reduce((sum, a) => sum + a.h, 0)) / 2;
            item.inner.forEach((entry) => {
              const point = {
                x: edge - side * partW,
                y: innerTop + entry.h / 2,
                inward: side,
              };
              innerTop += entry.h;
              at.set(key(entry.anchor), point);
              box.ports.push({
                key: key(entry.anchor),
                name: entry.anchor.port,
                side: -side,
                ...point,
              });
            });
            parts.push(box);
          }
          cursor += item.h + G.itemGap;
        });
      });
      y += h + G.deviceGap;
    });
    // A port linked to a switch of its device lies beside the switch's port, before the units.
    innerPorts.forEach((anchor, id) => {
      const from = at.get(key(anchor));
      const node = nodes.get(id);
      if (!from) return;
      const point = {
        x: from.x + from.inward * -1 * G.partLink,
        y: from.y,
        inward: -from.inward,
      };
      at.set(nodeKey(id), point);
      ports.push({
        id,
        device: node.device,
        name: node.name,
        virtual: false,
        side: from.inward,
        inner: true,
        ...point,
      });
    });
    const devicesBottom = y - G.deviceGap;

    // One box per hardware device: a peripheral alone on its device, sending by one
    // interface, level with the anchor it reaches the devices by; the peripherals and
    // interfaces sharing a device as rows of one box at the highest of theirs; boxes keep
    // clear of each other, the rest below.
    const wanted = new Map();
    leaves.forEach((sent, anchorId) => {
      const point = at.get(anchorId);
      if (!point) return;
      sent.forEach((entry, index) => {
        if (wanted.has(entry)) return;
        wanted.set(entry, point.y + (index - (sent.length - 1) / 2) * G.slot);
      });
    });
    const hardware = new Map();
    sending.forEach((entry) => {
      const { peripheral, sender } = entry;
      const side = sender ? sideOf(sender.id) : LEFT;
      const id = `${side}|${peripheral.device || peripheral.name}`;
      if (!hardware.has(id))
        hardware.set(id, { device: peripheral.device, side, members: [] });
      hardware.get(id).members.push(entry);
    });
    const placed = [];
    const senderY = new Map();
    let bottom = devicesBottom + G.deviceGap - G.peripheralGap;
    const lowest = { [LEFT]: -Infinity, [RIGHT]: -Infinity };
    [...hardware.values()]
      .map((group) => {
        const centres = group.members
          .map((entry) => wanted.get(entry.key))
          .filter((v) => v !== undefined);
        const shared = group.members.length > 1;
        // Rows of each interface, which together hold the stack of its lines.
        const sent = new Map();
        group.members.forEach(({ sender }) => {
          if (sender) sent.set(sender.id, (sent.get(sender.id) ?? 0) + 1);
        });
        const row = Math.max(
          G.peripheralRow,
          ...[...sent].map(([id, rows]) => (stackH(nodeKey(id)) + 2) / rows),
        );
        const h = shared
          ? G.peripheralHead + group.members.length * row + 4
          : Math.max(
              G.peripheralH,
              ...[...sent.keys()].map((id) => stackH(nodeKey(id)) + 4),
            );
        const first = shared ? G.peripheralHead + row / 2 : h / 2;
        return {
          ...group,
          shared,
          h,
          row,
          want: centres.length ? Math.min(...centres) - first : null,
        };
      })
      .sort((a, b) => (a.want ?? Infinity) - (b.want ?? Infinity))
      .forEach((group) => {
        const top =
          group.want === null
            ? (bottom += G.peripheralGap)
            : Math.max(group.want, lowest[group.side] + G.peripheralGap);
        if (group.want === null) bottom += group.h;
        else lowest[group.side] = top + group.h;
        // Rows in the order of the anchors they reach, those of one interface together.
        const level = (entry) => wanted.get(entry.key) ?? Infinity;
        const first = new Map();
        group.members.forEach((entry) => {
          const id = entry.sender?.id || entry.key;
          first.set(id, Math.min(first.get(id) ?? Infinity, level(entry)));
        });
        const lead = (entry) => first.get(entry.sender?.id || entry.key);
        const members = [...group.members].sort(
          (a, b) => lead(a) - lead(b) || level(a) - level(b),
        );
        const [only] = members;
        const rows = members.map((entry, index) => ({
          id: entry.peripheral.name,
          interface: entry.interface,
          sender: entry.sender?.id || null,
          disconnected: disconnected.has(entry.peripheral.name),
          y: group.shared
            ? top + G.peripheralHead + (index + 0.5) * group.row
            : top + group.h / 2,
        }));
        // An interface sends from the middle of the rows of its peripherals.
        const spans = new Map();
        rows
          .filter((row) => row.sender)
          .forEach((row) => {
            const span = spans.get(row.sender) || { y1: row.y, y2: row.y };
            spans.set(row.sender, { y1: span.y1, y2: row.y });
          });
        spans.forEach((span, id) => senderY.set(id, (span.y1 + span.y2) / 2));
        placed.push({
          senders: [...spans].map(([id, span]) => ({ id, ...span })),
          id: group.shared ? group.device : only.peripheral.name,
          device: group.shared
            ? group.device
            : only.peripheral.interface
              ? `${only.peripheral.device}.${only.peripheral.interface}`
              : only.peripheral.device,
          shared: group.shared,
          disconnected: rows.every((row) => row.disconnected),
          rows,
          side: group.side,
          x: 0,
          y: top,
          w: peripheralW,
          h: group.h,
          row: group.row,
        });
      });
    const bottomY = Math.max(
      devicesBottom,
      ...placed.map((box) => box.y + box.h),
    );
    // Sample lines of the width scale, the highest rate first.
    const sampled = SD.linkLoad.roundRates(scale.most, 4);
    let rowTop = bottomY + G.legendGap + G.legendHead;
    const legend = sampled.length
      ? {
          x: G.pad,
          y: bottomY + G.legendGap,
          rows: sampled.map((rate) => {
            const width = scale.width(rate);
            const h = Math.max(G.legendRow, width + 4);
            rowTop += h;
            return { rate, width, y: rowTop - h / 2 };
          }),
        }
      : null;
    const height = (legend ? rowTop : bottomY) + G.pad;

    // Switches and buses between devices span the points they are joined to, in the
    // first column of their side that is free there.
    const farY = (anchor) => {
      const node = nodes.get(anchor.node);
      if (node.kind === "peripheral") return senderY.get(node.id) ?? null;
      return at.get(key(anchor))?.y ?? null;
    };
    const shapes = { [LEFT]: [], [RIGHT]: [] };
    [LEFT, RIGHT].forEach((side) => {
      const columns = [];
      between[side]
        .map((node) => {
          const joins = (touching.get(node.id) || [])
            .filter((segment) => OUTSIDE.has(segment.kind))
            .map((segment) => {
              const far = other(segment, node.id);
              const farNode = nodes.get(far.node);
              return {
                segment,
                anchor: segment.a.node === node.id ? segment.a : segment.b,
                y: farY(far),
                // Edge of the node the far end lies beyond.
                edge:
                  farNode.kind === "peripheral"
                    ? side
                    : farNode.kind === "port" || farNode.inside
                      ? -side
                      : side,
              };
            });
          const known = joins.map((join) => join.y).filter((v) => v !== null);
          const middle = known.length
            ? (Math.min(...known) + Math.max(...known)) / 2
            : G.pad + G.slot;
          joins.forEach((join) => (join.y ??= middle));
          const ys = joins.map((join) => join.y);
          const span = Math.max(...ys) - Math.min(...ys);
          const crossed =
            node.kind === "switch" &&
            (touching.get(node.id) || []).some(
              (segment) => segment.kind === "through",
            );
          // Ways between ports of one edge take the room of their channels, ways across
          // a share of the height they span.
          const sameEdge = new Set(joins.map((join) => join.edge)).size < 2;
          const w =
            node.kind === "bus"
              ? G.busW
              : sameEdge && wants.has(node.id)
                ? Math.max(G.switchW, wants.get(node.id))
                : Math.max(
                    G.switchW + (crossed ? spanRoom(span) : 0),
                    wants.get(node.id) ?? 0,
                  );
          const half = (join) =>
            Math.max(G.slot, stackH(key(join.anchor)) + G.stackPad) / 2;
          return {
            node,
            joins,
            y1: Math.min(...joins.map((join) => join.y - half(join))),
            y2: Math.max(...joins.map((join) => join.y + half(join))),
            w: Math.max(w, node.kind === "bus" ? 0 : textW(node.name) + 12),
          };
        })
        .sort((a, b) => a.y1 - b.y1 || a.node.id.localeCompare(b.node.id))
        .forEach((shape) => {
          let column = columns.find((c) => c.bottom + 18 <= shape.y1);
          if (!column) columns.push((column = { w: 0, shapes: [] }));
          column.bottom = shape.y2;
          column.w = Math.max(column.w, shape.w, textW(shape.node.name));
          column.shapes.push(shape);
        });
      shapes[side] = columns;
    });
    const zoneW = (side) =>
      shapes[side].reduce((sum, c) => sum + c.w + G.columnGap, 0) -
      (shapes[side].length ? G.columnGap : 0);
    const has = (side) => placed.some((box) => box.side === side);
    // Room beside the device column: that of the lines between its own points, at least a zone.
    const turnRoom = (side) => wants.get(`zone|${side}`) ?? 0;
    const gap = (side) => Math.max(G.zoneGap, turnRoom(side));
    const bare = (side) => Math.max(G.turnRoom, turnRoom(side)) + G.labelRoom;
    const leftW =
      (has(LEFT) ? peripheralW : 0) +
      (shapes[LEFT].length ? zoneW(LEFT) + (has(LEFT) ? G.zoneGap : 0) : 0) +
      (has(LEFT) || shapes[LEFT].length
        ? gap(LEFT)
        : sided(LEFT)
          ? Math.max(G.labelRoom, turnRoom(LEFT) + G.pad)
          : 0);
    const deviceX = G.pad + leftW;
    const rightX = deviceX + deviceW;
    const shift = (box) => (box.x += deviceX);
    [...devices, ...units.values(), ...parts, ...ports].forEach(shift);
    units.forEach((unit) => unit.ports.forEach(shift));
    parts.forEach((part) => part.ports.forEach(shift));
    at.forEach(shift);

    // Columns nearest the devices first.
    const infra = [];
    [LEFT, RIGHT].forEach((side) => {
      let x = side === LEFT ? deviceX - gap(LEFT) : rightX + gap(RIGHT);
      shapes[side].forEach((column) => {
        column.shapes.forEach((shape) => {
          const left = side === LEFT ? x - column.w : x;
          const box = {
            id:
              shape.node.kind === "bus"
                ? shape.node.connection
                : shape.node.device,
            node: shape.node.id,
            kind: shape.node.kind,
            label: shape.node.name,
            x: left + (column.w - shape.w) / 2,
            y: shape.y1,
            w: shape.w,
            h: shape.y2 - shape.y1,
          };
          infra.push(box);
          shape.joins.forEach((join) => {
            const point = {
              x:
                shape.node.kind === "bus"
                  ? box.x + box.w / 2
                  : join.edge === LEFT
                    ? box.x
                    : box.x + box.w,
              y: join.y,
              inward: -join.edge,
            };
            // A bus is met where each tap ends; a switch by its port.
            at.set(
              shape.node.kind === "bus"
                ? `${join.segment.id}@${shape.node.id}`
                : key(join.anchor),
              point,
            );
          });
        });
        x += side * (column.w + G.columnGap);
      });
    });
    const farLeft = shapes[LEFT].length
      ? deviceX - gap(LEFT) - zoneW(LEFT) - G.zoneGap
      : deviceX - gap(LEFT);
    const farRight = shapes[RIGHT].length
      ? rightX + gap(RIGHT) + zoneW(RIGHT) + G.zoneGap
      : rightX + gap(RIGHT);
    placed.forEach((box) => {
      box.x = box.side === LEFT ? farLeft - peripheralW : farRight;
      box.senders.forEach((span) =>
        at.set(nodeKey(span.id), {
          x: box.side === LEFT ? box.x + box.w : box.x,
          y: (span.y1 + span.y2) / 2,
          inward: box.side,
        }),
      );
    });

    // Point of a segment's end; a unit is met on the edge nearest the far end.
    const pointOf = (segment, anchor, far) => {
      const node = nodes.get(anchor.node);
      if (node.kind === "bus") return at.get(`${segment.id}@${node.id}`);
      if (node.kind !== "unit") return at.get(key(anchor));
      const box = units.get(node.name);
      if (!box) return null;
      const farX = far ? far.x : Infinity;
      const right = segment.kind === "local" || farX > box.x + box.w / 2;
      return {
        x: right ? box.x + box.w : box.x,
        y: box.y + box.head / 2,
        inward: right ? LEFT : RIGHT,
      };
    };

    const capacityOf = new Map(model.connections.map((c) => [c.id, c.bitrate]));
    const named = (id) =>
      model.connections.find((c) => c.id === id)?.name || id;

    // A line per used direction of a segment. Its ends join the stacks of the points
    // they meet, one per face of a point; the end at a bus is level with the far one.
    const drafts = [];
    const stacks = new Map();
    segments.forEach((segment) => {
      const flat = (anchor) => nodes.get(anchor.node).kind !== "unit";
      const first = flat(segment.a) ? segment.a : segment.b;
      const second = first === segment.a ? segment.b : segment.a;
      const p1 = pointOf(segment, first, null);
      const p2 = p1 && pointOf(segment, second, p1);
      const start = first === segment.a ? p1 : p2;
      const end = first === segment.a ? p2 : p1;
      if (!start || !end) return;
      // A line between points of one edge turns away from their boxes, one inside a box into it.
      const facing =
        Math.abs(start.x - end.x) >= 1
          ? 0
          : segment.kind === "local"
            ? RIGHT
            : (OUTSIDE.has(segment.kind) ? -1 : 1) * start.inward;
      const endAt = (anchor, point, far) => {
        const node = nodes.get(anchor.node);
        const item = {
          anchor,
          x: point.x,
          y: point.y,
          level: point.y,
          inward: point.inward,
          far,
        };
        if (node.kind === "bus") return { ...item, bus: true };
        const id = `${node.kind === "unit" ? `${anchor.node}@${point.x}` : key(anchor)}|${faceOf(segment)}`;
        if (!stacks.has(id)) stacks.set(id, []);
        stacks.get(id).push(item);
        return item;
      };
      ["ab", "ba"]
        .filter((lane) => segment.lanes[lane].flows.length)
        .forEach((lane) => {
          const draft = {
            segment,
            lane,
            facing,
            start,
            end,
            order: drafts.length,
            width: widthOf.get(`${segment.id}|${lane}`),
            drawn: drawnOf.get(`${segment.id}|${lane}`),
          };
          const a = endAt(segment.a, start, end.y);
          const b = endAt(segment.b, end, start.y);
          a.draft = b.draft = draft;
          [draft.from, draft.to] = lane === "ab" ? [a, b] : [b, a];
          drafts.push(draft);
        });
    });
    // A stack holds a section per direction, the ends of the lines into the box of its
    // point and of those out of it; the lines that go rightwards over the point lie on
    // top, so the two lines of a link keep their sides. Both faces of a point part their
    // sections at one height, each section the room of the taller of the two. Ends of a
    // section from the top: the turns to points above, the bands in the order of their
    // far ends, the turns to points below; a turn nearer its far end lies inside a longer
    // one. `extents` holds the half height of the stacks of each point.
    const pointOfStack = (id) => id.slice(0, id.lastIndexOf("|"));
    const sectionOf = (item, id) =>
      ((item === item.draft.to) === id.endsWith("|out")) === item.inward > 0
        ? 0
        : 1;
    const sections = new Map();
    stacks.forEach((ends, id) => {
      const held = [0, 0];
      ends.forEach((item) => (held[sectionOf(item, id)] += item.draft.width));
      const most = sections.get(pointOfStack(id)) || [0, 0];
      sections.set(
        pointOfStack(id),
        most.map((value, index) => Math.max(value, held[index])),
      );
    });
    const extents = new Map();
    stacks.forEach((ends, id) => {
      const section = (item) => sectionOf(item, id);
      const group = (item) =>
        !item.draft.facing ? 1 : item.far < item.level ? 0 : 2;
      ends.sort(
        (a, b) =>
          section(a) - section(b) ||
          group(a) - group(b) ||
          (group(a) === 1 ? a.far - b.far : b.far - a.far) ||
          (group(a) === 2 ? -1 : 1) * (a.draft.order - b.draft.order),
      );
      const [over, under] = sections.get(pointOfStack(id));
      const parting = ends[0].level + (over - under) / 2;
      const upper = ends
        .filter((item) => !section(item))
        .reduce((sum, item) => sum + item.draft.width, 0);
      let top = parting - upper;
      ends.forEach((item) => {
        item.y = top + item.draft.width / 2;
        top += item.draft.width;
      });
      extents.set(pointOfStack(id), (over + under) / 2);
    });
    drafts.forEach(({ from, to }) => {
      if (from.bus) from.y = to.y;
      if (to.bus) to.y = from.y;
    });

    // Channel of each turn beside its edge: the shortest nearest, a longer one beyond
    // every turn it spans, so turns cross only at right angles. The room they take is
    // named per switch, fan of a device side and zone beside the devices.
    const turnsOf = new Map();
    drafts
      .filter((draft) => draft.facing)
      .forEach((draft) => {
        const id = `${Math.round(draft.from.x)}|${draft.facing}`;
        if (!turnsOf.has(id)) turnsOf.set(id, []);
        turnsOf.get(id).push(draft);
      });
    const needs = new Map();
    turnsOf.forEach((turns) => {
      const placed = [];
      const span = (draft) => Math.abs(draft.from.y - draft.to.y);
      turns
        .sort((a, b) => span(a) - span(b) || a.order - b.order)
        .forEach((draft) => {
          const { kind } = draft.segment;
          const half = draft.drawn / 2;
          const low = Math.min(draft.from.y, draft.to.y) - half;
          const high = Math.max(draft.from.y, draft.to.y) + half;
          // The first channel keeps clear of the rates beside a device and of the port
          // names inside a held switch.
          const held =
            kind === "through" && nodes.get(draft.segment.a.node).inside;
          const through = kind === "through";
          const between = through ? G.throughGap : G.turnGap;
          let reach =
            (OUTSIDE.has(kind) ? G.labelRoom : held ? G.partLabel : 0) +
            (through ? G.throughPad : G.turnPad) +
            half;
          placed.forEach((item) => {
            if (item.low < high - 0.01 && low < item.high - 0.01)
              reach = Math.max(reach, item.reach + item.half + between + half);
          });
          draft.reach = reach;
          placed.push({ low, high, reach, half });
          const room =
            kind === "through"
              ? draft.segment.a.node
              : OUTSIDE.has(kind)
                ? `zone|${draft.facing}`
                : `fan|${kind === "local" ? RIGHT : -draft.facing}`;
          needs.set(
            room,
            Math.max(needs.get(room) ?? 0, reach + half + G.turnPad),
          );
        });
    });

    // Band of each source inside its line, as its offset from the centre line and its
    // width: the sources lie in the order they arrive at the line's start from the lines
    // before it, then in that of the lines they leave its end by, so a source keeps its
    // place across the points where lines merge and split. An offset is downwards along
    // a band and outwards along a turn.
    const lineId = (step) => `${step.segment}|${step.lane}`;
    const draftOf = new Map(
      drafts.map((draft) => [`${draft.segment.id}|${draft.lane}`, draft]),
    );
    const feeds = { before: new Map(), after: new Map() };
    const feed = (map, line, source, far) => {
      if (!map.has(line)) map.set(line, new Map());
      if (!map.get(line).has(source)) map.get(line).set(source, new Set());
      map.get(line).get(source).add(far);
    };
    paths.forEach((path) => {
      const arrivals = new Map(
        path.map((step) => [`${step.way}|${key(step.to)}`, step]),
      );
      path.forEach((step) => {
        const before = arrivals.get(`${step.way}|${key(step.from)}`);
        if (!before) return;
        feed(feeds.before, lineId(step), step.source, lineId(before));
        feed(feeds.after, lineId(before), step.source, lineId(step));
      });
    });
    const falls = (draft) => (draft.to.y > draft.from.y ? 1 : -1);
    const bandsOf = new Map();
    const bands = (id) => {
      if (bandsOf.has(id)) return bandsOf.get(id);
      const found = new Map();
      bandsOf.set(id, found);
      const draft = draftOf.get(id);
      if (!draft) return found;
      // Height a source arrives at from the line `far` before this one.
      const arrival = (far, source) => {
        const band = bands(far).get(source);
        const line = draftOf.get(far);
        if (!band || !line) return null;
        return line.to.y + (line.facing ? falls(line) : 1) * band.offset;
      };
      const least = (values, otherwise) => {
        const known = values.filter((value) => value !== null);
        return known.length ? Math.min(...known) : otherwise;
      };
      const far = (map, source) => [...(map.get(id)?.get(source) ?? [])];
      // Along a turn that falls the upper end of its start is its outer side, which is
      // the lower end of its end.
      const outer = draft.facing ? -falls(draft) : 1;
      // A source takes the share of its rate of the line, one without a rate none.
      const sent = [...draft.segment.lanes[draft.lane].sources];
      const weight = (rate) => rate || 0;
      const whole = sent.reduce((sum, [, rate]) => sum + weight(rate), 0) || 1;
      const sources = sent.map(([source, rate], index) => ({
        source,
        index,
        width: (draft.width * weight(rate)) / whole,
        start: least(
          far(feeds.before, source).map((line) => arrival(line, source)),
          draft.from.y,
        ),
        end: least(
          far(feeds.after, source).map(
            (line) => draftOf.get(line)?.from.y ?? null,
          ),
          draft.to.y,
        ),
      }));
      sources.sort(
        (a, b) =>
          outer * (a.start - b.start) ||
          (draft.facing ? -outer : 1) * (a.end - b.end) ||
          a.index - b.index,
      );
      let edge = -draft.width / 2;
      sources.forEach(({ source, width }) => {
        found.set(source, { offset: edge + width / 2, width });
        edge += width;
      });
      return found;
    };

    const lines = [];
    const drawn = new Map();
    drafts.forEach((draft) => {
      const { segment, lane, facing, from, to, width } = draft;
      const data = segment.lanes[lane];
      const shape = facing
        ? {
            turn: true,
            x1: from.x,
            y1: from.y,
            x2: to.x,
            y2: to.y,
            x: from.x + facing * draft.reach,
            facing,
            r: segment.kind === "through" ? G.throughRadius : G.turnRadius,
          }
        : { turn: false, x1: from.x, y1: from.y, x2: to.x, y2: to.y };
      const capacity = capacityOf.get(segment.connection);
      const load = wiring.laneLoad(topology, segment, lane);
      const utilization = capacity && load ? load / capacity : null;
      lines.push({
        id: segment.id,
        lane,
        kind: segment.kind,
        shape,
        d: shape.turn ? turnPath(shape) : bandLine(shape),
        width: draft.drawn,
        span: width,
        bands: bands(`${segment.id}|${lane}`),
        rate: data.rate,
        unrated: data.rate === null,
        load: utilization > 1 ? "over" : utilization >= BUSY ? "busy" : "",
        title: [
          `${anchorName(topology, from.anchor)} → ${anchorName(topology, to.anchor)}: ${rateLabel(data)}`,
          segment.connection &&
            `${named(segment.connection)}${capacity ? `, capacity ${wiring.formatBitrate(capacity)}` : ""}`,
          `${data.flows.length} flow${data.flows.length > 1 ? "s" : ""}`,
        ]
          .filter(Boolean)
          .join("\n"),
      });
      if (!drawn.has(segment.id)) drawn.set(segment.id, []);
      drawn.get(segment.id).push(draft);
    });

    const labels = [];
    drawn.forEach((used, id) => {
      const segment = segments.get(id);
      if (!OUTSIDE.has(segment.kind)) return;
      // Rates beside the device end of the segment, else beside its peripheral.
      const onDevice = (anchor) => !!columnOf(anchor);
      const isPeripheral = (anchor) =>
        nodes.get(anchor.node).kind === "peripheral";
      const pick =
        [segment.a, segment.b].find(onDevice) ||
        [segment.a, segment.b].find(isPeripheral);
      if (!pick) return;
      const [{ facing, start, end }] = used;
      const point = pick === segment.a ? start : end;
      const out = facing || -point.inward;
      // Ends of the segment's lines at the point, clear of which the rates stand.
      const ends = used.map((draft) =>
        draft.from.anchor === pick ? draft.from : draft.to,
      );
      const top = Math.min(...ends.map((e) => e.y - e.draft.width / 2));
      const bottom = Math.max(...ends.map((e) => e.y + e.draft.width / 2));
      // A link inside one device takes its rates under its middle.
      const inner =
        !facing &&
        columnOf(segment.a) &&
        columnOf(segment.a) === columnOf(segment.b);
      labels.push({
        id,
        x: inner ? (start.x + end.x) / 2 : point.x + out * G.rateGap,
        y: inner ? bottom + 11 : top - 3,
        anchor: inner ? "middle" : out > 0 ? "start" : "end",
        parts: used.map(({ lane }) => {
          const leaving = (lane === "ab") === (pick === segment.a);
          return {
            lane,
            arrow: (leaving ? out : -out) > 0 ? "→" : "←",
            text: rateLabel(segment.lanes[lane]),
          };
        }),
      });
    });

    // Half height of the stack at each port, the bar it is drawn as.
    const halfOf = (anchorId) => extents.get(anchorId) ?? 0;
    ports.forEach((port) => (port.half = halfOf(nodeKey(port.id))));
    parts.forEach((part) =>
      part.ports.forEach((port) => (port.half = halfOf(port.key))),
    );
    units.forEach((unit) =>
      unit.ports.forEach((port) => (port.half = halfOf(nodeKey(port.id)))),
    );

    return {
      topology,
      scale,
      wants: needs,
      devices,
      units: [...units.values()],
      parts,
      ports,
      infra,
      peripherals: placed,
      lines,
      labels,
      legend,
      width:
        (has(RIGHT)
          ? farRight + peripheralW
          : shapes[RIGHT].length
            ? farRight - G.zoneGap + G.labelRoom
            : rightX + bare(RIGHT)) + G.pad,
      height,
    };
  }

  // The diagram, arranged again with the room its turns take when they have any.
  function layout(model, mode) {
    const first = arrange(model, mode);
    return first.wants.size ? arrange(model, mode, first.wants) : first;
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
    let shares = null;

    function applyZoom() {
      if (!root) return;
      root.setAttribute("width", shape.width * zoom);
      root.setAttribute("height", shape.height * zoom);
    }

    // Zooms by `factor`, about the point `at` of the window when given.
    function zoomBy(factor, at) {
      const before = zoom;
      zoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, zoom * factor));
      applyZoom();
      if (at) wiring.keepPoint(scroller, at, zoom / before);
    }
    wiring.wheelZoom(scroller, zoomBy);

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
      return node;
    }

    function box(layer, item, cls, target, tip) {
      const rect = svg(
        "rect",
        { x: item.x, y: item.y, width: item.w, height: item.h, rx: 3 },
        cls,
      );
      rect.addEventListener("click", (e) => pick(target, e));
      if (tip) {
        const title = svg("title");
        title.textContent = tip;
        rect.appendChild(title);
      }
      layer.appendChild(rect);
      return rect;
    }

    // Bar of a port: the height of the stack of line ends it holds, at least a square.
    function bar(port, cls) {
      const size = G.portSize;
      const half = Math.max(size / 2, port.half ?? 0);
      return svg(
        "rect",
        {
          x: port.x - size / 2,
          y: port.y - half,
          width: size,
          height: 2 * half,
        },
        cls,
      );
    }

    // Path of a line or of a share of it, `width` wide about its centre line.
    function trace(node, shape, width) {
      if (shape.turn) node.setAttribute("stroke-width", width);
      node.setAttribute(
        "d",
        shape.turn ? turnPath(shape) : bandPath(shape, width),
      );
    }

    function draw() {
      scroller.replaceChildren();
      root = svg(
        "svg",
        { viewBox: `0 0 ${shape.width} ${shape.height}` },
        "wiring-diagram unit-diagram",
      );
      root.addEventListener("click", () => onSelect?.(null));
      const layers = {};
      ["boxes", "wires", "shares", "marks", "hits", "texts"].forEach((name) => {
        layers[name] = svg("g");
        root.appendChild(layers[name]);
      });
      const { boxes, wires, texts } = layers;
      shares = layers.shares;

      shape.devices.forEach((item) => {
        box(boxes, item, "wiring-device row-core", {
          type: "device",
          id: item.id,
        }).dataset.device = item.id;
        text(texts, item.x + 8, item.y + 16, item.label, "name");
        if (item.sub)
          text(texts, item.x + item.w - 8, item.y + 16, item.sub, "sub", "end");
      });
      shape.infra.forEach((item) => {
        const target =
          item.kind === "bus"
            ? { type: "connection", id: item.id }
            : { type: "device", id: item.id };
        const rect = box(boxes, item, `ee-flow-node kind-${item.kind}`, target);
        rect.dataset[item.kind === "bus" ? "connection" : "device"] = item.id;
        text(
          texts,
          item.x + item.w / 2,
          item.y - 5,
          item.label,
          "name",
          "middle",
        );
      });
      shape.parts.forEach((item) => {
        box(boxes, item, "ee-flow-node kind-switch held", {
          type: "device",
          id: item.id,
        }).dataset.device = item.id;
        text(
          texts,
          item.x + item.w / 2,
          item.y + item.h - 4,
          item.label,
          "sub",
          "middle",
        );
        item.ports.forEach((port) =>
          text(
            texts,
            port.x - port.side * 5,
            port.y - Math.max(8, port.half + 4),
            port.name.startsWith("@") ? "" : port.name,
            "sub ee-port-label",
            port.side === LEFT ? "start" : "end",
          ),
        );
      });
      shape.units.forEach((item) => {
        box(boxes, item, "wiring-device unit-box", {
          type: "unit",
          id: item.id,
        }).dataset.unit = item.id;
        text(texts, item.x + 8, item.y + 16, item.id, "name");
        text(texts, item.x + 8, item.y + 31, item.environment, "sub");
        item.ports.forEach((port) => {
          const size = G.portSize;
          const mark = bar(port, "unit-port");
          mark.dataset.peripheral = port.peripheral;
          mark.dataset.gateway = port.node;
          const title = svg("title");
          title.textContent = `${port.node} (gateway of ${port.peripheral})`;
          const hit = svg(
            "rect",
            {
              x: item.x,
              y: port.y - port.h / 2,
              width: item.w,
              height: port.h,
            },
            "unit-port-hit",
          );
          hit.dataset.gateway = port.node;
          hit.appendChild(title);
          hit.addEventListener("click", (e) =>
            pick(
              { type: "gateway", id: port.node, peripheral: port.peripheral },
              e,
            ),
          );
          boxes.append(hit);
          layers.marks.appendChild(mark);
          text(
            texts,
            port.x - port.side * size,
            port.y + 3.5,
            wiring.shortNode(port.node, Math.floor((item.w - 16) / G.charW)),
            "sub gateway-label",
            port.side === LEFT ? "start" : "end",
          );
        });
      });
      shape.ports.forEach((port) => {
        if (port.virtual) return;
        const mark = bar(port, "ee-flow-port");
        mark.dataset.port = port.id;
        mark.addEventListener("click", (e) =>
          pick({ type: "port", id: port.id }, e),
        );
        const title = svg("title");
        title.textContent = `${port.device}.${port.name}`;
        mark.appendChild(title);
        layers.marks.appendChild(mark);
        text(
          texts,
          port.inner ? port.x : port.x - port.side * 7,
          port.y - Math.max(port.inner ? 9 : 8, port.half + 4),
          port.name,
          "sub ee-port-label",
          port.inner ? "middle" : port.side === LEFT ? "start" : "end",
        );
      });
      shape.peripherals.forEach((item) => {
        const cls = `wiring-device role-sensor${item.disconnected ? " disconnected" : ""}`;
        if (!item.shared) {
          const rect = box(
            boxes,
            item,
            cls,
            { type: "peripheral", id: item.id },
            item.disconnected
              ? `${item.id}: no gateway node in this mode`
              : `${item.id} (${item.device})`,
          );
          rect.dataset.peripheral = item.id;
          text(
            texts,
            item.x + 8,
            item.y + item.h / 2 + 4,
            item.disconnected ? `${item.id} · not connected` : item.id,
            "name peripheral",
          );
          return;
        }
        // A device several peripherals are bound to: its name over a row per peripheral.
        box(boxes, item, cls, { type: "device", id: item.id }).dataset.device =
          item.id;
        text(texts, item.x + 8, item.y + 14, item.device, "name");
        // An interface several peripherals send by joins their rows on the edge its line leaves.
        item.senders
          .filter((span) => span.y2 > span.y1)
          .forEach((span) => {
            const x = item.side === LEFT ? item.x + item.w : item.x;
            layers.marks.appendChild(
              svg(
                "line",
                {
                  x1: x,
                  x2: x,
                  y1: span.y1 - item.row / 2 + 2,
                  y2: span.y2 + item.row / 2 - 2,
                },
                "ee-sender",
              ),
            );
          });
        item.rows.forEach((row) => {
          const hit = svg(
            "rect",
            {
              x: item.x,
              y: row.y - item.row / 2,
              width: item.w,
              height: item.row,
            },
            "unit-port-hit",
          );
          hit.dataset.peripheral = row.id;
          const title = svg("title");
          title.textContent = row.disconnected
            ? `${row.id}: no gateway node in this mode`
            : `${row.id} (${[item.device, row.interface].filter(Boolean).join(".")})`;
          hit.appendChild(title);
          hit.addEventListener("click", (e) =>
            pick({ type: "peripheral", id: row.id }, e),
          );
          boxes.appendChild(hit);
          text(
            texts,
            item.x + 14,
            row.y + 3.5,
            [row.id, row.disconnected ? "not connected" : row.interface]
              .filter(Boolean)
              .join(" · "),
            `sub peripheral${row.disconnected ? " disconnected" : ""}`,
          );
        });
      });
      shape.lines.forEach((line) => {
        // A turn is its centre line stroked at its width, a band its outline filled.
        const form = line.shape.turn ? "turn" : "band";
        const cls = `ee-flow-lane ${form} kind-${line.kind}${line.unrated ? " unrated" : ""}`;
        const path = svg("path", {}, cls);
        trace(path, line.shape, line.width);
        path.dataset.lane = `${line.id}|${line.lane}`;
        path.dataset.segment = line.id;
        if (line.load) path.dataset.load = line.load;
        wires.appendChild(path);
        const hit = svg("path", { d: line.d }, "wiring-hit unit-hit");
        if (line.width > 9) hit.setAttribute("stroke-width", line.width);
        const tip = svg("title");
        tip.textContent = line.title;
        hit.appendChild(tip);
        hit.addEventListener("click", (e) =>
          pick({ type: "segment", id: line.id }, e),
        );
        layers.hits.appendChild(hit);
      });
      shape.labels.forEach((label) => {
        const node = svg(
          "text",
          { x: label.x, y: label.y, "text-anchor": label.anchor },
          "wiring-capacity named unit-rate",
        );
        node.dataset.label = label.id;
        texts.appendChild(node);
      });

      if (shape.legend) {
        const { x, y, rows } = shape.legend;
        text(texts, x, y + 11, "Line width: bit rate", "sub");
        rows.forEach((row) => {
          boxes.appendChild(
            svg(
              "rect",
              {
                x,
                y: row.y - row.width / 2,
                width: G.legendW,
                height: row.width,
              },
              "ee-flow-sample",
            ),
          );
          text(
            texts,
            x + G.legendW + 8,
            row.y + 3.5,
            `${wiring.formatBitrate(row.rate)}bit/s`,
            "sub",
          );
        });
      }

      scroller.appendChild(root);
      applyZoom();
      applySelection();
    }

    function applySelection() {
      if (!root) return;
      root
        .querySelectorAll(".selected")
        .forEach((node) => node.classList.remove("selected"));
      // The focused peripheral: its box and gateway ports.
      if (focus) {
        root.querySelectorAll("[data-peripheral]").forEach((node) => {
          if (node.dataset.peripheral === focus) node.classList.add("selected");
        });
      }
      const attribute = {
        device: "data-device",
        connection: "data-connection",
        unit: "data-unit",
        segment: "data-segment",
        peripheral: "data-peripheral",
        gateway: "data-gateway",
        port: "data-port",
      }[selection?.type];
      if (attribute)
        root.querySelectorAll(`[${attribute}]`).forEach((node) => {
          if (node.getAttribute(attribute) === selection.id)
            node.classList.add("selected");
        });

      // The lit flows fill the bands of their sources in each line in the colour of their
      // tone; a focused peripheral lights its flows when nothing else does.
      let tones = flowTones(shape.topology, selection);
      if (!tones.size && focus)
        tones = flowTones(shape.topology, { type: "peripheral", id: focus });
      const rates = litRates(shape.topology, tones);
      const widths = toneWidths(shape.topology, tones, shape.scale);
      const sources = toneSources(shape.topology, tones);
      // Tone a line shows where it holds one alone.
      const toneOf = (lane) => {
        const held = widths.get(lane);
        return held && held.in && !held.out ? "in" : "out";
      };
      root.classList.toggle("picked", rates.size > 0);
      root.querySelectorAll("[data-lane]").forEach((node) => {
        const lit = rates.has(node.dataset.lane);
        node.classList.toggle("lit", lit);
      });
      shares.replaceChildren(
        ...shape.lines.flatMap((line) => {
          const lane = `${line.id}|${line.lane}`;
          const lit = sources.get(lane);
          if (!lit) return [];
          const form = line.shape.turn ? "turn" : "band";
          const unrated = rates.get(lane) === null ? " unrated" : "";
          return litRuns(line.bands, lit).map((run) => {
            const node = svg(
              "path",
              {},
              `ee-flow-share ${form} tone-${run.tone}${unrated}`,
            );
            trace(
              node,
              shifted(line.shape, run.offset),
              Math.min(line.width, Math.max(run.width, shape.scale.least)),
            );
            return node;
          });
        }),
      );
      const labels = new Map(shape.labels.map((label) => [label.id, label]));
      root.querySelectorAll("[data-label]").forEach((node) => {
        const label = labels.get(node.dataset.label);
        node.replaceChildren(
          ...label.parts.map((part, index) => {
            const lane = `${label.id}|${part.lane}`;
            const own = rates.has(lane)
              ? `${wiring.formatBitrate(rates.get(lane)) || "?"}/`
              : "";
            const span = svg(
              "tspan",
              { dx: index ? 8 : 0 },
              rates.has(lane) ? `tone-${toneOf(lane)}` : "",
            );
            span.textContent = `${part.arrow} ${own}${part.text}`;
            return span;
          }),
        );
        node.classList.toggle(
          "lit",
          label.parts.some((part) => rates.has(`${label.id}|${part.lane}`)),
        );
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
      zoomBy,
      fit() {
        if (!shape || !scroller.clientWidth) return;
        zoom = Math.min(
          1,
          Math.max(MIN_ZOOM, scroller.clientWidth / shape.width),
        );
        applyZoom();
      },
      topology: () => shape?.topology || null,
      element: scroller,
    };
  }

  wiring.unitLayout = layout;
  wiring.rateLabel = rateLabel;
  wiring.anchorName = anchorName;
  wiring.litRates = litRates;
  wiring.flowTones = flowTones;
  wiring.toneNames = toneNames;
  wiring.laneTones = laneTones;
  wiring.toneWidths = toneWidths;
  wiring.toneSources = toneSources;
  wiring.litRuns = litRuns;
  wiring.unitDiagram = unitDiagram;
})();
