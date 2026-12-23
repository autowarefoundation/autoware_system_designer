(function () {
  const SVG_NS = ElkCanvas.SVG_NS;

  // Topic stars span the whole graph, so they are sized in screen pixels and
  // redrawn against the live zoom instead of a layer scale.
  const STAR_LINE_WIDTH = 1.4;
  const STAR_HUB_RADIUS = 7;
  const STAR_FONT_SIZE = 11;
  // Observation curves are thin solid lines, also in screen pixels.
  const OBSERVATION_LINE_WIDTH = 1;

  // A focused entity fills at most this fraction of the viewport, zoomed in no further than the cap.
  const FOCUS_VIEW_FRACTION = 0.25;
  const MAX_FOCUS_ZOOM = 5;

  // Scale step of a box over the logarithm of the childless boxes it holds:
  // its sizes grow with a power of the count.
  const STEP_WEIGHT_EXPONENT = 0.275;
  // A box sits at most this many steps below the box holding it.
  const STEP_DROP_LIMIT = 3;

  // Topics and services a domain bridge carries, a service under its name as
  // the topic, from the domain of its server to the domain of its client.
  const carriedBy = (bridge) => [
    ...(bridge?.topics || []),
    ...(bridge?.services || []).map((entry) => ({
      ...entry,
      topic: entry.service,
    })),
  ];

  // Debug marks of a drawn element: `debug` for a debug node, port or link,
  // `debug-bridged` for a bridge entry that carries debug connections only.
  // The debug level the diagram host sets fades what that level does not run.
  const debugClasses = (element, data) => {
    if (data.debug) element.classList.add("debug");
    if (data.debug_bridged) element.classList.add("debug-bridged");
  };

  // Direction priority of one link per pair of linked boxes. Cycle breaking
  // weighs links by it, so the boxes are ordered by the peers they feed and
  // are fed by; parallel links between one pair count once.
  const PEER_LINK_PRIORITY = 1000;
  // Pier of a domain bridge box from its port side, the shift of its port
  // labels past the pier, and the gap of the labels to the split between the
  // two domains, in port label offsets.
  const BRIDGE_PIER_INSET = 1.5;
  const BRIDGE_LABEL_SHIFT = 2;
  const BRIDGE_SPLIT_GAP = 1.5;
  // Grey tone of each half of a domain bridge box, by the index of the half's
  // domain in the bridge's domains.
  const BRIDGE_TONES = {
    light: ["#e4e4e4", "#b4b4b4"],
    dark: ["#4a4a4a", "#2a2a2a"],
  };

  // Title of a box that holds other boxes: font size as a power of its
  // laid-out width, TITLE_BASE_SIZE at TITLE_BASE_WIDTH, snapped to the
  // scale steps and evened out between the boxes sharing a parent.
  const TITLE_BASE_SIZE = 10;
  const TITLE_BASE_WIDTH = 120;
  const TITLE_WIDTH_EXPONENT = 0.7;
  // Steps of a compute unit title above the module titles it holds, and of
  // the outermost title above the titles directly inside it.
  const UNIT_TITLE_STEPS = 3;
  const OUTER_TITLE_STEPS = 1;
  const TITLE_LINE_HEIGHT = 1.25;
  // Caption size over the title size.
  const TITLE_CAPTION_RATIO = 5 / 8;
  // Width of a bold title over its measured regular width.
  const BOLD_WIDTH_FACTOR = 1.08;
  // The system root title stays regular.
  const isBoldTitle = (depth, entityType) =>
    depth <= 1 && entityType !== "system";
  // Namespace segments of a title stand back from the name they lead to.
  const PREFIX_OPACITY = 0.7;
  // Size of the namespace segments over the name they lead to, in a module
  // title and in a node title.
  const MODULE_PREFIX_RATIO = 0.6;
  const NODE_PREFIX_RATIO = 0.4;
  // ELK spacing of the links in a graph drawn at `style`'s step.
  const edgeSpacing = (style) => ({
    "org.eclipse.elk.spacing.edgeNode": String(style.edgeNodeSpacing),
    "org.eclipse.elk.layered.spacing.edgeNodeBetweenLayers": String(
      style.edgeNodeBetweenLayers,
    ),
    "org.eclipse.elk.spacing.edgeEdge": String(style.edgeEdgeSpacing),
    "org.eclipse.elk.layered.spacing.edgeEdgeBetweenLayers": String(
      style.edgeEdgeBetweenLayers,
    ),
  });

  // Gap between a node's namespace and the name on the line under it, over
  // the name size.
  const NODE_NAME_GAP = 0.15;
  // Height of the middle of a line over its baseline, in font sizes.
  const MIDDLE_OVER_BASELINE = 0.35;
  // The system root title stands back further.
  const SYSTEM_TITLE_OPACITY = 0.5;

  // Scale step a drawn box or edge carries.
  const stepAttr = (element) =>
    parseInt(element.getAttribute("data-step") || "0", 10);

  // Layout graph around a root that carries boundary ports; it is not drawn.
  const CANVAS_ID = "__canvas__";
  // Growth of a link's width per decade of its bit rate, in its plain width.
  const LOAD_STEP = 0.8;
  // Width of the dot of a link on agnocast, in heights of its arrowhead.
  const AGNOCAST_DOT = 2.5;
  // Shades of the load scale, one per decade.
  const LOAD_SHADES = 7;

  const topicName = (port) => port.topic || "";

  // Dot of a link on agnocast, `size` wide; hollow for a "partial" `share`.
  function agnocastDot(size, share) {
    const dot = document.createElementNS(SVG_NS, "circle");
    const line = size * 0.15;
    dot.setAttribute("cx", size / 2);
    dot.setAttribute("cy", size / 2);
    dot.setAttribute("r", (size - line) / 2);
    dot.setAttribute("stroke-width", line);
    dot.classList.add("agnocast-dot", share);
    return dot;
  }

  function legendHead(text) {
    const head = document.createElement("div");
    head.className = "load-legend-head";
    head.textContent = text;
    return head;
  }

  // Transport of a link whose two ends the measurement did not see.
  const TRANSPORT_UNSEEN = "not seen";

  // Legend rows of the marks of the links on agnocast and of the links whose
  // ends the measurement did not see; a link without a mark ran on ROS.
  function agnocastLegendRows() {
    const size = 10;
    const legendRow = (mark, label) => {
      const row = document.createElement("div");
      row.className = "agnocast-legend";
      const text = document.createElement("span");
      text.textContent = label;
      row.append(mark, text);
      return row;
    };
    const rows = [
      ["full", "agnocast"],
      ["partial", "bridged, or agnocast in part"],
    ].map(([share, label]) => {
      const mark = document.createElementNS(SVG_NS, "svg");
      mark.setAttribute("width", size);
      mark.setAttribute("height", size);
      mark.appendChild(agnocastDot(size, share));
      return legendRow(mark, label);
    });
    const unseen = document.createElement("span");
    unseen.className = "transport-unseen-mark";
    return [
      legendHead("Link transport"),
      ...rows,
      legendRow(unseen, TRANSPORT_UNSEEN),
    ];
  }

  class NodeDiagramModule extends ElkCanvas {
    // ── Initialization ──────────────────────────────────────────────────────────

    constructor(container, options = {}) {
      super(container, options);

      this.currentGraph = null;
      this.elementData = new Map();
      this.portToEdges = new Map();
      this.portToNode = new Map();
      this.nodeConnectionDirections = new Map();
      this.globalTopics = new Map();
      // Port id -> name of its communication domain.
      this.portDomain = new Map();
      // Communication domain name -> its identifier, for domains having one.
      this.domainIds = new Map();
      this.portAbsPos = new Map();
      // Box id -> its laid-out rectangle in the zoom layer's own space.
      this.boxAbsPos = new Map();
      // Port id -> the id of the entity owning it, and inner port id -> the
      // boundary output of the entity it feeds, over the whole structure.
      // Port id -> the port, over the tree being drawn.
      this.linkPorts = new Map();
      this.portOwner = new Map();
      this.outerPortOf = new Map();
      this.globalOverlay = null;
      this.activeGlobalTopics = [];
      // Lines of the selected observer inputs to the outputs they observe.
      this.activeObservations = [];
      // "from domain, to domain, name in the to domain" of each topic a drawn
      // domain bridge carries -> the input and output port ids of its pair.
      this.bridgePairs = new Map();
      // The mode's structure.
      this.structureRoot = null;
      // Deepest design level drawn inside a top-level component: the root is
      // level 0, and an entity at the limit is drawn as a box with its
      // boundary ports, its inside left out.
      this.componentDepth =
        typeof options.componentDepth === "function"
          ? (component) => Math.max(1, options.componentDepth(component))
          : () => Infinity;
      // Top-level entities left out of the drawing.
      this.hiddenIds = options.hiddenIds || new Set();
      // Entities whose inside the limit leaves out, and parent id of every
      // entity in the structure, drawn or not.
      this.collapsedIds = new Set();
      this.parentOf = new Map();
      // Box id -> scale step its sizes are drawn at.
      this.steps = new Map();
      // Box id -> title text, and its lines at the size the layout gave it.
      this.titles = new Map();
      this.titleLayouts = new Map();
      // Measured bit rate of each output (`<node path>|<topic>`) and of each
      // topic; null while the links are drawn at their plain width.
      this.linkLoads = null;
      this.linkPeaks = new Map();
      this.topicLoads = null;
      // Measured links per topic; null while their transports are not marked.
      this.linkTransports = null;
      // Scale step of the links the load legend draws its samples for, and
      // the zoom it was drawn at; the legend lies over the canvas, outside
      // the zoom layer.
      this.loadLegendStep = 0;
      this.loadLegendZoom = null;
      this.loadLegend = null;

      // Settles once the first layout is drawn.
      this.ready = this.init();
    }

    async init() {
      await this.initElk();
      await this.loadAndRender();
    }

    async loadAndRender() {
      try {
        const loaded = await this.loadModeData(this.options.mode);
        const data = this.hiddenIds.size
          ? {
              ...loaded,
              children: (loaded.children || []).filter(
                (child) => !this.hiddenIds.has(String(child.unique_id)),
              ),
            }
          : loaded;
        this.structureRoot = data;
        const elkGraph = this.transformDataToElk(data);
        await this.layoutAndRenderNodeDiagram(elkGraph);
      } catch (error) {
        console.error("Error loading node diagram:", error);
        this.showError(`Error loading node diagram: ${error.message}`);
      }
    }

    // ── Data transformation ─────────────────────────────────────────────────────

    transformDataToElk(root) {
      this._indexDomainIds(root);
      root = this._routeDomainBridges(root);
      this.linkPorts = SD.structure.portsById(root);
      this._indexGateways(root);
      this.elementData.clear();
      this.portToEdges.clear();
      this.portToNode.clear();
      this.collapsedIds.clear();
      this.titles.clear();
      this.titleLayouts.clear();
      this._indexParents(root);
      this._indexDomains(root);
      this._indexSteps(root);
      // A root with boundary ports is a subsystem: its interface ports sit on
      // its box, labelled outside with the topic each one is bound to.
      const isSubsystem =
        (root.in_ports || []).length + (root.out_ports || []).length > 0;

      const addPorts = (node, ports, side, style, labelOf) => {
        (ports || []).forEach((port) => {
          if (!port.unique_id) return;
          const portId = String(port.unique_id);
          const text = labelOf(port) || port.name || "Port";
          this.elementData.set(portId, port);
          this.portToNode.set(portId, node.id);
          node.ports.push({
            id: portId,
            width: style.portSize,
            height: style.portSize,
            properties: { "org.eclipse.elk.port.side": side },
            labels: [
              {
                text,
                width: this.measureTextWidth(text, style.portLabelFontSz),
                height: style.portSize,
              },
            ],
          });
        });
      };

      const convertNode = (instance, depth = 0, limit = Infinity) => {
        if (!instance?.unique_id) return null;
        if (depth === 1) limit = this.componentDepth(instance);
        // An entity drawn without its inside shows the global topics its
        // nodes publish and subscribe.
        if (instance.children?.length > 0 && depth >= limit)
          instance = this._withInnerGlobalPorts(instance);
        instance = this._withObservedSummary(instance);

        const nodeId = String(instance.unique_id);
        const style = this._styleOf(nodeId);
        this.elementData.set(nodeId, instance);

        const containerTarget = this.getContainerTarget(instance);
        const maxPorts = Math.max(
          (instance.in_ports || []).length,
          (instance.out_ports || []).length,
        );
        const nodeHeight = Math.max(
          style.nodeBaseH,
          style.nodeBaseH +
            maxPorts * (style.portSize + style.portSpacing * 2) +
            (containerTarget ? style.badgeH + style.badgePad : 0) +
            this._gatewayIconReserve(instance, style),
        );

        const title = this._titleOf(instance);
        this.titles.set(nodeId, title);
        const width = this.calculateNodeWidth(instance, style, title, depth);
        const titleLayout = this._layoutTitle(
          title,
          style.fontSize,
          width - style.badgePad * 2,
          isBoldTitle(depth, instance.entity_type),
        );

        const node = {
          id: nodeId,
          labels: [
            { text: instance.namespace || "" },
            { text: instance.name || nodeId || "Unnamed" },
          ],
          namespace: instance.namespace || "",
          width,
          height: nodeHeight + this._titleOverflow(titleLayout, style) * 2,
          children: [],
          ports: [],
          properties: {
            "org.eclipse.elk.portConstraints": "FIXED_SIDE",
            "org.eclipse.elk.nodeLabels.placement": "H_CENTER V_TOP",
            "org.eclipse.elk.portLabels.placement": "INSIDE",
            "org.eclipse.elk.portAlignment.default": "CENTER",
            "org.eclipse.elk.spacing.portPort": String(style.portSpacing),
            "org.eclipse.elk.spacing.nodeNode": String(style.nodeSpacing),
            ...edgeSpacing(style),
            "org.eclipse.elk.padding": `[top=${style.elkPadding},left=${style.elkPadding},bottom=${style.elkPadding},right=${style.elkPadding}]`,
          },
        };

        const interfaceBox = isSubsystem && depth === 0;
        if (interfaceBox)
          node.properties["org.eclipse.elk.portLabels.placement"] = "OUTSIDE";
        const labelOf = interfaceBox ? topicName : (port) => port.name;
        addPorts(node, instance.in_ports, "WEST", style, labelOf);
        addPorts(node, instance.out_ports, "EAST", style, labelOf);
        // A domain bridge keeps the input and output of each topic on one row.
        // ELK indexes ports clockwise: east ports top to bottom, then west
        // ports bottom to top.
        if (instance.domain_bridge) {
          node.properties["org.eclipse.elk.portConstraints"] = "FIXED_ORDER";
          const count = node.ports.length;
          node.ports.forEach((port, index) => {
            const east =
              port.properties["org.eclipse.elk.port.side"] === "EAST";
            const row = east ? index - (count >> 1) : index;
            port.properties["org.eclipse.elk.port.index"] = String(
              east ? row : count - 1 - row,
            );
          });
        }

        // The inside of an entity at the limit, children and the links joining
        // their ports, stays out of the graph.
        const inside = depth < limit;
        if (instance.children?.length > 0) {
          if (!inside) this.collapsedIds.add(nodeId);
          else {
            node.children = instance.children
              .map((child) => convertNode(child, depth + 1, limit))
              .filter(Boolean);
            if (node.children.length > 0) {
              delete node.width;
              delete node.height;
            }
          }
        }
        if (!node.children.length) this.titleLayouts.set(nodeId, titleLayout);

        if (instance.links && inside) {
          const linkedPairs = new Set();
          node.edges = instance.links
            .map((link) => {
              if (!link.from_port_id || !link.to_port_id) return null;
              const edgeId = link.unique_id;
              this.elementData.set(
                edgeId,
                SD.structure.linkView(link, this.linkPorts),
              );

              const fromId = String(link.from_port_id);
              const toId = String(link.to_port_id);

              if (!this.portToEdges.has(fromId))
                this.portToEdges.set(fromId, []);
              this.portToEdges.get(fromId).push(edgeId);
              if (!this.portToEdges.has(toId)) this.portToEdges.set(toId, []);
              this.portToEdges.get(toId).push(edgeId);

              const properties = {};
              const pair = `${this.portToNode.get(fromId)}>${this.portToNode.get(toId)}`;
              if (!linkedPairs.has(pair)) {
                linkedPairs.add(pair);
                properties["org.eclipse.elk.layered.priority.direction"] =
                  String(PEER_LINK_PRIORITY);
              }

              return {
                id: edgeId,
                sources: [fromId],
                targets: [toId],
                properties,
              };
            })
            .filter(Boolean);
        }

        return node;
      };

      const rootNode = convertNode(root);
      if (rootNode) {
        delete rootNode.width;
        delete rootNode.height;
        if (!rootNode.id) rootNode.id = "root";
      }
      this._injectRemapHub(rootNode);
      this._addObservationEdges(rootNode);
      // A subsystem is one launch unit; its instance is not clustered.
      if (!isSubsystem) this._groupByComputeUnit(rootNode, root);
      this._buildGlobalTopicIndex();
      // ELK lays out ports of child nodes only, so a root with boundary ports
      // is placed inside a bare graph.
      if (rootNode?.ports.length)
        return { id: CANVAS_ID, children: [rootNode], edges: [] };
      return rootNode;
    }

    // Layout-only edge from the box holding each observed output to the box
    // holding its observer, between the two boxes side by side in the graph
    // holding both, so an observer is placed downstream of what it observes.
    // Each pair of boxes counts once, as a link does: a pair already linked
    // gets no edge, the others one edge of the link priority. They are never
    // drawn.
    _addObservationEdges(rootNode) {
      if (!rootNode) return;
      const boxes = new Map();
      const index = (node) => {
        boxes.set(node.id, node);
        (node.children || []).forEach(index);
      };
      index(rootNode);
      const ancestry = (id) => {
        const chain = [];
        for (let at = id; at; at = this.parentOf.get(at)) chain.unshift(at);
        return chain;
      };
      const drawnBox = (id) => {
        for (let at = id; at; at = this.parentOf.get(at))
          if (boxes.has(at)) return at;
        return null;
      };
      const added = new Set();
      const place = (source, target) => {
        if (!source || !target || source === target) return;
        const from = ancestry(source);
        const to = ancestry(target);
        let depth = 0;
        while (
          depth < from.length &&
          depth < to.length &&
          from[depth] === to[depth]
        )
          depth++;
        const holder = boxes.get(from[depth - 1]);
        const fromBox = from[depth];
        const toBox = to[depth];
        if (!holder || !fromBox || !toBox) return;
        const id = `__observes__${fromBox}__${toBox}`;
        if (added.has(id)) return;
        added.add(id);
        holder.edges = holder.edges || [];
        const linked = holder.edges.some(
          (edge) =>
            this.portToNode.get(String(edge.sources?.[0])) === fromBox &&
            this.portToNode.get(String(edge.targets?.[0])) === toBox,
        );
        if (linked) return;
        holder.edges.push({
          id,
          sources: [fromBox],
          targets: [toBox],
          properties: {
            "org.eclipse.elk.layered.priority.direction":
              String(PEER_LINK_PRIORITY),
          },
        });
      };
      for (const [drawnId, drawnData] of this.elementData) {
        if (!drawnData?.observed || !this.portToNode.has(drawnId)) continue;
        const target = this.portToNode.get(drawnId);
        this._observedMembers(drawnId).forEach(({ id: portId, data }) =>
          (data.connected_ids || []).forEach((sourceId) => {
            const source = drawnBox(this.portOwner.get(String(sourceId)));
            // An output of another domain reaches the observer through its bridge.
            const from = this.portDomain.get(String(sourceId));
            const to = this.portDomain.get(String(portId));
            const pair =
              from && to && from !== to && data.topic?.length
                ? this.bridgePairs.get(`${from}\u0000${to}\u0000${data.topic}`)
                : null;
            const bridge = pair && this.portToNode.get(pair.in);
            if (bridge) {
              place(source, bridge);
              place(bridge, target);
            } else place(source, target);
          }),
        );
      }
    }

    // Copy of the root whose bridged links pass through their domain bridge.
    // A bridge is drawn once per direction it carries topics in; each box has
    // an input and an output per topic, and a link between the two domains is
    // one link into the box and one out of it.
    _routeDomainBridges(root) {
      this.bridgePairs.clear();
      const bridges = (root?.domain_bridges || [])
        .map((bridge) => ({ ...bridge, topics: carriedBy(bridge) }))
        .filter((bridge) => bridge.topics.length);
      if (!bridges.length || !root.children?.length) return root;

      const unitDomain = new Map(
        (root.compute_units || []).map((unit) => [
          unit.name,
          unit.communication_domain,
        ]),
      );
      const portDomain = new Map();
      root.children.forEach((child) =>
        [...(child.in_ports || []), ...(child.out_ports || [])].forEach(
          (port) =>
            portDomain.set(
              String(port.unique_id),
              unitDomain.get(child.compute_unit),
            ),
        ),
      );
      // "domain, topic" of each observer input: a bridge carries it on no link.
      const observedNames = new Set();
      const walkObserved = (instance, domain) => {
        (instance?.in_ports || []).forEach((port) => {
          if (port.observed && port.topic?.length)
            observedNames.add(`${domain}\u0000${port.topic}`);
        });
        (instance?.children || []).forEach((child) =>
          walkObserved(child, domain),
        );
      };
      root.children.forEach((child) =>
        walkObserved(child, unitDomain.get(child.compute_unit)),
      );

      const children = [...root.children];
      const sourcePorts = SD.structure.portsById(root);
      let links = (root.links || []).map((link) =>
        SD.structure.linkView(link, sourcePorts),
      );
      bridges.forEach((bridge) => {
        const index = children.findIndex((c) => c.path === bridge.node);
        if (index < 0) return;
        const instance = children[index];
        const label = (name) => this._domainLabel(name);
        // Carried entry by direction and by its name in either domain.
        const carried = new Map();
        bridge.topics.forEach((entry) =>
          [entry.topic, entry.far_name].filter(Boolean).forEach((name) => {
            const key = `${entry.from}\u0000${entry.to}\u0000${name}`;
            if (!carried.has(key)) carried.set(key, entry);
          }),
        );
        // Box of one direction: its id and the port pair of each topic.
        const boxes = new Map();
        const boxOf = (entry) => {
          const direction = `${entry.from}>${entry.to}`;
          if (!boxes.has(direction))
            boxes.set(direction, {
              id: boxes.size
                ? `${instance.unique_id}__${direction}`
                : String(instance.unique_id),
              direction: `${label(entry.from)} \u2192 ${label(entry.to)}`,
              tones: [entry.from, entry.to].map((domain) =>
                (bridge.domains || []).findIndex((d) => d.name === domain),
              ),
              pairs: new Map(),
            });
          return boxes.get(direction);
        };
        const pairOf = (entry) => {
          const box = boxOf(entry);
          if (!box.pairs.has(entry.topic)) {
            // Each port names the topic in its own domain.
            const port = (side, peer) => ({
              unique_id: `__bridge_${side}__${box.id}__${entry.topic}`,
              bridge_peer: `__bridge_${peer}__${box.id}__${entry.topic}`,
              name:
                side === "out" && entry.far_name ? entry.far_name : entry.topic,
              message_type: entry.message_type,
              topic: (side === "out" && entry.far_name
                ? entry.far_name
                : entry.topic
              )
                .split("/")
                .filter(Boolean),
              communication_domain: side === "in" ? entry.from : entry.to,
              domain_bridge: bridge.name,
              ...(entry.debug ? { debug_bridged: true } : {}),
            });
            box.pairs.set(entry.topic, {
              in: port("in", "out"),
              out: port("out", "in"),
            });
            this.bridgePairs.set(
              `${entry.from}\u0000${entry.to}\u0000${entry.far_name || entry.topic}`,
              {
                in: `__bridge_in__${box.id}__${entry.topic}`,
                out: `__bridge_out__${box.id}__${entry.topic}`,
              },
            );
          }
          return box.pairs.get(entry.topic);
        };
        const fed = new Set();
        const routed = [];
        links.forEach((link) => {
          const from = portDomain.get(String(link.from_port_id));
          const to = portDomain.get(String(link.to_port_id));
          const entry = carried.get(`${from}\u0000${to}\u0000${link.topic}`);
          if (!entry) {
            routed.push(link);
            return;
          }
          const pair = pairOf(entry);
          const mark = {
            domain_bridge: bridge.name,
            communication_domains: `${label(entry.from)} \u2192 ${label(entry.to)}`,
            ...(entry.debug ? { debug_bridged: true } : {}),
          };
          // Several subscribers of one publisher share the link into the bridge.
          const feed = `${link.from_port_id}>${entry.topic}`;
          if (!fed.has(feed)) {
            fed.add(feed);
            routed.push({
              ...link,
              ...mark,
              unique_id: `${link.unique_id}__into_bridge`,
              to_port_id: pair.in.unique_id,
            });
          }
          routed.push({
            ...link,
            ...mark,
            unique_id: `${link.unique_id}__out_of_bridge`,
            topic: entry.far_name || entry.topic,
            from_port_id: pair.out.unique_id,
          });
        });
        links = routed;
        // A carried topic on no link, a global topic or a declared rename,
        // joins the global topic of each domain on its ports; one an observer
        // reads joins the observation lines.
        bridge.topics.forEach((entry) => {
          if (boxOf(entry).pairs.has(entry.topic)) return;
          const pair = pairOf(entry);
          const name = entry.far_name || entry.topic;
          if (observedNames.has(`${entry.to}\u0000${name}`)) return;
          pair.in.is_global = true;
          pair.out.is_global = true;
        });
        const drawn = [...boxes.values()].map((box) => {
          const ports = [...box.pairs.values()];
          const drawnBox = {
            ...instance,
            unique_id: box.id,
            domain_bridge: {
              type: bridge.type,
              direction: box.direction,
              tones: box.tones,
            },
            communication_domains: box.direction,
            in_ports: ports.map((pair) => pair.in),
            out_ports: ports.map((pair) => pair.out),
          };
          // A bridge joins two domains: its ports carry theirs.
          delete drawnBox.communication_domain;
          return drawnBox;
        });
        if (drawn.length) children.splice(index, 1, ...drawn);
      });
      return { ...root, children, links };
    }

    // Node path -> peripherals it is a gateway of: the hardware the node talks to.
    _indexGateways(root) {
      this.gateways = new Map();
      (root?.peripherals || []).forEach((peripheral) => {
        (peripheral?.nodes || []).forEach((path) => {
          if (!this.gateways.has(path)) this.gateways.set(path, []);
          this.gateways.get(path).push(peripheral.name);
        });
      });
    }

    _indexParents(root) {
      this.parentOf.clear();
      const walk = (instance) => {
        (instance?.children || []).forEach((child) => {
          if (child?.unique_id && instance.unique_id)
            this.parentOf.set(
              String(child.unique_id),
              String(instance.unique_id),
            );
          walk(child);
        });
      };
      walk(root);
    }

    // Identifier of each communication domain the system, its units and
    // bridges declare.
    _indexDomainIds(root) {
      this.domainIds.clear();
      (root?.communication_domains || []).forEach((domain) => {
        if (Number.isInteger(domain.id))
          this.domainIds.set(domain.name, domain.id);
      });
      (root?.compute_units || []).forEach((unit) => {
        if (Number.isInteger(unit.domain_id))
          this.domainIds.set(unit.communication_domain, unit.domain_id);
      });
      (root?.domain_bridges || []).forEach((bridge) =>
        (bridge.domains || []).forEach((domain) => {
          if (Number.isInteger(domain.id) && !this.domainIds.has(domain.name))
            this.domainIds.set(domain.name, domain.id);
        }),
      );
    }

    // "name (id)" of a domain with an identifier, its name without one.
    _domainLabel(domain) {
      return SD.domainLabel(domain, this.domainIds.get(domain));
    }

    // Communication domain of every instance, port and link, from the nearest
    // instance declaring one, with its identifier when it has one. A name is
    // unique within its domain, so a topic is identified by its domain and its
    // name. Nodes publishing each global topic are indexed by its key.
    _indexDomains(root) {
      this.portDomain.clear();
      this.portOwner.clear();
      this.outerPortOf.clear();
      this.globalSources = new Map();
      const place = (element, domain) => {
        element.communication_domain = domain;
        if (this.domainIds.has(domain))
          element.domain_id = this.domainIds.get(domain);
      };
      const walk = (instance, inherited) => {
        const domain = instance?.communication_domain || inherited;
        if (domain && instance !== root) place(instance, domain);
        [...(instance?.in_ports || []), ...(instance?.out_ports || [])].forEach(
          (port) => {
            const own = port.communication_domain || domain;
            if (!own || !port.unique_id) return;
            this.portDomain.set(String(port.unique_id), own);
            place(port, own);
          },
        );
        [...(instance?.in_ports || []), ...(instance?.out_ports || [])].forEach(
          (port) => {
            if (!port.unique_id || !instance.unique_id) return;
            this.portOwner.set(
              String(port.unique_id),
              String(instance.unique_id),
            );
          },
        );
        const ownOutputs = new Set(
          (instance?.out_ports || []).map((port) => String(port.unique_id)),
        );
        (instance?.links || []).forEach((link) => {
          const from = String(link.from_port_id ?? "");
          const to = String(link.to_port_id ?? "");
          if (from && ownOutputs.has(to) && !this.outerPortOf.has(from))
            this.outerPortOf.set(from, to);
        });
        if (instance?.entity_type === "node")
          (instance.out_ports || []).forEach((port) => {
            if (!this._isGlobalPort(port)) return;
            const key = this._globalTopicKey(port.unique_id, port);
            if (!this.globalSources.has(key))
              this.globalSources.set(key, new Set());
            this.globalSources.get(key).add(String(instance.unique_id));
          });
        (instance?.children || []).forEach((child) => walk(child, domain));
        (instance?.links || []).forEach((link) => {
          const from = this.portDomain.get(String(link.from_port_id));
          const to = this.portDomain.get(String(link.to_port_id));
          if (from && from === to) place(link, from);
        });
      };
      walk(root, "");
    }

    // Scale step of every drawn box. A childless box sits at step 0; a box
    // holding others takes its step from the count of childless boxes inside,
    // at least one above the boxes directly inside. A box is then lifted to
    // within STEP_DROP_LIMIT of the box holding it.
    _indexSteps(root) {
      this.steps.clear();
      const limitOf = (instance, depth, limit) =>
        depth === 1 ? this.componentDepth(instance) : limit;
      const drawnChildren = (instance, depth, limit) =>
        depth < limit
          ? (instance.children || []).filter((child) => child?.unique_id)
          : [];
      const rise = (instance, depth, limit = Infinity) => {
        limit = limitOf(instance, depth, limit);
        const id = String(instance.unique_id);
        const children = drawnChildren(instance, depth, limit);
        if (!children.length) {
          this.steps.set(id, 0);
          return 1;
        }
        let leaves = 0;
        let inner = 0;
        children.forEach((child) => {
          leaves += rise(child, depth + 1, limit);
          inner = Math.max(inner, this.steps.get(String(child.unique_id)));
        });
        this.steps.set(
          id,
          Math.max(
            inner + 1,
            this.scaleStepOf(Math.pow(leaves, STEP_WEIGHT_EXPONENT)),
          ),
        );
        return leaves;
      };
      const settle = (instance, depth, floor, limit = Infinity) => {
        limit = limitOf(instance, depth, limit);
        const id = String(instance.unique_id);
        const step = Math.max(this.steps.get(id), floor);
        this.steps.set(id, step);
        drawnChildren(instance, depth, limit).forEach((child) =>
          settle(child, depth + 1, step - STEP_DROP_LIMIT, limit),
        );
      };
      if (root?.unique_id) {
        rise(root, 0);
        settle(root, 0, 0);
      }
      this.maxStep = Math.max(0, ...this.steps.values());
    }

    _stepOf(id) {
      return this.steps.get(id) ?? 0;
    }

    _styleOf(id) {
      return this.getLayerStyle(this._stepOf(id));
    }

    // Global ports carry no link, so the topic name is the only thing that groups
    // them. Ports that inherited is_global through a reference chain are members
    // of the group, but only the ports of the boxes drawn without an inside, the
    // nodes and the entities cut at the depth limit, are endpoints of the topic star.
    _buildGlobalTopicIndex() {
      this.globalTopics.clear();

      for (const [id, data] of this.elementData) {
        if (!this._isGlobalPort(data)) continue;
        if (!this.portToNode.has(id)) continue;

        const topicKey = this._globalTopicKey(id, data);
        let entry = this.globalTopics.get(topicKey);
        if (!entry) {
          entry = {
            topic: data.topic,
            communication_domain: data.communication_domain || "",
            members: [],
            publishers: [],
            subscribers: [],
          };
          this.globalTopics.set(topicKey, entry);
        }
        entry.members.push(id);

        const ownerId = this.portToNode.get(id);
        const owner = this.elementData.get(ownerId);
        if (owner?.entity_type !== "node" && !this.collapsedIds.has(ownerId))
          continue;
        const direction = this._getPortDirection(id);
        if (direction === "downstream") entry.publishers.push(id);
        else if (direction === "upstream") entry.subscribers.push(id);
      }
    }

    // Copy of an entity with one global port per domain, topic and side its
    // nodes use; each port stands for the node ports it gathers. An input
    // shows only for a topic a node outside the entity publishes in its domain.
    // The observer inputs of its nodes gather the same way, one per domain and
    // topic a node outside the entity publishes.
    _withInnerGlobalPorts(instance) {
      const gathered = { in_ports: new Map(), out_ports: new Map() };
      const observed = new Map();
      const innerNodes = new Set();
      const walk = (inst) => {
        if (inst?.entity_type === "node") {
          innerNodes.add(String(inst.unique_id));
          (inst.in_ports || []).forEach((port) => {
            if (!port.observed || !port.topic?.length) return;
            const domain = this.portDomain.get(String(port.unique_id)) || "";
            const key = `${domain}\u0000${port.topic}`;
            if (!observed.has(key))
              observed.set(key, {
                domain,
                port,
                inner: [],
                sources: new Set(),
              });
            const entry = observed.get(key);
            entry.inner.push({
              name: port.name || "Port",
              path: port.port_path || "",
            });
            (port.connected_ids || []).forEach((id) =>
              entry.sources.add(String(id)),
            );
          });
          Object.entries(gathered).forEach(([side, ports]) =>
            (inst[side] || []).forEach((port) => {
              if (!this._isGlobalPort(port)) return;
              const domain = this.portDomain.get(String(port.unique_id)) || "";
              const key = `${domain}\u0000${port.topic}`;
              if (!ports.has(key)) ports.set(key, { domain, port, inner: [] });
              ports.get(key).inner.push({
                name: port.name || "Port",
                path: port.port_path || "",
              });
            }),
          );
        }
        (inst?.children || []).forEach(walk);
      };
      (instance.children || []).forEach(walk);
      gathered.in_ports.forEach((_, key) => {
        const sources = this.globalSources?.get(key) || new Set();
        if (![...sources].some((id) => !innerNodes.has(id)))
          gathered.in_ports.delete(key);
      });
      const ownerId = String(instance.unique_id);
      const portsOf = (side) =>
        [...gathered[side].entries()]
          .sort(([a], [b]) => a.localeCompare(b))
          .map(([, { domain, port, inner }]) => {
            const id = `__global_${side}__${ownerId}__${domain}__${port.topic.slice(1)}`;
            if (domain) this.portDomain.set(id, domain);
            return {
              unique_id: id,
              name: `${port.topic}`,
              message_type: port.message_type,
              role: port.role,
              topic: port.topic,
              is_global: true,
              communication_domain: port.communication_domain,
              domain_id: port.domain_id,
              port_path: instance.path || "",
              inner_ports: inner,
            };
          });
      const observedPorts = [...observed.entries()]
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([, { domain, port, inner, sources }]) => ({
          domain,
          port,
          inner,
          sources: [...sources].filter(
            (id) => !innerNodes.has(this.portOwner.get(id)),
          ),
        }))
        .filter(({ sources }) => sources.length)
        .map(({ domain, port, inner, sources }) => {
          const id = `__observed__${ownerId}__${domain}__${port.topic.slice(1)}`;
          if (domain) this.portDomain.set(id, domain);
          return {
            unique_id: id,
            name: `${port.topic}`,
            message_type: port.message_type,
            role: port.role,
            topic: port.topic,
            observed: true,
            connected_ids: sources,
            communication_domain: port.communication_domain,
            domain_id: port.domain_id,
            port_path: instance.path || "",
            inner_ports: inner,
          };
        });
      const inPorts = [...portsOf("in_ports"), ...observedPorts];
      const outPorts = portsOf("out_ports");
      if (!inPorts.length && !outPorts.length) return instance;
      return {
        ...instance,
        in_ports: [...(instance.in_ports || []), ...inPorts],
        out_ports: [...(instance.out_ports || []), ...outPorts],
      };
    }

    // Copy of a box whose observer inputs show as one port standing for all
    // of them; the box keeps a single observer input as it is.
    _withObservedSummary(instance) {
      const ports = instance.in_ports || [];
      const observed = ports.filter((port) => port.observed && port.unique_id);
      if (observed.length < 2) return instance;
      return {
        ...instance,
        in_ports: [
          ...ports.filter((port) => !observed.includes(port)),
          {
            unique_id: `__observed_summary__${instance.unique_id}`,
            name: `observed ×${observed.length}`,
            message_type: "observed topics",
            observed: true,
            observed_members: observed,
            port_path: instance.path || "",
          },
        ],
      };
    }

    // Observer inputs drawn port `portId` stands for, with their data.
    _observedMembers(portId) {
      const data = this.elementData.get(String(portId));
      if (!data?.observed) return [];
      return data.observed_members
        ? data.observed_members.map((member) => ({
            id: String(member.unique_id),
            data: member,
          }))
        : [{ id: String(portId), data }];
    }

    // A remap owns the topic of the port it rewrites, so it takes the global key's
    // place; those ports belong to the remap hub instead.
    _isGlobalPort(portData) {
      return (
        portData?.is_global === true &&
        portData.is_remapped !== true &&
        portData.topic?.length > 0
      );
    }

    _globalTopicOf(portData) {
      if (!this._isGlobalPort(portData)) return null;
      const key = this._globalTopicKey(portData.unique_id, portData);
      return this.globalTopics.get(key) || null;
    }

    // A global topic is one per communication domain and name.
    _globalTopicKey(portId, portData) {
      const domain = this.portDomain.get(String(portId)) || "";
      return `${domain}\u0000${portData.topic}`;
    }

    getContainerTarget(data) {
      if (!data) return "";
      return data.launcher?.container_target || "";
    }

    _injectRemapHub(rootNode) {
      // Only collect boundary ports of top-level modules — inner ports also receive
      // is_remapped=true via _force_remap_port reference-chain propagation, so we
      // must restrict to ports whose parent node is a direct child of rootNode.
      const topLevelNodeIds = new Set(
        (rootNode?.children || []).map((c) => c.id),
      );
      // A port linked to a boundary port of the root shows its topic there.
      const boundaryIds = new Set((rootNode?.ports || []).map((p) => p.id));
      const reachesBoundary = (id) =>
        (this.portToEdges.get(id) || []).some((edgeId) => {
          const edge = this.elementData.get(edgeId);
          return (
            boundaryIds.has(String(edge?.from_port_id)) ||
            boundaryIds.has(String(edge?.to_port_id))
          );
        });
      const remappedPortEntries = [];
      for (const [id, data] of this.elementData) {
        if (
          data.is_remapped === true &&
          topLevelNodeIds.has(this.portToNode.get(id)) &&
          !reachesBoundary(id)
        ) {
          remappedPortEntries.push({ id, data });
        }
      }
      if (remappedPortEntries.length === 0 || !rootNode) return;

      // The hub is drawn at the step of the largest box beside it.
      const remapNodeId = "__remap_hub__";
      this.steps.set(
        remapNodeId,
        Math.max(
          0,
          ...(rootNode.children || []).map((c) => this._stepOf(c.id)),
        ),
      );
      const style = this._styleOf(remapNodeId);

      this.elementData.set(remapNodeId, {
        unique_id: remapNodeId,
        name: "Remap Hub",
        namespace: "System Remaps",
        entity_type: "remap_hub",
      });

      const hubNode = {
        id: remapNodeId,
        labels: [{ text: "System Remaps" }, { text: "Remap Hub" }],
        namespace: "System Remaps",
        width: 0,
        height: 0,
        children: [],
        ports: [],
        properties: {
          "org.eclipse.elk.portConstraints": "FIXED_SIDE",
          "org.eclipse.elk.nodeLabels.placement": "H_CENTER V_TOP",
          "org.eclipse.elk.portLabels.placement": "INSIDE",
          "org.eclipse.elk.portAlignment.default": "CENTER",
          "org.eclipse.elk.spacing.portPort": String(style.portSpacing),
          "org.eclipse.elk.spacing.nodeNode": String(style.nodeSpacing),
          "org.eclipse.elk.padding": `[top=${style.elkPadding},left=${style.elkPadding},bottom=${style.elkPadding},right=${style.elkPadding}]`,
        },
      };

      let maxTopicW = 0;
      remappedPortEntries.forEach(({ id, data }) => {
        const hubPortId = `__remap_hub_port__${id}`;
        const topicName = data.topic?.length
          ? data.topic
          : data.name || "unknown";
        maxTopicW = Math.max(
          maxTopicW,
          this.measureTextWidth(topicName, style.portLabelFontSz),
        );

        this.elementData.set(hubPortId, {
          unique_id: hubPortId,
          name: topicName,
          is_remap_hub_port: true,
          original_port_id: id,
          topic: data.topic,
          message_type: data.message_type || "remap",
        });
        this.portToNode.set(hubPortId, remapNodeId);

        hubNode.ports.push({
          id: hubPortId,
          width: style.portSize,
          height: style.portSize,
          properties: { "org.eclipse.elk.port.side": "WEST" },
          labels: [
            {
              text: topicName,
              width: this.measureTextWidth(topicName, style.portLabelFontSz),
              height: style.portSize,
            },
          ],
        });
      });

      const innerPad = style.portSize * 3;
      hubNode.width = Math.max(
        style.nodeWidth,
        maxTopicW + innerPad,
        this.measureTextWidth("Remap Hub", style.fontSize) * BOLD_WIDTH_FACTOR +
          innerPad,
      );
      const hubTitle = { caption: "System Remaps", tokens: ["Remap Hub"] };
      this.titles.set(remapNodeId, hubTitle);
      this.titleLayouts.set(
        remapNodeId,
        this._layoutTitle(hubTitle, style.fontSize, hubNode.width, true),
      );
      hubNode.height = Math.max(
        style.nodeBaseH,
        style.nodeBaseH +
          remappedPortEntries.length * (style.portSize + style.portSpacing * 2),
      );

      if (!rootNode.children) rootNode.children = [];
      rootNode.children.push(hubNode);

      if (!rootNode.edges) rootNode.edges = [];
      remappedPortEntries.forEach(({ id }) => {
        const hubPortId = `__remap_hub_port__${id}`;
        const edgeId = `__remap_edge__${id}`;
        const sources = [id];
        const targets = [hubPortId];

        this.elementData.set(edgeId, {
          unique_id: edgeId,
          from_port_id: sources[0],
          to_port_id: targets[0],
          is_remap_edge: true,
        });
        [sources[0], targets[0]].forEach((portId) => {
          if (!this.portToEdges.has(portId)) this.portToEdges.set(portId, []);
          this.portToEdges.get(portId).push(edgeId);
        });
        rootNode.edges.push({ id: edgeId, sources, targets, properties: {} });
      });
    }

    // Top-level components are wrapped in one dashed cluster per compute unit,
    // declared units first in declaration order. A cluster carries no ports:
    // links inside one unit belong to its cluster, links across units stay at
    // the root and are routed across the cluster boundary. A unit in a
    // communication domain shows it over its name, and a link between units
    // of two domains carries both, with the domain bridge its topic crosses by.
    _groupByComputeUnit(rootNode, root) {
      if (!rootNode?.children?.length) return;

      const declared = new Map(
        (root.compute_units || [])
          .filter((unit) => unit?.name)
          .map((unit) => [unit.name, unit]),
      );
      const unitOf = (nodeId) =>
        this.elementData.get(nodeId)?.compute_unit || "";
      // Communication domain of a unit, "" of a unit in none.
      const domainNameOf = (name) => {
        const domain = declared.get(name)?.communication_domain;
        return typeof domain === "string" ? domain : "";
      };
      // "main (1)" of a unit in a communication domain with an identifier,
      // "main" without one, "" of a unit in none.
      const domainOf = (name) => this._domainLabel(domainNameOf(name));

      // Domain bridge that carries a topic between the domains of two units,
      // under its name in either domain.
      const bridgeOf = (fromUnit, toUnit, topic) => {
        const from = domainNameOf(fromUnit);
        const to = domainNameOf(toUnit);
        const bridge = (root.domain_bridges || []).find((entry) =>
          carriedBy(entry).some(
            (t) =>
              t.from === from &&
              t.to === to &&
              (t.topic === topic || t.far_name === topic),
          ),
        );
        return bridge?.name || "";
      };

      const membersByUnit = new Map();
      for (const name of declared.keys()) membersByUnit.set(name, []);
      const ungrouped = [];
      rootNode.children.forEach((child) => {
        const unit = unitOf(child.id);
        if (!unit) {
          ungrouped.push(child);
          return;
        }
        if (!membersByUnit.has(unit)) membersByUnit.set(unit, []);
        membersByUnit.get(unit).push(child);
      });
      if ([...membersByUnit.values()].every((m) => m.length === 0)) return;

      // A cluster is drawn at the step of the root it sits in.
      const rootStep = this._stepOf(rootNode.id);
      const style = this.getLayerStyle(rootStep);
      const clusterByUnit = new Map();
      const clusters = [];
      for (const [name, members] of membersByUnit) {
        if (members.length === 0) continue;
        const unit = declared.get(name) || { name };
        const clusterId = `__compute_unit__${name}`;
        const kind =
          unit.kind || (declared.has(name) ? "onboard" : "undeclared");
        this.elementData.set(clusterId, {
          unique_id: clusterId,
          name,
          namespace: kind,
          entity_type: "compute_unit",
          kind,
          description: unit.description || "",
          ...(domainNameOf(name)
            ? {
                communication_domain: domainNameOf(name),
                ...(this.domainIds.has(domainNameOf(name))
                  ? { domain_id: this.domainIds.get(domainNameOf(name)) }
                  : {}),
              }
            : {}),
          members: members.map((m) => this.elementData.get(m.id)?.name || m.id),
        });
        this.steps.set(clusterId, rootStep);
        this.titles.set(clusterId, {
          caption: domainOf(name) ? `domain ${domainOf(name)}` : "",
          tokens: [name],
        });
        const cluster = {
          id: clusterId,
          labels: [{ text: kind }, { text: name }],
          namespace: kind,
          children: members,
          edges: [],
          ports: [],
          properties: {
            "org.eclipse.elk.nodeLabels.placement": "H_CENTER V_TOP",
            // Members take their port spacing from this cluster, their parent graph.
            "org.eclipse.elk.spacing.portPort": String(style.portSpacing),
            "org.eclipse.elk.spacing.nodeNode": String(style.nodeSpacing),
            ...edgeSpacing(style),
            "org.eclipse.elk.padding": `[top=${style.elkPadding * 2},left=${style.elkPadding},bottom=${style.elkPadding},right=${style.elkPadding}]`,
          },
        };
        clusterByUnit.set(name, cluster);
        clusters.push(cluster);
      }

      // Unit of the top-level component that owns a port, through the hub ports
      // and module boundary ports alike.
      const topLevelIds = new Set(rootNode.children.map((c) => c.id));
      const unitOfPort = (portId) => {
        const owner = this.portToNode.get(String(portId));
        return owner && topLevelIds.has(owner) ? unitOf(owner) : "";
      };
      const rootEdges = [];
      (rootNode.edges || []).forEach((edge) => {
        const fromUnit = unitOfPort(edge.sources[0]);
        const toUnit = unitOfPort(edge.targets[0]);
        const cluster =
          fromUnit === toUnit ? clusterByUnit.get(fromUnit) : null;
        if (cluster) cluster.edges.push(edge);
        else rootEdges.push(edge);
        const domains = [domainOf(fromUnit), domainOf(toUnit)];
        const edgeData = this.elementData.get(edge.id);
        if (edgeData?.domain_bridge) return;
        if (edgeData && !domains.includes("") && domains[0] !== domains[1]) {
          edgeData.communication_domains = `${domains[0]} \u2192 ${domains[1]}`;
          const bridge = bridgeOf(fromUnit, toUnit, edgeData.topic);
          if (bridge) edgeData.domain_bridge = bridge;
        }
      });

      rootNode.children = [...clusters, ...ungrouped];
      rootNode.edges = rootEdges;
      // Root-level links reach into the clusters, so the root and the clusters
      // are laid out as one graph; each component keeps its own inner layout.
      // Clusters sit apart by a wide gap that carries the cross-unit links;
      // the links keep the spacing of the root's step.
      const unitGap = String(style.elkPadding);
      rootNode.properties = {
        ...(rootNode.properties || {}),
        "org.eclipse.elk.hierarchyHandling": "INCLUDE_CHILDREN",
        "org.eclipse.elk.spacing.nodeNode": unitGap,
        "org.eclipse.elk.layered.spacing.nodeNodeBetweenLayers": unitGap,
        ...edgeSpacing(style),
      };
      clusters.forEach((cluster) =>
        cluster.children.forEach((member) => {
          member.properties = {
            ...(member.properties || {}),
            "org.eclipse.elk.hierarchyHandling": "SEPARATE_CHILDREN",
          };
        }),
      );
      ungrouped.forEach((member) => {
        member.properties = {
          ...(member.properties || {}),
          "org.eclipse.elk.hierarchyHandling": "SEPARATE_CHILDREN",
        };
      });
    }

    // ── Styling / metrics ────────────────────────────────────────────────────────

    // Title of an entity, its own name the last token: a module by the
    // segments of its path, a node by its namespace segments and then its
    // name; the system root carries its name alone. Leading segments read as
    // a namespace ending in "/", the own name bare. `prefixRatio` sizes the
    // leading segments against the name; a node's name starts a line of its
    // own, `nameGap` under its namespace.
    _titleOf(instance) {
      const name = instance.name || String(instance.unique_id) || "Unnamed";
      if (instance.entity_type === "system")
        return { caption: "", tokens: [name] };
      // A domain bridge box shows the direction it carries over its name.
      if (instance.domain_bridge)
        return { caption: instance.domain_bridge.direction, tokens: [name] };
      const segmentsOf = (text) =>
        String(text || "")
          .split("/")
          .filter(Boolean);
      const path = segmentsOf(instance.path);
      const isModule = instance.entity_type === "module";
      const segments =
        isModule && path.length
          ? path
          : [...segmentsOf(instance.namespace), name];
      const last = segments.length - 1;
      return {
        caption: "",
        prefixRatio: isModule ? MODULE_PREFIX_RATIO : NODE_PREFIX_RATIO,
        nameGap: isModule ? 0 : NODE_NAME_GAP,
        nameOnOwnLine: !isModule,
        tokens: segments.map((s, i) =>
          i === last ? s : i === last - 1 ? `/${s}/` : `/${s}`,
        ),
      };
    }

    // Font size of a title token where its name is drawn at `fontSize`.
    _titleTokenSize(title, index, fontSize) {
      return index === title.tokens.length - 1
        ? fontSize
        : fontSize * (title.prefixRatio ?? 1);
    }

    _titleTokenWidth(title, index, fontSize, bold) {
      const width = this.measureTextWidth(
        title.tokens[index],
        this._titleTokenSize(title, index, fontSize),
      );
      return bold && index === title.tokens.length - 1
        ? width * BOLD_WIDTH_FACTOR
        : width;
    }

    // Pieces of a token cut after its underscores, each as long as fits
    // within `maxWidth`.
    _splitToken(text, fontSize, maxWidth, widen) {
      const fits = (piece) =>
        this.measureTextWidth(piece, fontSize) * widen <= maxWidth;
      const pieces = [];
      let piece = "";
      (text.match(/[^_]*_+|[^_]+$/g) || [text]).forEach((word) => {
        if (piece && !fits(piece + word)) {
          pieces.push(piece);
          piece = word;
        } else piece += word;
      });
      pieces.push(piece);
      return pieces;
    }

    // Lines of the title's tokens within `maxWidth`, wrapped between tokens,
    // the name at `fontSize`. A line is as tall as its largest token, and
    // `top` is its offset under the caption. With `nameOnOwnLine`, the name
    // starts a line, `gap` under the namespace. A token wider than a line
    // continues on the next after an underscore.
    _layoutTitle(title, fontSize, maxWidth, bold) {
      const last = title.tokens.length - 1;
      const gap = last > 0 ? fontSize * (title.nameGap ?? 0) : 0;
      const parts = [];
      title.tokens.forEach((token, i) => {
        const own = i === last;
        const size = this._titleTokenSize(title, i, fontSize);
        const widen = bold && own ? BOLD_WIDTH_FACTOR : 1;
        const width = this.measureTextWidth(token, size) * widen;
        if (width <= maxWidth) {
          parts.push({ text: token, own, size, width });
          return;
        }
        this._splitToken(token, size, maxWidth, widen).forEach((text) =>
          parts.push({
            text,
            own,
            size,
            width: this.measureTextWidth(text, size) * widen,
            wrapped: true,
          }),
        );
      });
      const lines = [];
      let line = null;
      let lineWidth = 0;
      parts.forEach((part) => {
        const nameStart =
          title.nameOnOwnLine &&
          part.own &&
          line &&
          !line.tokens.some((token) => token.own);
        if (
          !line ||
          part.wrapped ||
          nameStart ||
          lineWidth + part.width > maxWidth
        ) {
          line = {
            tokens: [],
            size: 0,
            width: 0,
            gapAbove: nameStart ? gap : 0,
          };
          lineWidth = 0;
          lines.push(line);
        }
        line.tokens.push({ text: part.text, own: part.own, size: part.size });
        line.size = Math.max(line.size, part.size);
        lineWidth += part.width;
        line.width = lineWidth;
      });
      let top = 0;
      lines.forEach((entry) => {
        top += entry.gapAbove;
        entry.top = top;
        top += entry.size * TITLE_LINE_HEIGHT;
      });
      const captionSize = title.caption
        ? Math.max(1, Math.round(fontSize * TITLE_CAPTION_RATIO))
        : 0;
      return {
        fontSize,
        captionSize,
        lines,
        width: Math.max(
          title.caption ? this.measureTextWidth(title.caption, captionSize) : 0,
          ...lines.map((entry) => entry.width),
        ),
        height: fontSize * 0.5 + captionSize * TITLE_LINE_HEIGHT + top,
      };
    }

    // Height of a title beyond the band a childless box keeps above its ports.
    _titleOverflow(layout, style) {
      return Math.max(0, Math.ceil(layout.height - style.nodeBaseH / 2));
    }

    // Titles of the boxes holding other boxes. Each takes a size from its own
    // width in `laidOut`; the modules sharing a parent then take the mean of
    // theirs, at least a step above every title inside them. Compute units
    // share one size, UNIT_TITLE_STEPS above the largest module title any of
    // them holds, and the outermost box sits OUTER_TITLE_STEPS above the
    // largest title directly inside it. The top padding of each such box in
    // `graphData` takes the height of its title, and its minimum width the
    // width of the title. Childless boxes keep the size of their step.
    _sizeContainerTitles(laidOut, graphData) {
      const inputs = new Map();
      const index = (node) => {
        inputs.set(node.id, node);
        (node.children || []).forEach(index);
      };
      index(graphData);

      const isContainer = (node) =>
        this.titles.has(node.id) && node.children?.length > 0;
      const snap = (size) =>
        Math.round(
          TITLE_BASE_SIZE *
            this.getLayerScale(this.scaleStepOf(size / TITLE_BASE_SIZE)),
        );
      const ownSize = (node) =>
        Math.max(
          this._styleOf(node.id).fontSize,
          TITLE_BASE_SIZE *
            Math.pow(node.width / TITLE_BASE_WIDTH, TITLE_WIDTH_EXPONENT),
        );

      const place = (node, depth, fontSize) => {
        const style = this._styleOf(node.id);
        const entityType = this.elementData.get(node.id)?.entity_type;
        const layout = this._layoutTitle(
          this.titles.get(node.id),
          fontSize,
          node.width - style.elkPadding * 2,
          isBoldTitle(depth, entityType),
        );
        this.titleLayouts.set(node.id, layout);
        const properties = (inputs.get(node.id).properties ||= {});
        properties["org.eclipse.elk.nodeSize.constraints"] = "MINIMUM_SIZE";
        properties["org.eclipse.elk.nodeSize.minimum"] =
          `(${Math.ceil(layout.width + style.elkPadding * 2)},0)`;
        const top = Math.max(
          style.elkPadding,
          Math.ceil(layout.height + fontSize * 0.4),
        );
        const side = style.elkPadding;
        properties["org.eclipse.elk.padding"] =
          `[top=${top},left=${side},bottom=${side},right=${side}]`;
      };

      const isUnit = (node) =>
        this.elementData.get(node.id)?.entity_type === "compute_unit";
      // Children of a box with the level each is drawn at; a compute unit
      // stays at the level of the box it sits in.
      const childrenOf = (node, depth) =>
        (node.children || []).map((child) => ({
          child,
          depth: !this.titles.has(node.id) || isUnit(child) ? depth : depth + 1,
        }));
      // Mean size of the containers among `entries` that `pick` takes, null
      // without any.
      const meanSize = (entries, pick) => {
        const picked = entries.filter(
          ({ child }) => isContainer(child) && pick(child),
        );
        if (!picked.length) return null;
        return snap(
          picked.reduce((sum, entry) => sum + ownSize(entry.child), 0) /
            picked.length,
        );
      };
      const isModule = (node) => !isUnit(node);

      // The system or subsystem box, inside the canvas node when it has one.
      const outer = isContainer(laidOut)
        ? laidOut
        : (laidOut.children || []).find(isContainer);

      // Title sizes of the modules and of the compute units directly inside
      // `node`, null where it holds none. The modules sit at least a step
      // above every title inside any of them.
      const sizeCache = new Map();
      const sizesIn = (node, depth) => {
        if (sizeCache.has(node.id)) return sizeCache.get(node.id);
        const children = childrenOf(node, depth);
        const units = children.filter(({ child }) => isUnit(child));
        const modules = children.filter(
          ({ child }) => isContainer(child) && isModule(child),
        );
        const below = Math.max(
          0,
          ...modules.flatMap((entry) => {
            const inside = sizesIn(entry.child, entry.depth);
            return [
              inside.module ?? 0,
              ...inside.children.map(
                ({ child }) => this._styleOf(child.id).fontSize,
              ),
            ];
          }),
        );
        const inner = Math.max(
          0,
          ...units.map(
            (entry) => sizesIn(entry.child, entry.depth).module ?? 0,
          ),
        );
        const sizes = {
          children,
          module: modules.length
            ? Math.max(
                meanSize(children, isModule),
                Math.round(below * this.getLayerScale(1)),
              )
            : null,
          unit: inner
            ? Math.round(inner * this.getLayerScale(UNIT_TITLE_STEPS))
            : meanSize(units, isUnit),
        };
        sizeCache.set(node.id, sizes);
        return sizes;
      };

      const visit = (node, depth) => {
        const sizes = sizesIn(node, depth);
        sizes.children.forEach((entry) => {
          if (!isContainer(entry.child) || entry.child === outer) return;
          place(
            entry.child,
            entry.depth,
            isUnit(entry.child) ? sizes.unit : sizes.module,
          );
        });
        sizes.children.forEach((entry) => visit(entry.child, entry.depth));
      };
      if (outer) {
        const sizes = sizesIn(outer, 0);
        const inside = Math.max(sizes.module ?? 0, sizes.unit ?? 0);
        place(
          outer,
          0,
          inside
            ? Math.round(inside * this.getLayerScale(OUTER_TITLE_STEPS))
            : snap(ownSize(outer)),
        );
      }
      visit(laidOut, 0);
    }

    _isGateway(instance) {
      return (
        instance?.entity_type === "node" &&
        !!this.gateways?.get(instance.path)?.length
      );
    }

    _gatewayIconSize(style) {
      return Math.round(style.badgeH * 1.5);
    }

    // Height a gateway node with inputs adds for its hardware mark above them.
    // Ports stay centered on their side, so twice the slot lowers them by one.
    _gatewayIconReserve(instance, style) {
      if (!this._isGateway(instance) || !instance.in_ports?.length) return 0;
      return (this._gatewayIconSize(style) + style.badgePad) * 2;
    }

    calculateNodeWidth(instance, style, title, depth) {
      const maxWestLabelW = (instance.in_ports || []).reduce(
        (max, p) =>
          Math.max(
            max,
            this.measureTextWidth(p.name || "Port", style.portLabelFontSz),
          ),
        0,
      );
      const maxEastLabelW = (instance.out_ports || []).reduce(
        (max, p) =>
          Math.max(
            max,
            this.measureTextWidth(p.name || "Port", style.portLabelFontSz),
          ),
        0,
      );
      const bold = isBoldTitle(depth, instance.entity_type);
      const titleW = Math.max(
        ...title.tokens.map((_, i) =>
          this._titleTokenWidth(title, i, style.fontSize, bold),
        ),
      );
      const innerPad = style.portSize * 3;
      const pierPad = instance.domain_bridge
        ? style.portLabelOffset * (BRIDGE_LABEL_SHIFT + BRIDGE_SPLIT_GAP) * 2
        : 0;
      return Math.max(
        style.nodeWidth,
        maxWestLabelW + maxEastLabelW + innerPad + pierPad,
        titleW + innerPad,
      );
    }

    // ── Layout + render ──────────────────────────────────────────────────────────

    async layoutAndRenderNodeDiagram(graphData) {
      if (!this.elk) throw new Error("ELK instance not initialized");

      const placedBy = (strategy) => ({
        layoutOptions: {
          algorithm: "layered",
          "org.eclipse.elk.direction": "RIGHT",
          "org.eclipse.elk.edgeRouting": "ORTHOGONAL",
          // Layer assignment minimizes total edge length, so connected boxes stay
          // adjacent.
          "org.eclipse.elk.layered.layering.strategy": "NETWORK_SIMPLEX",
          "org.eclipse.elk.layered.nodePlacement.strategy": strategy,
          // Horizontal compaction pass over the placed graph. SCANLINE
          // constraints reject this graph's hitboxes.
          "org.eclipse.elk.layered.compaction.postCompaction.strategy": "LEFT",
          "org.eclipse.elk.layered.compaction.postCompaction.constraints":
            "QUADRATIC",
          "org.eclipse.elk.padding": "[top=50,left=50,bottom=50,right=50]",
        },
      });
      // A box's width is known once laid out, and its title is sized from the
      // widths; the second layout makes room for the titles. The sizing layout
      // takes the fastest node placement: the widths it gives are close to the
      // placed ones, and a title is held by the minimum width set from it.
      const sized = await this.elk.layout(
        structuredClone(graphData),
        placedBy("SIMPLE"),
      );
      this._sizeContainerTitles(sized, graphData);
      const graph = await this._layoutPlaced(graphData, placedBy);

      this.renderNodeDiagram(graph);
      this.fitToScreen();
    }

    // NETWORK_SIMPLEX placement minimizes the vertical run of the links between
    // ports, which keeps a chain of boxes level. A graph with a level too large
    // for it, or one it fails on, is placed by LINEAR_SEGMENTS.
    async _layoutPlaced(graphData, placedBy) {
      if (ElkCanvas.fitsCompactPlacement(graphData)) {
        try {
          return await this.elk.layout(
            structuredClone(graphData),
            placedBy("NETWORK_SIMPLEX"),
          );
        } catch (error) {
          console.warn("Node placement failed, placing by segments:", error);
        }
      }
      return this.elk.layout(graphData, placedBy("LINEAR_SEGMENTS"));
    }

    renderNodeDiagram(graph) {
      this._closeObservationPopup();
      this.globalOverlay = null;
      this.activeGlobalTopics = [];
      this.activeObservations = [];

      const { layer: svg } = this.createCanvas();

      this.portAbsPos.clear();
      this.boxAbsPos.clear();
      this.renderNode(graph.id === CANVAS_ID ? graph.children[0] : graph, svg);

      // Topic stars are drawn last so straight lines cross over the boxes they
      // connect; the layer never takes pointer events.
      this.globalOverlay = document.createElementNS(SVG_NS, "g");
      this.globalOverlay.setAttribute("id", "global-topic-overlay");
      this.globalOverlay.setAttribute("pointer-events", "none");
      svg.appendChild(this.globalOverlay);

      this.currentGraph = graph;
      this._applyLinkLoads();
    }

    // ── Link loads ────────────────────────────────────────────────────────────────

    // Draws each link at the width and shade of the bit rate `bitrates`
    // (output key -> bit/s) gives it, a link without one pale, with the
    // legend of both scales over the canvas; null restores the plain widths.
    // `peaks` gives the peak bit rate of the outputs that have one.
    // Returns the count of links drawn and of those rated.
    setLinkLoads(bitrates, peaks) {
      this.linkLoads = bitrates || null;
      this.topicLoads = bitrates ? SD.linkLoad.topicBitrates(bitrates) : null;
      this.linkPeaks = (bitrates && peaks) || new Map();
      return this._applyLinkLoads();
    }

    // Marks the links of which `topics` (topic -> measured links) holds one
    // on agnocast, with the legend of the marks over the canvas; null takes
    // the marks off.
    setLinkTransports(topics) {
      this.linkTransports = topics || null;
      this._applyLinkLoads();
    }

    // Transports measured on a link, between the nodes at its ends; an end at
    // a module stands for every node of the topic on that side.
    _linkTransports(edgeData) {
      if (!this.linkTransports || !edgeData.topic) return [];
      const nodeAt = (portId) => {
        const box = this.elementData.get(this.portToNode.get(String(portId)));
        return box?.entity_type === "node" ? box.path : null;
      };
      return SD.linkTransport.between(
        this.linkTransports,
        edgeData.topic,
        nodeAt(edgeData.from_port_id),
        nodeAt(edgeData.to_port_id),
      );
    }

    // Whether a topic link has none of its `transports` measured while the
    // transports are marked.
    _transportUnseen(edgeData, transports) {
      return (
        !!this.linkTransports &&
        !!edgeData.topic &&
        !edgeData.service &&
        !transports.length
      );
    }

    // Markers of the canvas with the dots of the links on agnocast, one per scale step.
    _buildArrowDefs(arrowColor) {
      const defs = super._buildArrowDefs(arrowColor);
      for (let step = 0; step <= (this.maxStep || 0); step += 1) {
        const size = AGNOCAST_DOT * this.getLayerStyle(step).arrowH;
        ["full", "partial"].forEach((share) => {
          const marker = document.createElementNS(SVG_NS, "marker");
          Object.entries({
            id: `agnocast-${share}-step-${step}`,
            markerWidth: size,
            markerHeight: size,
            refX: 0,
            refY: size / 2,
            orient: "auto",
            markerUnits: "userSpaceOnUse",
          }).forEach(([name, value]) => marker.setAttribute(name, value));
          marker.appendChild(agnocastDot(size, share));
          defs.appendChild(marker);
        });
      }
      return defs;
    }

    // Bit rate of a link: the output of the node publishing into it, the sum
    // of the outputs on its topic when it leaves a module; null when unknown.
    _linkLoad(edgeData) {
      return this._linkRate(edgeData).load;
    }

    // Load of a link with the peak of the one output behind it; a link of
    // several outputs has no peak.
    _linkRate(edgeData) {
      const none = { load: null, peak: null };
      if (!this.linkLoads) return none;
      const topic = edgeData.topic;
      if (!topic) return none;
      const source = this.elementData.get(
        this.portToNode.get(String(edgeData.from_port_id)),
      );
      if (source?.entity_type !== "node")
        return { load: this.topicLoads.get(topic) ?? null, peak: null };
      const key = SD.linkLoad.outputKey(source.path, topic);
      return {
        load: this.linkLoads.get(key) ?? null,
        peak: this.linkPeaks.get(key) ?? null,
      };
    }

    _applyLinkLoads() {
      const count = { drawn: 0, rated: 0 };
      const scope = this.currentSvgRoot;
      if (!scope) return count;
      // Links per scale step; the legend follows the step most are drawn at.
      const steps = new Map();
      scope.querySelectorAll(".edge-path").forEach((path) => {
        const step = stepAttr(path);
        steps.set(step, (steps.get(step) || 0) + 1);
        const base = parseFloat(this.getLayerStyle(step).edgeW);
        const edgeData = this.elementData.get(path.id) || {};
        const load = this._linkLoad(edgeData);
        const transports = this._linkTransports(edgeData);
        const share = SD.linkTransport.share(transports);
        ["full", "partial"].forEach((name) =>
          path.classList.toggle(`agnocast-${name}`, share === name),
        );
        if (share)
          path.setAttribute(
            "marker-start",
            `url(#agnocast-${share}-step-${step})`,
          );
        else path.removeAttribute("marker-start");
        const unseen = this._transportUnseen(edgeData, transports);
        path.classList.toggle("transport-unseen", unseen);
        path.classList.toggle(
          "load-unknown",
          !!this.linkLoads && load === null,
        );
        const shade = this.linkLoads ? SD.linkLoad.shade(load) : null;
        for (let index = 0; index < LOAD_SHADES; index += 1)
          path.classList.toggle(`load-shade-${index}`, shade === index);
        path.setAttribute(
          "stroke-width",
          SD.linkLoad.width(load, base, base * LOAD_STEP),
        );
        path.querySelector("title")?.remove();
        count.drawn += 1;
        if (load !== null) count.rated += 1;
        const text = [
          load !== null && `${SD.linkLoad.formatBitrate(load) || "0 "}bit/s`,
          unseen ? `transport ${TRANSPORT_UNSEEN}` : transports.join(", "),
        ]
          .filter(Boolean)
          .join(" · ");
        if (!text) return;
        const title = document.createElementNS(SVG_NS, "title");
        title.textContent = text;
        path.appendChild(title);
      });
      this.loadLegendStep = [...steps].reduce(
        (most, entry) => (entry[1] > most[1] ? entry : most),
        [0, 0],
      )[0];
      this.loadLegendZoom = null;
      this._drawLoadLegend();
      return count;
    }

    // Legend of the load scales, its sample widths at the zoom the links are
    // seen at, and of the agnocast marks, in a corner of the canvas; none
    // while neither is drawn.
    _drawLoadLegend() {
      if (!this.linkLoads && !this.linkTransports) {
        this.loadLegend?.remove();
        this.loadLegend = null;
        return;
      }
      const zoom = this.transform.k;
      if (this.loadLegend?.isConnected && this.loadLegendZoom === zoom) return;
      this.loadLegendZoom = zoom;
      if (!this.loadLegend) {
        this.loadLegend = document.createElement("div");
        this.loadLegend.className = "load-legend-panel";
      }
      this.loadLegend.replaceChildren(
        ...(this.linkLoads ? this._loadLegendRows(zoom) : []),
        ...(this.linkTransports ? agnocastLegendRows() : []),
      );
      if (!this.loadLegend.isConnected)
        this.container.appendChild(this.loadLegend);
    }

    _loadLegendRows(zoom) {
      const base = parseFloat(this.getLayerStyle(this.loadLegendStep).edgeW);
      const unknown = SD.linkLoad.legendOf([[0, base * zoom]]);
      unknown.querySelector(".load-legend-line").style.stroke =
        SD.linkLoad.shadeColor(null);
      unknown.querySelector(".load-legend-text").textContent = "not measured";
      return [
        legendHead("Link load"),
        SD.linkLoad.legend(base, base * LOAD_STEP, zoom),
        unknown,
      ];
    }

    renderNode(node, parentGroup, depth = 0, originX = 0, originY = 0) {
      const step = this._stepOf(node.id);
      const style = this.getLayerStyle(step);
      const userData = this.elementData.get(node.id) || {};
      // ELK coordinates are parent-relative; the topic star draws straight lines
      // across the hierarchy and needs them in the zoom layer's own space.
      const absX = originX + (node.x || 0);
      const absY = originY + (node.y || 0);
      this.boxAbsPos.set(node.id, {
        x: absX,
        y: absY,
        width: node.width || 0,
        height: node.height || 0,
      });

      const g = document.createElementNS(SVG_NS, "g");
      g.setAttribute("transform", `translate(${node.x},${node.y})`);
      g.setAttribute("id", node.id);
      g.setAttribute("data-step", step);
      g.classList.add("node-group");
      debugClasses(g, userData);

      if (userData.domain_bridge)
        g.appendChild(this._buildBridgeTone(node, userData, style));
      g.appendChild(this._buildNodeRect(node, depth, userData, style));

      const containerTarget = this.getContainerTarget(userData);
      if (containerTarget) {
        this._appendBadge(g, node, style, containerTarget);
      }
      if (this._isGateway(userData)) {
        this._appendGatewayIcon(
          g,
          node,
          style,
          this.gateways.get(userData.path),
        );
      }

      if (node.labels?.length > 0) {
        this._appendLabels(g, node, userData, style, depth);
      }

      if (node.ports) {
        node.ports.forEach((port) => {
          const cx = (port.x || 0) + port.width / 2;
          this.portAbsPos.set(port.id, {
            x: absX + cx,
            y: absY + (port.y || 0) + port.height / 2,
            r: port.width / 2,
            side: cx > (node.width || 0) / 2 ? "EAST" : "WEST",
          });
          g.appendChild(this._buildPortGroup(port, userData, style, node));
        });
      }

      // A compute unit cluster is not a design level; its members keep the
      // level the cluster sits in.
      if (node.children) {
        node.children.forEach((child) => {
          const isCluster =
            this.elementData.get(child.id)?.entity_type === "compute_unit";
          this.renderNode(child, g, isCluster ? depth : depth + 1, absX, absY);
        });
      }

      if (node.edges) {
        node.edges.forEach((edge) => {
          if (!edge.sections || edge.id.startsWith("__observes__")) return;
          g.appendChild(this._buildEdgePath(edge, step, style));
        });
      }

      parentGroup.appendChild(g);
    }

    _buildNodeRect(node, depth, userData, style) {
      const visGuide = userData.vis_guide || {};
      const defaults = this.styleDefaults;

      let fillColor, strokeColor;
      if (this.isDarkMode()) {
        fillColor =
          visGuide.dark_background_color ||
          visGuide.background_color ||
          defaults.dark.bg;
        if (userData.entity_type === "node") {
          fillColor =
            visGuide.dark_medium_color ||
            visGuide.medium_color ||
            defaults.dark.nodeBg;
        }
        strokeColor =
          visGuide.dark_color || visGuide.color || defaults.dark.stroke;
        if (depth === 0) fillColor = defaults.dark.rootBg;
      } else {
        fillColor = visGuide.background_color || defaults.light.bg;
        if (userData.entity_type === "node") {
          fillColor = visGuide.medium_color || defaults.light.nodeBg;
        }
        strokeColor = visGuide.color || defaults.light.stroke;
        if (depth === 0) fillColor = defaults.light.rootBg;
      }

      if (userData.entity_type === "remap_hub") {
        fillColor = this.isDarkMode() ? "#2a1800" : "#fff8e1";
        strokeColor = this.isDarkMode()
          ? defaults.dark.stroke
          : defaults.light.stroke;
      }

      const isComputeUnit = userData.entity_type === "compute_unit";
      if (isComputeUnit) {
        fillColor = "none";
        strokeColor = this.isDarkMode()
          ? defaults.dark.stroke
          : defaults.light.stroke;
      }

      // A domain bridge is a box with a pier inside each port side, between
      // the ports and their labels.
      const isBridge = !!userData.domain_bridge;
      const rect = document.createElementNS(SVG_NS, isBridge ? "path" : "rect");
      if (isBridge) {
        const w = node.width;
        const h = node.height;
        const pier = style.portLabelOffset * BRIDGE_PIER_INSET;
        rect.setAttribute(
          "d",
          `M0,0H${w}V${h}H0Z M${pier},0V${h} M${w - pier},0V${h}`,
        );
        rect.classList.add("domain-bridge");
        fillColor = `url(#${this._bridgeToneId(node.id)})`;
      } else {
        rect.setAttribute("width", node.width);
        rect.setAttribute("height", node.height);
        rect.setAttribute("rx", style.cornerR);
      }
      rect.setAttribute("fill", fillColor);
      rect.setAttribute("stroke", strokeColor);
      rect.setAttribute("stroke-width", style.borderW);
      if (isComputeUnit) {
        const dw = parseFloat(style.borderW);
        rect.setAttribute("stroke-dasharray", `${dw * 6} ${dw * 4}`);
        // Only the outline is clickable, so members inside stay selectable.
        rect.setAttribute("pointer-events", "stroke");
      } else if (userData.entity_type === "remap_hub") {
        const dw = parseFloat(style.borderW);
        rect.setAttribute("stroke-dasharray", `${dw * 5} ${dw * 2.5}`);
        rect.setAttribute("stroke-linecap", "round");
      }
      rect.classList.add("node-rect");

      rect.onclick = (e) => {
        if (this.hasDragged) return;
        e.stopPropagation();
        this.updateInfoPanel(
          userData,
          isComputeUnit ? "Compute unit" : isBridge ? "Domain bridge" : "Node",
          userData,
        );
        this.clearHighlights();
        const nodeGroup = this.elementById(node.id);
        if (isComputeUnit) {
          if (nodeGroup) this.highlightModule(node, nodeGroup);
          return;
        }
        if (depth === 0) return;

        if (userData.entity_type === "remap_hub") {
          nodeGroup?.classList.add("highlighted");
          for (const [portId, nodeId] of this.portToNode) {
            if (nodeId !== node.id) continue;
            this._applyPortHighlight(portId, "orange");
            for (const edgeId of this.portToEdges.get(portId) || []) {
              const edgeData = this.elementData.get(edgeId);
              if (!edgeData?.is_remap_edge) continue;
              this._applyEdgeHighlight(edgeId, "orange");
              const fromId = String(edgeData.from_port_id ?? "");
              const toId = String(edgeData.to_port_id ?? "");
              const originalPortId = fromId === portId ? toId : fromId;
              if (originalPortId)
                this._applyPortHighlight(originalPortId, "orange");
            }
          }
          return;
        }

        if (node.children?.length) {
          this.highlightModule(node, nodeGroup);
        } else {
          nodeGroup?.classList.add("highlighted");
        }

        const outwardInPortIds = (userData.in_ports || [])
          .filter((p) => p.unique_id)
          .map((p) => String(p.unique_id));
        const outwardOutPortIds = (userData.out_ports || [])
          .filter((p) => p.unique_id)
          .map((p) => String(p.unique_id));

        if (outwardInPortIds.length > 0)
          this.highlightBoundaryChain(outwardInPortIds, "upstream", "green");
        this.highlightObservationsIn(node.id);
        this.highlightObserversOf(node.id);
        if (isBridge)
          this.highlightObservationsVia(
            [...(userData.in_ports || []), ...(userData.out_ports || [])].map(
              (p) => String(p.unique_id),
            ),
          );
        if (outwardOutPortIds.length > 0)
          this.highlightBoundaryChain(
            outwardOutPortIds,
            "downstream",
            "orange",
          );
        if (this.activeObservations.length)
          this.updateInfoPanel(
            { ...userData, observations: this.observationList() },
            isBridge ? "Domain bridge" : "Node",
            userData,
          );
      };

      return rect;
    }

    _bridgeToneId(nodeId) {
      return `bridge-tone-${nodeId}`;
    }

    // x of the split between the two domains of a domain bridge box: its
    // input labels end before it, its output labels start after it.
    _bridgeSplit(userData, width, style) {
      const widest = (ports) =>
        Math.max(
          0,
          ...(ports || []).map((p) =>
            this.measureTextWidth(p.name || "Port", style.portLabelFontSz),
          ),
        );
      return (
        width / 2 + (widest(userData.in_ports) - widest(userData.out_ports)) / 2
      );
    }

    // Fill of a domain bridge box: the grey tone of the source domain before
    // the split, of the destination domain after it.
    _buildBridgeTone(node, userData, style) {
      const tones = BRIDGE_TONES[this.isDarkMode() ? "dark" : "light"];
      const [from, to] = (userData.domain_bridge.tones || []).map(
        (index) => tones[index] || tones[0],
      );
      const split = this._bridgeSplit(userData, node.width, style);
      const offset = String(node.width ? split / node.width : 0.5);
      const gradient = document.createElementNS(SVG_NS, "linearGradient");
      gradient.setAttribute("id", this._bridgeToneId(node.id));
      [
        [0, from],
        [offset, from],
        [offset, to],
        [1, to],
      ].forEach(([at, color]) => {
        const stop = document.createElementNS(SVG_NS, "stop");
        stop.setAttribute("offset", String(at));
        stop.setAttribute("stop-color", color || tones[0]);
        gradient.appendChild(stop);
      });
      return gradient;
    }

    // Hardware mark on the input side of a gateway node, above its inputs, so
    // hardware reads as the node's source in the left-to-right flow; a double
    // click opens its first peripheral in the E/E view.
    _appendGatewayIcon(g, node, style, peripherals) {
      const size = this._gatewayIconSize(style);
      const pad = style.badgePad;
      const westTops = (node.ports || [])
        .filter((port) => (port.x || 0) + port.width / 2 <= node.width / 2)
        .map((port) => port.y || 0);
      const y = westTops.length
        ? Math.min(...westTops) - style.portSpacing - pad - size
        : Math.round(style.nodeBaseH / 2);
      const icon = document.createElementNS(SVG_NS, "g");
      icon.setAttribute("transform", `translate(${pad * 2},${y})`);
      icon.classList.add("gateway-icon");
      icon.dataset.peripherals = peripherals.join(" ");
      const title = document.createElementNS(SVG_NS, "title");
      title.textContent = `Gateway of ${peripherals.join(", ")}; double-click to open in E/E`;
      const back = document.createElementNS(SVG_NS, "rect");
      back.setAttribute("width", size);
      back.setAttribute("height", size);
      back.setAttribute("rx", Math.max(1, Math.round(style.cornerR * 0.6)));
      back.classList.add("gateway-icon-back");
      // Plug on a 10-unit grid: cable from the left, prongs to the right.
      const glyph = document.createElementNS(SVG_NS, "path");
      glyph.setAttribute(
        "d",
        "M0.5 5H3M7 3v4H5a2 2 0 0 1 0-4zM7 4h2.5M7 6h2.5",
      );
      glyph.setAttribute("transform", `scale(${size / 10})`);
      glyph.setAttribute("stroke-width", 1);
      glyph.classList.add("gateway-icon-glyph");
      icon.append(title, back, glyph);
      icon.addEventListener("dblclick", (event) => {
        event.stopPropagation();
        if (this.hasDragged) return;
        this.options.onOpenPeripheral?.(peripherals[0]);
      });
      g.appendChild(icon);
    }

    _appendBadge(g, node, style, containerTarget) {
      const badgeText = String(containerTarget);
      const badgeH = style.badgeH;
      const badgePad = style.badgePad;
      const badgeWidth = Math.min(
        node.width - badgePad * 2,
        Math.max(
          badgeH * 2,
          this.measureTextWidth(badgeText, style.badgeFontSz) + badgePad * 2,
        ),
      );
      const badgeX = (node.width - badgeWidth) / 2;
      const badgeY = node.height - badgeH - badgePad;

      const badgeRect = document.createElementNS(SVG_NS, "rect");
      badgeRect.setAttribute("x", badgeX);
      badgeRect.setAttribute("y", badgeY);
      badgeRect.setAttribute("width", badgeWidth);
      badgeRect.setAttribute("height", badgeH);
      badgeRect.setAttribute(
        "rx",
        Math.max(1, Math.round(style.cornerR * 0.6)),
      );
      badgeRect.setAttribute("stroke-width", style.borderW);
      badgeRect.style.fill = this.isDarkMode() ? "rgba(0,0,0,0.25)" : "#e9ecef";
      badgeRect.style.stroke = this.isDarkMode() ? "#6c757d" : "#adb5bd";
      g.appendChild(badgeRect);

      const badgeLabel = document.createElementNS(SVG_NS, "text");
      badgeLabel.setAttribute("x", node.width / 2);
      badgeLabel.setAttribute("y", badgeY + badgeH / 2 + 0.5);
      this._truncateSVGText(
        badgeLabel,
        badgeText,
        badgeWidth - badgePad * 2,
        style.badgeFontSz,
      );
      badgeLabel.classList.add("node-label");
      badgeLabel.style.fontSize = style.badgeFontSz + "px";
      badgeLabel.style.fill = this.isDarkMode() ? "#dee2e6" : "#495057";
      g.appendChild(badgeLabel);
    }

    _appendLabels(g, node, userData, style, depth) {
      const visGuide = userData.vis_guide || {};
      const title = this.titles.get(node.id);
      if (!title) return;
      const bold = isBoldTitle(depth, userData.entity_type);
      const layout =
        this.titleLayouts.get(node.id) ||
        this._layoutTitle(title, style.fontSize, node.width, bold);
      const { fontSize, captionSize } = layout;
      const mutedFill = this.isDarkMode()
        ? visGuide.dark_text_color || "#adb5bd"
        : visGuide.text_color || "#6c757d";
      const nameFill = this.isDarkMode()
        ? visGuide.dark_text_color || "#e9ecef"
        : visGuide.text_color || "#333";
      const isSystem = userData.entity_type === "system";
      let y = fontSize * 0.5;

      if (title.caption) {
        const caption = document.createElementNS(SVG_NS, "text");
        caption.setAttribute("x", node.width / 2);
        caption.setAttribute("y", y + (captionSize * TITLE_LINE_HEIGHT) / 2);
        caption.textContent = title.caption;
        caption.classList.add("node-label");
        caption.style.fontSize = `${captionSize}px`;
        caption.style.fill = mutedFill;
        g.appendChild(caption);
        y += captionSize * TITLE_LINE_HEIGHT;
      }

      const text = document.createElementNS(SVG_NS, "text");
      text.classList.add("node-label");
      text.style.fontSize = `${fontSize}px`;
      layout.lines.forEach((line) => {
        const middle = y + line.top + (line.size * TITLE_LINE_HEIGHT) / 2;
        // Tokens of a line share its baseline; `drop` is a token's middle
        // under the middle of the line.
        let dropped = 0;
        line.tokens.forEach((token, tokenIndex) => {
          const span = document.createElementNS(SVG_NS, "tspan");
          const drop = (line.size - token.size) * MIDDLE_OVER_BASELINE;
          if (tokenIndex === 0) {
            span.setAttribute("x", node.width / 2);
            span.setAttribute("y", middle + drop);
          } else if (drop !== dropped) {
            span.setAttribute("dy", drop - dropped);
          }
          dropped = drop;
          if (token.size !== fontSize) span.style.fontSize = `${token.size}px`;
          span.textContent = token.text;
          span.style.fill = token.own ? nameFill : mutedFill;
          if (isSystem) span.style.fillOpacity = SYSTEM_TITLE_OPACITY;
          else if (!token.own) span.style.fillOpacity = PREFIX_OPACITY;
          if (token.own && bold) span.style.fontWeight = "bold";
          text.appendChild(span);
        });
      });
      g.appendChild(text);
    }

    _buildPortGroup(port, userData, style, node) {
      const portData = this.elementData.get(port.id) || {};
      const isRemapHub = portData.is_remap_hub_port === true;
      const isRemapped = portData.is_remapped === true;
      const isGlobal = portData.is_global === true;
      const visGuide = userData.vis_guide || {};

      let prect;
      if (isRemapped) {
        // Circle: topic overridden by a system remap entry
        prect = document.createElementNS(SVG_NS, "circle");
        const r = port.width / 2;
        prect.setAttribute("cx", r);
        prect.setAttribute("cy", r);
        prect.setAttribute("r", r);
      } else if (isGlobal) {
        // Diamond: topic fixed by node-level global key
        prect = document.createElementNS(SVG_NS, "polygon");
        const ps = port.width;
        const h = ps / 2;
        prect.setAttribute(
          "points",
          `${h},${-h * 0.4} ${ps + h * 0.4},${h} ${h},${ps + h * 0.4} ${-h * 0.4},${h}`,
        );
      } else {
        prect = document.createElementNS(SVG_NS, "rect");
        prect.setAttribute("width", port.width);
        prect.setAttribute("height", port.height);
      }
      prect.classList.add("port-rect");
      if (isGlobal && !isRemapped) prect.classList.add("port-global");

      const topicHint =
        !isRemapHub && portData.topic?.length ? " → " + portData.topic : "";
      const titlePrefix = isRemapHub
        ? "[remap-topic]"
        : isRemapped
          ? "[remap]"
          : isGlobal
            ? "[global]"
            : "";
      const title = document.createElementNS(SVG_NS, "title");
      title.textContent = titlePrefix
        ? `${titlePrefix} ${portData.name || "Port"}${topicHint}`
        : portData.name || "Port";
      prect.appendChild(title);

      const pg = document.createElementNS(SVG_NS, "g");
      debugClasses(pg, portData);
      pg.setAttribute("id", port.id);
      pg.setAttribute("transform", `translate(${port.x},${port.y})`);
      pg.style.cursor = "pointer";
      pg.appendChild(prect);

      pg.onclick = (e) => {
        if (this.hasDragged) return;
        e.stopPropagation();
        const topicEntry = this._globalTopicOf(portData);
        this.updateInfoPanel(
          topicEntry
            ? {
                ...portData,
                global_topic: this._describeGlobalTopic(topicEntry),
              }
            : portData,
          "Port",
        );
        this.highlightConnected(port.id);
        if (topicEntry) this.highlightGlobalTopic(topicEntry);
        if (portData.observed) this.highlightObservations([port.id]);
        if (portData.domain_bridge)
          this.highlightObservationsVia([port.id, portData.bridge_peer]);
        if (portData.observed && this.activeObservations.length)
          this.updateInfoPanel(
            { ...portData, observations: this.observationList() },
            "Port",
          );
      };

      if (port.labels) {
        port.labels.forEach((label) => {
          const text = document.createElementNS(SVG_NS, "text");
          const lx = (label.x || 0) + (label.width || 0) / 2;
          const offsetDir = lx >= 0 ? 1 : -1;
          // A domain bridge lines its inputs up before the split, its outputs
          // after it.
          const split = userData.domain_bridge
            ? this._bridgeSplit(userData, node.width, style)
            : null;
          if (split === null)
            text.setAttribute("x", lx + offsetDir * style.portLabelOffset);
          else {
            const gap = style.portLabelOffset * BRIDGE_SPLIT_GAP;
            const west = offsetDir > 0;
            text.setAttribute("x", split - (port.x || 0) + (west ? -gap : gap));
            text.style.textAnchor = west ? "end" : "start";
          }
          text.setAttribute("y", (label.y || 0) + (label.height || 0) / 2);
          text.textContent = label.text;
          text.classList.add("port-label");
          text.style.fontSize = style.portLabelFontSz + "px";
          text.style.fill = this.isDarkMode()
            ? visGuide.dark_text_color || "#e9ecef"
            : visGuide.text_color || "#333";
          pg.appendChild(text);
        });
      }

      return pg;
    }

    _buildEdgePath(edge, step, style) {
      let d = "";
      edge.sections.forEach((section) => {
        d += `M ${section.startPoint.x} ${section.startPoint.y} `;
        if (section.bendPoints) {
          section.bendPoints.forEach((bp) => (d += `L ${bp.x} ${bp.y} `));
        }
        d += `L ${section.endPoint.x} ${section.endPoint.y} `;
      });

      const edgeData = this.elementData.get(edge.id) || {};

      const path = document.createElementNS(SVG_NS, "path");
      path.setAttribute("id", edge.id);
      path.setAttribute("d", d);
      path.classList.add("edge-path");
      debugClasses(path, edgeData);
      path.setAttribute("data-step", String(step));
      path.setAttribute("stroke-width", style.edgeW);

      // A service link carries a call and its response: no arrow of a data flow.
      if (edgeData.service) path.classList.add("service");
      else path.setAttribute("marker-end", `url(#arrowhead-step-${step})`);
      if (edgeData.is_remap_edge) {
        const ew = parseFloat(style.edgeW);
        path.setAttribute("stroke-dasharray", `${ew} ${ew * 6}`);
        path.setAttribute("stroke-linecap", "round");
      }
      if (edgeData.communication_domains) {
        path.classList.add("cross-domain");
        if (!edgeData.domain_bridge) path.classList.add("unbridged");
      }

      path.onclick = (e) => {
        if (this.hasDragged) return;
        e.stopPropagation();
        const { load, peak } = this._linkRate(edgeData);
        const bits = (rate) =>
          `${SD.linkLoad.formatBitrate(rate) || "0 "}bit/s`;
        const transports = this._linkTransports(edgeData);
        this.updateInfoPanel(
          {
            ...edgeData,
            ...(load === null ? {} : { measured_load: bits(load) }),
            ...(load === null || peak === null
              ? {}
              : { measured_peak: bits(peak) }),
            ...(transports.length ? { transport: transports.join(", ") } : {}),
            ...(this._transportUnseen(edgeData, transports)
              ? { transport: TRANSPORT_UNSEEN }
              : {}),
          },
          "Link",
        );
        this.highlightConnected(edge.id);
      };

      return path;
    }

    // ── Viewport / navigation ─────────────────────────────────────────────────────

    // Selects the entity drawn with `id` as a click would and centres it in the
    // viewport. An entity inside a box the depth limit closed is stood in for
    // by that box; false when this diagram draws neither.
    focusEntity(id) {
      let drawnId = String(id);
      while (drawnId && !this.elementById(drawnId))
        drawnId = this.parentOf.get(drawnId);
      const group = this.elementById(drawnId);
      const rect = group?.querySelector(":scope > .node-rect");
      if (!rect || !this.zoomLayer) return false;
      this.hasDragged = false;
      rect.dispatchEvent(new MouseEvent("click", { bubbles: true }));

      const toLayer = this.zoomLayer
        .getCTM()
        .inverse()
        .multiply(group.getCTM());
      const width = parseFloat(rect.getAttribute("width")) || 0;
      const height = parseFloat(rect.getAttribute("height")) || 0;
      const view = this.container.getBoundingClientRect();
      const fit = Math.min(
        (view.width * FOCUS_VIEW_FRACTION) / width,
        (view.height * FOCUS_VIEW_FRACTION) / height,
      );
      const k = Math.min(Math.max(fit, this.getMinZoom()), MAX_FOCUS_ZOOM);
      this.transform.k = k;
      this.transform.x = view.width / 2 - (toLayer.e + width / 2) * k;
      this.transform.y = view.height / 2 - (toLayer.f + height / 2) * k;
      this.updateTransform();
      return true;
    }

    onTransform() {
      if (this.activeGlobalTopics.length || this.activeObservations.length)
        this._drawOverlay();
      if (this.linkLoads || this.linkTransports) this._drawLoadLegend();
    }

    updateTheme() {
      if (this.currentGraph && this.currentSvgRoot) {
        this.renderNodeDiagram(this.currentGraph);
      }
    }

    // ── Highlighting ──────────────────────────────────────────────────────────────

    // The selection is its highlights.
    clearSelection() {
      this.clearHighlights();
    }

    clearHighlights() {
      this.nodeConnectionDirections.clear();
      this.activeGlobalTopics = [];
      this.activeObservations = [];
      this._closeObservationPopup();
      if (this.globalOverlay) this.globalOverlay.replaceChildren();

      const scope = this.currentSvgRoot || this.container;
      if (!scope) return;

      scope.querySelectorAll(".highlighted").forEach((el) => {
        el.classList.remove("highlighted");
        if (el.tagName === "path") {
          const d = stepAttr(el);
          if (!el.classList.contains("service"))
            el.setAttribute("marker-end", `url(#arrowhead-step-${d})`);
          el.style.stroke = "";
          el.style.strokeWidth = "";
        }
      });
      scope.querySelectorAll(".module-highlighted").forEach((el) => {
        el.classList.remove("module-highlighted");
        const rect = el.querySelector(":scope > .node-rect");
        if (rect) rect.style.strokeWidth = "";
      });
      scope.querySelectorAll(".child-highlighted").forEach((el) => {
        el.classList.remove("child-highlighted");
        el.style.strokeWidth = "";
      });
      scope.querySelectorAll(".port-highlighted").forEach((el) => {
        el.classList.remove("port-highlighted");
        el.style.fill = "";
        el.style.stroke = "";
      });
      scope.querySelectorAll(".node-connection-highlight").forEach((el) => {
        el.classList.remove("node-connection-highlight");
        el.style.stroke = "";
        el.style.strokeWidth = "";
      });
    }

    highlightModule(node, moduleGroup) {
      moduleGroup.classList.add("module-highlighted");

      const moduleRect = moduleGroup.querySelector(":scope > .node-rect");
      if (moduleRect) {
        const currentBorderW = parseFloat(
          moduleRect.getAttribute("stroke-width") || "1",
        );
        moduleRect.style.strokeWidth = (currentBorderW * 2).toFixed(1) + "px";
      }

      Array.from(moduleGroup.children)
        .filter(
          (child) =>
            child.tagName === "path" && child.classList.contains("edge-path"),
        )
        .forEach((path) => {
          path.classList.add("highlighted");
          // A width that stands for the load is left to it.
          if (this.linkLoads) return;
          const d = stepAttr(path);
          path.style.strokeWidth =
            (parseFloat(this.getLayerStyle(d).edgeW) * 2).toFixed(1) + "px";
        });

      if (node.children?.length > 0) {
        node.children.forEach((childNode) => {
          const childGroup = Array.from(moduleGroup.children).find(
            (child) =>
              child.tagName === "g" &&
              child.classList.contains("node-group") &&
              child.id === childNode.id,
          );
          const childRect = childGroup?.querySelector(".node-rect");
          if (childRect) {
            childRect.classList.add("child-highlighted");
            const currentBorderW = parseFloat(
              childRect.getAttribute("stroke-width") || "1",
            );
            childRect.style.strokeWidth =
              (currentBorderW * 2).toFixed(1) + "px";
          }
        });
      }
    }

    highlightConnected(
      startIds,
      clearExisting = true,
      colorPreset = "default",
    ) {
      if (!this.colorPresets[colorPreset]) colorPreset = "default";
      if (!Array.isArray(startIds)) startIds = [startIds];
      if (clearExisting) this.clearHighlights();

      const queue = [...startIds];
      const visited = new Set();

      while (queue.length > 0) {
        const currentId = queue.shift();
        if (visited.has(currentId)) continue;
        visited.add(currentId);

        const data = this.elementData.get(currentId);
        if (!data) continue;

        if (this._isPort(data)) {
          this._applyPortHighlight(currentId, colorPreset);
          (this.portToEdges.get(currentId) || []).forEach((edgeId) => {
            if (!visited.has(edgeId)) queue.push(edgeId);
          });
          data.connected_ids?.forEach((connectedId) => {
            if (!visited.has(connectedId)) queue.push(connectedId);
          });
        } else if (this._isEdge(data)) {
          this._applyEdgeHighlight(currentId, colorPreset);
          const fromId = data.from_port_id;
          const toId = data.to_port_id;
          if (fromId) queue.push(String(fromId));
          if (toId) queue.push(String(toId));
        }
      }
    }

    // "upstream"  – in-ports:  external publisher → boundary in-port
    // "downstream"– out-ports: boundary out-port → external consumer
    // connected_ids is intentionally not followed here to avoid fan-out across unrelated topic subscribers.
    highlightBoundaryChain(startIds, direction, colorPreset = "default") {
      if (!this.colorPresets[colorPreset]) colorPreset = "default";
      if (!Array.isArray(startIds)) startIds = [startIds];

      const queue = [...startIds];
      const visited = new Set();

      while (queue.length > 0) {
        const currentId = queue.shift();
        if (visited.has(currentId)) continue;
        visited.add(currentId);

        const data = this.elementData.get(currentId);
        if (!data) continue;

        if (this._isPort(data)) {
          this._applyPortHighlight(currentId, colorPreset, direction);
          // A topic entering a domain bridge leaves it on the paired port.
          if (data.bridge_peer && !visited.has(data.bridge_peer))
            queue.push(data.bridge_peer);

          (this.portToEdges.get(currentId) || []).forEach((edgeId) => {
            if (visited.has(edgeId)) return;
            const edgeData = this.elementData.get(edgeId);
            if (!edgeData) return;
            const fromId = String(edgeData.from_port_id ?? "");
            const toId = String(edgeData.to_port_id ?? "");
            if (direction === "upstream" && toId === currentId)
              queue.push(edgeId);
            if (direction === "downstream" && fromId === currentId)
              queue.push(edgeId);
          });
        } else if (this._isEdge(data)) {
          this._applyEdgeHighlight(currentId, colorPreset);

          if (direction === "upstream") {
            const fromId = String(data.from_port_id ?? "");
            if (fromId && !visited.has(fromId)) queue.push(fromId);
          } else {
            const toId = String(data.to_port_id ?? "");
            if (toId && !visited.has(toId)) queue.push(toId);
          }
        }
      }
    }

    // ── Global topics ─────────────────────────────────────────────────────────────

    _describeGlobalTopic(entry) {
      // A port of an entity drawn without its inside stands for its nodes' ports.
      const describe = (id) => {
        const port = this.elementData.get(id) || {};
        return (
          port.inner_ports || [
            { name: port.name || "Port", path: port.port_path || "" },
          ]
        );
      };
      return {
        topic: entry.communication_domain
          ? `${entry.topic} in ${this._domainLabel(entry.communication_domain)}`
          : entry.topic,
        publishers: entry.publishers.flatMap(describe),
        subscribers: entry.subscribers.flatMap(describe),
      };
    }

    // Publisher and subscriber sides keep the diagram's direction colors:
    // an output feeding the topic is orange, an input reading it is green.
    _globalSideColor(direction) {
      if (direction === "downstream") return "orange";
      if (direction === "upstream") return "green";
      return "teal";
    }

    // A global topic and those it continues as across domain bridges: a member
    // port on a bridge leads to the global topic of its paired port.
    _bridgedGlobalTopics(entry) {
      const entries = [entry];
      for (let i = 0; i < entries.length; i++)
        entries[i].members.forEach((id) => {
          const peer = this.elementData.get(id)?.bridge_peer;
          const next = peer && this._globalTopicOf(this.elementData.get(peer));
          if (next && !entries.includes(next)) entries.push(next);
        });
      return entries;
    }

    highlightGlobalTopic(entry) {
      const entries = this._bridgedGlobalTopics(entry);
      entries.forEach((topic) =>
        topic.members.forEach((id) =>
          this._applyPortHighlight(
            id,
            this._globalSideColor(this._getPortDirection(id)),
          ),
        ),
      );
      this.activeGlobalTopics = entries;
      this._drawOverlay();
    }

    // Topic stars and observation lines, redrawn on every viewport change,
    // which is what keeps their strokes and labels screen-sized.
    _drawOverlay() {
      if (!this.globalOverlay) return;
      this.globalOverlay.replaceChildren();
      this._drawGlobalTopicStars(this.activeGlobalTopics);
      this._drawObservationLines(this.activeObservations);
    }

    // Members of a global topic share no link, so the star is drawn on demand
    // between the member ports and one representative point.
    // Stars of one topic in several domains name their domain.
    _drawGlobalTopicStars(entries) {
      const overlay = this.globalOverlay;
      if (!overlay) return;
      entries.forEach((entry) =>
        this._drawGlobalTopicStar(
          overlay,
          entry,
          entries.length > 1 && entry.communication_domain
            ? `${entry.topic} in ${this._domainLabel(entry.communication_domain)}`
            : entry.topic,
        ),
      );
    }

    // ── Observations ──────────────────────────────────────────────────────────────

    // An observer input shares no link with the outputs it observes: one line
    // runs from each of them, as drawn, to the input; drawing gathers the lines
    // per source component (`_observationGroups`).
    // With `sourceFilter`, only the lines from the outputs it accepts, given
    // each output and the observer input. `tone` is the side of the selection:
    // green when it is the observer, orange when it is what is observed.
    highlightObservations(portIds, sourceFilter = null, tone = "green") {
      const direction = tone === "green" ? "upstream" : "downstream";
      const lines = [];
      portIds.forEach((portId) => {
        if (!this.portAbsPos.has(portId)) return;
        const seen = new Set();
        this._observedMembers(portId).forEach(
          ({ id: memberId, data: port }) => {
            const topic = port.topic?.length
              ? `${port.topic}`
              : port.name || "";
            (port.connected_ids || [])
              .map(String)
              .filter((id) => !sourceFilter || sourceFilter(id, memberId, port))
              .forEach((sourceId) => {
                const via = this._observedBridge(memberId, port, sourceId);
                const target = via ? via.in : portId;
                const source = this._drawnSourceOf(sourceId, target);
                if (!source) return;
                this._applyPortHighlight(portId, tone, direction);
                const key = `${source.key}>${target}>${topic}`;
                if (seen.has(key)) return;
                seen.add(key);
                (source.chain || []).forEach((id) =>
                  this._applyPortHighlight(id, tone, direction),
                );
                lines.push({
                  from: source.point,
                  fromBox: source.portId
                    ? this.portToNode.get(source.portId)
                    : source.key,
                  to: target,
                  topic,
                  tone,
                });
                if (!via || seen.has(`${via.out}>${topic}`)) return;
                seen.add(`${via.out}>${topic}`);
                this._applyPortHighlight(via.in, tone, direction);
                this._applyPortHighlight(via.out, tone, direction);
                lines.push({
                  from: this.portAbsPos.get(via.out),
                  fromBox: this.portToNode.get(via.out),
                  to: portId,
                  topic,
                  tone,
                });
              });
          },
        );
      });
      if (!lines.length) return;
      this.activeObservations = this.activeObservations.concat(lines);
      this._drawOverlay();
    }

    // Whether box `id` is box `boxId` or lies inside it.
    _isWithin(id, boxId) {
      let at = id;
      while (at && at !== boxId) at = this.parentOf.get(at);
      return at === boxId;
    }

    // Observer inputs, as drawn, in box `boxId`, with the outputs outside it
    // they observe; the ones inside are drawn as observed.
    highlightObservationsIn(boxId) {
      const observers = [];
      for (const [id, data] of this.elementData)
        if (
          data?.observed &&
          this.portAbsPos.has(id) &&
          this._isWithin(this.portToNode.get(id), boxId)
        )
          observers.push(id);
      this.highlightObservations(
        observers,
        (sourceId) => !this._isWithin(this.portOwner.get(sourceId), boxId),
      );
    }

    // Observations carried through the drawn bridge ports `bridgePortIds`.
    highlightObservationsVia(bridgePortIds) {
      const ports = new Set(bridgePortIds.filter(Boolean).map(String));
      const observers = [];
      for (const [id, data] of this.elementData)
        if (data?.observed && this.portAbsPos.has(id)) observers.push(id);
      this.highlightObservations(observers, (sourceId, memberId, member) => {
        const via = this._observedBridge(memberId, member, sourceId);
        return !!via && (ports.has(via.in) || ports.has(via.out));
      });
    }

    // Observer inputs, as drawn, of the outputs of the nodes in box `boxId`.
    highlightObserversOf(boxId) {
      const inside = (sourceId) =>
        this._isWithin(this.portOwner.get(sourceId), boxId);
      const observers = [];
      for (const [id, data] of this.elementData)
        if (data?.observed && this.portAbsPos.has(id)) observers.push(id);
      this.highlightObservations(observers, inside, "orange");
    }

    // Drawn bridge pair carrying observed output `sourceId` of another domain
    // to observer input `portId`, which names the topic as its domain sees it.
    _observedBridge(portId, port, sourceId) {
      const from = this.portDomain.get(String(sourceId));
      const to = this.portDomain.get(String(portId));
      if (!from || !to || from === to || !port.topic?.length) return null;
      const pair = this.bridgePairs.get(
        `${from}\u0000${to}\u0000${port.topic}`,
      );
      if (!pair) return null;
      return this.portAbsPos.has(pair.in) && this.portAbsPos.has(pair.out)
        ? pair
        : null;
    }

    // Where an observed output shows: its port, else the boundary output of
    // the entity it feeds, else the box of the nearest entity drawn holding
    // its node. A drawn port leaves through the boundary outputs it feeds of
    // the entities not holding port `targetId`, the drawn ports it passes
    // listed as its chain.
    _drawnSourceOf(portId, targetId) {
      let id = portId;
      const visited = new Set();
      while (id && !this.portAbsPos.has(id) && !visited.has(id)) {
        visited.add(id);
        id = this.outerPortOf.get(id);
      }
      if (id && this.portAbsPos.has(id)) {
        const chain = [id];
        const targetBox = this.portToNode.get(String(targetId));
        for (
          let outer = this.outerPortOf.get(id);
          outer &&
          !visited.has(outer) &&
          this.portAbsPos.has(outer) &&
          !this._isWithin(targetBox, this.portToNode.get(outer));
          outer = this.outerPortOf.get(outer)
        ) {
          visited.add(outer);
          chain.push(outer);
          id = outer;
        }
        return { key: id, portId: id, point: this.portAbsPos.get(id), chain };
      }
      let owner = this.portOwner.get(portId);
      while (owner) {
        const box = this.boxAbsPos.get(owner);
        if (box)
          return {
            key: owner,
            portId: null,
            point: {
              x: box.x + box.width,
              y: box.y + box.height / 2,
              r: 0,
              side: "EAST",
            },
          };
        owner = this.parentOf.get(owner);
      }
      return null;
    }

    // Observations gather per source component: the outermost box around
    // the source not holding the observer gets one badge, the observer box
    // one inlet, and one curve joins each pair. A source inside the observer
    // box keeps its own line. Each badge lists its topics on click.
    _observationGroups(lines) {
      const components = new Map();
      const inlets = new Map();
      const direct = new Map();
      const entryOf = (map, key, make) => {
        if (!map.has(key)) map.set(key, make());
        return map.get(key);
      };
      lines.forEach((line) => {
        const target = this.portAbsPos.get(line.to);
        if (!target) return;
        const targetBox = this.portToNode.get(String(line.to));
        const component = this._observedComponent(line.fromBox, targetBox);
        if (!component || !this.boxAbsPos.has(targetBox)) {
          direct.set(`${line.tone}|${line.from.x},${line.from.y}|${line.to}`, {
            ...line,
            target,
          });
          return;
        }
        const source = entryOf(components, `${line.tone}|${component}`, () => ({
          box: component,
          tone: line.tone,
          rows: new Map(),
        }));
        source.rows.set(`${line.topic}|${targetBox}`, {
          name: line.topic,
          path: this._boxName(targetBox),
          inlet: `${line.tone}|${targetBox}`,
        });
        const inlet = entryOf(inlets, `${line.tone}|${targetBox}`, () => ({
          box: targetBox,
          tone: line.tone,
          ports: new Set(),
          rows: new Map(),
        }));
        inlet.ports.add(line.to);
        inlet.rows.set(`${line.topic}|${component}`, {
          name: line.topic,
          path: this._boxName(component),
        });
      });
      return { components, inlets, direct: [...direct.values()] };
    }

    _drawObservationLines(lines) {
      const overlay = this.globalOverlay;
      if (!overlay || !lines.length) return;
      const metrics = this._globalStarMetrics();
      const { components, inlets, direct } = this._observationGroups(lines);

      direct.forEach(({ from, target, tone }) => {
        const line = this._observationCurve(from, target, tone);
        line.classList.add("observation-line");
        overlay.appendChild(line);
      });

      const radius = metrics.hubRadius;
      const topicCount = (rows) =>
        new Set([...rows.values()].map((row) => row.name)).size;
      // A curve meets a badge at its rim; `r` is what the curve keeps clear.
      const rim = (count) =>
        (this._badgeSize(count, metrics).width / 2 + metrics.lineWidth * 2) /
        1.5;
      const sourcePoint = (entry) => {
        const box = this.boxAbsPos.get(entry.box);
        return {
          x: box.x + box.width,
          y: box.y + Math.min(box.height / 2, radius * 3),
          r: rim(topicCount(entry.rows)),
          side: "EAST",
        };
      };
      // One target port takes the inlet beside it, several the box edge.
      const inletPoint = (inlet) => {
        const r = rim(topicCount(inlet.rows));
        if (inlet.ports.size === 1) {
          const port = this.portAbsPos.get([...inlet.ports][0]);
          return {
            x: port.x - (port.r || 0) * 1.5 - r * 1.5,
            y: port.y,
            r,
            side: "WEST",
          };
        }
        const box = this.boxAbsPos.get(inlet.box);
        return {
          x: box.x,
          y: box.y + Math.min(box.height / 2, radius * 3),
          r,
          side: "WEST",
        };
      };
      const inletPoints = new Map();
      inlets.forEach((inlet, key) => inletPoints.set(key, inletPoint(inlet)));

      const badges = [];
      components.forEach((entry) => {
        const from = sourcePoint(entry);
        const reached = new Set(
          [...entry.rows.values()].map((row) => row.inlet),
        );
        reached.forEach((key) => {
          const curve = this._observationCurve(
            from,
            inletPoints.get(key),
            entry.tone,
          );
          curve.classList.add("observation-line");
          overlay.appendChild(curve);
        });
        const topics = new Set([...entry.rows.values()].map((r) => r.name));
        badges.push({
          point: from,
          tone: entry.tone,
          count: topics.size,
          title: `Observed from ${this._boxName(entry.box)}`,
          rows: [...entry.rows.values()],
        });
      });
      inlets.forEach((inlet, key) => {
        const topics = new Set([...inlet.rows.values()].map((r) => r.name));
        badges.push({
          point: inletPoints.get(key),
          tone: inlet.tone,
          count: topics.size,
          title: `Observed by ${this._boxName(inlet.box)}`,
          rows: [...inlet.rows.values()],
        });
      });
      badges.forEach((badge) =>
        this._appendObservationBadge(overlay, badge, metrics),
      );
    }

    // Topics of the drawn observations, grouped by the box at the far side
    // of the selection, for the inspector.
    observationList() {
      const { components, direct } = this._observationGroups(
        this.activeObservations,
      );
      const groups = new Map();
      const add = (title, row) => {
        if (!groups.has(title)) groups.set(title, new Map());
        groups.get(title).set(`${row.name}|${row.path}`, row);
      };
      components.forEach((entry) =>
        entry.rows.forEach((row) =>
          entry.tone === "orange"
            ? add(`Observed by ${row.path}`, {
                name: row.name,
                path: this._boxName(entry.box),
              })
            : add(`Observed from ${this._boxName(entry.box)}`, {
                name: row.name,
                path: row.path,
              }),
        ),
      );
      direct.forEach((line) => {
        const observer = this._boxName(this.portToNode.get(String(line.to)));
        add(`Observed by ${observer}`, {
          name: line.topic,
          path: this._boxName(line.fromBox),
        });
      });
      return [...groups.entries()]
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([title, rows]) => ({
          title,
          entries: [...rows.values()].sort((a, b) =>
            a.name.localeCompare(b.name),
          ),
        }));
    }

    // Outermost box holding `fromBox` that does not hold `targetBox`.
    _observedComponent(fromBox, targetBox) {
      if (!fromBox || !targetBox || this._isWithin(targetBox, fromBox))
        return null;
      let at = fromBox;
      for (
        let parent = this.parentOf.get(at);
        parent &&
        this.boxAbsPos.has(parent) &&
        !this._isWithin(targetBox, parent);
        parent = this.parentOf.get(parent)
      )
        at = parent;
      return this.boxAbsPos.has(at) ? at : null;
    }

    _boxName(boxId) {
      const data = this.elementData.get(boxId) || {};
      return data.name || data.label || boxId || "";
    }

    _appendObservationBadge(overlay, badge, metrics) {
      const { point, count, title, tone } = badge;
      const color = this.colorPresets[tone].edge;
      const background = this.isDarkMode()
        ? this.styleDefaults.dark.rootBg
        : this.styleDefaults.light.rootBg;
      const g = document.createElementNS(SVG_NS, "g");
      g.classList.add("observation-badge");
      const tip = document.createElementNS(SVG_NS, "title");
      tip.textContent = `${title}: ${count} topics`;
      g.appendChild(tip);
      const { width, height, fontSize } = this._badgeSize(count, metrics);
      const text = String(count);
      const rect = document.createElementNS(SVG_NS, "rect");
      rect.setAttribute("x", point.x - width / 2);
      rect.setAttribute("y", point.y - height / 2);
      rect.setAttribute("width", width);
      rect.setAttribute("height", height);
      rect.setAttribute("rx", height / 2);
      rect.style.fill = background;
      rect.style.stroke = color;
      rect.style.strokeWidth = metrics.lineWidth + "px";
      g.appendChild(rect);
      const label = document.createElementNS(SVG_NS, "text");
      label.setAttribute("x", point.x);
      label.setAttribute("y", point.y);
      label.textContent = text;
      label.classList.add("global-topic-label");
      label.style.fontSize = fontSize + "px";
      label.style.fill = color;
      g.appendChild(label);
      g.addEventListener("click", (e) => {
        e.stopPropagation();
        this._showObservationPopup(e, badge);
      });
      overlay.appendChild(g);
    }

    _badgeSize(count, metrics) {
      const fontSize = metrics.fontSize * 0.9;
      const height = fontSize * 1.6;
      const width = Math.max(
        height,
        this.measureTextWidth(String(count), fontSize) + fontSize,
      );
      return { width, height, fontSize };
    }

    // Floating list of the topics a badge stands for.
    _showObservationPopup(event, { title, rows }) {
      this._closeObservationPopup();
      const popup = document.createElement("div");
      popup.className = "observation-popup";
      popup.addEventListener("click", (e) => e.stopPropagation());
      popup.addEventListener("wheel", (e) => e.stopPropagation());
      const head = document.createElement("div");
      head.className = "observation-popup-title";
      head.textContent = `${title} (${new Set(rows.map((r) => r.name)).size})`;
      const close = document.createElement("button");
      close.className = "observation-popup-close";
      close.textContent = "×";
      close.addEventListener("click", () => this._closeObservationPopup());
      head.appendChild(close);
      popup.appendChild(head);
      const list = document.createElement("div");
      list.className = "observation-popup-list";
      [...rows]
        .sort(
          (a, b) =>
            a.name.localeCompare(b.name) || a.path.localeCompare(b.path),
        )
        .forEach((row) => {
          const entry = document.createElement("div");
          entry.className = "observation-popup-row";
          const name = document.createElement("div");
          name.className = "observation-popup-topic";
          name.textContent = row.name;
          const path = document.createElement("div");
          path.className = "observation-popup-path";
          path.textContent = row.path;
          entry.append(name, path);
          list.appendChild(entry);
        });
      popup.appendChild(list);
      popup.style.left = `${event.clientX + 8}px`;
      popup.style.top = `${event.clientY + 8}px`;
      document.body.appendChild(popup);
      const bounds = popup.getBoundingClientRect();
      if (bounds.right > window.innerWidth)
        popup.style.left = `${Math.max(0, window.innerWidth - bounds.width - 8)}px`;
      if (bounds.bottom > window.innerHeight)
        popup.style.top = `${Math.max(0, window.innerHeight - bounds.height - 8)}px`;
      this.observationPopup = popup;
    }

    _closeObservationPopup() {
      this.observationPopup?.remove();
      this.observationPopup = null;
    }

    // Curve leaving `from` and entering `to` along the outward normal of the
    // side each port sits on, as a link leaves and enters its ports.
    _observationCurve(from, to, colorPreset) {
      const normal = (point) => (point.side === "WEST" ? -1 : 1);
      const start = {
        x: from.x + normal(from) * (from.r || 0) * 1.5,
        y: from.y,
      };
      const end = { x: to.x + normal(to) * (to.r || 0) * 1.5, y: to.y };
      const reach = Math.max(
        Math.hypot(end.x - start.x, end.y - start.y) * 0.15,
        ((from.r || 0) + (to.r || 0)) * 2,
      );
      const path = document.createElementNS(SVG_NS, "path");
      path.setAttribute(
        "d",
        `M ${start.x} ${start.y} C ${start.x + normal(from) * reach} ${start.y}` +
          ` ${end.x + normal(to) * reach} ${end.y} ${end.x} ${end.y}`,
      );
      path.classList.add("global-topic-line");
      path.style.stroke = this.colorPresets[colorPreset].edge;
      path.style.strokeWidth =
        OBSERVATION_LINE_WIDTH / (this.transform.k || 1) + "px";
      path.setAttribute("marker-end", `url(#arrowhead-global-${colorPreset})`);
      return path;
    }

    _drawGlobalTopicStar(overlay, entry, caption) {
      const positions = (ids) =>
        ids.map((id) => this.portAbsPos.get(id)).filter(Boolean);
      const publishers = positions(entry.publishers);
      const subscribers = positions(entry.subscribers);
      const members = publishers.concat(subscribers);
      if (members.length === 0) return;

      const metrics = this._globalStarMetrics();
      const hub = this._globalHubPoint(members, metrics);
      const gap = metrics.hubRadius + metrics.lineWidth;

      publishers.forEach((port) =>
        overlay.appendChild(
          this._globalTopicLine(
            this._pointAlong(port, hub, port.r * 1.5),
            this._pointAlong(hub, port, gap),
            metrics,
            "orange",
          ),
        ),
      );
      subscribers.forEach((port) =>
        overlay.appendChild(
          this._globalTopicLine(
            this._pointAlong(hub, port, gap),
            this._pointAlong(port, hub, port.r * 1.5),
            metrics,
            "green",
          ),
        ),
      );

      // One-sided topics reach a producer or consumer outside the system.
      const oneSided = publishers.length === 0 || subscribers.length === 0;
      this._appendGlobalHub(overlay, caption, hub, metrics, oneSided);
    }

    _globalStarMetrics() {
      const scale = this.transform.k || 1;
      return {
        lineWidth: STAR_LINE_WIDTH / scale,
        hubRadius: STAR_HUB_RADIUS / scale,
        fontSize: STAR_FONT_SIZE / scale,
      };
    }

    _globalHubPoint(members, metrics) {
      if (members.length === 1) {
        const only = members[0];
        return {
          x:
            only.x +
            (only.side === "WEST" ? -1 : 1) *
              Math.max(metrics.hubRadius * 6, only.r * 20),
          y: only.y,
        };
      }
      const sum = members.reduce(
        (acc, p) => ({ x: acc.x + p.x, y: acc.y + p.y }),
        { x: 0, y: 0 },
      );
      return { x: sum.x / members.length, y: sum.y / members.length };
    }

    // Point at `distance` from `from`, on the segment towards `to`.
    _pointAlong(from, to, distance) {
      const dx = to.x - from.x;
      const dy = to.y - from.y;
      const length = Math.hypot(dx, dy) || 1;
      const ratio = Math.min(1, distance / length);
      return { x: from.x + dx * ratio, y: from.y + dy * ratio };
    }

    _globalTopicLine(from, to, metrics, colorPreset) {
      const width = metrics.lineWidth;
      const line = document.createElementNS(SVG_NS, "line");
      line.setAttribute("x1", from.x);
      line.setAttribute("y1", from.y);
      line.setAttribute("x2", to.x);
      line.setAttribute("y2", to.y);
      line.classList.add("global-topic-line");
      line.style.stroke = this.colorPresets[colorPreset].edge;
      line.style.strokeWidth = width + "px";
      line.setAttribute("stroke-dasharray", `${width * 4} ${width * 2.5}`);
      line.setAttribute("marker-end", `url(#arrowhead-global-${colorPreset})`);
      return line;
    }

    _appendGlobalHub(overlay, topic, hub, metrics, oneSided) {
      const color = this.colorPresets.teal.edge;
      const background = this.isDarkMode()
        ? this.styleDefaults.dark.rootBg
        : this.styleDefaults.light.rootBg;
      const strokeW = metrics.lineWidth;
      const radius = metrics.hubRadius;

      const circle = document.createElementNS(SVG_NS, "circle");
      circle.setAttribute("cx", hub.x);
      circle.setAttribute("cy", hub.y);
      circle.setAttribute("r", radius);
      circle.classList.add("global-topic-hub");
      circle.style.fill = background;
      circle.style.stroke = color;
      circle.style.strokeWidth = strokeW + "px";
      if (oneSided) {
        circle.setAttribute(
          "stroke-dasharray",
          `${strokeW * 2} ${strokeW * 1.5}`,
        );
      }
      overlay.appendChild(circle);

      const fontSize = metrics.fontSize;
      const pad = fontSize * 0.4;
      const boxWidth = this.measureTextWidth(topic, fontSize) + pad * 2;
      const boxHeight = fontSize + pad * 2;
      const boxY = hub.y - radius - pad - boxHeight;

      const box = document.createElementNS(SVG_NS, "rect");
      box.setAttribute("x", hub.x - boxWidth / 2);
      box.setAttribute("y", boxY);
      box.setAttribute("width", boxWidth);
      box.setAttribute("height", boxHeight);
      box.setAttribute("rx", pad);
      box.classList.add("global-topic-label-box");
      box.style.fill = background;
      box.style.stroke = color;
      box.style.strokeWidth = strokeW + "px";
      overlay.appendChild(box);

      const label = document.createElementNS(SVG_NS, "text");
      label.setAttribute("x", hub.x);
      label.setAttribute("y", boxY + boxHeight / 2);
      label.textContent = topic;
      label.classList.add("global-topic-label");
      label.style.fontSize = fontSize + "px";
      label.style.fill = color;
      overlay.appendChild(label);
    }

    _isPort(data) {
      return !!(data.message_type && !data.from_port_id);
    }

    _isEdge(data) {
      return !!(data.from_port_id && data.to_port_id);
    }

    _getPortDirection(portId) {
      const nodeId = this.portToNode.get(String(portId));
      if (!nodeId) return null;

      const nodeData = this.elementData.get(nodeId);
      if (!nodeData) return null;

      const pid = String(portId);
      if ((nodeData.in_ports || []).some((p) => String(p.unique_id) === pid))
        return "upstream";
      if ((nodeData.out_ports || []).some((p) => String(p.unique_id) === pid))
        return "downstream";
      return null;
    }

    _applyNodeConnectionHighlight(portId, directionHint = null) {
      const nodeId = this.portToNode.get(String(portId));
      if (!nodeId) return;

      const nodeData = this.elementData.get(nodeId);
      if (!nodeData || nodeData.entity_type !== "node") return;

      const direction = directionHint || this._getPortDirection(portId);
      if (direction !== "upstream" && direction !== "downstream") return;

      const nodeGroup = this.elementById(nodeId);
      if (!nodeGroup) return;
      const rect = nodeGroup.querySelector(".node-rect");
      if (!rect) return;

      const state = this.nodeConnectionDirections.get(nodeId) || {
        upstream: false,
        downstream: false,
      };
      state[direction] = true;
      this.nodeConnectionDirections.set(nodeId, state);

      const strokeColor =
        state.upstream && state.downstream
          ? this.colorPresets.purple.edge
          : state.upstream
            ? this.colorPresets.green.edge
            : this.colorPresets.orange.edge;

      rect.classList.add("node-connection-highlight");
      rect.style.stroke = strokeColor;
      const currentBorderW = parseFloat(
        rect.getAttribute("stroke-width") || "1",
      );
      rect.style.strokeWidth = (currentBorderW * 2).toFixed(1) + "px";
    }

    _applyPortHighlight(id, colorPreset, directionHint = null) {
      const portGroup = this.elementById(id);
      if (!portGroup) return;
      const rect = portGroup.querySelector(".port-rect");
      if (!rect) return;
      rect.classList.add("port-highlighted");
      rect.style.fill = this.colorPresets[colorPreset].port;
      rect.style.stroke = this.colorPresets[colorPreset].port;
      this._applyNodeConnectionHighlight(id, directionHint);
    }

    _applyEdgeHighlight(id, colorPreset) {
      const edgePath = this.elementById(id);
      if (!edgePath) return;
      edgePath.classList.add("highlighted");
      const step = stepAttr(edgePath);
      if (!edgePath.classList.contains("service"))
        edgePath.setAttribute(
          "marker-end",
          `url(#arrowhead-highlighted-${colorPreset}-step-${step})`,
        );
      edgePath.style.stroke = this.colorPresets[colorPreset].edge;
      // A width that stands for the load is left to it.
      if (!this.linkLoads)
        edgePath.style.strokeWidth =
          (parseFloat(this.getLayerStyle(step).edgeW) * 2).toFixed(1) + "px";
      if (edgePath.parentNode) edgePath.parentNode.appendChild(edgePath);
    }
  }

  SD.diagrams.register("node_diagram", NodeDiagramModule);
})();
