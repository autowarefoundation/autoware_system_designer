// Wiring model: one exported E/E architecture record as devices, their
// interfaces and the connections between them, with the lookups the wiring
// layout and the E/E activity read. A record without connections gets one
// logical connection per network, joining the interfaces attached to it.
// The analysis of each mode holds the flows into and out of the compute
// units and the load they put on each connection; the flow topology is the
// graph of ports, switches and buses those flows go over.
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

  const { formatBitrate, outputKey } = SD.linkLoad;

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
      routeRates: list(raw.route_rates).map(rate),
      hops: list(raw.hops)
        .filter((h) => h && typeof h.connection === "string")
        .map((h) => ({ connection: h.connection, from: text(h.from) || null })),
      topics: list(raw.topics)
        .filter((t) => t && typeof t === "object" && text(t.topic))
        .map((t) => ({
          topic: t.topic,
          msgType: text(t.message_type),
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

  const anchorKey = (anchor) => `${anchor.node}#${anchor.port ?? ""}`;

  // Flows over the wiring as a graph. Nodes are the compute units, the
  // gateway nodes of a peripheral on a unit, the interfaces of the peripherals'
  // devices (one node for all peripherals bound to it), the interfaces
  // (ports) of the devices hosting units, the devices passed through
  // (switches, `inside` the hosting device they are a part of) and the buses.
  // A segment joins two anchors, a node and for a switch its port: a link, a
  // tap of a bus, the way inside a device between a port and a unit, the way
  // through a switch between two ports, the way between units of one device
  // (local), or between the ends of a flow without a route (direct), which
  // gets a port without a name on each device. A peripheral flow goes one way
  // per route, each from the interface that sends on it at the rate of that
  // interface. Each segment holds, per direction (`ab`, `ba`), the flows on it,
  // per flow key the sources it carries there with their rates (`carried`),
  // the sum of the known bit rates of the sources, the interface of a
  // peripheral's device sending its rate once to every unit, and the count of
  // sources without a rate. `paths` lists per flow key its segments in travel
  // order, each with the `way` it belongs to, `flows` the flow, and `busLoads`
  // per bus the rates its taps bring onto it together. A node with `topics`
  // carries topics between units.
  function flowTopology(wiringModel, flows) {
    const { owner } = wiringModel;
    const connections = new Map(wiringModel.connections.map((c) => [c.id, c]));
    const unitDevice = new Map();
    wiringModel.environments.forEach((environment) =>
      list(environment.compute_units).forEach((unit) =>
        unitDevice.set(unit, environment.device),
      ),
    );
    const hosting = new Set(unitDevice.values());
    const hostingTops = new Set([...hosting].map(owner));
    const nodes = new Map();
    const segments = new Map();
    const paths = new Map();

    const node = (record) => {
      if (!nodes.has(record.id)) nodes.set(record.id, record);
      return { node: record.id, port: null };
    };
    const unitNode = (name) =>
      node({
        id: `unit:${name}`,
        kind: "unit",
        name,
        device: owner(unitDevice.get(name)),
      });
    const portNode = (device, name, virtual = false) =>
      node({
        id: `port:${device}.${name}`,
        kind: "port",
        device: owner(device),
        holder: device,
        name: virtual ? "" : name,
        virtual,
      });
    // Interface of a peripheral's device, one node for all peripherals bound to it.
    const hardwareNode = (peripheral, name) => {
      const anchor = node({
        id: `peripheral:${peripheral.device}.${name || ""}`,
        kind: "peripheral",
        name: name ? `${peripheral.device}.${name}` : peripheral.device,
        device: peripheral.device,
        interface: name || null,
        peripherals: [],
      });
      const bound = nodes.get(anchor.node).peripherals;
      if (!bound.includes(peripheral.name)) bound.push(peripheral.name);
      return anchor;
    };
    const same = (a, b) => a === b || owner(a) === owner(b);

    function anchorOf(endpoint, connection, peripheral) {
      const device = endpoint.device;
      if (peripheral && device === peripheral.device)
        return hardwareNode(peripheral, endpoint.interface);
      if (hosting.has(device))
        return portNode(device, endpoint.interface || connection.id);
      const top = owner(device);
      node({
        id: `switch:${device}`,
        kind: "switch",
        name: device,
        device,
        inside: top !== device && hostingTops.has(top) ? top : null,
      });
      return {
        node: `switch:${device}`,
        port: endpoint.interface || `@${connection.id}`,
      };
    }

    // Connections of a route from the flow's source, with the endpoints it enters and leaves each by.
    function walk(route, peripheral, start, goal) {
      const chain = route.map((id) => connections.get(id));
      if (!chain.length || chain.some((c) => !c)) return null;
      const at = (connection, device) =>
        connection.endpoints.find((e) => e.device === device) ||
        connection.endpoints.find((e) => same(e.device, device));
      // The route of a peripheral is listed from its host.
      if (peripheral) chain.reverse();
      const steps = [];
      let here = start;
      for (let index = 0; index < chain.length; index += 1) {
        const connection = chain[index];
        const entry = at(connection, here);
        if (!entry) return null;
        const others = connection.endpoints.filter((e) => e !== entry);
        const next = chain[index + 1];
        const exit =
          others.length === 1
            ? others[0]
            : others.find((e) =>
                next ? at(next, e.device) : same(e.device, goal),
              );
        if (!exit) return null;
        const from = anchorOf(entry, connection, peripheral);
        const to = anchorOf(exit, connection, peripheral);
        if (connection.kind === KIND_LINK) {
          steps.push({ a: from, b: to, kind: "link", connection });
        } else {
          const bus = node({
            id: `bus:${connection.id}`,
            kind: "bus",
            name: connection.name || connection.id,
            connection: connection.id,
          });
          steps.push(
            { a: from, b: bus, kind: "tap", connection },
            { a: bus, b: to, kind: "tap", connection },
          );
        }
        here = exit.device;
      }
      return same(here, goal) ? steps : null;
    }

    // Ways of a flow with the rate on each: a peripheral flow of several routes
    // with their rates goes each at the rate of its interface, any other flow
    // one way at its own rate.
    function waysOf(flow) {
      const several =
        flow.kind === "peripheral" &&
        flow.routes.length > 1 &&
        flow.routeRates.length === flow.routes.length;
      if (several)
        return flow.routes.map((route, index) => ({
          route,
          rate: flow.routeRates[index],
        }));
      const route = flow.hops.length
        ? flow.hops.map((hop) => hop.connection)
        : flow.routes[0] || [];
      return [{ route, rate: flow.bitrate }];
    }

    function stepsOf(flow, route) {
      const peripheral =
        flow.kind === "peripheral"
          ? wiringModel.peripherals.find((p) => p.name === flow.source.name)
          : null;
      const start = peripheral
        ? peripheral.device
        : unitDevice.get(flow.source.name);
      const goal = unitDevice.get(flow.target.name);
      if (!start || !goal || (flow.kind === "peripheral" && !peripheral))
        return [];
      let steps =
        peripheral || !flow.local ? walk(route, peripheral, start, goal) : null;
      const source = !peripheral
        ? unitNode(flow.source.name)
        : steps
          ? steps[0].a
          : hardwareNode(peripheral, peripheral.interface);
      const unit = flow.target.name;
      const targets = flow.nodes.length
        ? flow.nodes.map((path) =>
            node({
              id: `gateway:${unit}|${path}|${flow.source.name}`,
              kind: "gateway",
              name: path,
              unit,
              peripheral: flow.source.name,
            }),
          )
        : [unitNode(unit)];
      if (
        !peripheral &&
        (flow.local || (!flow.hops.length && same(start, goal)))
      )
        return [{ a: source, b: targets[0], kind: "local" }];
      if (!steps) {
        const far = peripheral ? `~${peripheral.name}` : `~${owner(start)}`;
        const arrive = portNode(goal, far, true);
        steps = [
          {
            a: peripheral ? source : portNode(start, `~${owner(goal)}`, true),
            b: arrive,
            kind: "direct",
          },
        ];
      }
      const path = [];
      const join = (from, to) => {
        if (anchorKey(from) === anchorKey(to)) return;
        path.push({
          a: from,
          b: to,
          kind: from.node === to.node ? "through" : "inside",
        });
      };
      join(source, steps[0].a);
      steps.forEach((step, index) => {
        if (index) join(steps[index - 1].b, step.a);
        path.push(step);
      });
      const last = steps[steps.length - 1].b;
      // A flow to several gateway nodes forks to each after its first.
      return [
        ...path,
        ...targets.map((target) => ({ a: last, b: target, kind: "inside" })),
      ];
    }

    const routed = new Map();
    flows.forEach((flow) => {
      const travelled = [];
      waysOf(flow).forEach(({ route, rate }, way) => {
        const steps = stepsOf(flow, route);
        // What puts the data out: the interface of a peripheral's device, else the flow itself.
        const source = flow.kind === "peripheral" ? steps[0]?.a.node : flow.id;
        steps.forEach((step) => {
          const forward = anchorKey(step.a) <= anchorKey(step.b);
          const [a, b] = forward ? [step.a, step.b] : [step.b, step.a];
          const id = `${anchorKey(a)}~${anchorKey(b)}~${step.connection?.id || step.kind}`;
          if (!segments.has(id)) {
            const lane = () => ({
              rate: null,
              unrated: 0,
              flows: [],
              carried: new Map(),
              sources: new Map(),
            });
            segments.set(id, {
              id,
              kind: step.kind,
              connection: step.connection?.id || null,
              a,
              b,
              lanes: { ab: lane(), ba: lane() },
            });
          }
          const lane = forward ? "ab" : "ba";
          const held = segments.get(id).lanes[lane];
          if (!held.flows.includes(flow)) held.flows.push(flow);
          const key = flowKey(flow);
          if (!held.carried.has(key)) held.carried.set(key, new Map());
          held.carried.get(key).set(source, rate);
          const sent = held.sources.get(source) ?? null;
          held.sources.set(
            source,
            rate === null ? sent : Math.max(sent ?? 0, rate),
          );
          const rates = [...held.sources.values()];
          const known = rates.filter((value) => value !== null);
          held.unrated = rates.length - known.length;
          held.rate = known.length
            ? known.reduce((sum, value) => sum + value, 0)
            : null;
          if (flow.kind === "topics")
            [a, b].forEach((anchor) => (nodes.get(anchor.node).topics = true));
          travelled.push({
            segment: id,
            lane,
            way,
            source,
            from: step.a,
            to: step.b,
          });
        });
      });
      if (!travelled.length) return;
      paths.set(flowKey(flow), travelled);
      routed.set(flowKey(flow), flow);
    });
    const busLoads = new Map();
    segments.forEach((segment) => {
      if (segment.kind !== "tap") return;
      const onto = nodes.get(segment.b.node).kind === "bus" ? "ab" : "ba";
      const sent = segment.lanes[onto].rate;
      if (sent !== null)
        busLoads.set(
          segment.connection,
          (busLoads.get(segment.connection) ?? 0) + sent,
        );
    });
    return { nodes, segments, paths, flows: routed, busLoads };
  }

  // Load a direction of a segment puts on its connection: every sender of
  // the bus for a tap, else the rate of the direction; null when unknown.
  function laneLoad(topology, segment, lane) {
    return segment.kind === "tap"
      ? (topology.busLoads.get(segment.connection) ?? null)
      : segment.lanes[lane].rate;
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
  wiring.measuredAnalysis = measuredAnalysis;
  wiring.flowKey = flowKey;
  wiring.connectionNetworks = connectionNetworks;
  wiring.networkMembers = networkMembers;
  wiring.anchorKey = anchorKey;
  wiring.flowTopology = flowTopology;
  wiring.laneLoad = laneLoad;
  wiring.unitFlows = unitFlows;
  wiring.peripheralsOfNode = peripheralsOfNode;
  wiring.shortNode = shortNode;
  wiring.model = model;
  wiring.isInfra = isInfra;
  wiring.deviceEnvironments = deviceEnvironments;
})();
