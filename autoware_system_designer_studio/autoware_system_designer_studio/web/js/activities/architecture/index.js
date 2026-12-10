// E/E activity: the wiring of an E/E architecture the system is declared for.
// Its rail items are two diagrams: the wiring, the connections with on
// request those of a network or of a time sync domain lit, and the flows, the
// compute units with the flows of the mode over the ports, switches and buses
// they take. The side panel picks the architecture and what the wiring
// lights, and lists the environments with their compute units. The mode's
// system measurement rates the topic flows by the load of their topics. The
// inspector shows the selected device, connection, network, flow, unit, port,
// stretch of the flows' way, peripheral or gateway node. The focused
// peripheral is shared with the Explore activity, whose gateway nodes open
// here and whose node graph a gateway node opens.
(function () {
  const SD = window.SD;
  const { element, field, section, boundSelect, segmented, list } = SD.widgets;
  const wiring = SD.wiring;

  // Diagrams of the activity, its rail items.
  const DIAGRAMS = [
    {
      value: "wiring",
      label: "Wiring",
      title: "E/E wiring",
      icon: "M3.5 2v16M3.5 4.5H9M3.5 10H9M3.5 15.5H9M9 2.75h8v3.5H9zM9 8.25h8v3.5H9zM9 13.75h8v3.5H9z",
    },
    {
      value: "flows",
      label: "Flows",
      title: "E/E flows",
      icon: "M1.5 2.5H3v5H1.5zM1.5 13H3v4H1.5zM17 5.25h1.5v9.5H17zM4 2.5C10 2.5 10 5.25 16 5.25v5C10 10.25 10 7.5 4 7.5zM4 13C10 13 10 10.75 16 10.75v4C10 14.75 10 17 4 17z",
    },
  ];
  // Scales of the line width of the flows diagram.
  const SCALES = [
    ["", "Linear"],
    ["log", "Log"],
  ];
  // What the wiring diagram lights.
  const HIGHLIGHTS = [
    ["", "None"],
    ["networks", "Networks"],
    ["sync", "Time sync"],
  ];
  // View a selection of each type is drawn in alone.
  const HOME_VIEW = {
    unit: "flows",
    segment: "flows",
    port: "flows",
    gateway: "flows",
    network: "networks",
    flow: "flows",
  };
  const ZOOM_STEP = 1.25;

  function row(label, value) {
    const line = element("div", "info-row");
    line.append(
      element("span", "info-label", label),
      element("span", "info-value", value),
    );
    return line;
  }

  function card(title, ...children) {
    const box = element("div", "info-card");
    box.appendChild(element("div", "info-title", title));
    box.append(...children.filter(Boolean));
    return box;
  }

  // Marks a card with the colour of a tone of the lit flows.
  function toned(box, tone) {
    box.firstChild.prepend(element("span", `ee-tone tone-${tone}`));
    return box;
  }

  // What the colours of the lit flows of a selection stand for, the tones it lights alone.
  function toneCard(topology, selection) {
    const names = topology && wiring.toneNames(topology, selection);
    if (!names) return null;
    const lit = new Set(
      [...wiring.flowTones(topology, selection).values()].flat(),
    );
    const rows = ["out", "in"]
      .filter((tone) => lit.has(tone))
      .map((tone) => {
        const line = element("div", "info-row");
        line.append(
          element("span", `ee-tone tone-${tone}`),
          element("span", "info-value", names[tone]),
        );
        return line;
      });
    return rows.length ? card("Lit flows", ...rows) : null;
  }

  const endpointLabel = (e) =>
    e.interface ? `${e.device}.${e.interface}` : e.device;
  const capacityLabel = (bitrate) => {
    const short = wiring.formatBitrate(bitrate);
    return short ? `${short}bit/s` : "not given";
  };
  const percent = (value) =>
    typeof value === "number" ? `${Math.round(value * 100)} %` : "–";
  const endLabel = (end) =>
    end.kind === "peripheral" ? `${end.name} (peripheral)` : end.name;

  // Rate of a flow with the count of its topics whose rate is unknown.
  function flowRate(flow) {
    const known = flow.bitrate ? capacityLabel(flow.bitrate) : "";
    const peak = flow.peak ? `peak up to ${capacityLabel(flow.peak)}` : "";
    const unrated = flow.unrated ? `${flow.unrated} without a rate` : "";
    return [known, peak, unrated].filter(Boolean).join(" · ") || "–";
  }

  const topicRate = (topic) => {
    if (topic.bitrate)
      return (
        `${wiring.formatBitrate(topic.bitrate)}bit/s` +
        (topic.peak ? ` · peak ${wiring.formatBitrate(topic.peak)}bit/s` : "")
      );
    return topic.measured ? "0 bit/s" : "not measured";
  };

  // What the measurement rated of a mode's analysis, for the side panel.
  // Loads count message bytes alone.
  const UNDERESTIMATE =
    " Protocol overhead is not measured, so the loads are underestimated.";

  function measurementNote(rated) {
    if (!rated) return "";
    const { topics, rated: measured } = rated.measured;
    if (!topics) return "The mode has no topics between units.";
    if (!measured)
      return "The measurement holds no message sizes of the topics between units.";
    const unrouted = rated.flows.some(
      (flow) =>
        flow.kind === "topics" &&
        flow.bitrate &&
        flow.routes.some((route) => route.length) &&
        !flow.hops.length,
    );
    return (
      `${measured} of ${topics} topics between units measured: ` +
      "message bytes per second over the measurement's window." +
      UNDERESTIMATE +
      (unrouted
        ? " The export gives no hops of the flows; a rebuild adds them to the connection loads."
        : "")
    );
  }

  function flowCard(model, flow) {
    const rows = [
      row("Rate", flowRate(flow)),
      flow.nodes.length && row("Gateway", flow.nodes.join(", ")),
      flow.kind === "topics" &&
        row("Way", flow.local ? "inside one device" : "over the wiring"),
      ...flow.routes.map((route, index) =>
        row(
          index ? "" : "Via",
          route.map((id) => connectionName(model, id)).join(" → ") || "–",
        ),
      ),
    ];
    const box = card(
      `${endLabel(flow.source)} → ${endLabel(flow.target)}`,
      ...rows,
    );
    flow.topics.forEach((topic) => {
      const group = element("div", "info-group");
      group.appendChild(element("div", "info-subtitle", topic.topic));
      if (topic.msgType) group.appendChild(row("Type", topic.msgType));
      group.appendChild(
        row(
          "Rate",
          [
            topic.frequency ? `${topic.frequency} Hz` : "no rate",
            topicRate(topic),
          ]
            .filter(Boolean)
            .join(" · "),
        ),
      );
      box.appendChild(group);
    });
    return box;
  }

  // Button that lights a flow on the flows diagram.
  function flowLink(flow, showFlow, label) {
    const button = element(
      "button",
      "link-button",
      label || `${endLabel(flow.source)} → ${endLabel(flow.target)}`,
    );
    button.type = "button";
    button.title = "Light the flow on the flows diagram";
    button.addEventListener("click", () => showFlow(flow));
    return button;
  }

  function networkCards(model, name) {
    const network = model.networks.find((n) => n.name === name);
    if (!network) return [];
    const members = wiring.networkMembers(model, name);
    const carriers = model.connections.filter((c) =>
      wiring.connectionNetworks(model, c).includes(name),
    );
    return [
      card(
        name,
        row("Subnet", network.subnet || "–"),
        network.vlan !== null && row("VLAN", String(network.vlan)),
        network.gateway && row("Gateway", network.gateway),
        network.carries.length && row("Carries", network.carries.join(", ")),
        network.description && row("About", network.description),
      ),
      card(
        "Attached",
        ...(members.length
          ? members.map((m) =>
              row(
                m.device,
                [m.interface, m.address].filter(Boolean).join(" · "),
              ),
            )
          : [element("p", "panel-empty", "None.")]),
      ),
      !model.logical &&
        card(
          "Connections",
          ...(carriers.length
            ? carriers.map((c) =>
                row(
                  c.kind,
                  c.name || c.endpoints.map(endpointLabel).join(" — "),
                ),
              )
            : [element("p", "panel-empty", "None.")]),
        ),
    ].filter(Boolean);
  }

  function connectionName(model, id) {
    const connection = model.connections.find((c) => c.id === id);
    return connection?.name || id;
  }

  function unitCards(model, mode, unit, showFlow) {
    const environment = [...model.environments.values()].find((e) =>
      (e.compute_units || []).includes(unit),
    );
    const flows = wiring.unitFlows(model.analysis.get(mode)?.flows || [], unit);
    const listed = (title, items, end) =>
      card(
        title,
        ...(items.length
          ? items.map((flow) => {
              const group = element("div", "info-group");
              group.append(
                flowLink(flow, showFlow, endLabel(flow[end])),
                row("Rate", flowRate(flow)),
              );
              return group;
            })
          : [element("p", "panel-empty", "None.")]),
      );
    return [
      card(
        unit,
        environment && row("Environment", environment.id),
        environment && row("Device", environment.device),
        environment?.provides?.length &&
          row("Provides", environment.provides.join(", ")),
      ),
      toned(listed("In", flows.inputs, "source"), "in"),
      toned(listed("Out", flows.outputs, "target"), "out"),
    ];
  }

  // A port of a device: its interface, and the flows into and out of the device by it.
  function portCards(model, mode, topology, id, showFlow) {
    const node = topology?.nodes.get(id);
    if (!node) return [];
    const port = model.byId
      .get(node.holder)
      ?.interfaces.find((i) => i.name === node.name);
    const tones = wiring.flowTones(topology, { type: "port", id });
    const listed = (title, tone) => {
      const flows = (model.analysis.get(mode)?.flows || []).filter(
        (flow) => tones.get(wiring.flowKey(flow))?.find(Boolean) === tone,
      );
      return (
        flows.length &&
        toned(
          card(
            title,
            ...flows.map((flow) => {
              const group = element("div", "info-group");
              group.append(
                flowLink(flow, showFlow),
                row("Rate", flowRate(flow)),
              );
              return group;
            }),
          ),
          tone,
        )
      );
    };
    return [
      card(
        node.virtual ? node.device : `${node.holder}.${node.name}`,
        row("Device", node.holder),
        port && row("Type", port.type),
        port && row("Capacity", capacityLabel(port.bitrate)),
        port?.mtu && row("MTU", String(port.mtu)),
        ...(port?.attachments || []).map((a) =>
          row(a.network, a.address || "no address"),
        ),
      ),
      listed(`Into ${node.device}`, "in"),
      listed(`Out of ${node.device}`, "out"),
    ].filter(Boolean);
  }

  // A stretch of the flows' way: what it is, and per direction its rate with
  // the flows on it, each with the share of the rate it takes.
  function segmentCards(model, topology, id, showFlow) {
    const segment = topology?.segments.get(id);
    if (!segment) return [];
    const connection = model.connections.find(
      (c) => c.id === segment.connection,
    );
    const name = (anchor) => wiring.anchorName(topology, anchor);
    const what = {
      link: "link",
      tap: "tap of a bus",
      inside: "inside a device",
      through: "through a switch",
      local: "inside one device",
      direct: "no route on the wiring",
    }[segment.kind];
    const networks = connection
      ? wiring.connectionNetworks(model, connection)
      : [];
    const cards = [
      card(
        connection?.name || `${name(segment.a)} — ${name(segment.b)}`,
        row("Way", what),
        connection && row("Type", connection.type),
        connection && row("Capacity", capacityLabel(connection.bitrate)),
        connection?.mtu && row("MTU", String(connection.mtu)),
        networks.length && row("Networks", networks.join(", ")),
      ),
    ];
    [
      ["ab", segment.a, segment.b],
      ["ba", segment.b, segment.a],
    ].forEach(([lane, from, to]) => {
      const { rate, unrated, flows, carried } = segment.lanes[lane];
      if (!flows.length) return;
      const tone = wiring.laneTones(topology, segment)[lane];
      // A tap is loaded by every sender of its bus.
      const load = wiring.laneLoad(topology, segment, lane);
      const box = toned(
        card(
          `${name(from)} → ${name(to)}`,
          row(
            "Rate",
            wiring.rateLabel({ rate, unrated }) + (rate ? "bit/s" : ""),
          ),
          connection?.bitrate &&
            load !== null &&
            row(
              segment.kind === "tap" ? "Bus utilization" : "Utilization",
              percent(load / connection.bitrate),
            ),
        ),
        tone,
      );
      // Sources a flow carries on the line with their rates, and their known sum.
      const sent = (flow) => carried.get(wiring.flowKey(flow));
      const sentRate = (flow) => {
        const known = [...sent(flow).values()].filter((v) => v !== null);
        return known.length ? known.reduce((sum, v) => sum + v, 0) : null;
      };
      // Flows of one source carry the same data, sent once.
      const sharing = (flow) =>
        flows.some(
          (other) =>
            other !== flow &&
            [...sent(other).keys()].some((source) => sent(flow).has(source)),
        );
      [...flows]
        .sort((a, b) => (sentRate(b) ?? -1) - (sentRate(a) ?? -1))
        .forEach((flow) => {
          const share =
            rate && sentRate(flow) !== null ? sentRate(flow) / rate : null;
          const group = element("div", "info-group");
          const bar = element("div", "ee-share-bar");
          const fill = element("div", `ee-share-fill tone-${tone}`);
          fill.style.width = `${Math.round((share || 0) * 100)}%`;
          bar.appendChild(fill);
          group.append(
            flowLink(flow, showFlow),
            row(
              "Rate",
              [
                flowRate(flow),
                share !== null && percent(share),
                sharing(flow) && "same data, sent once",
              ]
                .filter(Boolean)
                .join(" · "),
            ),
            bar,
          );
          box.appendChild(group);
        });
      cards.push(box);
    });
    return cards;
  }

  function deviceCards(model, device) {
    const cards = [];
    const identity = card(
      device.id,
      row("Role", device.role),
      device.definition && row("Device", device.definition),
      device.hardware && row("Hardware", device.hardware),
      device.compute?.processor &&
        row(
          "Processor",
          [
            device.compute.processor,
            device.compute.cores && `${device.compute.cores} cores`,
          ]
            .filter(Boolean)
            .join(" · "),
        ),
      device.compute?.memory && row("Memory", device.compute.memory),
      device.compute?.gpu &&
        row(
          "GPU",
          [device.compute.gpu, device.compute.gpuMemory]
            .filter(Boolean)
            .join(" · "),
        ),
      device.parent && row("Part of", device.parent),
      device.description && row("About", device.description),
    );
    cards.push(identity);

    if (device.interfaces.length) {
      const interfaces = card("Interfaces");
      device.interfaces.forEach((iface) => {
        const group = element("div", "info-group");
        group.appendChild(
          element(
            "div",
            "info-subtitle",
            [
              iface.name,
              iface.type,
              wiring.formatBitrate(iface.bitrate),
              iface.mtu && `MTU ${iface.mtu}`,
            ]
              .filter(Boolean)
              .join(" · "),
          ),
        );
        if (iface.priority !== null)
          group.appendChild(row("Topics", `priority ${iface.priority}`));
        iface.attachments.forEach((a) =>
          group.appendChild(row(a.network || "address", a.address || "–")),
        );
        model.connections
          .filter((c) =>
            c.endpoints.some(
              (e) => e.device === device.id && e.interface === iface.name,
            ),
          )
          .forEach((c) =>
            group.appendChild(
              row(
                c.kind,
                c.name ||
                  c.endpoints
                    .filter((e) => e.device !== device.id)
                    .map(endpointLabel)
                    .join(", "),
              ),
            ),
          );
        interfaces.appendChild(group);
      });
      cards.push(interfaces);
    }

    const environments = wiring.deviceEnvironments(model, device);
    if (environments.length) {
      const hosted = card("Environments");
      environments.forEach((id) => {
        const environment = model.environments.get(id) || {};
        const group = element("div", "info-group");
        group.appendChild(
          element(
            "div",
            "info-subtitle",
            id === model.mainEnvironment ? `${id} (main)` : id,
          ),
        );
        if (environment.os) group.appendChild(row("OS", environment.os));
        group.append(
          row("Units", (environment.compute_units || []).join(", ") || "none"),
          row("Provides", (environment.provides || []).join(", ") || "–"),
          row(
            "Daemon",
            [environment.address, environment.daemon_port]
              .filter((v) => v !== null && v !== undefined)
              .join(":") || "–",
          ),
        );
        hosted.appendChild(group);
      });
      cards.push(hosted);
    }

    const bound = model.peripherals.filter((p) => p.device === device.id);
    if (bound.length) {
      const peripherals = card("Peripherals");
      bound.forEach((p) => {
        const group = element("div", "info-group");
        group.appendChild(element("div", "info-subtitle", p.name));
        if (p.interface) group.appendChild(row("Interface", p.interface));
        p.nodes.forEach((g) => group.appendChild(row("Gateway", g.node)));
        if (!p.nodes.length && p.component)
          group.appendChild(row("Component", p.component));
        p.parameters.forEach((parameter) =>
          group.appendChild(
            row(
              parameter.name,
              `${parameter.resolved ?? "–"} (${parameter.value})`,
            ),
          ),
        );
        p.hosts.forEach((host) =>
          group.appendChild(
            row(
              host.compute_unit || "host",
              [
                host.device && endpointLabel(host),
                host.address,
                host.path ? "" : "no path",
              ]
                .filter(Boolean)
                .join(" · "),
            ),
          ),
        );
        peripherals.appendChild(group);
      });
      cards.push(peripherals);
    }

    const roles = [];
    model.timeSync.forEach((domain) => {
      if (domain.grandmaster?.device === device.id)
        roles.push(
          row(
            domain.name,
            `grandmaster · ${domain.grandmaster.interface || ""}`,
          ),
        );
      domain.members
        .filter((m) => m.device === device.id)
        .forEach((m) =>
          roles.push(
            row(
              domain.name,
              `slave · ${m.interface || ""}${m.path ? "" : " · no path"}`,
            ),
          ),
        );
    });
    if (roles.length) cards.push(card("Time sync", ...roles));
    return cards;
  }

  // A peripheral: its device, its gateway nodes, each opening the node graph,
  // the values they take and the interfaces their units reach it by.
  function peripheralCards(model, mode, name, openNode) {
    const peripheral = model.peripherals.find((p) => p.name === name);
    if (!peripheral) return [];
    const analysis = model.analysis.get(mode);
    const connected = !analysis?.disconnected.includes(name);
    const gateways = card("Gateway nodes");
    if (!peripheral.nodes.length)
      gateways.appendChild(
        row("Component", peripheral.component || "none named"),
      );
    peripheral.nodes.forEach((gateway) => {
      const button = element("button", "link-button", gateway.node);
      button.type = "button";
      button.title = "Show the node in the node graph";
      button.addEventListener("click", () => openNode(gateway.node));
      const group = element("div", "info-group");
      group.append(
        button,
        row("Unit", gateway.computeUnits.join(", ") || "none"),
      );
      gateways.appendChild(group);
    });
    const cards = [
      card(
        name,
        row(
          "Device",
          peripheral.interface
            ? `${peripheral.device}.${peripheral.interface}`
            : peripheral.device,
        ),
        analysis &&
          row(
            `In ${mode}`,
            connected ? "connected" : "not connected: no gateway node",
          ),
        peripheral.description && row("About", peripheral.description),
      ),
      gateways,
    ];
    if (peripheral.parameters.length)
      cards.push(
        card(
          "Parameters",
          ...peripheral.parameters.map((p) =>
            row(p.name, `${p.resolved ?? "–"} (${p.value})`),
          ),
        ),
      );
    if (peripheral.hosts.length)
      cards.push(
        card(
          "Reached by",
          ...peripheral.hosts.map((host) =>
            row(
              host.compute_unit || "host",
              [
                host.device && endpointLabel(host),
                host.address,
                host.path ? "" : "no path",
              ]
                .filter(Boolean)
                .join(" · "),
            ),
          ),
        ),
      );
    return cards;
  }

  function connectionCards(model, mode, connection, showFlow) {
    const domains = model.timeSync
      .filter((d) =>
        d.members.some((m) => (m.path || []).includes(connection.id)),
      )
      .map((d) => d.name);
    const analysis = model.analysis.get(mode);
    const load = analysis?.loads.get(connection.id);
    const carried = (load?.flows || [])
      .map((id) => analysis.flows.find((f) => f.id === id))
      .filter(Boolean);
    const networks = wiring.connectionNetworks(model, connection);
    return [
      card(
        connection.name || connection.id,
        row("Kind", connection.kind),
        row("Type", connection.type),
        row("Capacity", capacityLabel(connection.bitrate)),
        connection.mtu && row("MTU", String(connection.mtu)),
        connection.internal && row("Inside", connection.internal),
        networks.length && row("Networks", networks.join(", ")),
        domains.length && row("Time sync", domains.join(", ")),
      ),
      card(
        "Endpoints",
        ...connection.endpoints.map((e) =>
          row(e.device, e.interface || "any port"),
        ),
      ),
      load &&
        card(
          `Load in ${mode}`,
          row(
            connection.kind === wiring.KIND_BUS
              ? "All senders"
              : "Busiest direction",
            capacityLabel(load.load),
          ),
          row("Utilization", percent(load.utilization)),
          ...carried.map((flow) => {
            const group = element("div", "info-group");
            group.append(flowLink(flow, showFlow), row("Rate", flowRate(flow)));
            return group;
          }),
        ),
    ].filter(Boolean);
  }

  SD.workbench.registerActivity({
    id: "architecture",
    title: "E/E",
    group: "Experimental",
    order: 50,
    daemon: false,
    inspector: true,
    icon: "M3 3h5v4H3zM12 3h5v4h-5zM7.5 13h5v4h-5zM5.5 7v3h9V7M10 10v3",
    views: () => ({ key: "ee", fallback: "wiring", items: DIAGRAMS }),
    status: (store) =>
      store.get("architecture") ? [store.get("architecture")] : [],
    mount({ side, main, inspector }, { config, store }) {
      const records = config.eeArchitectures || [];
      const names = records.map((record) => record.name);
      // Architecture of a deploy, when the deploy names one of the exported.
      const deployArchitecture = (deploy) => {
        const name = (config.deployArchitectures || {})[deploy];
        return names.includes(name) ? name : "";
      };
      store.define(
        "architecture",
        deployArchitecture(store.get("deploy")) || names[0] || "",
        (v) => names.includes(v),
      );
      store.define("highlight", "", (v) => HIGHLIGHTS.some(([id]) => id === v));
      store.define("scale", "", (v) => SCALES.some(([id]) => id === v));
      // View drawn: the flows, or the wiring plain or with its highlight.
      const viewOf = () =>
        store.get("ee") === "flows"
          ? "flows"
          : store.get("highlight") || "connections";
      store.define("domain", "");
      store.define("peripheral", "");
      store.define("network", "");
      store.define("flow", "");
      store.syncUrl();

      const frame = SD.widgets.mainView({
        empty: names.length
          ? ""
          : "No E/E architecture is declared for this system.",
      });
      main.appendChild(frame.element);
      const empty = element(
        "p",
        "panel-empty",
        "Select an element of the diagram.",
      );
      const details = element("div", "info-panel");
      details.hidden = true;
      inspector.append(empty, details);

      // The architecture as exported, and with the mode's analysis rated by the measurement.
      let base = null;
      let model = null;
      let selected = null;
      // Per mode, the bit rate and peak of each output by the mode's system measurement.
      const measurements = new Map();
      const measureSeq = new Map();
      const diagram = wiring.diagram(frame.body, { onSelect: select });
      const flowsDiagram = wiring.unitDiagram(frame.body, { onSelect: select });
      const shown = () => (viewOf() === "flows" ? flowsDiagram : diagram);
      [
        ["−", "Zoom out", () => shown().zoomBy(1 / ZOOM_STEP)],
        ["+", "Zoom in", () => shown().zoomBy(ZOOM_STEP)],
        ["Fit", "Fit the width", () => shown().fit()],
      ].forEach(([label, title, run]) => {
        const button = element("button", "panel-button", label);
        button.type = "button";
        button.title = title;
        button.addEventListener("click", run);
        frame.trailing.appendChild(button);
      });

      // Shows a gateway node in the Explore node graph.
      async function openNode(path) {
        const data = await SD.NamespaceTree.loadStructure(
          config.dataBase,
          store.get("mode"),
        );
        const entity = SD.NamespaceTree.entities(data || {}).find(
          (e) => e.entity_type === "node" && e.path === path,
        );
        if (!entity) return;
        store.navigate({
          diagram: "node_diagram",
          entity: SD.NamespaceTree.entityKey(entity),
          activity: "explore",
        });
      }

      // Lights a flow on the flows diagram.
      function showFlow(flow) {
        const key = wiring.flowKey(flow);
        selected = { type: "flow", id: key };
        store.navigate({ ee: "flows", flow: key });
        select(selected);
      }

      function select(target) {
        selected = target;
        // The flow lit from the list leaves with another selection.
        if (target && target.type !== "flow") store.set("flow", "");
        if (target?.type === "peripheral") store.set("peripheral", target.id);
        if (target?.type === "gateway")
          store.set("peripheral", target.peripheral);
        // The wiring diagram draws a peripheral as its device.
        const name =
          target?.type === "gateway" ? target.peripheral : target?.id;
        const peripheral = ["peripheral", "gateway"].includes(target?.type)
          ? model.peripherals.find((p) => p.name === name)
          : null;
        const drawn = ["device", "connection"].includes(target?.type);
        diagram.select(
          peripheral
            ? { type: "device", id: peripheral.device }
            : drawn
              ? target
              : null,
        );
        flowsDiagram.select(target);
        const mode = store.get("mode");
        const device =
          target?.type === "device" ? model.byId.get(target.id) : null;
        const connection =
          target?.type === "connection"
            ? model.connections.find((c) => c.id === target.id)
            : null;
        let cards = [];
        if (device) cards = deviceCards(model, device);
        else if (connection)
          cards = connectionCards(model, mode, connection, showFlow);
        else if (target?.type === "unit")
          cards = unitCards(model, mode, target.id, showFlow);
        else if (target?.type === "segment")
          cards = segmentCards(
            model,
            flowsDiagram.topology(),
            target.id,
            showFlow,
          );
        else if (target?.type === "port")
          cards = portCards(
            model,
            mode,
            flowsDiagram.topology(),
            target.id,
            showFlow,
          );
        else if (target?.type === "network")
          cards = networkCards(model, target.id);
        else if (target?.type === "flow")
          cards = (model.analysis.get(mode)?.flows || [])
            .filter((flow) => wiring.flowKey(flow) === target.id)
            .map((flow) => flowCard(model, flow));
        else if (target?.type === "peripheral")
          cards = peripheralCards(model, mode, target.id, openNode);
        else if (target?.type === "gateway")
          cards = peripheralCards(model, mode, target.peripheral, openNode);
        // The colours of the lit flows, for a selection whose cards do not name them.
        const legend =
          viewOf() === "flows" &&
          !["unit", "segment", "port"].includes(target?.type) &&
          toneCard(flowsDiagram.topology(), target);
        if (legend) cards.splice(1, 0, legend);
        details.replaceChildren(...cards);
        details.hidden = !cards.length;
        empty.hidden = !!cards.length;
      }

      // Escape drops the selection with the flow, network and peripheral it lights.
      document.addEventListener("keydown", (event) => {
        if (event.key !== "Escape" || event.defaultPrevented) return;
        if (store.get("activity") !== "architecture" || !model) return;
        if (
          document.querySelector(".popup-overlay.open, #settings-overlay.open")
        )
          return;
        if (event.target.closest?.("input, textarea, select")) return;
        selected = null;
        ["flow", "network", "peripheral"].forEach((key) => store.set(key, ""));
        select(null);
      });

      const highlights = segmented(HIGHLIGHTS, (value) =>
        store.navigate({ highlight: value }),
      );
      highlights.element.classList.add("ee-highlights");
      const highlightField = field("Highlight", highlights.element);
      const capacity = document.createElement("input");
      capacity.type = "checkbox";
      capacity.checked = true;
      const capacityCheck = element("label", "panel-check");
      capacityCheck.append(capacity, "Capacity of each connection");
      capacity.addEventListener("change", () =>
        diagram.setView({ capacity: capacity.checked }),
      );
      // Width scale of the flows diagram, its reading in the tooltip.
      const widths = element("div", "ee-legend");
      widths.title =
        "The diagram reads as a Sankey diagram. Each direction of a stretch is a line with its arrow, as wide as the bit rates of its sources together, so the lines that merge at a port add up to the line that leaves it. A source takes its share of the busiest line on the linear scale, with a least width, or a step per decade on the log scale. +n? counts flows without a known rate; a pale line has none, a dashed line stays inside one device. Hardware traffic is on the left, topics between units on the right. A selection fills the share its flows take of every line they go over, in one colour for the flows away from it and another for those towards it; a line names its directions from its unit, else its device port, else its peripheral.";
      const scales = segmented(SCALES, (value) =>
        store.navigate({ scale: value }),
      );
      scales.element.classList.add("ee-scales");
      const samples = element("div", "ee-legend-samples");
      widths.append(field("Line width: bit rate", scales.element), samples);

      // Sample lines of the scale the flows diagram is drawn at.
      function showScale() {
        const scale = flowsDiagram.scale();
        scales.mark(store.get("scale"));
        if (!scale) return;
        const { base, step } = wiring.unitLineScale;
        samples.replaceChildren(
          scale.kind === "linear"
            ? SD.linkLoad.legendOf(
                SD.linkLoad
                  .roundRates(scale.most, 4)
                  .map((rate) => [rate, scale.width(rate)]),
                { square: true },
              )
            : SD.linkLoad.legend(base, step, { square: true }),
        );
      }
      const note = element("p", "panel-note");
      const measureToggle = document.createElement("input");
      measureToggle.type = "checkbox";
      measureToggle.checked = true;
      const measureCheck = element("label", "panel-check");
      // Count of the measured topics, the reading of the rates in the tooltip.
      const measureCount = element("span", "ee-measured");
      measureCheck.append(measureToggle, "Measured rates", measureCount);
      measureToggle.addEventListener("change", showView);
      const choices = element("div", "panel-group");
      const environments = element("div", "panel-group");
      side.append(
        field(
          "E/E architecture",
          boundSelect(
            "architecture",
            names.map((name) => [name, name]),
          ),
        ),
        highlightField,
        capacityCheck,
        measureCheck,
        widths,
        note,
        choices,
        environments,
      );

      // Choices of the view: its networks, domains or flows, the first entry showing all.
      function showChoices() {
        const view = viewOf();
        const lists = {
          networks: {
            key: "network",
            title: "Networks",
            none: "The architecture declares no network.",
            items: () =>
              model.networks.map((n) => [
                n.name,
                [
                  n.name,
                  n.subnet,
                  n.vlan !== null && `VLAN ${n.vlan}`,
                  n.carries.join(", "),
                ]
                  .filter(Boolean)
                  .join(" · "),
              ]),
          },
          sync: {
            key: "domain",
            title: "Domains",
            none: "The architecture declares no time sync.",
            items: () =>
              model.timeSync.map((d) => [
                d.name,
                [d.name, d.profile, d.source ? `from ${d.source}` : d.reference]
                  .filter(Boolean)
                  .join(" · "),
              ]),
          },
          flows: {
            key: "flow",
            title: "Flows",
            none: "The mode has no flow on this architecture.",
            // The busiest first, those without a known rate last.
            items: () =>
              [...(model.analysis.get(store.get("mode"))?.flows || [])]
                .sort((a, b) => (b.bitrate ?? -1) - (a.bitrate ?? -1))
                .map((f) => [
                  wiring.flowKey(f),
                  `${endLabel(f.source)} → ${endLabel(f.target)} · ${flowRate(f)}`,
                ]),
          },
        };
        choices.replaceChildren();
        const shown = lists[view];
        if (!shown) return;
        const items = shown.items();
        if (!items.length) {
          choices.appendChild(element("p", "panel-empty", shown.none));
          return;
        }
        if (!items.some(([value]) => value === store.get(shown.key)))
          store.set(shown.key, "");
        const type = HOME_VIEW[shown.key] && shown.key;
        const picker = list([["", "All"], ...items], (value) => {
          if (type) select(value ? { type, id: value } : null);
          store.set(shown.key, value);
        });
        picker.mark(store.get(shown.key));
        choices.appendChild(section(shown.title, picker.element));
      }

      function showEnvironments() {
        environments.replaceChildren();
        const items = [...model.environments.values()].map((e) => [
          e.device,
          `${e.id}: ${(e.compute_units || []).join(", ") || "no unit"}`,
        ]);
        if (!items.length) return;
        const picker = list(items, (device) =>
          select({ type: "device", id: device }),
        );
        environments.appendChild(section("Environments", picker.element));
      }

      // Reads the system measurement of a mode, `fresh` past the one held.
      function loadMeasurement(mode, fresh = false) {
        const source = window.LatencySource;
        if (!source || !(config.latencyModes || []).includes(mode)) return;
        if (!fresh && measureSeq.has(mode)) return;
        const seq = (measureSeq.get(mode) || 0) + 1;
        measureSeq.set(mode, seq);
        Promise.resolve()
          .then(() => source.loadBundled(mode, config.dataBase, { fresh }))
          .then((measured) => {
            if (seq !== measureSeq.get(mode)) return;
            if (measured)
              measurements.set(mode, {
                bitrates: SD.linkLoad.outputBitrates(measured),
                peaks: SD.linkLoad.outputPeaks(measured),
              });
            else measurements.delete(mode);
            if (mode === store.get("mode")) showView();
          })
          .catch((error) => console.warn("system measurement:", error));
      }

      function showView() {
        if (!base) return;
        const view = viewOf();
        const mode = store.get("mode");
        const measurement = measurements.get(mode);
        const rated =
          measurement && measureToggle.checked
            ? wiring.measuredAnalysis(
                base,
                mode,
                measurement.bitrates,
                measurement.peaks,
              )
            : null;
        model = rated
          ? { ...base, analysis: new Map(base.analysis).set(mode, rated) }
          : base;
        measureCheck.hidden = !measurement || view !== "flows";
        measureCount.textContent = rated
          ? `${rated.measured.rated}/${rated.measured.topics} topics`
          : "";
        measureCheck.title =
          measurementNote(rated) ||
          "Rates the topics between units by the mode's newest system measurement";
        highlights.mark(store.get("highlight"));
        highlightField.hidden = view === "flows";
        showChoices();
        diagram.element.hidden = view === "flows";
        flowsDiagram.element.hidden = view !== "flows";
        capacityCheck.hidden = view === "flows";
        widths.hidden = view !== "flows";
        diagram.setView({
          mode: view,
          domain: store.get("domain"),
          network: store.get("network"),
        });
        if (view === "flows") {
          flowsDiagram.show(model, mode, { scale: store.get("scale") });
          showScale();
        }
        flowsDiagram.focus(store.get("peripheral"));
        // A selection drawn in one view alone leaves with it, a connection that
        // is no bus of the flows with the wiring.
        const home = HOME_VIEW[selected?.type];
        const bus =
          selected?.type === "connection" &&
          !!flowsDiagram.topology()?.nodes.has(`bus:${selected.id}`);
        const kept =
          !selected ||
          (home
            ? home === view
            : selected.type !== "connection" || view !== "flows" || bus);
        // The network or flow lit alone is the selection of its view.
        const key = { networks: "network", flows: "flow" }[view];
        const lit =
          key && store.get(key) ? { type: key, id: store.get(key) } : null;
        const chosen = lit && (!kept || !selected || selected.type === key);
        select(chosen ? lit : kept ? selected : null);
      }

      function load() {
        const record = records.find(
          (r) => r.name === store.get("architecture"),
        );
        if (!record) return;
        base = wiring.model(record);
        model = base;
        frame.setTitle(model.description || model.name);
        note.textContent = model.logical
          ? "The architecture declares no connections; devices are joined by their networks."
          : "";
        note.hidden = !model.logical;
        diagram.show(model);
        if (!model.timeSync.some((d) => d.name === store.get("domain")))
          store.set("domain", "");
        const focused = model.peripherals.some(
          (p) => p.name === store.get("peripheral"),
        );
        if (!focused) store.set("peripheral", "");
        select(
          focused ? { type: "peripheral", id: store.get("peripheral") } : null,
        );
        showEnvironments();
        showView();
      }

      store.onChange("architecture", load);
      store.onChange("deploy", (deploy) => {
        const name = deployArchitecture(deploy);
        if (name) store.set("architecture", name);
      });
      // A peripheral focused here or on a gateway node elsewhere shows in the inspector.
      store.onChange("peripheral", (name) => {
        if (!model) return;
        const shown =
          selected?.type === "gateway" ? selected.peripheral : selected?.id;
        const onPeripheral = ["peripheral", "gateway"].includes(selected?.type);
        if (name && (!onPeripheral || shown !== name)) {
          if (model.peripherals.some((p) => p.name === name))
            select({ type: "peripheral", id: name });
        } else if (!name && onPeripheral) select(null);
      });
      [
        "ee",
        "highlight",
        "scale",
        "domain",
        "peripheral",
        "network",
        "flow",
        "mode",
      ].forEach((key) => store.onChange(key, showView));
      store.onChange("mode", (mode) => loadMeasurement(mode));
      // A new record of a mode replaces the measurement held of it.
      SD.on("daemon.records.changed", (change) => {
        if (change.system !== config.systemId) return;
        const modes = (config.latencyModes ||= []);
        if (!modes.includes(change.mode)) modes.push(change.mode);
        loadMeasurement(change.mode, true);
      });
      load();
      loadMeasurement(store.get("mode"));
    },
  });
})();
