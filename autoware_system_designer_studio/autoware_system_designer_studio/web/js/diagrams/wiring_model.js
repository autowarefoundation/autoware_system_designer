// Wiring model: one exported E/E architecture record as devices, their
// interfaces and the connections between them, with the lookups the wiring
// layout and the E/E activity read. A record without connections gets one
// logical connection per network, joining the interfaces attached to it.
// The analysis of each mode holds the flows into and out of the compute
// units and the load they put on each connection.
(function () {
  const SD = window.SD;
  const wiring = (SD.wiring ||= {});

  const INFRA_ROLES = new Set(["switch", "router"]);
  const KIND_LINK = "link";
  const KIND_BUS = "bus";
  // Connection standing in for a network of a record without wiring.
  const KIND_NETWORK = "network";

  const list = (value) => (Array.isArray(value) ? value : []);
  const text = (value) => (typeof value === "string" ? value : "");

  const { formatBitrate, outputBitrates, outputPeaks, outputKey } = SD.linkLoad;

  const rate = (value) =>
    typeof value === "number" && value >= 0 ? value : null;

  function interfaceOf(raw) {
    return {
      name: text(raw?.name),
      type: text(raw?.type) || "ethernet",
      bitrate: typeof raw?.bitrate === "number" ? raw.bitrate : null,
      dataRate: rate(raw?.data_rate),
      mtu: typeof raw?.mtu === "number" ? raw.mtu : null,
      priority: typeof raw?.priority === "number" ? raw.priority : null,
      attachments: list(raw?.attachments)
        .filter((a) => a && typeof a === "object")
        .map((a) => ({ network: text(a.network), address: text(a.address) })),
    };
  }

  // Computing hardware of a device; null when the description gives none.
  function computeOf(raw) {
    if (!raw || typeof raw !== "object") return null;
    return {
      processor: text(raw.processor),
      cores: typeof raw.cores === "number" ? raw.cores : null,
      memory: text(raw.memory),
      gpu: text(raw.gpu),
      gpuMemory: text(raw.gpu_memory),
    };
  }

  function wiredDevice(raw) {
    return {
      id: text(raw.id) || text(raw.name),
      name: text(raw.name) || text(raw.id),
      parent: text(raw.parent) || null,
      definition: text(raw.definition),
      role: text(raw.role) || "other",
      hardware: text(raw.hardware),
      compute: computeOf(raw.compute),
      description: text(raw.description),
      interfaces: list(raw.interfaces).map(interfaceOf),
      environments: list(raw.environments).filter((e) => typeof e === "string"),
    };
  }

  // Device of a record's declared `devices`, which carry networks on their interfaces.
  function declaredDevice(raw) {
    const name = text(raw.name);
    const environments = list(raw.environments)
      .map((e) => text(e?.name))
      .filter(Boolean)
      .map((e) => `${name}/${e}`);
    return {
      id: name,
      name,
      parent: null,
      definition: text(raw.device),
      role: environments.length ? "ecu" : "other",
      hardware: text(raw.hardware),
      compute: computeOf(raw.compute),
      description: text(raw.description),
      interfaces: list(raw.interfaces).map((i) =>
        interfaceOf({
          name: i?.name,
          type: i?.type,
          mtu: i?.mtu,
          priority: i?.priority,
          attachments: i?.network
            ? [{ network: i.network, address: i.address }]
            : [],
        }),
      ),
      environments,
    };
  }

  function endpointOf(raw) {
    return {
      device: text(raw?.device),
      interface: text(raw?.interface) || null,
    };
  }

  function connectionOf(raw, index) {
    return {
      id: text(raw.id) || `c${index}`,
      kind: raw.kind === KIND_BUS ? KIND_BUS : KIND_LINK,
      name: text(raw.name) || null,
      type: text(raw.type) || "ethernet",
      bitrate: typeof raw.bitrate === "number" ? raw.bitrate : null,
      mtu: typeof raw.mtu === "number" ? raw.mtu : null,
      internal: text(raw.internal) || null,
      endpoints: list(raw.endpoints).map(endpointOf),
    };
  }

  function networkConnections(networks, devices) {
    return networks
      .map((network) => ({
        id: `network:${network.name}`,
        kind: KIND_NETWORK,
        name: network.name,
        type: KIND_NETWORK,
        bitrate: null,
        internal: null,
        endpoints: devices.flatMap((device) =>
          device.interfaces
            .filter((i) =>
              i.attachments.some((a) => a.network === network.name),
            )
            .map((i) => ({ device: device.id, interface: i.name })),
        ),
      }))
      .filter((connection) => connection.endpoints.length);
  }

  function model(record) {
    const source = record && typeof record === "object" ? record : {};
    const networks = list(source.networks)
      .filter((n) => n && typeof n === "object" && text(n.name))
      .map((n) => ({
        name: n.name,
        subnet: text(n.subnet),
        vlan: typeof n.vlan === "number" ? n.vlan : null,
        gateway: text(n.gateway),
        carries: list(n.carries).filter((c) => typeof c === "string"),
        description: text(n.description),
      }));

    const wired = list(source.wiring?.devices).filter(
      (d) => d && typeof d === "object",
    );
    const devices = (
      wired.length
        ? wired.map(wiredDevice)
        : list(source.devices)
            .filter((d) => d && typeof d === "object")
            .map(declaredDevice)
    ).filter((device) => device.id);
    const byId = new Map(devices.map((device) => [device.id, device]));

    const known = (endpoint) => byId.has(endpoint.device);
    let connections = list(source.wiring?.connections)
      .filter((c) => c && typeof c === "object")
      .map(connectionOf)
      .map((c) => ({ ...c, endpoints: c.endpoints.filter(known) }))
      .filter((c) => c.endpoints.length);
    const logical = !connections.length;
    if (logical) connections = networkConnections(networks, devices);

    // Top-level device a device lies in; itself when it is no part.
    function owner(id) {
      let device = byId.get(id);
      const seen = new Set();
      while (
        device?.parent &&
        byId.has(device.parent) &&
        !seen.has(device.id)
      ) {
        seen.add(device.id);
        device = byId.get(device.parent);
      }
      return device ? device.id : id;
    }

    const parts = new Map();
    devices.forEach((device) => {
      if (device.parent && byId.has(device.parent)) {
        if (!parts.has(device.parent)) parts.set(device.parent, []);
        parts.get(device.parent).push(device);
      }
    });

    const environments = new Map(
      list(source.environments)
        .filter((e) => e && typeof e.id === "string")
        .map((e) => [e.id, e]),
    );

    const timeSync = list(source.time_sync)
      .filter((d) => d && typeof d === "object" && text(d.name))
      .map((d) => ({
        name: d.name,
        profile: text(d.profile),
        reference: text(d.reference) || null,
        source: text(d.source) || null,
        grandmaster: d.grandmaster ? endpointOf(d.grandmaster) : null,
        members: list(d.members).map((m) => ({
          ...endpointOf(m),
          path: Array.isArray(m?.path)
            ? m.path.filter((p) => typeof p === "string")
            : null,
        })),
      }));

    const peripherals = list(source.peripherals)
      .filter((p) => p && typeof p === "object" && text(p.name))
      .map((p) => ({
        name: p.name,
        device: text(p.device),
        interface: text(p.interface) || null,
        component: text(p.component),
        // Gateway nodes: the nodes that talk to the device, with their compute units.
        nodes: list(p.nodes)
          .filter((g) => g && typeof g === "object" && text(g.node))
          .map((g) => ({
            node: g.node,
            component: text(g.component),
            computeUnits: list(g.compute_units).filter(
              (u) => typeof u === "string",
            ),
          })),
        description: text(p.description),
        parameters: list(p.parameters).filter(
          (v) => v && typeof v === "object" && text(v.name),
        ),
        addresses: list(p.addresses).filter((a) => a && typeof a === "object"),
        hosts: list(p.hosts)
          .filter((h) => h && typeof h === "object")
          .map((h) => ({
            ...h,
            path: Array.isArray(h.path)
              ? h.path.filter((c) => typeof c === "string")
              : null,
          })),
      }));

    return {
      analysis: analysisOf(source.analysis),
      name: text(source.name),
      description: text(source.description),
      mainEnvironment: text(source.main_environment) || null,
      networks,
      devices,
      byId,
      parts,
      owner,
      connections,
      logical,
      environments,
      timeSync,
      peripherals,
    };
  }

  const endOf = (raw) => ({ kind: text(raw?.kind), name: text(raw?.name) });

  function flowOf(raw, index) {
    return {
      id: text(raw.id) || `f${index}`,
      kind: raw.kind === "peripheral" ? "peripheral" : "topics",
      source: endOf(raw.source),
      target: endOf(raw.target),
      nodes: list(raw.nodes).filter((n) => typeof n === "string"),
      bitrate: rate(raw.bitrate),
      unrated: typeof raw.unrated === "number" ? raw.unrated : 0,
      local: raw.local === true,
      routes: list(raw.routes).filter(Array.isArray),
      hops: list(raw.hops)
        .filter((h) => h && typeof h.connection === "string")
        .map((h) => ({ connection: h.connection, from: text(h.from) || null })),
      topics: list(raw.topics)
        .filter((t) => t && typeof t === "object" && text(t.topic))
        .map((t) => ({
          topic: t.topic,
          msgType: text(t.msg_type),
          frequency: rate(t.frequency),
          bitrate: rate(t.bitrate),
          publishers: list(t.publishers).filter((n) => typeof n === "string"),
        })),
    };
  }

  // Flows and connection loads of each mode the record was analysed in.
  function analysisOf(raw) {
    const modes = new Map();
    if (!raw || typeof raw !== "object") return modes;
    Object.entries(raw).forEach(([mode, entry]) => {
      const flows = list(entry?.flows)
        .filter((f) => f && typeof f === "object")
        .map(flowOf);
      const loads = new Map(
        list(entry?.loads)
          .filter((l) => l && typeof l.connection === "string")
          .map((l) => [
            l.connection,
            {
              load: rate(l.load),
              capacity: rate(l.capacity),
              utilization: rate(l.utilization),
              directions: list(l.directions)
                .filter((d) => d && rate(d.load) !== null)
                .map((d) => ({ from: text(d.from) || null, load: d.load })),
              flows: list(l.flows).filter((f) => typeof f === "string"),
            },
          ]),
      );
      const disconnected = list(entry?.disconnected).filter(
        (name) => typeof name === "string",
      );
      modes.set(mode, { flows, loads, disconnected });
    });
    return modes;
  }

  // Analysis of a mode with its topics rated by `bitrates` (output -> bit/s):
  // each topic of a flow carries the sum of its publishers on the flow's
  // source unit, each topic flow the sum of its measured topics, and each
  // connection the declared load with the flows added on their hops.
  // `measured` counts the rated topics among those between units. With
  // `peaks` (output -> bit/s) a topic and a flow carry `peak`, the sum of the
  // peaks behind them, a bound their own peak stays under. Null for a mode
  // without analysis.
  function measuredAnalysis(wiringModel, mode, bitrates, peaks = new Map()) {
    const analysis = wiringModel.analysis.get(mode);
    if (!analysis) return null;
    const count = { topics: 0, rated: 0 };
    const added = new Map();
    const flows = analysis.flows.map((flow) => {
      if (flow.kind !== "topics") return flow;
      const topics = flow.topics.map((topic) => {
        const keys = topic.publishers
          .map((node) => outputKey(node, topic.topic))
          .filter((key) => bitrates.has(key));
        if (!keys.length) return topic;
        const total = (rateOf) =>
          keys.reduce((sum, key) => sum + rateOf(key), 0);
        return {
          ...topic,
          bitrate: total((key) => bitrates.get(key)),
          peak: keys.some((key) => peaks.has(key))
            ? total((key) => peaks.get(key) ?? bitrates.get(key))
            : null,
          measured: true,
        };
      });
      const rated = topics.filter((topic) => topic.bitrate !== null);
      count.topics += topics.length;
      count.rated += topics.filter((topic) => topic.measured).length;
      const bitrate = rated.length
        ? rated.reduce((sum, topic) => sum + topic.bitrate, 0)
        : null;
      if (bitrate > (flow.bitrate || 0))
        added.set(flow.id, bitrate - (flow.bitrate || 0));
      return {
        ...flow,
        topics,
        bitrate,
        peak: rated.some((topic) => topic.peak)
          ? rated.reduce((sum, topic) => sum + (topic.peak ?? topic.bitrate), 0)
          : null,
        unrated: topics.length - rated.length,
      };
    });

    const directions = new Map();
    const carried = new Map();
    analysis.loads.forEach((load, id) => {
      directions.set(id, new Map(load.directions.map((d) => [d.from, d.load])));
      carried.set(id, [...load.flows]);
    });
    flows.forEach((flow) => {
      if (!added.has(flow.id)) return;
      flow.hops.forEach(({ connection, from }) => {
        if (!directions.has(connection)) {
          directions.set(connection, new Map());
          carried.set(connection, []);
        }
        const senders = directions.get(connection);
        senders.set(from, (senders.get(from) || 0) + added.get(flow.id));
        if (!carried.get(connection).includes(flow.id))
          carried.get(connection).push(flow.id);
      });
    });
    const capacityOf = new Map(
      wiringModel.connections.map((c) => [c.id, rate(c.bitrate)]),
    );
    const loads = new Map(
      [...directions].map(([id, senders]) => {
        const load = Math.max(...senders.values());
        const capacity = capacityOf.get(id) || null;
        return [
          id,
          {
            load,
            capacity,
            utilization: capacity ? load / capacity : null,
            directions: [...senders].map(([from, sent]) => ({
              from,
              load: sent,
            })),
            flows: carried.get(id),
          },
        ];
      }),
    );
    return { ...analysis, flows, loads, measured: count };
  }

  // Key of a flow that a rebuild keeps: its kind and its ends.
  function flowKey(flow) {
    return `${flow.kind === "peripheral" ? "p" : "u"}:${flow.source.name}>${flow.target.name}`;
  }

  // Connections a flow goes over, in order: its hops, else its routes.
  function flowConnections(flow) {
    const ids = flow.hops.length
      ? flow.hops.map((hop) => hop.connection)
      : flow.routes.flat();
    return [...new Set(ids)];
  }

  // Top-level device a flow's end sits on: the device of a unit's environment or of a peripheral.
  function endDevice(wiringModel, end) {
    if (end.kind === "peripheral") {
      const peripheral = wiringModel.peripherals.find(
        (p) => p.name === end.name,
      );
      return peripheral?.device ? wiringModel.owner(peripheral.device) : null;
    }
    const environment = [...wiringModel.environments.values()].find((e) =>
      list(e.compute_units).includes(end.name),
    );
    return environment?.device ? wiringModel.owner(environment.device) : null;
  }

  // Networks a connection carries: those its endpoint interfaces are attached to.
  function connectionNetworks(wiringModel, connection) {
    const names = new Set();
    connection.endpoints.forEach((endpoint) => {
      const device = wiringModel.byId.get(endpoint.device);
      device?.interfaces
        .filter((i) => i.name === endpoint.interface)
        .forEach((i) => i.attachments.forEach((a) => names.add(a.network)));
    });
    return wiringModel.networks
      .map((network) => network.name)
      .filter((name) => names.has(name));
  }

  // Interfaces attached to a network, with their device and address.
  function networkMembers(wiringModel, name) {
    return wiringModel.devices.flatMap((device) =>
      device.interfaces.flatMap((i) =>
        i.attachments
          .filter((a) => a.network === name)
          .map((a) => ({
            device: device.id,
            interface: i.name,
            address: a.address,
          })),
      ),
    );
  }

  // Lines of the units view: one per peripheral and unit, one per unordered pair of
  // units with both directions on it; a line of units on one device is local.
  function unitLines(flows) {
    const lines = new Map();
    flows.forEach((flow) => {
      const peripheral = flow.kind === "peripheral";
      const ends = peripheral
        ? [flow.source.name, flow.target.name]
        : [flow.source.name, flow.target.name].sort();
      const key = `${peripheral ? "p" : "u"}:${ends.join("|")}`;
      if (!lines.has(key)) {
        lines.set(key, {
          id: key,
          kind: flow.kind,
          ends,
          forward: null,
          backward: null,
          local: true,
        });
      }
      const line = lines.get(key);
      const forward = peripheral || flow.source.name === ends[0];
      line[forward ? "forward" : "backward"] = flow;
      line.local = line.local && (peripheral ? false : flow.local);
    });
    return [...lines.values()];
  }

  // Flows into and out of one compute unit.
  function unitFlows(flows, unit) {
    return {
      inputs: flows.filter(
        (f) => f.target.kind === "compute_unit" && f.target.name === unit,
      ),
      outputs: flows.filter(
        (f) => f.source.kind === "compute_unit" && f.source.name === unit,
      ),
    };
  }

  // Node path cut to its last segments to fit `room` characters.
  function shortNode(path, room) {
    const parts = String(path || "")
      .split("/")
      .filter(Boolean);
    let label = parts.pop() || "";
    while (
      parts.length &&
      label.length + parts[parts.length - 1].length + 1 <= room
    )
      label = `${parts.pop()}/${label}`;
    return label.length > room
      ? `…${label.slice(label.length - room + 1)}`
      : label;
  }

  // Peripherals whose gateway nodes include the node path.
  function peripheralsOfNode(peripherals, node) {
    return peripherals.filter((p) => p.nodes.some((g) => g.node === node));
  }

  // Whether a top-level device forwards between its ports.
  function isInfra(device) {
    return INFRA_ROLES.has(device.role);
  }

  // Environments of a device and of its parts, at any depth.
  function deviceEnvironments(wiringModel, device, seen = new Set()) {
    if (seen.has(device.id)) return [];
    seen.add(device.id);
    return [
      ...device.environments,
      ...(wiringModel.parts.get(device.id) || []).flatMap((p) =>
        deviceEnvironments(wiringModel, p, seen),
      ),
    ];
  }

  wiring.KIND_LINK = KIND_LINK;
  wiring.KIND_BUS = KIND_BUS;
  wiring.KIND_NETWORK = KIND_NETWORK;
  wiring.formatBitrate = formatBitrate;
  wiring.outputBitrates = outputBitrates;
  wiring.outputPeaks = outputPeaks;
  wiring.measuredAnalysis = measuredAnalysis;
  wiring.flowKey = flowKey;
  wiring.flowConnections = flowConnections;
  wiring.endDevice = endDevice;
  wiring.connectionNetworks = connectionNetworks;
  wiring.networkMembers = networkMembers;
  wiring.unitLines = unitLines;
  wiring.unitFlows = unitFlows;
  wiring.peripheralsOfNode = peripheralsOfNode;
  wiring.shortNode = shortNode;
  wiring.model = model;
  wiring.isInfra = isInfra;
  wiring.deviceEnvironments = deviceEnvironments;
})();
