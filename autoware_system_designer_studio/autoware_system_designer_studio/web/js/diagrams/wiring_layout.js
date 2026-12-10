// Wiring layout: the devices of a wiring model as boxes in canvas coordinates
// and its connections as axis-aligned wires. Devices hosting environments form
// the core column. Switches and routers joining several of them are rails on
// its left, with the devices reached only through a rail in a column left of
// the rails. Buses and links between core devices run in lanes on the right of
// the core column. Every other device hangs beside the core device it is wired
// to, right of the lanes, and the devices wired through it are stacked under it.
(function () {
  const SD = window.SD;
  const wiring = (SD.wiring ||= {});

  // Geometry in canvas pixels.
  const G = {
    margin: 28,
    charW: 6.1,
    colGap: 30,
    leafGap: 12,
    indent: 16,
    stackGap: 8,
    aboveGap: 24,
    slotH: 26,
    slotPad: 12,
    groupGap: 10,
    captionH: 14,
    coreMinW: 150,
    leafMinW: 88,
    lineH: 13,
    headH: 36,
    railLabel: 18,
    railStep: 36,
    // Room between the last rail and the core column for the load labels.
    railRoom: 124,
    laneGap: 22,
    busHead: 22,
    busTail: 12,
    rowGap: 44,
    partBar: 10,
    partBox: 24,
    partEdge: 20,
    portStep: 14,
    labelRoom: 110,
  };

  const ROW_CORE = "core";
  const ROW_BELOW = "below";
  const ROW_ABOVE = "above";
  const ROW_RAIL = "rail";

  const textW = (value, bold) =>
    Math.ceil((value || "").length * G.charW * (bold ? 1.12 : 1));
  const shortDefinition = (name) => (name || "").replace(/\.device$/, "");

  // First address of an interface, with the count of the others.
  function addressLabel(iface) {
    const addresses = (iface?.attachments || [])
      .map((a) => a.address)
      .filter(Boolean);
    if (!addresses.length) return "";
    return addresses.length > 1
      ? `${addresses[0]} +${addresses.length - 1}`
      : addresses[0];
  }

  function deviceAddresses(device) {
    const addresses = [
      ...new Set(
        device.interfaces.flatMap((i) => i.attachments.map((a) => a.address)),
      ),
    ].filter(Boolean);
    if (addresses.length <= 2) return addresses.join(" ");
    return `${addresses[0]} +${addresses.length - 1}`;
  }

  function layout(model) {
    const { byId, owner } = model;
    const tops = model.devices.filter((d) => owner(d.id) === d.id);
    const ownersOf = (c) => [
      ...new Set(c.endpoints.map((e) => owner(e.device))),
    ];
    const external = model.connections.filter(
      (c) => !c.internal && ownersOf(c).length > 1,
    );
    const internal = model.connections.filter((c) => !external.includes(c));
    const isLink = (c) =>
      c.kind === wiring.KIND_LINK && c.endpoints.length === 2;

    const byOwner = new Map(tops.map((d) => [d.id, []]));
    external.forEach((c) =>
      ownersOf(c).forEach((id) => byOwner.get(id)?.push(c)),
    );

    // -- rows ------------------------------------------------------------

    const hosting = tops.filter(
      (d) => d.role === "ecu" || wiring.deviceEnvironments(model, d).length,
    );
    const coreSet = new Set(
      (hosting.length ? hosting : tops.filter((d) => !wiring.isInfra(d))).map(
        (d) => d.id,
      ),
    );
    const place = new Map();
    tops.forEach((d) => {
      if (coreSet.has(d.id)) place.set(d.id, { row: ROW_CORE, depth: 0 });
    });
    tops.forEach((d) => {
      if (coreSet.has(d.id) || !wiring.isInfra(d)) return;
      const linkedCore = new Set(
        byOwner
          .get(d.id)
          .filter(isLink)
          .flatMap(ownersOf)
          .filter((id) => coreSet.has(id)),
      );
      if (linkedCore.size !== 1) place.set(d.id, { row: ROW_RAIL, depth: 0 });
    });
    const children = new Map();
    const queue = tops.filter((d) => coreSet.has(d.id)).map((d) => d.id);
    while (queue.length) {
      const id = queue.shift();
      byOwner.get(id).forEach((c) => {
        ownersOf(c).forEach((other) => {
          if (other === id || place.has(other)) return;
          place.set(other, {
            row: ROW_BELOW,
            parent: id,
            via: c,
            depth: place.get(id).depth + 1,
          });
          if (!children.has(id)) children.set(id, []);
          children.get(id).push(other);
          queue.push(other);
        });
      });
    }
    tops.forEach((d) => {
      if (!place.has(d.id)) place.set(d.id, { row: ROW_ABOVE, depth: 0 });
    });
    const rowOf = (id) => place.get(id).row;
    const inRow = (row) => tops.filter((d) => rowOf(d.id) === row);
    const kids = (id) => children.get(id) || [];

    // -- leaf boxes ------------------------------------------------------

    const peripheralsOf = (id) =>
      model.peripherals.filter((p) => owner(p.device) === id);
    const boxes = new Map();
    function leafBox(device) {
      const lines = [{ text: device.name, cls: "name" }];
      const sub =
        shortDefinition(device.definition) || device.hardware || device.role;
      if (sub) lines.push({ text: sub, cls: "sub" });
      const addresses = deviceAddresses(device);
      if (addresses) lines.push({ text: addresses, cls: "address" });
      peripheralsOf(device.id).forEach((p) => {
        const units = [...new Set(p.hosts.map((h) => h.compute_unit))].filter(
          Boolean,
        );
        lines.push({
          text: `⇄ ${units.length ? units.join(", ") : p.name}`,
          cls: "peripheral",
        });
      });
      const w = Math.max(
        G.leafMinW,
        ...lines.map((l) => textW(l.text, l.cls === "name") + 18),
      );
      return { device, lines, w, h: 10 + lines.length * G.lineH + 4 };
    }
    tops
      .filter((d) => rowOf(d.id) !== ROW_CORE && rowOf(d.id) !== ROW_RAIL)
      .forEach((d) => boxes.set(d.id, leafBox(d)));

    const subtreeH = (id) =>
      kids(id).reduce(
        (sum, kid) => sum + G.stackGap + subtreeH(kid),
        boxes.get(id).h,
      );

    // -- core boxes: slots of the connections leaving each side -------------

    const slotKey = (c, index) => `${c.id}#${index}`;
    const slotOf = new Map();
    function coreBox(device) {
      const parts = model.parts.get(device.id) || [];
      const partIds = parts.map((p) => p.id);
      // Interface of the device wired to one of its parts.
      const ifaceToPart = new Map();
      internal.forEach((c) => {
        const own = c.endpoints.find(
          (e) => e.device === device.id && e.interface,
        );
        const part = c.endpoints.find((e) => partIds.includes(e.device));
        if (own && part)
          ifaceToPart.set(own.interface, { part: part.device, conn: c.id });
      });
      const left = [];
      const right = [];
      const wired = new Set();
      // Connections whose hung devices have their slot on this device.
      const hanging = new Set();
      byOwner.get(device.id).forEach((c) => {
        c.endpoints.forEach((e, index) => {
          if (owner(e.device) !== device.id) return;
          const ownEnd = e.device === device.id;
          if (ownEnd && e.interface) wired.add(e.interface);
          const through = ownEnd ? ifaceToPart.get(e.interface)?.part : null;
          const part = ownEnd ? through || null : e.device;
          const iface = ownEnd
            ? device.interfaces.find((i) => i.name === e.interface)
            : null;
          const label = ownEnd && !through ? e.interface || "" : "";
          const sub = ownEnd && !through ? addressLabel(iface) : "";
          const slot = {
            conn: c,
            index,
            part,
            label,
            sub,
            w: Math.max(textW(label), textW(sub)),
            h: G.slotH,
          };
          slotOf.set(slotKey(c, index), slot);
          const others = ownersOf(c).filter((id) => id !== device.id);
          if (isLink(c) && rowOf(others[0]) === ROW_RAIL) {
            slot.side = "left";
            left.push(slot);
            return;
          }
          slot.side = "right";
          right.push(slot);
          const hung = hanging.has(c)
            ? []
            : kids(device.id).filter((kid) => place.get(kid).via === c);
          hanging.add(c);
          // The first device hung by the connection sits beside its port, the others in rows under it.
          hung.forEach((kid, i) => {
            const h = subtreeH(kid) + G.leafGap;
            if (i) right.push({ column: kid, part, w: 0, h, side: "right" });
            else {
              slot.child = kid;
              slot.h = Math.max(slot.h, h);
            }
          });
        });
      });
      const groupIndex = (slot) => partIds.indexOf(slot.part);
      right.sort((a, b) => groupIndex(a) - groupIndex(b));

      const groups = parts.map((part) => {
        const uplinks = [...ifaceToPart]
          .filter(([name, to]) => to.part === part.id && !wired.has(name))
          .map(([name, to]) => {
            const iface = device.interfaces.find((i) => i.name === name);
            const sub = addressLabel(iface);
            return {
              conn: to.conn,
              label: name,
              sub,
              w: Math.max(textW(name), textW(sub)),
            };
          });
        const caption = [part.name, shortDefinition(part.definition)]
          .filter(Boolean)
          .join(" · ");
        const slotsH = right
          .filter((s) => s.part === part.id)
          .reduce((sum, s) => sum + s.h, 0);
        const need = G.slotH * Math.max(1, uplinks.length);
        if (slotsH < need) {
          const filler = {
            part: part.id,
            w: 0,
            h: need - slotsH,
            side: "right",
          };
          const last = right
            .map(groupIndex)
            .lastIndexOf(partIds.indexOf(part.id));
          if (last < 0) {
            const after = right.findIndex(
              (s) => groupIndex(s) > partIds.indexOf(part.id),
            );
            right.splice(after < 0 ? right.length : after, 0, filler);
          } else right.splice(last + 1, 0, filler);
        }
        const thickness = wiring.isInfra(part) ? G.partBar : G.partBox;
        return {
          part,
          caption,
          uplinks,
          thickness,
          w: Math.max(
            textW(caption) + G.partEdge,
            Math.max(0, ...uplinks.map((u) => u.w)) +
              10 +
              thickness +
              G.partEdge,
          ),
        };
      });

      let rightH = 0;
      right.forEach((slot, i) => {
        if (i && slot.part !== right[i - 1].part) rightH += G.groupGap;
        // The first slot of a part leaves a line for the part's caption.
        if (slot.part && slot.part !== right[i - 1]?.part) rightH += G.captionH;
        slot.offset = rightH;
        rightH += slot.h;
      });
      let leftH = 0;
      left.forEach((slot) => {
        slot.offset = leftH;
        leftH += slot.h;
      });
      const sub =
        [shortDefinition(device.definition), device.hardware]
          .filter(Boolean)
          .join(" · ") || device.role;
      const sideW = (slots) =>
        slots.length ? Math.max(...slots.map((s) => s.w)) + G.slotPad : 0;
      return {
        device,
        core: true,
        left,
        right,
        groups,
        sub,
        w: Math.max(
          G.coreMinW,
          textW(device.name, true) + 110,
          textW(sub) + 24,
          sideW(left) +
            16 +
            Math.max(
              sideW(right.filter((s) => !s.part)),
              ...groups.map((g) => g.w + G.slotPad),
            ),
        ),
        h: G.headH + 4 + Math.max(leftH, rightH) + 8,
      };
    }
    inRow(ROW_CORE).forEach((d) => boxes.set(d.id, coreBox(d)));

    // -- positions ---------------------------------------------------------

    // A hung device with the devices wired through it stacked under it.
    function placeSubtree(id, x0, y0) {
      const box = boxes.get(id);
      box.x = x0;
      box.y = y0;
      let next = y0 + box.h + G.stackGap;
      kids(id).forEach((kid) => {
        placeSubtree(kid, x0 + G.indent, next);
        next += subtreeH(kid) + G.stackGap;
      });
    }

    // Lanes of the vertical runs: buses, and links joining two placed devices.
    const hangs = (c) =>
      isLink(c) &&
      ownersOf(c).some(
        (id) =>
          place.get(id).via === c && ownersOf(c).includes(place.get(id).parent),
      );
    const toRail = (c) =>
      isLink(c) && ownersOf(c).some((id) => rowOf(id) === ROW_RAIL);
    const laned = external.filter((c) => !toRail(c) && !hangs(c));
    const outerLanes = laned.filter((c) =>
      ownersOf(c).every((id) => rowOf(id) === ROW_ABOVE),
    );
    const innerLanes = laned.filter((c) => !outerLanes.includes(c));
    const laneX = new Map();

    const railDevices = inRow(ROW_RAIL);
    // Each rail starts a label line lower than the rail on its left, whose label passes over it.
    const railTop = (i) => G.margin + 12 + i * G.railLabel;
    const top = railDevices.length ? railTop(railDevices.length) + 4 : G.margin;

    let x = G.margin;
    const above = inRow(ROW_ABOVE);
    if (above.length) {
      let y0 = top;
      above.forEach((d) => {
        const box = boxes.get(d.id);
        box.x = x;
        box.y = y0;
        y0 += box.h + G.aboveGap;
      });
      x += Math.max(...above.map((d) => boxes.get(d.id).w));
      outerLanes.forEach((c) => {
        x += G.laneGap;
        laneX.set(c.id, x);
      });
      if (!railDevices.length) x += G.rowGap;
    }
    const rails = railDevices.map((device, i) => {
      x += G.railStep;
      return { device, x, top: railTop(i), ys: [] };
    });
    const railOf = new Map(rails.map((rail) => [rail.device.id, rail]));
    if (rails.length) x += G.railRoom;

    const core = inRow(ROW_CORE);
    const coreX = x;
    const coreW = Math.max(0, ...core.map((d) => boxes.get(d.id).w));
    x += coreW;
    if (innerLanes.length) {
      x += 6;
      innerLanes.forEach((c) => {
        x += G.laneGap;
        laneX.set(c.id, x);
      });
    }
    // The gap before the hung devices holds the names of the buses.
    const laneName = (c) =>
      [
        c.name,
        c.type === wiring.KIND_NETWORK ? "" : c.type,
        wiring.formatBitrate(c.bitrate),
      ]
        .filter(Boolean)
        .join(" · ");
    const hungX =
      x +
      Math.max(
        G.rowGap,
        ...innerLanes
          .filter((c) => !isLink(c))
          .map((c) => textW(laneName(c)) + 14),
      );

    let y = top;
    core.forEach((d) => {
      const box = boxes.get(d.id);
      box.x = coreX;
      box.y = y;
      box.w = coreW;
      const slotsY = y + G.headH + 4;
      box.left.forEach((slot) => {
        slot.y0 = slotsY + slot.offset;
        slot.cy = slot.y0 + slot.h / 2;
      });
      box.right.forEach((slot) => {
        slot.y0 = slotsY + slot.offset;
        slot.cy = slot.y0 + slot.h / 2;
        const hung = slot.child || slot.column;
        if (!hung) return;
        const y0 = slot.y0 + G.leafGap / 2;
        placeSubtree(hung, hungX, y0);
        slot.cy = y0 + boxes.get(hung).h / 2;
      });
      y += box.h + G.colGap;
    });

    // -- box contents --------------------------------------------------------

    const texts = [];
    const partBoxes = [];
    const innerStubs = [];
    const badgeAnchors = new Map();
    const say = (text, x0, y0, cls, anchor = "start", owner0 = null) =>
      texts.push({ text, x: x0, y: y0, cls, anchor, device: owner0 });

    boxes.forEach((box, id) => {
      if (!box.core) {
        const cx = box.x + box.w / 2;
        box.lines.forEach((line, i) =>
          say(line.text, cx, box.y + 19 + i * G.lineH, line.cls, "middle", id),
        );
        badgeAnchors.set(
          id,
          rowOf(id) === ROW_ABOVE
            ? { x: cx, y: box.y + box.h + 12, anchor: "middle" }
            : { x: box.x + box.w + 6, y: box.y + 12, anchor: "start" },
        );
        return;
      }
      const rightX = box.x + box.w;
      say(box.device.name, box.x + 10, box.y + 18, "name core", "start", id);
      say(box.sub, box.x + 10, box.y + 32, "sub", "start", id);
      badgeAnchors.set(id, { x: rightX - 10, y: box.y + 18, anchor: "end" });
      const partRect = new Map();
      box.groups.forEach((group) => {
        const slots = box.right.filter((s) => s.part === group.part.id);
        const last = slots[slots.length - 1];
        const y0 = slots[0].y0 + 2;
        const rect = {
          id: group.part.id,
          parent: id,
          device: group.part,
          x: rightX - G.partEdge - group.thickness,
          y: y0,
          w: group.thickness,
          h: last.y0 + last.h - 2 - y0,
          bar: group.thickness === G.partBar,
        };
        partRect.set(group.part.id, rect);
        partBoxes.push(rect);
        say(
          group.caption,
          rect.x + rect.w,
          y0 - 5,
          "sub",
          "end",
          group.part.id,
        );
        group.uplinks.forEach((uplink, i) => {
          const cy = y0 + (rect.h * (i + 0.5)) / group.uplinks.length;
          say(uplink.label, rect.x - 10, cy - 2, "port", "end", id);
          say(uplink.sub, rect.x - 10, cy + 9, "address", "end", id);
          innerStubs.push({
            y: cy,
            x1: rect.x - 6,
            x2: rect.x,
            device: id,
            connection: uplink.conn,
          });
        });
      });
      box.left.forEach((slot) => {
        const rect = slot.part ? partRect.get(slot.part) : null;
        slot.fromX = rect ? rect.x : box.x;
        say(slot.label, box.x + 6, slot.cy - 2, "port", "start", id);
        say(slot.sub, box.x + 6, slot.cy + 9, "address", "start", id);
      });
      box.right.forEach((slot) => {
        const rect = slot.part ? partRect.get(slot.part) : null;
        slot.fromX = rect ? rect.x + rect.w : rightX;
        if (!slot.conn) return;
        say(slot.label, rightX - 6, slot.cy - 2, "port", "end", id);
        say(slot.sub, rightX - 6, slot.cy + 9, "address", "end", id);
      });
    });

    // -- wires ---------------------------------------------------------------

    // Ports of a leaf box: the connection it hangs by at its centre, the others beside it.
    const leafPorts = new Map();
    function leafPort(id, c) {
      const box = boxes.get(id);
      const row = rowOf(id);
      if (!leafPorts.has(id)) {
        const via = place.get(id).via;
        const own = byOwner
          .get(id)
          .filter(
            (other) => !kids(id).some((kid) => place.get(kid).via === other),
          );
        leafPorts.set(
          id,
          [...own].sort((a, b) => (b === via) - (a === via)),
        );
      }
      const order = leafPorts.get(id);
      const index = Math.max(0, order.indexOf(c));
      if (row === ROW_ABOVE) {
        return {
          x: box.x + box.w,
          y: box.y + (box.h * (index + 1)) / (order.length + 1),
          dir: "left",
        };
      }
      const step = Math.ceil(index / 2) * G.portStep * (index % 2 ? -1 : 1);
      return { x: box.x, y: box.y + box.h / 2 + step, dir: "right" };
    }

    function anchor(c, index) {
      const endpoint = c.endpoints[index];
      const id = owner(endpoint.device);
      const row = rowOf(id);
      if (row === ROW_RAIL)
        return { rail: railOf.get(id), device: endpoint.device, owner: id };
      if (row === ROW_CORE) {
        const slot = slotOf.get(slotKey(c, index));
        return {
          x: slot.fromX,
          y: slot.cy,
          dir: slot.side === "left" ? "right" : "left",
          device: endpoint.device,
          owner: id,
        };
      }
      return { ...leafPort(id, c), device: endpoint.device, owner: id };
    }

    const wires = [];
    let connectors = 0;
    // Lowest run so far; the connectors joining two rails run under it.
    let bottomEdge = Math.max(
      top,
      ...[...boxes.values()].map((box) => box.y + box.h),
    );
    // Heights of the rails' runs to the lanes, each crossing the core column.
    const railRuns = [];
    const railToRail = (c) =>
      toRail(c) && ownersOf(c).every((id) => rowOf(id) === ROW_RAIL);
    [
      ...external.filter((c) => !railToRail(c)),
      ...external.filter(railToRail),
    ].forEach((c) => {
      const wire = {
        id: c.id,
        connection: c,
        segments: [],
        ends: [],
        label: null,
      };
      const line = (x1, y1, x2, y2, run = false) => {
        if (x1 !== x2 || y1 !== y2) wire.segments.push({ x1, y1, x2, y2, run });
      };
      const end = (a, x0 = a.x, y0 = a.y, dir = a.dir) =>
        wire.ends.push({ device: a.device, owner: a.owner, x: x0, y: y0, dir });
      const anchors = c.endpoints.map((_, index) => anchor(c, index));
      const capacity = wiring.formatBitrate(c.bitrate);

      if (toRail(c)) {
        const [first, second] = anchors;
        if (first.rail && second.rail) {
          const cy = bottomEdge + 24 + connectors++ * G.portStep;
          line(first.rail.x, cy, second.rail.x, cy);
          [first, second].forEach((a) => {
            a.rail.ys.push(cy);
            const other = a === first ? second : first;
            end(a, a.rail.x, cy, other.rail.x > a.rail.x ? "left" : "right");
          });
          wire.label = {
            x: (first.rail.x + second.rail.x) / 2,
            y: cy - 4,
            text: capacity,
            anchor: "middle",
          };
        } else {
          const railEnd = first.rail ? first : second;
          const other = first.rail ? second : first;
          const railX = railEnd.rail.x;
          const after = other.x > railX;
          railEnd.rail.ys.push(other.y);
          line(other.x, other.y, railX, other.y);
          end(other);
          end(railEnd, railX, other.y, after ? "left" : "right");
          wire.label = {
            x: railX + (after ? 6 : -6),
            y: other.y - 4,
            text: capacity,
            anchor: after ? "start" : "end",
          };
        }
      } else if (hangs(c)) {
        const childIndex = anchors.findIndex(
          (a) => place.get(a.owner).via === c,
        );
        const child = anchors[childIndex];
        const parent = anchors[1 - childIndex];
        if (rowOf(parent.owner) === ROW_CORE) {
          line(parent.x, parent.y, child.x, child.y);
          end(parent);
          end(child);
          wire.label = {
            x: child.x - 5,
            y: child.y - 4,
            text: capacity,
            anchor: "end",
          };
        } else {
          const above = boxes.get(parent.owner);
          const box = boxes.get(child.owner);
          const trunk = above.x + G.indent / 2;
          const mid = box.y + box.h / 2;
          line(trunk, above.y + above.h, trunk, mid);
          line(trunk, mid, box.x, mid);
          end(parent, trunk, above.y + above.h, "up");
          end(child, box.x, mid, "right");
          wire.label = { x: box.x + box.w + 4, y: mid + 3, text: capacity };
        }
      } else {
        const laneAt = laneX.get(c.id);
        const ys = [];
        anchors.forEach((a) => {
          if (a.rail) return;
          ys.push(a.y);
          line(a.x, a.y, laneAt, a.y);
          end(a);
        });
        if (ys.length) {
          const bus = !isLink(c);
          let y1 = Math.min(...ys);
          let y2 = Math.max(...ys);
          if (y1 === y2) {
            y1 -= 24;
            y2 += 24;
          }
          // A bus runs past its first and last ends, its name on the head above the first end.
          if (bus) {
            y1 = Math.min(y1, Math.min(...ys) - G.busHead);
            y2 = Math.max(y2, Math.max(...ys) + G.busTail);
          }
          // A rail on the lane joins it by a run of its own past the other
          // ends, under the core device it would pass through and a step
          // apart from the other rails' runs.
          anchors.forEach((a) => {
            if (!a.rail) return;
            y2 += G.portStep;
            for (;;) {
              const over = core
                .map((d) => boxes.get(d.id))
                .find((box) => box.y <= y2 && y2 <= box.y + box.h);
              if (over) y2 = over.y + over.h + G.colGap / 2;
              else if (railRuns.some((y) => Math.abs(y - y2) < G.portStep))
                y2 += G.portStep;
              else break;
            }
            railRuns.push(y2);
            a.rail.ys.push(y2);
            bottomEdge = Math.max(bottomEdge, y2);
            line(a.rail.x, y2, laneAt, y2);
            end(a, a.rail.x, y2, laneAt > a.rail.x ? "left" : "right");
          });
          line(laneAt, y1, laneAt, y2, true);
          wire.run = { x: laneAt, y1, y2 };
          wire.label = bus
            ? { x: laneAt - 3, y: y1 - 7, text: laneName(c), name: true }
            : { x: laneAt + 4, y: (y1 + y2) / 2 + 3, text: capacity };
        }
      }
      wires.push(wire);
    });

    const railBars = rails.map((rail) => {
      const y2 = rail.ys.length ? Math.max(...rail.ys) + 16 : rail.top + 120;
      const label = [
        rail.device.name,
        shortDefinition(rail.device.definition) || rail.device.hardware,
      ]
        .filter(Boolean)
        .join(" · ");
      badgeAnchors.set(rail.device.id, {
        x: rail.x,
        y: y2 + 14,
        anchor: "middle",
      });
      return {
        id: rail.device.id,
        device: rail.device,
        x: rail.x,
        y1: rail.top,
        y2,
        label,
      };
    });

    // Points where a horizontal run passes over the vertical run of another wire or a rail.
    const verticals = [
      ...railBars.map((bar) => ({
        id: bar.id,
        x: bar.x,
        y1: bar.y1,
        y2: bar.y2,
      })),
      ...wires.flatMap((wire) =>
        wire.segments
          .filter((s) => s.x1 === s.x2)
          .map((s) => ({
            id: wire.id,
            x: s.x1,
            y1: Math.min(s.y1, s.y2),
            y2: Math.max(s.y1, s.y2),
          })),
      ),
    ];
    const crossings = [];
    wires.forEach((wire) => {
      const touched = new Set(wire.ends.map((e) => e.owner));
      wire.segments
        .filter((s) => s.y1 === s.y2)
        .forEach((s) => {
          const from = Math.min(s.x1, s.x2);
          const to = Math.max(s.x1, s.x2);
          verticals.forEach((v) => {
            if (v.id === wire.id || touched.has(v.id)) return;
            if (v.x > from && v.x < to && s.y1 > v.y1 && s.y1 < v.y2)
              crossings.push({ x: v.x, y: s.y1 });
          });
        });
    });

    const deviceBoxes = [...boxes.entries()].map(([id, box]) => ({
      id,
      device: box.device,
      row: rowOf(id),
      x: box.x,
      y: box.y,
      w: box.w,
      h: box.h,
    }));
    const width =
      Math.max(
        coreX + coreW,
        x,
        ...deviceBoxes.map((box) => box.x + box.w + G.labelRoom),
        ...railBars.map((bar) => bar.x + textW(bar.label, true)),
      ) + G.margin;
    const height =
      Math.max(
        bottomEdge + (connectors ? 24 + connectors * G.portStep : 0),
        ...railBars.map((bar) => bar.y2 + 14),
      ) + G.margin;
    return {
      width,
      height,
      devices: deviceBoxes,
      parts: partBoxes,
      rails: railBars,
      texts: texts.filter((t) => t.text),
      innerStubs,
      wires,
      crossings,
      badgeAnchors,
    };
  }

  wiring.layout = layout;
  wiring.layoutGeometry = G;
})();
