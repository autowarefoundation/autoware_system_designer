(function () {
  const SVG_NS = ElkCanvas.SVG_NS;

  // Scripts of the scene and of its renderer, loaded from beside this one.
  const SCRIPT_BASE = (document.currentScript?.src || "").replace(/[^/]*$/, "");
  const SCENE_SCRIPTS = [
    "node_scene.js",
    "node_renderers/canvas.js",
    "node_minimap.js",
  ];
  // Rest of the pointer over a mark before its card shows, in milliseconds.
  const HOVER_REST_MS = 250;
  // Offset of the card of a mark from the pointer, in pixels.
  const HOVER_OFFSET_PX = 14;
  // Plug of a gateway node on a 10-unit grid: cable from the left, prongs to
  // the right.
  const GATEWAY_GLYPH = "M0.5 5H3M7 3v4H5a2 2 0 0 1 0-4zM7 4h2.5M7 6h2.5";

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

  // Layout graph around a root that carries boundary ports; it is not drawn.
  const CANVAS_ID = "__canvas__";
  // Layout graph around a component laid out alone.
  const COMPONENT_GRAPH_ID = "__component__";
  // Hop counts the trace of a selected box offers, Infinity for every hop,
  // and the share of its colour a hop keeps of the one before.
  const TRACE_HOPS = [1, 2, 3, Infinity];
  const TRACE_HOP_SHARE = 0.7;
  const TRACE_LEAST_SHARE = 0.35;
  // Speed of the flow marks of a rated link, at the floor of the load scale
  // and at its top, over the speed on a link without a rate.
  const FLOW_SPEED = [0.5, 3];
  // Least share of its scale the gauge of a rated box side shows.
  const GAUGE_LEAST_SHARE = 0.04;
  // Step of a zoom key, and px of a pan key.
  const KEY_ZOOM = 1.25;
  const KEY_PAN_PX = 80;
  // Fields of a box, a port and a link the filter reads.
  const FILTER_FIELDS = {
    boxes: ["name", "path", "compute_unit", "package", "communication_domain"],
    ports: ["name", "topic", "message_type", "communication_domain"],
    links: ["topic", "name", "message_type", "communication_domain"],
  };
  // Links one level of a graph may hold for NETWORK_SIMPLEX node placement,
  // whose run time climbs steeply with them.
  const PLACEMENT_LINK_LIMIT = 120;
  // Links of the busiest level of a graph, and of all its levels.
  const busiestLinks = (node) =>
    Math.max(
      node.edges?.length || 0,
      ...(node.children || []).map(busiestLinks),
    );
  const allLinks = (node) =>
    (node.edges?.length || 0) +
    (node.children || []).reduce((sum, child) => sum + allLinks(child), 0);
  // Growth of a link's width per decade of its bit rate, in its plain width.
  const LOAD_STEP = 0.8;
  // Width of the dot of a link on agnocast, in heights of its arrowhead.
  const AGNOCAST_DOT = 2.5;

  const topicName = (port) => port.topic || "";

  // Whether `element` or a box around it, the page aside, scrolls its
  // content.
  function inScrollingPane(element) {
    for (
      let pane = element;
      pane && pane !== document.body;
      pane = pane.parentElement
    ) {
      const { overflowX, overflowY } = getComputedStyle(pane);
      if (
        (pane.scrollHeight > pane.clientHeight &&
          /auto|scroll/.test(overflowY)) ||
        (pane.scrollWidth > pane.clientWidth && /auto|scroll/.test(overflowX))
      )
        return true;
    }
    return false;
  }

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

  // Bit rate as the inspector and the cards show it.
  const bitsOf = (rate) => `${SD.linkLoad.formatBitrate(rate) || "0 "}bit/s`;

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
      // Kind and id of the mark selected, and the latest drawing started.
      this.selected = null;
      this.drawCount = 0;
      // Set by destroy; a step still waiting then draws nothing.
      this.destroyed = false;
      // Hops lit up and down from a selected box, the share of its colour
      // the hop being lit takes, and the text of the filter.
      this.traceHops = 1;
      this.litShare = 1;
      this.filterText = "";
      // Whether the lit links show their flow, and whether a frame of it
      // is due.
      this.flowOn = !window.matchMedia?.("(prefers-reduced-motion: reduce)")
        .matches;
      this.flowing = false;
      // Boxes, ports and links the filter keeps, null without a filter.
      this.kept = null;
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

      // The scene drawn, its renderer and surface, the marks a selection
      // lit, and the id of the selected box that holds no other.
      this.scene = null;
      this.sceneRenderer = null;
      // View to place once the container has a size: {} for the whole
      // drawing, {focus} for the box of an entity; null when placed.
      this.pendingView = null;
      // Depth limit of each component of the drawing on screen, by id.
      this.drawnLevels = new Map();
      this.sceneSurface = null;
      this.sceneSize = { width: 0, height: 0 };
      this.litMarks = [];
      this.pickedBox = null;
      // Debug level whose marks are drawn in full; the others are faded.
      this.debugLevel = SD.debugLevel?.effective?.() ?? null;
      // Mark under the pointer, and its card once the pointer rests.
      this.hoverMark = null;
      this.hoverCard = null;
      // Milliseconds of the last transform, layout, scene build and frame,
      // and the marks the last frame drew.
      this.timings = {};

      // Settles once the first layout is drawn.
      this.ready = this.init();
    }

    async init() {
      await this.initElk();
      for (const script of SCENE_SCRIPTS)
        await DiagramBase.loadScript(SCRIPT_BASE + script);
      if (this.destroyed) return;
      this._buildControls();
      this._bindKeys();
      await this.loadAndRender();
    }

    // ── Controls ──────────────────────────────────────────────────────────────────

    // Controls of the diagram: the hops of the trace.
    _buildControls() {
      const bar = document.createElement("div");
      bar.className = "node-controls";

      const hops = document.createElement("div");
      hops.className = "node-segment";
      hops.title = "Hops lit up and down from the selected box ( [ and ] )";
      TRACE_HOPS.forEach((count) => {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = Number.isFinite(count) ? String(count) : "all";
        button.addEventListener("click", () => this.setTraceHops(count));
        hops.appendChild(button);
      });
      const trace = document.createElement("div");
      trace.className = "panel-row";
      const traceLabel = document.createElement("span");
      traceLabel.className = "panel-row-label";
      traceLabel.textContent = "Trace hops";
      trace.append(traceLabel, hops);

      bar.append(trace);
      this.controls = { hops };
      this._markControls();
      this.mountControls(bar);
    }

    _markControls() {
      if (!this.controls) return;
      [...this.controls.hops.children].forEach((button, index) =>
        button.classList.toggle("active", TRACE_HOPS[index] === this.traceHops),
      );
    }

    // Keys of the diagram while it is shown, no popup is open, no field has
    // the focus and no other handler took the key; an arrow is left to a
    // focused element in a scrolling pane outside the diagram. F
    // or 0 fits the drawing, + and - zoom on the middle of the view, the
    // arrows move it, [ and ] take a hop off and add one to the trace.
    _bindKeys() {
      this._keyHandler = (event) => {
        if (event.ctrlKey || event.metaKey || event.altKey) return;
        if (event.defaultPrevented) return;
        if (!this.sceneRenderer || !this.container.offsetParent) return;
        if (
          document.querySelector(".popup-overlay.open, #settings-overlay.open")
        )
          return;
        const target = event.target;
        if (
          target?.isContentEditable ||
          ["INPUT", "TEXTAREA", "SELECT"].includes(target?.tagName)
        )
          return;
        const pan = {
          ArrowLeft: [KEY_PAN_PX, 0],
          ArrowRight: [-KEY_PAN_PX, 0],
          ArrowUp: [0, KEY_PAN_PX],
          ArrowDown: [0, -KEY_PAN_PX],
        }[event.key];
        const at = TRACE_HOPS.indexOf(this.traceHops);
        if (pan && !this.container.contains(target) && inScrollingPane(target))
          return;
        if (pan) {
          this.transform.x += pan[0];
          this.transform.y += pan[1];
          this.updateTransform();
        } else if (event.key === "f" || event.key === "0") this.fitToScreen();
        else if (event.key === "+" || event.key === "=")
          this.zoomAt(KEY_ZOOM, ...this._viewMiddle());
        else if (event.key === "-")
          this.zoomAt(1 / KEY_ZOOM, ...this._viewMiddle());
        else if (event.key === "[")
          this.setTraceHops(TRACE_HOPS[Math.max(0, at - 1)]);
        else if (event.key === "]")
          this.setTraceHops(
            TRACE_HOPS[Math.min(TRACE_HOPS.length - 1, at + 1)],
          );
        else return;
        event.preventDefault();
      };
      document.addEventListener("keydown", this._keyHandler);
    }

    // The flow marks move while a link is lit and the diagram is on screen;
    // each frame that draws some asks for the next.
    _startFlow() {
      this.flowing =
        this.flowOn && this.litMarks.some((mark) => mark.lines !== undefined);
      this._requestDraw();
    }

    // Whether the lit links show their flow.
    setFlow(on) {
      this.flowOn = !!on;
      this._startFlow();
    }

    _viewMiddle() {
      return [this.sceneSize.width / 2, this.sceneSize.height / 2];
    }

    // Lights `hops` hops up and down from a selected box.
    setTraceHops(hops) {
      this.traceHops = TRACE_HOPS.includes(hops) ? hops : 1;
      this._markControls();
      if (this.selected?.kind === "box" && this.scene)
        this._reselect(this.selected);
    }

    // Dims every mark the words of `text` do not all match: a box by its
    // name, path, package, compute unit or domain, with what it holds; a
    // port and a link by name, topic, message type or domain. A box stays
    // with a port of its own that matches, a box holding one that stays
    // stays, and so does a link between two ports that stay. An empty text
    // dims none.
    setFilter(text) {
      this.filterText = String(text || "").trim();
      this._applyFilter();
    }

    _applyFilter() {
      if (!this.scene) return;
      const words = this.filterText.toLowerCase().split(/\s+/).filter(Boolean);
      this.kept = words.length ? this._keptBy(words) : null;
      this.scene.dim(this.kept);
      this.minimap?.paint();
      this._requestDraw();
      this.options.onFilter?.(this.filterMatches());
    }

    // What the filter keeps: the counts of its boxes and links, and the
    // topics, message types and compute units among them that hold one of
    // its words, sorted; null without a filter.
    filterMatches() {
      if (!this.kept || !this.scene) return null;
      const words = this.filterText.toLowerCase().split(/\s+/).filter(Boolean);
      const named = (values) =>
        [...new Set(values.flat().filter(Boolean).map(String))]
          .filter((value) =>
            words.some((word) => value.toLowerCase().includes(word)),
          )
          .sort();
      const { boxes, ports } = this.scene;
      const keptPorts = [...this.kept.ports].map((index) => ports[index].data);
      return {
        boxes: this.kept.boxes.size,
        links: this.kept.links.size,
        topics: named(keptPorts.map((data) => data?.topic)),
        types: named(keptPorts.map((data) => data?.message_type)),
        units: named(
          [...this.kept.boxes].map((index) => boxes[index].data?.compute_unit),
        ),
      };
    }

    // Indices of the boxes, ports and links that stay with the filter `words`.
    _keptBy(words) {
      const { boxes, ports, links, indexOf } = this.scene;
      const matches = (kind, data) => {
        const text = FILTER_FIELDS[kind]
          .map((field) => data?.[field])
          .flat()
          .filter(Boolean)
          .join(" ")
          .toLowerCase();
        return words.every((word) => text.includes(word));
      };
      const kept = { boxes: new Set(), ports: new Set(), links: new Set() };
      const named = new Set();
      boxes.forEach((box, index) => {
        if (
          named.has(box.parent) ||
          (box.depth > 0 && matches("boxes", box.data))
        )
          named.add(index);
      });
      ports.forEach((port, index) => {
        if (named.has(port.box) || matches("ports", port.data)) {
          kept.ports.add(index);
          kept.boxes.add(port.box);
        }
      });
      named.forEach((index) => kept.boxes.add(index));
      [...kept.boxes].forEach((index) => {
        for (
          let parent = boxes[index].parent;
          parent >= 0 && !kept.boxes.has(parent);
          parent = boxes[parent].parent
        )
          kept.boxes.add(parent);
      });
      links.forEach((link, index) => {
        const from = indexOf.ports.get(String(link.data?.from_port_id));
        const to = indexOf.ports.get(String(link.data?.to_port_id));
        if (
          matches("links", link.data) ||
          (kept.ports.has(from) && kept.ports.has(to))
        )
          kept.links.add(index);
      });
      return kept;
    }

    // Draws the structure again with the depth limits and the hidden
    // entities of `options`, in place: the selection stays, and so does the
    // spot of the screen where the component with a changed limit, or
    // without one the box in the middle of the view, is drawn. Settles once
    // drawn, false when a later call took over or the drawing failed.
    async redraw({ componentDepth, hiddenIds }) {
      await this.ready;
      if (this.destroyed) return false;
      const levels = this.drawnLevels;
      if (typeof componentDepth === "function")
        this.componentDepth = (component) =>
          Math.max(1, componentDepth(component));
      this.hiddenIds = hiddenIds || new Set();
      const changed = (this.structureRoot?.children || [])
        .filter(
          (child) =>
            levels.get(String(child.unique_id)) !== this.componentDepth(child),
        )
        .map((child) => String(child.unique_id));
      return this.loadAndRender({ changed });
    }

    // Loads the mode's structure and draws it fitted to the viewport. With
    // `held`, the ids of the boxes to hold the view on, the view and the
    // selection are kept. False when a later drawing took over or this one
    // failed, which leaves the error message and no drawing.
    async loadAndRender(held = null) {
      const count = ++this.drawCount;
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
        const started = performance.now();
        const elkGraph = this.transformDataToElk(data);
        this.timings.transform = performance.now() - started;
        const graph = await this.layoutNodeDiagram(
          elkGraph,
          () => count !== this.drawCount,
        );
        if (!graph || count !== this.drawCount) return false;
        const laidOut = performance.now();
        const anchor = held && this._viewAnchor(held.changed);
        const selected = held && this.selected;
        this.renderNodeDiagram(graph);
        this.drawnLevels = new Map(
          (data.children || []).map((child) => [
            String(child.unique_id),
            this.componentDepth(child),
          ]),
        );
        if (anchor) this._holdView(anchor);
        else this.fitToScreen();
        if (selected) this._reselect(selected);
        this.timings.render = performance.now() - laidOut;
        return true;
      } catch (error) {
        if (count !== this.drawCount) return false;
        console.error("Error loading node diagram:", error);
        this._dropDrawing();
        this.showError(`Error loading node diagram: ${error.message}`);
        return false;
      }
    }

    // Releases the scene and what draws it; the diagram holds no drawing after.
    _dropDrawing() {
      if (this._drawRequest) cancelAnimationFrame(this._drawRequest);
      this._drawRequest = null;
      this._hideHoverCard();
      this._sceneResize?.disconnect();
      this.sceneRenderer?.destroy();
      this.sceneRenderer = null;
      this.minimap?.destroy();
      this.minimap = null;
      this.scene = null;
      this.selected = null;
      this.litMarks = [];
      this.flowing = false;
      this.drawnLevels = new Map();
      this.pendingView = null;
    }

    // Box to hold the view on and its corner on the screen: the first of
    // `ids` drawn in the view, else the innermost box over the middle of the
    // view; null without a drawing or a box there.
    _viewAnchor(ids) {
      if (!this.scene) return null;
      const { x, y, k } = this.transform;
      const { width, height } = this.sceneSize;
      const { boxes } = this.scene;
      const inView = (box) =>
        box.x * k + x < width &&
        (box.x + box.w) * k + x > 0 &&
        box.y * k + y < height &&
        (box.y + box.h) * k + y > 0;
      const middle = { x: (width / 2 - x) / k, y: (height / 2 - y) / k };
      const over = (box) =>
        box.depth > 0 &&
        box.x <= middle.x &&
        middle.x <= box.x + box.w &&
        box.y <= middle.y &&
        middle.y <= box.y + box.h;
      const box =
        ids
          .map((id) => boxes[this.scene.indexOf.boxes.get(id)])
          .find((found) => found && inView(found)) ||
        boxes.filter(over).sort((a, b) => b.depth - a.depth)[0];
      return box && { id: box.id, x: box.x * k + x, y: box.y * k + y };
    }

    // Moves the view so the box of `anchor`, or the nearest box around it
    // that is drawn, has its corner where the anchor had it; fits the
    // drawing when none is drawn.
    _holdView(anchor) {
      if (this.pendingView) {
        this._placePendingView();
        return;
      }
      const index = this._drawnBox(anchor.id);
      if (index === undefined) {
        this.fitToScreen();
        return;
      }
      const box = this.scene.boxes[index];
      const { k } = this.transform;
      this.transform = {
        k,
        x: anchor.x - box.x * k,
        y: anchor.y - box.y * k,
      };
      this.updateTransform();
    }

    // Index of the box drawn for the entity `id`, or for the nearest entity
    // around it that is drawn; undefined when none is.
    _drawnBox(id) {
      const { boxes } = this.scene.indexOf;
      let drawnId = String(id);
      while (drawnId && !boxes.has(drawnId))
        drawnId = this.parentOf.get(drawnId);
      return drawnId ? boxes.get(drawnId) : undefined;
    }

    // Selects the mark of `selected` as a click would, a box closed since by
    // the box that stands in for it.
    _reselect({ kind, id }) {
      const list = { box: "boxes", port: "ports", link: "links" }[kind];
      const index =
        kind === "box" ? this._drawnBox(id) : this.scene.indexOf[list].get(id);
      if (index === undefined) return;
      this._selectMark({ kind, index, mark: this.scene[list][index] });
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

    // `graphData` laid out; null once `superseded()` tells a later drawing
    // took over.
    async layoutNodeDiagram(graphData, superseded = () => false) {
      if (!this.elk) throw new Error("ELK instance not initialized");

      const placedBy = (strategy, constraints = "QUADRATIC") => ({
        layoutOptions: {
          algorithm: "layered",
          "org.eclipse.elk.direction": "RIGHT",
          "org.eclipse.elk.edgeRouting": "ORTHOGONAL",
          // Layer assignment minimizes total edge length, so connected boxes stay
          // adjacent.
          "org.eclipse.elk.layered.layering.strategy": "NETWORK_SIMPLEX",
          "org.eclipse.elk.layered.nodePlacement.strategy": strategy,
          // Horizontal compaction pass over the placed graph. SCANLINE
          // constraints are the fast ones, and reject the hitboxes of a
          // graph with nested levels.
          "org.eclipse.elk.layered.compaction.postCompaction.strategy": "LEFT",
          "org.eclipse.elk.layered.compaction.postCompaction.constraints":
            constraints,
          "org.eclipse.elk.padding": "[top=50,left=50,bottom=50,right=50]",
        },
      });
      const started = performance.now();
      const graph = await this._layoutStaged(graphData, placedBy, superseded);
      if (!graph) return null;
      this.timings.layout = performance.now() - started;
      return graph;
    }

    // Lays the graph out in stages. Each component, an entity directly in the
    // root or in a compute unit that holds others, is laid out alone, side
    // by side with the others; the root then places the components as boxes
    // of that size, their ports where the inner layout put them. A component
    // is laid out twice: its widths are known once laid out and its titles
    // are sized from them, so the second layout makes room for the titles.
    // The sizing layout takes the fastest node placement: the widths it
    // gives are close to the placed ones, and a title is held by the minimum
    // width set from it. A compute unit and the root take the width of their
    // widest member for the sizing of theirs. The title layouts belong to
    // the latest drawing, so a superseded one stops ahead of sizing them.
    async _layoutStaged(graphData, placedBy, superseded) {
      const root =
        graphData.id === CANVAS_ID ? graphData.children[0] : graphData;
      const isUnit = (node) =>
        this.elementData.get(node.id)?.entity_type === "compute_unit";
      const holders = [root, ...(root.children || []).filter(isUnit)];
      // Each component with the box holding it and its place in that box,
      // the largest first.
      const components = holders
        .flatMap((holder) =>
          (holder.children || []).map((child, index) => ({
            holder,
            index,
            node: child,
          })),
        )
        .filter(({ node }) => !isUnit(node) && node.children?.length)
        .sort(
          (a, b) =>
            ElkCanvas.graphElements(b.node) - ElkCanvas.graphElements(a.node),
        );
      // Each component laid out alone, placed by `pick` of it and compacted
      // with SCANLINE constraints; one that fails so is placed by SIMPLE.
      const alone = async (pick) =>
        (
          await this.elk.layoutEach(
            components.map(({ node }) => [
              { id: COMPONENT_GRAPH_ID, children: [node] },
              placedBy(pick(node), "SCANLINE"),
              placedBy("SIMPLE"),
            ]),
          )
        ).map((graph) => graph.children[0]);

      const marks = [performance.now()];
      const sized = new Map(
        (await alone(() => "SIMPLE")).map((node) => [node.id, node]),
      );
      if (superseded()) return null;
      const widthOf = (node) => sized.get(node.id)?.width ?? node.width ?? 0;
      const widest = (nodes) => Math.max(0, ...nodes.map(widthOf));
      const sizedRoot = {
        ...root,
        children: (root.children || []).map((child) =>
          isUnit(child)
            ? {
                ...child,
                width: widest(child.children || []),
                children: (child.children || []).map(
                  (member) => sized.get(member.id) || member,
                ),
              }
            : sized.get(child.id) || child,
        ),
      };
      sizedRoot.width = widest(sizedRoot.children);
      this._sizeContainerTitles(
        root === graphData
          ? sizedRoot
          : { ...graphData, children: [sizedRoot] },
        graphData,
      );

      marks.push(performance.now());
      // NETWORK_SIMPLEX placement minimizes the vertical run of the links
      // between ports, which keeps a chain of boxes level. A component with
      // a level too large for it is placed by SIMPLE, which packs the boxes
      // closest.
      const laid = await alone((node) =>
        ElkCanvas.fitsCompactPlacement(node) &&
        busiestLinks(node) <= PLACEMENT_LINK_LIMIT
          ? "NETWORK_SIMPLEX"
          : "SIMPLE",
      );
      const inside = new Map();
      components.forEach(({ holder, index, node }, at) => {
        const placed = laid[at];
        inside.set(node.id, placed);
        holder.children[index] = {
          ...node,
          children: undefined,
          edges: undefined,
          width: placed.width,
          height: placed.height,
          ports: placed.ports,
          properties: {
            ...node.properties,
            "org.eclipse.elk.nodeSize.constraints": "",
            "org.eclipse.elk.portConstraints": "FIXED_POS",
          },
        };
      });

      marks.push(performance.now());
      const graph = await this._layoutRoot(graphData, placedBy);
      marks.push(performance.now());
      const fill = (node) =>
        (node.children || []).forEach((child, index) => {
          const placed = inside.get(child.id);
          if (placed)
            node.children[index] = { ...placed, x: child.x, y: child.y };
          else fill(child);
        });
      fill(graph);
      // Milliseconds of the sizing and the placing of the components, and
      // of the root.
      this.timings.stages = {
        sizing: marks[1] - marks[0],
        components: marks[2] - marks[1],
        root: marks[3] - marks[2],
      };
      return graph;
    }

    // Layout of the root with its components as boxes, which the root and
    // its compute units place as one level: by NETWORK_SIMPLEX within the
    // links it takes, else by SIMPLE, compacted with SCANLINE constraints. A
    // root one of them fails on takes the next, QUADRATIC constraints last.
    async _layoutRoot(graphData, placedBy) {
      const attempts = [
        ...(allLinks(graphData) <= PLACEMENT_LINK_LIMIT
          ? [placedBy("NETWORK_SIMPLEX", "SCANLINE")]
          : []),
        placedBy("SIMPLE", "SCANLINE"),
      ];
      for (const options of attempts) {
        try {
          return await this.elk.layout(structuredClone(graphData), options);
        } catch {
          // The next attempt lays it out.
        }
      }
      return this.elk.layout(graphData, placedBy("SIMPLE"));
    }

    // Draws `graph` as a scene on the canvas renderer, with the topic stars
    // and observation lines on an SVG layer over it. The surface takes the
    // pointer: a click selects the mark the scene finds under it, and a
    // pointer resting on a mark shows its card.
    renderNodeDiagram(graph) {
      this._closeObservationPopup();
      this._hideHoverCard();
      this.activeGlobalTopics = [];
      this.activeObservations = [];
      this.nodeConnectionDirections.clear();
      this.pickedBox = null;
      this.litMarks = [];
      this.selected = null;
      this.flowing = false;
      this.sceneRenderer?.destroy();
      this.minimap?.destroy();
      this._sceneResize?.disconnect();
      this.container.innerHTML = "";
      this._colors?.clear();
      this._computeThemeStyles();

      const started = performance.now();
      this.scene = SD.nodeScene.build(
        graph.id === CANVAS_ID ? graph.children[0] : graph,
        {
          dataOf: (id) => this.elementData.get(id),
          stepOf: (id) => this._stepOf(id),
          styleOf: (step) => this.getLayerStyle(step),
          boxPaint: (...args) => this._boxPaint(...args),
          labelOf: (...args) => this._labelOf(...args),
          textMarks: (...args) => this._textMarks(...args),
          glyphMarks: (...args) => this._glyphMarks(...args),
          portMark: (...args) => this._portMark(...args),
          linkMark: (...args) => this._linkMark(...args),
        },
      );
      this.scene.fade(this.debugLevel);
      this.timings.scene = performance.now() - started;
      this.graphBBox = this.scene.bounds;
      this._indexPositions();

      const surface = document.createElement("div");
      surface.className = "node-scene";
      this.container.appendChild(surface);
      this.sceneSurface = surface;
      this.sceneSize = {
        width: surface.clientWidth,
        height: surface.clientHeight,
      };
      this.sceneRenderer = SD.nodeRenderers.canvas(surface, this.scene, {
        fontFamily: this._measureFontFamily || "sans-serif",
        flowColor: this._cssColor("var(--bg-primary)"),
      });
      surface.appendChild(this._buildOverlay());
      this.minimap = SD.nodeMinimap(surface, this.scene, {
        fontFamily: this._measureFontFamily || "sans-serif",
        onMove: (x, y) => this._centreOn(x, y),
      });
      this.setupZoomPan(surface, null);
      this._bindPointer(surface);
      this._sceneResize = new ResizeObserver(() => {
        this.sceneSize = {
          width: surface.clientWidth,
          height: surface.clientHeight,
        };
        this._placePendingView();
        this._requestDraw();
      });
      this._sceneResize.observe(surface);

      this.currentGraph = graph;
      this._applyLinkLoads();
      this._applyFilter();
    }

    // ── Scene drawing ─────────────────────────────────────────────────────────────

    // Colour as the canvas reads it, "#rrggbb" or "rgba(r, g, b, a)", with the
    // custom properties of the page resolved; null for none.
    _cssColor(value) {
      if (!value || value === "none") return null;
      this._colorCtx ||= document.createElement("canvas").getContext("2d");
      this._colors ||= new Map();
      if (!this._colors.has(value)) {
        const page = getComputedStyle(document.documentElement);
        this._colorCtx.fillStyle = "#000";
        this._colorCtx.fillStyle = value.replace(
          /var\((--[\w-]+)\)/g,
          (_, name) => page.getPropertyValue(name).trim(),
        );
        this._colors.set(value, this._colorCtx.fillStyle);
      }
      return this._colors.get(value);
    }
    // Paint of a box. A domain bridge is a box with a pier inside each port
    // side, between the ports and their labels, filled with the grey tone of
    // the source domain before its split and of the destination domain after.
    _boxPaint(node, data, depth, style) {
      const { fillColor, strokeColor } = this._boxColors(data, depth);
      const line = parseFloat(style.borderW);
      const unit = data.entity_type === "compute_unit";
      const bridge = data.domain_bridge;
      const tones = BRIDGE_TONES[this.isDarkMode() ? "dark" : "light"];
      const [from, to] = (bridge?.tones || []).map(
        (index) => tones[index] || tones[0],
      );
      const pier = style.portLabelOffset * BRIDGE_PIER_INSET;
      return {
        fill: this._cssColor(bridge ? from || tones[0] : fillColor),
        stroke: this._cssColor(strokeColor),
        line,
        radius: bridge ? 0 : style.cornerR,
        dash: unit
          ? [line * 6, line * 4]
          : data.entity_type === "remap_hub"
            ? [line * 5, line * 2.5]
            : null,
        hollow: unit,
        tone: bridge
          ? {
              split: this._bridgeSplit(data, node.width, style),
              fill: this._cssColor(to || tones[0]),
            }
          : null,
        piers: bridge ? [pier, node.width - pier] : null,
      };
    }

    // Name of a box as its title lays it out: its size, the height of its
    // middle under the top of the box and its paint, with the fill around it
    // for the halo; null for a box without a title.
    _labelOf(node, data, depth, style) {
      const title = this.titles.get(node.id);
      if (!title || !node.labels?.length) return null;
      const bold = isBoldTitle(depth, data.entity_type);
      const layout =
        this.titleLayouts.get(node.id) ||
        this._layoutTitle(title, style.fontSize, node.width, bold);
      const visGuide = data.vis_guide || {};
      const dark = this.isDarkMode();
      const last = layout.lines[layout.lines.length - 1];
      const captionHeight = title.caption
        ? layout.captionSize * TITLE_LINE_HEIGHT
        : 0;
      const { fillColor } = this._boxColors(data, depth);
      return {
        text: title.tokens[title.tokens.length - 1],
        size: layout.fontSize,
        y:
          layout.fontSize * 0.5 +
          captionHeight +
          (last ? last.top + (last.size * TITLE_LINE_HEIGHT) / 2 : 0),
        fill: this._cssColor(
          dark
            ? visGuide.dark_text_color || "#e9ecef"
            : visGuide.text_color || "#333",
        ),
        halo: this._cssColor(
          data.domain_bridge
            ? BRIDGE_TONES[dark ? "dark" : "light"][0]
            : fillColor !== "none"
              ? fillColor
              : this.styleDefaults[dark ? "dark" : "light"].rootBg,
        ),
        bold,
        opacity: data.entity_type === "system" ? SYSTEM_TITLE_OPACITY : 1,
      };
    }

    // Rectangle and text of the badge at the foot of a node, naming the
    // container it is loaded into; null for a node outside a container.
    _badgeOf(node, data, style) {
      const target = String(this.getContainerTarget(data));
      if (!target) return null;
      const h = style.badgeH;
      const pad = style.badgePad;
      const w = Math.min(
        node.width - pad * 2,
        Math.max(
          h * 2,
          this.measureTextWidth(target, style.badgeFontSz) + pad * 2,
        ),
      );
      return {
        x: (node.width - w) / 2,
        y: node.height - h - pad,
        w,
        h,
        text: this.truncatedText(target, w - pad * 2, style.badgeFontSz),
      };
    }

    // Texts of a box, from its corner: its title and the name on its badge.
    _textMarks(node, data, depth, style) {
      const marks = this._titleMarks(node, data, depth, style);
      const badge = this._badgeOf(node, data, style);
      if (badge)
        marks.push({
          x: node.width / 2,
          y: badge.y + badge.h / 2 + 0.5,
          text: badge.text,
          size: style.badgeFontSz,
          fill: this._cssColor(this.isDarkMode() ? "#dee2e6" : "#495057"),
          opacity: 1,
          bold: false,
          anchor: "middle",
          width: this.measureTextWidth(badge.text, style.badgeFontSz),
        });
      return marks;
    }

    // Glyphs of a box, from its corner: the back of its badge, and the
    // hardware mark of a gateway node on its input side, above its inputs, so
    // hardware reads as the source of the node in the left-to-right flow. The
    // hardware mark carries the peripherals of the node.
    _glyphMarks(node, data, style) {
      const marks = [];
      const dark = this.isDarkMode();
      const radius = Math.max(1, Math.round(style.cornerR * 0.6));
      const badge = this._badgeOf(node, data, style);
      if (badge)
        marks.push({
          x: badge.x,
          y: badge.y,
          w: badge.w,
          h: badge.h,
          radius,
          line: parseFloat(style.borderW),
          fill: this._cssColor(dark ? "rgba(0,0,0,0.25)" : "#e9ecef"),
          stroke: this._cssColor(dark ? "#6c757d" : "#adb5bd"),
        });
      if (this._isGateway(data)) {
        const size = this._gatewayIconSize(style);
        const pad = style.badgePad;
        const westTops = (node.ports || [])
          .filter((port) => (port.x || 0) + port.width / 2 <= node.width / 2)
          .map((port) => port.y || 0);
        const tone = this._cssColor("var(--state-ok)");
        marks.push({
          x: pad * 2,
          y: westTops.length
            ? Math.min(...westTops) - style.portSpacing - pad - size
            : Math.round(style.nodeBaseH / 2),
          w: size,
          h: size,
          radius,
          line: 1,
          fill: this._cssColor("var(--bg-secondary)"),
          stroke: tone,
          path: GATEWAY_GLYPH,
          pathScale: size / 10,
          pathStroke: tone,
          data: { peripherals: this.gateways.get(data.path) },
        });
      }
      return marks;
    }

    // Texts of a box's title, from the corner of the box: the caption, then
    // the tokens of each line side by side around the middle of the box.
    _titleMarks(node, data, depth, style) {
      const title = this.titles.get(node.id);
      if (!title || !node.labels?.length) return [];
      const visGuide = data.vis_guide || {};
      const bold = isBoldTitle(depth, data.entity_type);
      const layout =
        this.titleLayouts.get(node.id) ||
        this._layoutTitle(title, style.fontSize, node.width, bold);
      const { fontSize, captionSize } = layout;
      const dark = this.isDarkMode();
      const muted = this._cssColor(
        dark
          ? visGuide.dark_text_color || "#adb5bd"
          : visGuide.text_color || "#6c757d",
      );
      const name = this._cssColor(
        dark
          ? visGuide.dark_text_color || "#e9ecef"
          : visGuide.text_color || "#333",
      );
      const isSystem = data.entity_type === "system";
      const centre = node.width / 2;
      const marks = [];
      let y = fontSize * 0.5;
      if (title.caption) {
        marks.push({
          x: centre,
          y: y + (captionSize * TITLE_LINE_HEIGHT) / 2,
          text: title.caption,
          size: captionSize,
          fill: muted,
          opacity: 1,
          bold: false,
          anchor: "middle",
          width: this.measureTextWidth(title.caption, captionSize),
          title: true,
        });
        y += captionSize * TITLE_LINE_HEIGHT;
      }
      layout.lines.forEach((line) => {
        const middle = y + line.top + (line.size * TITLE_LINE_HEIGHT) / 2;
        const widths = line.tokens.map(
          (token) =>
            this.measureTextWidth(token.text, token.size) *
            (bold && token.own ? BOLD_WIDTH_FACTOR : 1),
        );
        let x = centre - widths.reduce((sum, width) => sum + width, 0) / 2;
        line.tokens.forEach((token, index) => {
          marks.push({
            x,
            y: middle + (line.size - token.size) * MIDDLE_OVER_BASELINE,
            text: token.text,
            size: token.size,
            fill: token.own ? name : muted,
            opacity: isSystem
              ? SYSTEM_TITLE_OPACITY
              : token.own
                ? 1
                : PREFIX_OPACITY,
            bold: token.own && bold,
            anchor: "start",
            width: widths[index],
            title: true,
          });
          x += widths[index];
        });
      });
      return marks;
    }
    // Glyph of a port and its labels, from the corner of the port.
    _portMark(port, node, data, style) {
      const portData = this.elementData.get(port.id) || {};
      const remapped = portData.is_remapped === true;
      const global = portData.is_global === true && !remapped;
      const visGuide = data.vis_guide || {};
      const fill = this._cssColor(
        this.isDarkMode()
          ? visGuide.dark_text_color || "#e9ecef"
          : visGuide.text_color || "#333",
      );
      const split = data.domain_bridge
        ? this._bridgeSplit(data, node.width, style)
        : null;
      const labels = (port.labels || []).map((label) => {
        const lx = (label.x || 0) + (label.width || 0) / 2;
        const west = lx >= 0;
        const mark = {
          y: (label.y || 0) + (label.height || 0) / 2,
          text: label.text,
          size: style.portLabelFontSz,
          fill,
          opacity: 1,
          bold: false,
          width: label.width || 0,
        };
        if (split === null)
          return {
            ...mark,
            x: lx + (west ? 1 : -1) * style.portLabelOffset,
            anchor: "middle",
          };
        const gap = style.portLabelOffset * BRIDGE_SPLIT_GAP;
        return {
          ...mark,
          x: split - (port.x || 0) + (west ? -gap : gap),
          anchor: west ? "end" : "start",
        };
      });
      return {
        shape: remapped ? "circle" : global ? "diamond" : "square",
        fill: this._cssColor(
          global ? "rgba(32, 201, 151, 0.3)" : "var(--bg-tertiary)",
        ),
        stroke: this._cssColor(global ? "#20c997" : "var(--text-muted)"),
        data: portData,
        labels,
      };
    }
    // Line of a link; null for an edge that only orders the layout. A service
    // link carries a call and its response: no arrow of a data flow. A
    // cross-domain link no domain bridge carries keeps its colour whatever is
    // measured on it.
    _linkMark(edge, step, style) {
      if (edge.id.startsWith("__observes__")) return null;
      const data = this.elementData.get(edge.id) || {};
      const width = parseFloat(style.edgeW);
      const unbridged = !!data.communication_domains && !data.domain_bridge;
      return {
        width,
        color: this._cssColor(
          unbridged ? "var(--error-color)" : "var(--text-secondary)",
        ),
        pinned: unbridged,
        arrow: data.service
          ? null
          : {
              length: parseFloat(style.arrowW),
              width: parseFloat(style.arrowH),
            },
        dash: data.is_remap_edge
          ? [width, width * 6]
          : data.service
            ? [1, 3]
            : data.debug
              ? [4, 3]
              : null,
        cap: data.is_remap_edge || data.service ? "round" : "butt",
        data,
      };
    }

    // Centre and side of each drawn port and rectangle of each drawn box, in
    // the space of the scene, for the lines drawn across the hierarchy.
    _indexPositions() {
      this.portAbsPos.clear();
      this.boxAbsPos.clear();
      this.scene.boxes.forEach((box) =>
        this.boxAbsPos.set(box.id, {
          x: box.x,
          y: box.y,
          width: box.w,
          height: box.h,
        }),
      );
      this.scene.ports.forEach((port) => {
        const box = this.scene.boxes[port.box];
        const half = port.size / 2;
        const x = port.x + half;
        this.portAbsPos.set(port.id, {
          x,
          y: port.y + half,
          r: half,
          side: x - box.x > box.w / 2 ? "EAST" : "WEST",
        });
      });
    }

    // SVG layer over the scene, in its space, for the topic stars and the
    // observation lines; only their badges take the pointer.
    _buildOverlay() {
      const svg = document.createElementNS(SVG_NS, "svg");
      svg.classList.add("node-overlay");
      svg.appendChild(this._buildArrowDefs("none"));
      this.globalOverlay = document.createElementNS(SVG_NS, "g");
      this.globalOverlay.setAttribute("id", "global-topic-overlay");
      svg.appendChild(this.globalOverlay);
      return svg;
    }

    _bindPointer(surface) {
      const markAt = (event) => {
        const rect = surface.getBoundingClientRect();
        const { x, y, k } = this.transform;
        return this.scene.hit(
          (event.clientX - rect.left - x) / k,
          (event.clientY - rect.top - y) / k,
          k,
        );
      };
      surface.addEventListener("click", (event) => {
        if (!this.hasDragged) this._selectMark(markAt(event));
      });
      surface.addEventListener("dblclick", (event) => {
        const hit = markAt(event);
        const peripherals =
          hit?.kind === "glyph" ? hit.mark.data?.peripherals : null;
        if (peripherals?.length)
          this.options.onOpenPeripheral?.(peripherals[0]);
        else if (hit?.kind === "box") this._toggleInside(hit.mark);
      });
      surface.addEventListener("mousemove", (event) => {
        if (this.isDragging || event.target.closest?.(".node-minimap"))
          this._hideHoverCard();
        else this._hover(markAt(event), event);
      });
      surface.addEventListener("mouseleave", () => this._hideHoverCard());
      surface.addEventListener("wheel", () => this._hideHoverCard(), {
        passive: true,
      });
    }

    // Asks the host to open the inside of the entity of `box`, drawn closed,
    // or to close it, drawn open: the depth limit of its component moves to
    // the level under it, or to its own. The component is level 1.
    _toggleInside(box) {
      const top = new Map(
        (this.structureRoot?.children || []).map((child) => [
          String(child.unique_id),
          child,
        ]),
      );
      let level = 1;
      let id = box.id;
      while (id && !top.has(id)) {
        id = this.parentOf.get(id);
        level += 1;
      }
      const closed = this.collapsedIds.has(box.id);
      if (!id || !(closed || box.holds)) return;
      this.options.onComponentDepth?.(top.get(id), closed ? level + 1 : level);
    }

    destroy() {
      this.destroyed = true;
      this.drawCount += 1;
      this._dropDrawing();
      document.removeEventListener("keydown", this._keyHandler);
      super.destroy();
    }

    // One frame of the scene per animation frame, however often the view changes.
    _requestDraw() {
      if (!this.sceneRenderer || this._drawRequest) return;
      this._drawRequest = requestAnimationFrame(() => {
        this._drawRequest = 0;
        this.drawScene();
      });
    }

    drawScene() {
      if (!this.sceneRenderer) return;
      const started = performance.now();
      const { x, y, k } = this.transform;
      const flows = this.flowing && !!this.container.offsetParent;
      this.timings.marks = this.sceneRenderer.draw({
        ...this.transform,
        ...this.sceneSize,
        flow: flows ? started / 1000 : undefined,
      });
      if (flows && this.sceneRenderer.flowed) this._requestDraw();
      this.globalOverlay.setAttribute(
        "transform",
        `translate(${x},${y}) scale(${k})`,
      );
      this.minimap.update({ ...this.transform, ...this.sceneSize });
      this.timings.frame = performance.now() - started;
    }

    updateTransform() {
      if (!this.sceneRenderer) return;
      this._requestDraw();
      this.onTransform();
    }

    // Moves the scene point (x, y) to the middle of the viewport.
    _centreOn(x, y) {
      const { k } = this.transform;
      this.transform = {
        k,
        x: this.sceneSize.width / 2 - x * k,
        y: this.sceneSize.height / 2 - y * k,
      };
      this.updateTransform();
    }

    // True while the container has a size to place a view in.
    _hasRoom() {
      const view = this.container.getBoundingClientRect();
      return view.width > 0 && view.height > 0;
    }

    // Places the view asked for while the container had no size, once it has one.
    _placePendingView() {
      const pending = this.pendingView;
      if (!pending || !this._hasRoom()) return;
      this.pendingView = null;
      if (pending.focus === undefined) this.fitToScreen();
      else this._frameBox(pending.focus);
    }

    // Fits the whole drawing in the viewport; a container without a size is
    // fitted once it has one.
    fitToScreen() {
      if (!this.scene) return;
      if (!this._hasRoom()) {
        this.pendingView = {};
        return;
      }
      this.pendingView = null;
      const { x, y, width, height } = this.scene.bounds;
      const view = this.container.getBoundingClientRect();
      const k = this.getMinZoom();
      this.transform = {
        k,
        x: (view.width - width * k) / 2 - x * k,
        y: (view.height - height * k) / 2 - y * k,
      };
      this.updateTransform();
    }

    // Fades the marks the debug `level` does not run: debug nodes, ports and
    // links at "off", bridge entries carrying debug connections only at
    // "local" and "off".
    setDebugLevel(level) {
      this.debugLevel = level ?? null;
      this.scene?.fade(this.debugLevel);
      this.minimap?.paint();
      this._requestDraw();
    }

    // The whole drawing as a standalone SVG document in scene units, whatever
    // the viewport shows, with the stars and lines of the selection as the
    // viewport shows them; null before the first render.
    exportSvg() {
      if (!this.scene) return null;
      const overlay = this.globalOverlay;
      let over = "";
      if (overlay.childElementCount) {
        const copy = this.styledCopy(overlay);
        copy.removeAttribute("transform");
        const serializer = new XMLSerializer();
        over =
          serializer.serializeToString(overlay.previousElementSibling) +
          serializer.serializeToString(copy);
      }
      return SD.nodeScene.toSvg(this.scene, {
        fontFamily: this._measureFontFamily || "sans-serif",
        background: this._canvasBackground(),
        over,
      });
    }

    // ── Selection ─────────────────────────────────────────────────────────────────

    // Selection of the mark a click found: the inspector shows it and the
    // diagram lights it with what it connects to; none clears the selection.
    _selectMark(hit) {
      this.clearHighlights();
      if (!hit) {
        this.minimap?.paint();
        return;
      }
      const index = hit.kind === "glyph" ? hit.mark.box : hit.index;
      if (hit.kind === "port") this._selectPort(hit.mark);
      else if (hit.kind === "link") this._selectLink(hit.mark);
      else this._selectBox(index);
      this.selected =
        hit.kind === "port" || hit.kind === "link"
          ? { kind: hit.kind, id: hit.mark.id }
          : { kind: "box", id: this.scene.boxes[index].id };
      this.scene.sink(this.litMarks.length > 0);
      this.minimap?.paint();
      this._startFlow();
    }

    // A box is lit with the chains into its inputs in green and out of its
    // outputs in orange, and with the observations into, out of and through it.
    _selectBox(index) {
      const box = this.scene.boxes[index];
      const data = box.data;
      const unit = data.entity_type === "compute_unit";
      const bridge = !!data.domain_bridge;
      const kind = unit ? "Compute unit" : bridge ? "Domain bridge" : "Node";
      this.updateInfoPanel(data, kind, data);
      if (unit) {
        this._lightModule(index);
        return;
      }
      if (box.depth === 0) return;

      const highlight = this.colorPresets.default.edge;
      if (data.entity_type === "remap_hub") {
        this._light("boxes", index, highlight);
        for (const [portId, nodeId] of this.portToNode) {
          if (nodeId !== box.id) continue;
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

      if (this.scene.boxes.some((other) => other.parent === index))
        this._lightModule(index);
      else {
        this.pickedBox = box.id;
        this._light("boxes", index, highlight);
      }

      const idsOf = (ports) =>
        (ports || [])
          .filter((port) => port.unique_id)
          .map((port) => String(port.unique_id));
      const inputs = idsOf(data.in_ports);
      const outputs = idsOf(data.out_ports);
      this._trace(box.id, inputs, "upstream", "green");
      this.highlightObservationsIn(box.id);
      this.highlightObserversOf(box.id);
      if (bridge)
        this.highlightObservationsVia(
          [...(data.in_ports || []), ...(data.out_ports || [])].map((port) =>
            String(port.unique_id),
          ),
        );
      this._trace(box.id, outputs, "downstream", "orange");
      if (this.activeObservations.length)
        this.updateInfoPanel(
          { ...data, observations: this.observationList() },
          kind,
          data,
        );
    }

    // Lights the chains into the input `ports` of the box `id` ("upstream")
    // or out of its outputs ("downstream"), then the chains of the boxes
    // those end on, for the hops of the trace. A hop is paler than the one
    // before, and a box is traced once.
    _trace(id, ports, direction, colorPreset) {
      const far = direction === "upstream" ? "out_ports" : "in_ports";
      const near = direction === "upstream" ? "in_ports" : "out_ports";
      const idsOf = (list) =>
        (list || [])
          .filter((port) => port.unique_id)
          .map((port) => String(port.unique_id));
      const traced = new Set([id]);
      let starts = ports;
      for (let hop = 1; starts.length && hop <= this.traceHops; hop += 1) {
        this.litShare = Math.max(
          TRACE_LEAST_SHARE,
          Math.round(TRACE_HOP_SHARE ** (hop - 1) * 100) / 100,
        );
        const reached = this.highlightBoundaryChain(
          starts,
          direction,
          colorPreset,
        );
        starts = [];
        for (const portId of reached) {
          const boxId = this.portToNode.get(portId);
          const index = this.scene.indexOf.boxes.get(boxId);
          if (index === undefined || traced.has(boxId)) continue;
          const data = this.scene.boxes[index].data;
          if (this.scene.boxes[index].holds || data.domain_bridge) continue;
          if (!idsOf(data[far]).includes(portId)) continue;
          traced.add(boxId);
          starts.push(...idsOf(data[near]));
        }
      }
      this.litShare = 1;
    }

    // A port is lit with everything linked to it, the star of its global
    // topic and the observations it takes or carries.
    _selectPort(port) {
      const data = port.data;
      const topicEntry = this._globalTopicOf(data);
      this.updateInfoPanel(
        topicEntry
          ? { ...data, global_topic: this._describeGlobalTopic(topicEntry) }
          : data,
        "Port",
      );
      this.highlightConnected(port.id);
      if (topicEntry) this.highlightGlobalTopic(topicEntry);
      if (data.observed) this.highlightObservations([port.id]);
      if (data.domain_bridge)
        this.highlightObservationsVia([port.id, data.bridge_peer]);
      if (data.observed && this.activeObservations.length)
        this.updateInfoPanel(
          { ...data, observations: this.observationList() },
          "Port",
        );
    }

    _selectLink(link) {
      const data = link.data;
      const { load, peak } = this._linkRate(data);
      const transports = this._linkTransports(data);
      this.updateInfoPanel(
        {
          ...data,
          ...(load === null ? {} : { measured_load: bitsOf(load) }),
          ...(load === null || peak === null
            ? {}
            : { measured_peak: bitsOf(peak) }),
          ...(transports.length ? { transport: transports.join(", ") } : {}),
          ...(this._transportUnseen(data, transports)
            ? { transport: TRANSPORT_UNSEEN }
            : {}),
        },
        "Link",
      );
      this.highlightConnected(link.id);
    }

    // ── Hover card ────────────────────────────────────────────────────────────────

    // Card of the mark under the pointer, shown once the pointer rests on it.
    _hover(hit, event) {
      const held = hit && !(hit.kind === "box" && hit.mark.depth === 0);
      const mark = held ? hit.mark : null;
      this.sceneSurface.style.cursor = mark ? "pointer" : "grab";
      this.hoverPoint = { x: event.clientX, y: event.clientY };
      if (mark === this.hoverMark) return;
      this._hideHoverCard();
      this.hoverMark = mark;
      if (mark)
        this.hoverTimer = setTimeout(
          () => this._showHoverCard(hit),
          HOVER_REST_MS,
        );
    }

    _hideHoverCard() {
      clearTimeout(this.hoverTimer);
      this.hoverCard?.remove();
      this.hoverCard = null;
      this.hoverMark = null;
    }

    _showHoverCard(hit) {
      const [head, ...rows] = this._cardLines(hit).filter(Boolean);
      if (!head) return;
      const card = document.createElement("div");
      card.className = "node-hover-card";
      [head, ...rows].forEach((text, index) => {
        const row = document.createElement("div");
        row.className = index ? "node-hover-row" : "node-hover-head";
        row.textContent = text;
        card.appendChild(row);
      });
      this.container.appendChild(card);
      const bounds = this.container.getBoundingClientRect();
      const left = this.hoverPoint.x - bounds.left + HOVER_OFFSET_PX;
      const top = this.hoverPoint.y - bounds.top + HOVER_OFFSET_PX;
      card.style.left = `${Math.max(0, Math.min(left, bounds.width - card.offsetWidth))}px`;
      card.style.top = `${Math.max(0, Math.min(top, bounds.height - card.offsetHeight))}px`;
      this.hoverCard = card;
    }

    // Lines of the card of a mark, its name first.
    _cardLines({ kind, mark }) {
      const data = mark.data || {};
      if (kind === "glyph")
        return [
          `Gateway of ${data.peripherals.join(", ")}`,
          "Double-click to open in E/E",
        ];
      if (kind === "port") {
        const hub = data.is_remap_hub_port === true;
        const tag = hub
          ? "[remap-topic] "
          : data.is_remapped === true
            ? "[remap] "
            : data.is_global === true
              ? "[global] "
              : "";
        return [
          `${tag}${data.name || "Port"}`,
          !hub && data.topic?.length ? `${data.topic}` : "",
          data.message_type,
          mark.note,
        ];
      }
      if (kind === "link")
        return [
          data.topic || data.name || "Link",
          data.message_type,
          mark.note,
        ];
      const inputs = (data.in_ports || []).length;
      const outputs = (data.out_ports || []).length;
      return [
        this._boxName(mark.id),
        data.path && data.path !== data.name ? data.path : "",
        inputs + outputs ? `${inputs} in · ${outputs} out` : "",
        mark.note,
      ];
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

    // Widths, colours and transport dots of the links by what is measured on
    // them: the width and shade of its load on a rated link, the dot of
    // agnocast at the start of a link measured on it, filled for a link
    // wholly on it. Returns the count of links drawn and of those rated.
    _applyLinkLoads() {
      const count = { drawn: 0, rated: 0 };
      if (!this.scene) return count;
      const rated = !!this.linkLoads;
      const agnocast = this._cssColor("var(--agnocast)");
      const unknown = this._cssColor("var(--border-hover)");
      const plain = this._cssColor("var(--bg-secondary)");
      // Links per scale step; the legend follows the step most are drawn at.
      const steps = new Map();
      this.scene.links.forEach((link, index) => {
        steps.set(link.step, (steps.get(link.step) || 0) + 1);
        const data = link.data;
        const load = this._linkLoad(data);
        const transports = this._linkTransports(data);
        const share = SD.linkTransport.share(transports);
        const unseen = this._transportUnseen(data, transports);
        const base = link.baseWidth;
        const color = link.pinned
          ? null
          : rated
            ? this._cssColor(SD.linkLoad.shadeColor(SD.linkLoad.shade(load)))
            : unseen
              ? unknown
              : share
                ? agnocast
                : null;
        this.scene.styleLink(
          index,
          rated ? SD.linkLoad.width(load, base, base * LOAD_STEP) : null,
          color,
        );
        link.flow =
          rated && load !== null
            ? FLOW_SPEED[0] +
              (SD.linkLoad.level(load) / SD.linkLoad.LEVELS) *
                (FLOW_SPEED[1] - FLOW_SPEED[0])
            : 1;
        link.dot = share
          ? {
              size: AGNOCAST_DOT * this.getLayerStyle(link.step).arrowH,
              color: agnocast,
              fill: share === "full" ? agnocast : plain,
            }
          : null;
        link.note = [
          load !== null && bitsOf(load),
          unseen ? `transport ${TRANSPORT_UNSEEN}` : transports.join(", "),
        ]
          .filter(Boolean)
          .join(" · ");
        count.drawn += 1;
        if (load !== null) count.rated += 1;
      });
      this._applyBoxLoads();
      this.minimap?.paint();
      this.loadLegendStep = [...steps].reduce(
        (most, entry) => (entry[1] > most[1] ? entry : most),
        [0, 0],
      )[0];
      this.loadLegendZoom = null;
      this._requestDraw();
      this._drawLoadLegend();
      return count;
    }

    // Bit rate into and out of each box drawn without an inside, as its
    // gauge and on its card, and of each port on its card: the rate of a
    // port is the highest of its rated links, the rate of a box side the sum
    // of its ports. None without loads.
    _applyBoxLoads() {
      const { boxes, ports, links, indexOf } = this.scene;
      const rated = !!this.linkLoads;
      const rates = new Map();
      if (rated)
        links.forEach((link) => {
          const load = this._linkLoad(link.data);
          if (load === null) return;
          [link.data.from_port_id, link.data.to_port_id].forEach((id) => {
            const port = indexOf.ports.get(String(id));
            if (port !== undefined)
              rates.set(port, Math.max(rates.get(port) ?? 0, load));
          });
        });
      ports.forEach((port, index) => {
        port.note = rates.has(index) ? bitsOf(rates.get(index)) : "";
      });
      const sums = new Map();
      rates.forEach((rate, index) => {
        const port = ports[index];
        const data = boxes[port.box].data;
        const side = (data.in_ports || []).some(
          (entry) => String(entry.unique_id) === port.id,
        )
          ? "in"
          : "out";
        const sum = sums.get(port.box) || { in: null, out: null };
        sum[side] = (sum[side] ?? 0) + rate;
        sums.set(port.box, sum);
      });
      const share = (rate) =>
        rate === null
          ? null
          : Math.max(
              GAUGE_LEAST_SHARE,
              SD.linkLoad.level(rate) / SD.linkLoad.LEVELS,
            );
      const colors = {
        inColor: this._cssColor(this.colorPresets.green.edge),
        outColor: this._cssColor(this.colorPresets.orange.edge),
        track: this._cssColor("var(--border-color)"),
      };
      boxes.forEach((box, index) => {
        const sum = !box.holds && sums.get(index);
        box.gauge = sum
          ? { in: share(sum.in), out: share(sum.out), ...colors }
          : null;
        box.note = sum
          ? [
              sum.in !== null && `in ${bitsOf(sum.in)}`,
              sum.out !== null && `out ${bitsOf(sum.out)}`,
            ]
              .filter(Boolean)
              .join(" · ")
          : "";
      });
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
        this._gaugeLegendRow(),
      ];
    }

    // Legend row of the gauge of a box: the colours of its two sides.
    _gaugeLegendRow() {
      const row = document.createElement("div");
      row.className = "gauge-legend";
      [
        ["in", this.colorPresets.green.edge],
        ["out", this.colorPresets.orange.edge],
      ].forEach(([text, color]) => {
        const swatch = document.createElement("span");
        swatch.className = "gauge-legend-swatch";
        swatch.style.background = color;
        const name = document.createElement("span");
        name.textContent = text;
        row.append(swatch, name);
      });
      const rest = document.createElement("span");
      rest.textContent = "of a box, same scale";
      row.append(rest);
      return row;
    }

    // Fill and outline colours of a box, from its visualization guide and the theme.
    _boxColors(userData, depth) {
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

      if (userData.entity_type === "compute_unit") {
        fillColor = "none";
        strokeColor = this.isDarkMode()
          ? defaults.dark.stroke
          : defaults.light.stroke;
      }
      return { fillColor, strokeColor };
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

    // ── Viewport / navigation ─────────────────────────────────────────────────────

    // Selects the box drawn for the entity `id` as a click would and centres
    // it in the viewport. An entity inside a box the depth limit closed is
    // stood in for by that box; false when this diagram draws neither.
    focusEntity(id) {
      if (!this.scene) return false;
      const index = this._drawnBox(id);
      if (index === undefined) return false;
      const box = this.scene.boxes[index];
      this._selectMark({ kind: "box", index, mark: box });
      this._frameBox(box.id);
      return true;
    }

    // Centres the box of the entity `id` in the viewport, zoomed to show it;
    // a container without a size is placed once it has one.
    _frameBox(id) {
      if (!this._hasRoom()) {
        this.pendingView = { focus: id };
        return;
      }
      this.pendingView = null;
      const index = this._drawnBox(id);
      if (index === undefined) {
        this.fitToScreen();
        return;
      }
      const box = this.scene.boxes[index];
      const view = this.container.getBoundingClientRect();
      const fit = Math.min(
        (view.width * FOCUS_VIEW_FRACTION) / box.w,
        (view.height * FOCUS_VIEW_FRACTION) / box.h,
      );
      const k = Math.min(Math.max(fit, this.getMinZoom()), MAX_FOCUS_ZOOM);
      this.transform = {
        k,
        x: view.width / 2 - (box.x + box.w / 2) * k,
        y: view.height / 2 - (box.y + box.h / 2) * k,
      };
      this.updateTransform();
    }

    onTransform() {
      if (this.activeGlobalTopics.length || this.activeObservations.length)
        this._drawOverlay();
      if (this.linkLoads || this.linkTransports) this._drawLoadLegend();
    }

    updateTheme() {
      if (!this.currentGraph || !this.scene) return;
      const selected = this.selected;
      this.renderNodeDiagram(this.currentGraph);
      if (selected) this._reselect(selected);
      this.drawScene();
    }

    // ── Highlighting ──────────────────────────────────────────────────────────────

    // The selection is its highlights.
    clearSelection() {
      this.clearHighlights();
      this.minimap?.paint();
    }

    clearHighlights() {
      this.nodeConnectionDirections.clear();
      this.activeGlobalTopics = [];
      this.activeObservations = [];
      this.pickedBox = null;
      this.selected = null;
      this._closeObservationPopup();
      this.globalOverlay?.replaceChildren();
      this.litMarks.forEach((mark) => {
        mark.lit = null;
        mark.litWide = false;
      });
      this.litMarks = [];
      this.flowing = false;
      this.scene?.sink(false);
      this._requestDraw();
    }

    // Lights mark `index` of `kind` in `color` until the selection changes,
    // its line twice as wide with `wide`.
    _light(kind, index, color, wide = false) {
      const mark = this.scene?.[kind][index];
      if (!mark) return;
      // A mark a nearer hop of the trace lit keeps its colour.
      if (mark.lit && this.litShare < 1) return;
      if (!mark.lit) this.litMarks.push(mark);
      mark.lit = this._paler(this._cssColor(color), this.litShare);
      mark.litWide = mark.litWide || wide;
      this._requestDraw();
    }

    // `color`, as `_cssColor` gives it, at `share` of its opacity.
    _paler(color, share) {
      if (!color || share >= 1) return color;
      const hex = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(color);
      if (hex)
        return `rgba(${hex
          .slice(1)
          .map((part) => parseInt(part, 16))
          .join(", ")}, ${share})`;
      const parts = /^rgba\(([^)]+)\)$/.exec(color)?.[1].split(",");
      if (!parts) return color;
      return `rgba(${parts.slice(0, 3).join(",")}, ${Number(parts[3]) * share})`;
    }

    // Lights a box holding others: its outline, the links laid out in it and
    // the outlines of the boxes directly inside it. A link whose width
    // stands for its load keeps it.
    _lightModule(index) {
      const color = this.colorPresets.default.edge;
      this._light("boxes", index, color, true);
      this.scene.links.forEach((link, at) => {
        if (link.box === index)
          this._light("links", at, color, !this.linkLoads);
      });
      this.scene.boxes.forEach((box, at) => {
        if (box.parent === index) this._light("boxes", at, color, true);
      });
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
    // Returns the ids of the ports on the chains.
    highlightBoundaryChain(startIds, direction, colorPreset = "default") {
      if (!this.colorPresets[colorPreset]) colorPreset = "default";
      if (!Array.isArray(startIds)) startIds = [startIds];

      const queue = [...startIds];
      const visited = new Set();
      const ports = [];

      while (queue.length > 0) {
        const currentId = queue.shift();
        if (visited.has(currentId)) continue;
        visited.add(currentId);

        const data = this.elementData.get(currentId);
        if (!data) continue;

        if (this._isPort(data)) {
          ports.push(currentId);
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
      return ports;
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

    // Outline of the box of a lit port, a node or an entity drawn without
    // its inside: green for a lit input, orange for a lit output, purple for
    // both; the selected box keeps its own colour.
    _applyNodeConnectionHighlight(portId, directionHint = null) {
      const nodeId = this.portToNode.get(String(portId));
      if (!nodeId) return;

      const direction = directionHint || this._getPortDirection(portId);
      if (direction !== "upstream" && direction !== "downstream") return;

      const index = this.scene?.indexOf.boxes.get(nodeId);
      if (index === undefined) return;
      const drawn = this.scene.boxes[index];
      const closed =
        !drawn.holds && ["node", "module"].includes(drawn.data.entity_type);
      if (!closed) return;

      const state = this.nodeConnectionDirections.get(nodeId) || {
        upstream: false,
        downstream: false,
      };
      state[direction] = true;
      this.nodeConnectionDirections.set(nodeId, state);

      const color =
        nodeId === this.pickedBox
          ? this.colorPresets.default.edge
          : state.upstream && state.downstream
            ? this.colorPresets.purple.edge
            : state.upstream
              ? this.colorPresets.green.edge
              : this.colorPresets.orange.edge;
      this._light("boxes", index, color, true);
    }

    _applyPortHighlight(id, colorPreset, directionHint = null) {
      const index = this.scene?.indexOf.ports.get(String(id));
      if (index === undefined) return;
      this._light("ports", index, this.colorPresets[colorPreset].port);
      this._applyNodeConnectionHighlight(id, directionHint);
    }

    // A link whose width stands for its load keeps it.
    _applyEdgeHighlight(id, colorPreset) {
      const index = this.scene?.indexOf.links.get(String(id));
      if (index === undefined) return;
      this._light(
        "links",
        index,
        this.colorPresets[colorPreset].edge,
        !this.linkLoads,
      );
    }
  }

  SD.diagrams.register("node_diagram", NodeDiagramModule);
})();
