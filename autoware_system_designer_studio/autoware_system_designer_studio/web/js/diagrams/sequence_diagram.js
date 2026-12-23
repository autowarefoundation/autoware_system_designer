// Sequence Diagram Module
// Event-chain latency view drawn as a timeline: time runs left to right, every
// process gate is a block as wide as its run, and the gaps between blocks are
// the transport, alignment and sampling delays that separate them. Every chain
// of the system is drawn: one group per clock root, from its periodic source
// to its deepest ends, stacked down the page on a shared axis; clocks whose
// streams one gate merges share a group and meet at that gate. Within a group
// the chain into the sink the axis is driven by is the spine; the branches
// that join or leave it are packed onto tracks of their own, the earliest to
// start on top. A queue is where a chain hands off: the filling chain ends at it and
// its readers take from it on their own triggers, drawn under their blocks.
// The chains come from the design's event graph; a loaded measurement
// supplies the time along them: every gate's run, the wait of every input
// before that run and the transport of every link the run observed. A
// measured timeline of a joining gate places a group's events at their
// offsets from that gate's runs; the axis then counts from a chosen event
// (t₀). The page
// is navigated like a document: the wheel scrolls it and ctrl+wheel zooms the
// time scale; the drawing keeps its size on screen.

(function () {
  const SVG_NS = ElkCanvas.SVG_NS;
  const T = window.TimingModel;

  // What the numbers are: none, the design's rates alone, or a loaded
  // measurement with the rates filling the gaps.
  const STATES = {
    logical: { button: "logical", timed: false },
    rates: { button: "rates", timed: true },
    measured: { button: "measured", timed: true },
  };

  // The component of every summary the time axis is read from.
  const DRIVERS = [
    ["min", "min"],
    ["mean", "mean"],
    ["max", "max"],
    ["sigma1", "mean+1σ"],
    ["sigma2", "mean+2σ"],
    ["sigma3", "mean+3σ"],
  ];

  const CHAIN_CLASS = {
    max: "seq-on-max",
    min: "seq-on-min",
    mean: "seq-on-mean",
  };
  const CHAIN_COLOR = { max: "red", min: "green", mean: "orange" };

  const VIEW = {
    trackH: 52,
    blockH: 14,
    blockMinW: 5,
    logicalBlockW: 40,
    logicalColW: 150,
    glyphW: 12,
    glyphH: 8,
    fontSize: 12,
    subSize: 10,
    padLeft: 24,
    padRight: 60,
    padTop: 12,
    padBottom: 16,
    axisH: 28,
    groupHeaderH: 24,
    groupGap: 14,
    fallbackWidth: 1400,
    labelMin: 18,
    labelTierH: 12,
    nameChars: 22,
    endStubW: 10,
    loopDip: 18,
    readDrop: 12,
  };

  // Time-scale zoom: floor as a fraction of the fit scale, ceiling in px/ms,
  // and the rate a wheel notch turns into a factor.
  const TIME_ZOOM_MIN = 0.1;
  const TIME_ZOOM_MAX = 5000;
  const WHEEL_ZOOM_RATE = 0.0015;
  const WHEEL_LINE_PX = 16;
  // Space between the toolbar's lower edge and the top of the canvas.
  const TOOLBAR_GAP = 6;
  const ENUMERATE_LIMIT = 12;
  const CHAIN_LIST_LIMIT = 40;

  const LEGEND = [
    ["block", "process run"],
    ["wait", "wait before the run"],
    ["whisker", "±1 sd"],
    ["max", "maximum chain"],
    ["min", "minimum chain"],
    ["mean", "mean chain"],
    ["branch", "held branch: waits at a join a later input released"],
    ["late", "late hop: lands after the run started"],
    ["held", "held hop: arrives at the tick, held until the run"],
    ["sampled", "sampled hop: includes the wait to the run"],
    ["loop", "loop end"],
    ["end", "open end"],
    ["queued", "queued end"],
    ["read", "queue read"],
    ["stamp", "output stamp is not the input's"],
    ["dead", "never fires in the run"],
  ];

  const LEGEND_NOTES = [
    "≈ a mean folded at an and/or gate · ? a spread missing some sd",
    "a faint block has no measured sample",
    "a faded gate or hop is off every chain and held at no join",
  ];

  class SequenceDiagramModule extends ElkCanvas {
    // ── Initialization ──────────────────────────────────────────────────────────

    constructor(container, options = {}) {
      super(container, options);
      this.designGraph = new EventGraph();
      this.graph = this.designGraph;
      this.groups = [];
      this.activeGroup = null;
      this.hopLimit = null;
      this.showTrivial = false;
      this.state = "logical";
      this.driver = "mean";
      this.measured = null; // loaded measurement, see latency_source.js
      this.measuredFromFile = false; // the measurement was dropped in, not the mode's record
      this.measuring = null; // label of the mode's window not yet recorded, see explore/measure_follow.js
      this.pxPerMs = null;
      this.fitPxPerMs = null;
      this.legendOpen = false;
      this.selectedId = null;
      this.enumerated = null;
      this.highlightEdges = null; // edge ids of an enumerated chain on show
      this.zeroIds = new Map(); // group key → event a timeline's time counts from
      this.zeroPicker = null;
      this.init();
    }

    async init() {
      try {
        await this.loadAndRender();
      } catch (error) {
        console.error("Error loading sequence diagram:", error);
        this.showError(`Error loading sequence diagram: ${error.message}`);
      }
    }

    async loadAndRender() {
      const data = await this.loadModeData(this.options.mode);
      this.designGraph.build(data);
      // Modes the page config lists as carrying latency; without a list, every mode is asked.
      const latencyModes = this.options.latencyModes;
      if (
        window.LatencySource &&
        (!latencyModes || latencyModes.includes(this.options.mode))
      ) {
        const measured = await window.LatencySource.loadBundled(
          this.options.mode,
          this.options.dataBase,
        );
        if (measured) this.attachMeasurement(measured);
      }
      this.solveAndRender();
    }

    // The mode's latency file again, after a new record was written behind
    // it. The shown state, group and selection stay; a dropped-in
    // measurement stays in place of the record.
    async reloadMeasurement() {
      if (!window.LatencySource || this.measuredFromFile) return;
      const measured = await window.LatencySource.loadBundled(
        this.options.mode,
        this.options.dataBase,
        { fresh: true },
      );
      if (!measured || this.measuredFromFile) return;
      this.measured = measured;
      if (!this.groups.length) return;
      if (this.state === "measured") {
        this.pxPerMs = null;
        this.solveAndRender();
      } else this.render();
    }

    // The state of the mode's window not yet recorded, null without one; the
    // measured state names it where it draws no chain.
    setMeasuring(label) {
      if (label === this.measuring) return;
      this.measuring = label;
      if (this.groups.length) this.render();
    }

    // A loaded measurement opens the measured state.
    attachMeasurement(measured, { fromFile = false } = {}) {
      this.measured = measured;
      this.measuredFromFile = fromFile;
      this.state = "measured";
      this.activeGroup = null;
      this.selectedId = null;
      this.highlightEdges = null;
      this.enumerated = null;
    }

    // The sink a group opens on: a chain the run completed before one it did
    // not, then the deepest, then the longest. Dead chains stay in view as
    // side branches of the live one where they feed it.
    defaultSink(solution) {
      let best = null;
      solution.sinkIds.forEach((id) => {
        const arrival = solution.arrivals.get(id);
        const score = [
          arrival.total.dead ? 0 : 1,
          arrival.rank,
          T.at(arrival.total, "max"),
        ];
        const ahead =
          score.findIndex((value, i) => value !== best?.score[i]) ?? -1;
        if (!best || (ahead >= 0 && score[ahead] > best.score[ahead])) {
          best = { id, score };
        }
      });
      return best?.id ?? solution.sourceId;
    }

    // The ends a group draws: its sink first, then every other sink of the
    // same rank that, like the sink, the run completed or did not.
    topEnds(solution, sinkId) {
      const top = solution.arrivals.get(sinkId);
      if (!top) return [sinkId];
      const peers = solution.sinkIds.filter((id) => {
        const arrival = solution.arrivals.get(id);
        return (
          id !== sinkId &&
          arrival.rank === top.rank &&
          Boolean(arrival.total.dead) === Boolean(top.total.dead)
        );
      });
      return [sinkId, ...peers];
    }

    // ── Solve ───────────────────────────────────────────────────────────────────

    costs() {
      if (this.state === "logical") return T.logicalCosts();
      if (this.state === "measured" && this.measured) {
        return T.measuredCosts(this.graph, this.measured.costs(this.graph));
      }
      return T.designCosts(this.graph);
    }

    // One group per set of peer clock roots: the chain a periodic source
    // drives, analyzed from the graph, with the clocks a gate merges solved
    // together so their chains meet there. Groups that never leave their
    // sources' nodes are trivial and hidden unless asked for.
    solveAndRender() {
      const solver = new T.ChainSolver(this.graph, this.costs());
      const specs = this.graph
        .peerRoots()
        .map((ids) => ({ sourceIds: ids, key: ids.join("|") }));

      if (!specs.length) {
        this.showError("The design declares no events to chain.");
        return;
      }

      const activeKey = this.activeGroup?.key ?? null;
      this.groups = specs.map((spec, index) => {
        const group = { ...spec, index, sourceId: spec.sourceIds[0] };
        group.sources = new Set(spec.sourceIds);
        group.solution = solver.solve(spec.sourceIds, {
          hopLimit: this.hopLimit,
        });
        group.sinkId = this.defaultSink(group.solution);
        group.endIds = this.topEnds(group.solution, group.sinkId);
        group.title = this.groupTitle(spec.sourceIds);
        group.rate = this.groupRate(spec.sourceIds);
        this.buildView(group);
        const owners = new Set(
          spec.sourceIds.map((id) => this.graph.events.get(id).ownerId),
        );
        group.trivial = group.gates.every((gate) => owners.has(gate.ownerId));
        group.measured = group.gates.some(
          (gate) =>
            group.solution.arrivals.get(gate.id)?.exec?.source === "measured",
        );
        return group;
      });
      this.groups.sort((a, b) => {
        const rankA = a.solution.arrivals.get(a.sinkId).rank;
        const rankB = b.solution.arrivals.get(b.sinkId).rank;
        if (rankA !== rankB) return rankB - rankA;
        return a.title.localeCompare(b.title);
      });
      this.groups.forEach((group, index) => {
        group.index = index;
        group.gates.forEach((gate) => {
          gate.key = `${index}/${gate.id}`;
        });
        group.hops.forEach((hop, hopIndex) => {
          hop.id = `sq_hop_${index}_${hopIndex}`;
        });
      });
      const visible = this.visibleGroups();
      this.activeGroup =
        visible.find((group) => group.key === activeKey) ||
        visible[0] ||
        (this.state === "measured" ? null : this.groups[0]);
      this.render();
    }

    // The title of a group: its source's path and event, or for peer sources
    // the paths folded into one, the segments they differ in braced:
    // `/sensing/lidar/{left,right,top}/lidar:decoder_0`.
    groupTitle(sourceIds) {
      const sources = sourceIds.map((id) => ({
        path: this.graph.ownerOf(id)?.path || "",
        name: this.graph.events.get(id)?.name || "",
      }));
      if (sources.length === 1) {
        return `${sources[0].path}:${sources[0].name}`;
      }
      const names = [...new Set(sources.map((s) => s.name))];
      const split = sources.map((s) => s.path.split("/"));
      const depth = Math.max(...split.map((s) => s.length));
      const same = (index) =>
        split.every(
          (s) => s.length === split[0].length && s[index] === split[0][index],
        );
      let head = 0;
      while (head < depth && same(head)) head += 1;
      let tail = 0;
      while (
        tail < depth - head &&
        same(split[0].length - 1 - tail) &&
        split.every((s) => s.length === split[0].length)
      ) {
        tail += 1;
      }
      const middle = [
        ...new Set(
          split.map((s) => s.slice(head, s.length - tail).join("/") || "·"),
        ),
      ].sort();
      const path = [
        ...split[0].slice(0, head),
        `{${middle.join(",")}}`,
        ...split[0].slice(split[0].length - tail),
      ].join("/");
      return `${path}:${names.join("|")}`;
    }

    // The rate line of a group: the sources' declared rates, each counted.
    groupRate(sourceIds) {
      const counts = new Map();
      sourceIds.forEach((id) => {
        const rate = this.rateLabel(this.graph.events.get(id)?.frequency);
        if (rate) counts.set(rate, (counts.get(rate) || 0) + 1);
      });
      return [...counts]
        .map(([rate, n]) => (n > 1 ? `${rate} ×${n}` : rate))
        .join(" / ");
    }

    // The rate the run observed at an event, formatted with what it was read
    // from, or "" when nothing was measured there.
    measuredRate(event) {
      if (this.state !== "measured" || !this.measured?.rateOf) return "";
      const hit = this.measured.rateOf(this.graph, event);
      if (!hit) return "";
      return hit.rate_hz === 0 ? "0Hz" : this.rateLabel(hit.rate_hz);
    }

    // Declared versus observed rate, when both exist and differ by more than
    // a fifth of the declared rate.
    rateWarning(event) {
      if (this.state !== "measured" || !this.measured?.rateOf) return null;
      const hit = this.measured.rateOf(this.graph, event);
      const declared = event.frequency;
      if (!hit || !(declared > 0)) return null;
      if (Math.abs(hit.rate_hz - declared) <= declared * 0.2) return null;
      return `declared ${this.rateLabel(declared)} · measured ${this.rateLabel(hit.rate_hz)} (${hit.via})`;
    }

    // The groups drawn: single-node ones only when asked for, and in the
    // measured state only those with a measured run.
    visibleGroups() {
      return this.groups.filter(
        (group) =>
          (this.showTrivial || !group.trivial) &&
          (this.state !== "measured" || group.measured),
      );
    }

    // Why the measured state draws no chain, null while it draws one.
    emptyNote(groups) {
      if (this.state !== "measured" || groups.length) return null;
      const pending = this.measuring
        ? `system measurement: ${this.measuring}; drawn once it lands`
        : null;
      if (!this.measured) return pending || "No measurement loaded.";
      const trivial = this.groups.some(
        (group) => group.measured && group.trivial,
      );
      const none = trivial
        ? `${this.measured.label} measured single-node chains only; show them with "single-node chains"`
        : `${this.measured.label} has no measured run of this design`;
      return pending ? `${pending}. ${none}.` : `${none}.`;
    }

    // ── View model ──────────────────────────────────────────────────────────────

    // The events on some path from the source to any of the group's ends, the
    // gates among them, the hops between gates with the ports folded into
    // them, and the tracks the gates sit on. Each component's chain runs into
    // the sink and is the spine; its edge set holds the chains into every
    // end. Gates are views over the graph's events, since one event may sit
    // in several groups.
    buildView(group) {
      const { solution } = group;
      const { graph } = this;
      const onPath = new Set(group.endIds);
      const queue = [...group.endIds];
      for (let cursor = 0; cursor < queue.length; cursor += 1) {
        const arrival = solution.arrivals.get(queue[cursor]);
        (arrival?.branches || []).forEach((branch) => {
          if (onPath.has(branch.fromId)) return;
          onPath.add(branch.fromId);
          queue.push(branch.fromId);
        });
      }
      group.onPath = onPath;
      this.placeGroup(group);

      group.chains = {};
      const chainInto = (sinkId, component) =>
        group.placed
          ? this.placedChain(group, sinkId)
          : T.chainTo(solution, sinkId, component);
      ["min", "mean", "max"].forEach((component) => {
        const chain = chainInto(group.sinkId, component);
        chain.edgeSet = new Set(chain.edges);
        group.endIds.slice(1).forEach((sinkId) => {
          chainInto(sinkId, component).edges.forEach((edgeId) =>
            chain.edgeSet.add(edgeId),
          );
        });
        group.chains[component] = chain;
      });

      group.gates = [...onPath]
        .map((id) => graph.events.get(id))
        .filter(
          (event) => event.kind === "process" || group.sources.has(event.id),
        )
        .sort((a, b) => this.orderKey(group, a.id) - this.orderKey(group, b.id))
        .map((event) => ({ ...event, key: `${group.index}/${event.id}` }));
      group.gateIds = new Set(group.gates.map((gate) => gate.id));

      group.hops = [];
      group.gates.forEach((gate) => {
        this.foldBack(group, gate.id).forEach((hop) => group.hops.push(hop));
      });
      group.hops.forEach((hop, index) => {
        hop.id = `sq_hop_${group.index}_${index}`;
        hop.on = {};
        ["min", "mean", "max"].forEach((component) => {
          hop.on[component] = hop.edges.every((edgeId) =>
            group.chains[component].edgeSet.has(edgeId),
          );
        });
        hop.info = this.hopInfo(hop);
      });
      this.heldBranches(group);
      group.stamps = this.gateStamps(group);
      this.chainEnds(group);

      this.assignTracks(group);
    }

    // Where a loaded timeline puts a group's events, or null: ports at their
    // recorded offsets from the anchor's runs, gates between their inputs and
    // outputs, the rest composed from placed neighbours by the solved hop
    // times. The earliest event is zero.
    placeGroup(group) {
      group.placed = null;
      group.timeline = null;
      if (this.state !== "measured" || !this.measured?.timelineFor) return;
      const { solution } = group;
      const { graph } = this;
      const timeline = this.measured.timelineFor(graph, [...group.onPath]);
      if (!timeline) return;
      // Recorded offsets place the typical run: each at its median, the
      // spread across runs left out.
      const at = new Map(
        [...timeline.at].map(([id, s]) => [
          id,
          T.summary({ ...s, min: s.mean, max: s.mean, sd: 0 }),
        ]),
      );
      const v = (summary) => T.at(summary, this.driver);
      const offset = (summary, ms) =>
        T.add(summary, T.summary({ min: ms, mean: ms, max: ms }));
      const point = (summary) => ({
        arrive: summary,
        start: summary,
        total: summary,
      });
      const placed = new Map();
      const order = solution.order.filter((id) => group.onPath.has(id));
      order.forEach((id) => {
        if (at.has(id)) placed.set(id, point(at.get(id)));
      });
      order.forEach((id) => {
        const event = graph.events.get(id);
        if (event.kind !== "process" || placed.has(id)) return;
        const arrival = solution.arrivals.get(id);
        const outs = (graph.succ.get(id) || [])
          .map((next) => at.get(next))
          .filter(Boolean);
        const ins = arrival.branches
          .map((branch) => at.get(branch.fromId))
          .filter(Boolean);
        if (!outs.length && !ins.length) return;
        const run = arrival.exec ? v(arrival.exec) : 0;
        const arrive = ins.length
          ? ins.reduce((a, b) => (v(b) > v(a) ? b : a))
          : null;
        const total = outs.length
          ? outs.reduce((a, b) => (v(b) < v(a) ? b : a))
          : offset(arrive, run);
        const earliest = offset(total, -run);
        const start = arrive && v(arrive) > v(earliest) ? arrive : earliest;
        placed.set(id, { arrive: arrive ?? start, start, total });
      });
      order.forEach((id) => {
        if (placed.has(id)) return;
        const arrival = solution.arrivals.get(id);
        let arrive = null;
        arrival.branches.forEach((branch) => {
          const from = placed.get(branch.fromId);
          if (!from) return;
          const here = T.add(from.total, branch.comm);
          if (!arrive || v(here) > v(arrive)) arrive = here;
        });
        if (!arrive) return;
        const start = T.add(arrive, arrival.wait);
        placed.set(id, { arrive, start, total: T.add(start, arrival.exec) });
      });
      [...order].reverse().forEach((id) => {
        if (placed.has(id)) return;
        let total = null;
        (graph.succ.get(id) || []).forEach((nextId) => {
          const next = placed.get(nextId);
          const branch = solution.arrivals
            .get(nextId)
            ?.branches.find((b) => b.fromId === id);
          if (!next || !branch) return;
          const here = offset(next.arrive, -v(branch.comm));
          if (!total || v(here) < v(total)) total = here;
        });
        if (!total) return;
        const arrival = solution.arrivals.get(id);
        const start = offset(total, -(arrival.exec ? v(arrival.exec) : 0));
        placed.set(id, {
          arrive: offset(start, -(arrival.wait ? v(arrival.wait) : 0)),
          start,
          total,
        });
      });
      // Nothing arrives before what feeds it: an earlier event moves up to its
      // latest feeder, its run shrinking before its end moves.
      const later = (summary, ms) =>
        v(summary) >= ms ? summary : offset(summary, ms - v(summary));
      order.forEach((id) => {
        const place = placed.get(id);
        if (!place) return;
        let feeder = -Infinity;
        solution.arrivals.get(id).branches.forEach((branch) => {
          const from = group.onPath.has(branch.fromId)
            ? placed.get(branch.fromId)
            : null;
          if (from) feeder = Math.max(feeder, v(from.total));
        });
        if (feeder <= v(place.arrive)) return;
        const arrive = later(place.arrive, feeder);
        const start = later(place.start, v(arrive));
        placed.set(id, {
          arrive,
          start,
          total: later(place.total, v(start)),
        });
      });
      let earliest = Infinity;
      placed.forEach((place) => {
        earliest = Math.min(earliest, v(place.arrive));
      });
      placed.forEach((place, id) => {
        placed.set(id, {
          arrive: offset(place.arrive, -earliest),
          start: offset(place.start, -earliest),
          total: offset(place.total, -earliest),
        });
      });
      group.placed = placed;
      group.timeline = {
        anchor: timeline.anchor,
        runs: timeline.runs,
      };
    }

    // The chain into one end of a placed group: at every event, the latest
    // branch placed no later than its start, else the latest. The three
    // components share it, since a timeline places the typical run alone.
    placedChain(group, sinkId) {
      const { solution, placed } = group;
      const events = [];
      const edges = [];
      const seen = new Set();
      let id = sinkId;
      while (id && !seen.has(id)) {
        seen.add(id);
        events.push(id);
        const place = placed.get(id);
        const branches = (solution.arrivals.get(id)?.branches || []).filter(
          (branch) =>
            group.onPath.has(branch.fromId) && placed.has(branch.fromId),
        );
        if (!place || !branches.length) break;
        const at = (branch) =>
          T.at(placed.get(branch.fromId).total, this.driver);
        const latest = (pool) => pool.reduce((a, b) => (at(b) > at(a) ? b : a));
        const released = branches.filter(
          (branch) => at(branch) <= T.at(place.start, this.driver) + 0.05,
        );
        const branch = latest(released.length ? released : branches);
        edges.push(branch.key);
        id = branch.fromId;
      }
      events.reverse();
      edges.reverse();
      return {
        component: "placed",
        events,
        edges,
        total: solution.arrivals.get(sinkId)?.total || null,
      };
    }

    // The times an event is drawn at: its placed times on a timeline, else
    // the solved arrival.
    placeOf(group, eventId) {
      return group.placed?.get(eventId) || group.solution.arrivals.get(eventId);
    }

    // Where a hop lands: the take of its input on a timeline, else the
    // arrival the solver composed over the hop.
    hopArrival(group, hop) {
      if (group.placed) {
        const edge = this.graph.edgeById.get(hop.lastEdge);
        const input = edge && group.placed.get(edge.from);
        if (input) return input.total;
        const gate = group.placed.get(hop.to);
        if (gate) return gate.arrive;
      }
      return hop.arrival;
    }

    // The time zero of the axis while a group is active: its chosen event's
    // start on a timeline, else the group's start.
    zeroMs(group) {
      const zeroId = group && this.zeroIds.get(group.key);
      const place = zeroId && group.placed?.get(zeroId);
      return place ? T.at(place.start, this.driver) : 0;
    }

    // Sets the event a group's time counts from; null counts from its
    // earliest event.
    setZero(group, eventId) {
      if (eventId) this.zeroIds.set(group.key, eventId);
      else this.zeroIds.delete(group.key);
      this.render({ keepView: true });
    }

    // Branches held at a join: off every chain, delivering, and feeding a
    // chain gate whose run their message waits for, released by a later
    // input. The hop into the join carries how long it is held there; every
    // gate and hop upstream of it on no chain is held at the same join. A
    // message that lands after the run it feeds has started is not held.
    heldBranches(group) {
      const onChain = (hop) => hop.on.min || hop.on.mean || hop.on.max;
      const chainGates = new Set(group.endIds);
      group.hops.forEach((hop) => {
        if (!onChain(hop)) return;
        chainGates.add(hop.from);
        chainGates.add(hop.to);
      });
      const delivers = (hop) =>
        !hop.arrival?.dead &&
        !group.solution.arrivals.get(hop.from)?.exec?.dead;
      const timed = STATES[this.state].timed;
      const holdMs = (hop) =>
        timed
          ? T.at(this.placeOf(group, hop.to).start, this.driver) -
            T.at(this.hopArrival(group, hop), this.driver)
          : null;
      group.heldGates = new Map();
      const queue = [];
      group.hops.forEach((hop) => {
        hop.held = null;
        if (onChain(hop) || !delivers(hop) || !chainGates.has(hop.to)) return;
        const ms = holdMs(hop);
        if (ms !== null && ms < -0.05) return;
        hop.held = { joinId: hop.to, ms: ms === null ? null : Math.max(0, ms) };
        queue.push([hop.from, hop.to]);
      });
      for (let cursor = 0; cursor < queue.length; cursor += 1) {
        const [id, joinId] = queue[cursor];
        if (chainGates.has(id) || group.heldGates.has(id)) continue;
        group.heldGates.set(id, joinId);
        group.hops.forEach((hop) => {
          if (hop.to !== id || hop.held || onChain(hop) || !delivers(hop))
            return;
          hop.held = { joinId, ms: null };
          queue.push([hop.from, joinId]);
        });
      }
    }

    // Where a group's chains stop and where they fold back. A loop-closing
    // edge leaving an on-path gate, or a port its message reaches, is a loop
    // exit of that gate into the gate it rejoins; every end is a terminal
    // unless a loop exit leaves it.
    chainEnds(group) {
      const { solution } = group;
      const { graph } = this;
      const gateAfter = (id) => {
        let cursor = id;
        for (let depth = 0; depth < 8 && cursor; depth += 1) {
          if (group.gateIds.has(cursor)) return cursor;
          cursor =
            (graph.succ.get(cursor) || []).find((next) =>
              group.onPath.has(next),
            ) ?? null;
        }
        return null;
      };
      const gateBefore = (id) => {
        let cursor = id;
        for (let depth = 0; depth < 8 && cursor; depth += 1) {
          if (group.gateIds.has(cursor)) return cursor;
          const arrival = solution.arrivals.get(cursor);
          const via = arrival?.via[this.spineComponent()];
          const branch =
            arrival?.branches.find((b) => b.key === via) ??
            arrival?.branches[0];
          cursor = branch?.fromId ?? null;
        }
        return null;
      };

      const loops = [];
      const claimed = new Set();
      group.gates.forEach((gate) => {
        const stack = [[gate.id, 0]];
        const seen = new Set([gate.id]);
        while (stack.length) {
          const [id, depth] = stack.pop();
          T.loopExits(solution, graph, id).forEach((exit) => {
            if (claimed.has(exit.edgeId)) return;
            claimed.add(exit.edgeId);
            const tail = graph.events.get(id);
            loops.push({
              from: gate.id,
              to: gateAfter(exit.toId),
              tail: id,
              head: exit.toId,
              edgeId: exit.edgeId,
              topic: tail.kind === "process" ? null : this.topicOf(tail),
              atSink: group.endIds.includes(id),
            });
          });
          if (depth >= 6) continue;
          (graph.succ.get(id) || []).forEach((next) => {
            const event = graph.events.get(next);
            if (!event || seen.has(next) || event.kind === "process") return;
            if (!solution.reach.has(next)) return;
            if (solution.loopEdges.has(graph.edgeId(id, next))) return;
            seen.add(next);
            stack.push([next, depth + 1]);
          });
        }
      });

      const terminals = [];
      group.endIds.forEach((sinkId) => {
        const end = T.endOf(solution, graph, sinkId);
        if (end.kind === "loop") return;
        const sink = graph.events.get(sinkId);
        const label =
          end.kind === "limit"
            ? "hop limit"
            : end.kind === "queued"
              ? `${sink.name} ⇥ ${this.readerNames(sinkId)}`
              : sink.kind === "process"
                ? "no output"
                : this.shortName(this.topicOf(sink), 30);
        terminals.push({
          gate: gateBefore(sinkId),
          kind: end.kind,
          sinkId,
          readers: end.readers || [],
          label,
        });
      });
      group.ends = { loops, terminals };
    }

    // The gates behind one gate, each with the port events between folded into
    // the hop: the edges it stands for, the transport cost along them, and the
    // topic the message travelled on.
    foldBack(group, gateId) {
      const { solution } = group;
      const { graph } = this;
      const hops = [];
      const walk = (id, edges, comm, topic, branchSummary, depth) => {
        const arrival = solution.arrivals.get(id);
        if (!arrival) return;
        arrival.branches.forEach((branch) => {
          if (!group.onPath.has(branch.fromId)) return;
          const from = graph.events.get(branch.fromId);
          const nextEdges = [branch.key, ...edges];
          const nextComm = T.add(branch.comm, comm);
          const nextTopic =
            topic ??
            (from.kind === "input" || from.kind === "output"
              ? this.topicOf(from)
              : null);
          if (from.kind === "process" || group.sources.has(branch.fromId)) {
            hops.push({
              from: branch.fromId,
              to: gateId,
              edges: nextEdges,
              comm: nextComm,
              topic: nextTopic,
              arrival: branchSummary,
              lastEdge: edges.length ? edges[edges.length - 1] : branch.key,
            });
          } else if (depth < 6) {
            walk(
              branch.fromId,
              nextEdges,
              nextComm,
              nextTopic,
              branchSummary,
              depth + 1,
            );
          }
        });
      };
      const arrival = solution.arrivals.get(gateId);
      (arrival?.branches || []).forEach((branch) => {
        if (!group.onPath.has(branch.fromId)) return;
        const from = graph.events.get(branch.fromId);
        const topic =
          from.kind === "input" || from.kind === "output"
            ? this.topicOf(from)
            : null;
        if (from.kind === "process" || group.sources.has(branch.fromId)) {
          hops.push({
            from: branch.fromId,
            to: gateId,
            edges: [branch.key],
            comm: branch.comm,
            topic,
            arrival: branch.summary,
            lastEdge: branch.key,
          });
        } else {
          walk(
            branch.fromId,
            [branch.key],
            branch.comm,
            topic,
            branch.summary,
            1,
          );
        }
      });
      return hops;
    }

    topicOf(event) {
      return (
        event.port?.topic ||
        event.port?.name ||
        event.name.replace(/^(input|output)_/, "")
      );
    }

    // What the measurement says about the edges a hop folds: the link it rode
    // and the in→out response its wait was taken from.
    hopInfo(hop) {
      if (this.state !== "measured" || !this.measured?.hopInfo) return null;
      const info = {
        link: null,
        intra: false,
        response: null,
        run: null,
        stamp: null,
        size: null,
      };
      let any = false;
      hop.edges.forEach((edgeId) => {
        const edge = this.graph.edgeById.get(edgeId);
        if (!edge) return;
        const hit = this.measured.hopInfo(
          this.graph,
          edge,
          this.graph.events.get(edge.from),
          this.graph.events.get(edge.to),
        );
        if (!hit) return;
        any = true;
        if (hit.link) info.link = hit.link;
        if (hit.intra) info.intra = true;
        if (hit.size) info.size = hit.size;
        if (hit.response) {
          info.response = hit.response;
          info.run = hit.run;
          info.stamp = hit.stamp ?? null;
        }
      });
      return any ? info : null;
    }

    // Per gate, how its output is stamped against the inputs the chain brings
    // it: carried when any of them passed its stamp through, else the verdict
    // of the hop nearest a carry.
    gateStamps(group) {
      const stamps = new Map();
      const rank = { carried: 0, older: 1, renewed: 2 };
      group.hops.forEach((hop) => {
        const stamp = hop.info?.stamp;
        if (!stamp) return;
        const held = stamps.get(hop.to);
        if (!held || rank[stamp.verdict] < rank[held.verdict]) {
          stamps.set(hop.to, stamp);
        }
      });
      return stamps;
    }

    // What the stamp says about a group: the age at its sink, the last gate on
    // the spine that did not carry its input's stamp (the age counts from
    // there), and how many checked gates carried it.
    groupStamp(group) {
      if (this.state !== "measured" || !this.measured?.ageOf) return null;
      const sinkEvent = this.graph.events.get(group.sinkId);
      const sink = this.measured.ageOf(this.graph, sinkEvent);
      const checks = [...(group.stamps?.values() || [])];
      if (!sink && !checks.length) return null;
      const component = this.spineComponent();
      let anchor = null;
      group.gates.forEach((gate) => {
        const stamp = group.stamps.get(gate.id);
        if (!stamp || stamp.verdict === "carried") return;
        const onSpine = group.hops.some(
          (hop) => hop.to === gate.id && hop.on[component],
        );
        if (onSpine) anchor = { gate, stamp };
      });
      return {
        sink: sink?.age ?? null,
        anchor,
        carried: checks.filter((stamp) => stamp.verdict === "carried").length,
        checked: checks.length,
      };
    }

    // Where an event sits along the axis the view is driven by.
    orderKey(group, eventId) {
      const arrival = group.solution.arrivals.get(eventId);
      if (!arrival) return Infinity;
      if (!STATES[this.state].timed) return arrival.rank;
      return T.at(this.placeOf(group, eventId).start, this.driver);
    }

    // The chain the spine follows: the axis driver, the mean under a σ driver.
    spineComponent() {
      if (!STATES[this.state].timed) return "max";
      return ["min", "mean", "max"].includes(this.driver)
        ? this.driver
        : "mean";
    }

    // Tracks: the spine on track 0; the last gate before each other end opens
    // a track of its own; every other gate continues the track of the gate it
    // feeds, or takes the nearest track beside the spine that is free over
    // its span, sides alternating. Successors are placed before the gates
    // that feed them, so a branch reads as one run leaving the spine. Spans
    // are in time, so gates with no cost share a track at one instant. On a
    // timeline, a branch that does not continue a track opens its own. Rows
    // run down the page in the order their tracks start.
    assignTracks(group) {
      const spans = new Map();
      group.gates.forEach((gate) =>
        spans.set(gate.id, this.spanOf(group, gate.id)),
      );
      const trackOf = new Map();
      const occupancy = new Map();
      const overlaps = (track, [x0, x1]) =>
        (occupancy.get(track) || []).some(([a, b]) => x0 < b && a < x1);
      const claim = (id, track) => {
        trackOf.set(id, track);
        if (!occupancy.has(track)) occupancy.set(track, []);
        occupancy.get(track).push(spans.get(id));
      };
      const own = Boolean(group.placed);
      const nearestFree = (from, dir, id) => {
        let track = from;
        while (
          track === 0 ||
          overlaps(track, spans.get(id)) ||
          (own && occupancy.has(track))
        ) {
          track += dir;
        }
        return track;
      };

      const spine = group.chains[this.spineComponent()].events.filter((id) =>
        group.gateIds.has(id),
      );
      spine.forEach((id) => claim(id, 0));
      if (!trackOf.has(group.sinkId) && group.gateIds.has(group.sinkId)) {
        claim(group.sinkId, 0);
      }

      const hopsInto = new Map();
      group.hops.forEach((hop) => {
        if (!hopsInto.has(hop.to)) hopsInto.set(hop.to, []);
        hopsInto.get(hop.to).push(hop);
      });
      const rankHop = (hop) =>
        hop.on.max ? 0 : hop.on.mean ? 1 : hop.on.min ? 2 : 3;

      let side = 1;
      const queue = [...spine].reverse();
      const seen = new Set(queue);
      const grow = () => {
        for (let cursor = 0; cursor < queue.length; cursor += 1) {
          const id = queue[cursor];
          const track = trackOf.get(id);
          let continued = track === 0;
          (hopsInto.get(id) || [])
            .slice()
            .sort(
              (a, b) =>
                rankHop(a) - rankHop(b) ||
                spans.get(b.from)[1] - spans.get(a.from)[1],
            )
            .forEach((hop) => {
              if (!trackOf.has(hop.from)) {
                if (!continued && !overlaps(track, spans.get(hop.from))) {
                  claim(hop.from, track);
                  continued = true;
                } else if (track !== 0) {
                  const dir = Math.sign(track);
                  claim(hop.from, nearestFree(track + dir, dir, hop.from));
                } else {
                  claim(hop.from, nearestFree(side, side, hop.from));
                  side = -side;
                }
              }
              if (!seen.has(hop.from)) {
                seen.add(hop.from);
                queue.push(hop.from);
              }
            });
        }
      };
      grow();
      group.ends.terminals.forEach(({ gate }) => {
        if (!gate || trackOf.has(gate)) return;
        claim(gate, nearestFree(side, side, gate));
        side = -side;
        seen.add(gate);
        queue.push(gate);
        grow();
      });
      group.gates.forEach((gate) => {
        if (!trackOf.has(gate.id))
          claim(gate.id, nearestFree(side, side, gate.id));
      });

      // Rows: the tracks in use, the earliest to start on top, empty ones
      // dropped.
      const startOf = new Map();
      trackOf.forEach((track, id) => {
        const start = spans.get(id)[0];
        if (!(startOf.get(track) <= start)) startOf.set(track, start);
      });
      const tracks = [...startOf.keys()].sort(
        (a, b) => startOf.get(a) - startOf.get(b) || a - b,
      );
      group.rowOf = new Map();
      group.gates.forEach((gate) => {
        group.rowOf.set(gate.id, tracks.indexOf(trackOf.get(gate.id)));
      });
      group.rows = tracks.map((track, index) => ({
        index,
        track,
        spine: track === 0,
        gates: group.gates
          .filter((gate) => trackOf.get(gate.id) === track)
          .sort((a, b) => spans.get(a.id)[0] - spans.get(b.id)[0]),
      }));
    }

    shortName(name, limit = VIEW.nameChars) {
      if (name.length <= limit) return name;
      return `…${name.slice(name.length - limit + 1)}`;
    }

    // ── Geometry ────────────────────────────────────────────────────────────────

    // Time to x. In the logical state one column per rank; in a timed state the
    // scale is shared by every group and set so the longest sink chain fills
    // the viewport width, then zoomed. Gates off the sink chains may run past
    // it: a rarely published output samples over a long period.
    prepareScale() {
      const timed = STATES[this.state].timed;
      this.originX = VIEW.padLeft;
      this.originY = VIEW.padTop + VIEW.axisH;
      if (!timed) {
        this.pxPerMs = null;
        return;
      }
      if (this.pxPerMs === null) {
        let extent = 0;
        this.visibleGroups().forEach((group) => {
          const ids = group.placed ? group.placed.keys() : group.endIds;
          [...ids].forEach((id) => {
            const total = this.placeOf(group, id).total;
            extent = Math.max(extent, T.at(total, this.driver) + total.sd);
          });
        });
        const width =
          (this.container.clientWidth || VIEW.fallbackWidth) -
          VIEW.padLeft -
          VIEW.padRight;
        this.fitPxPerMs = extent > 0 ? width / extent : 1;
        this.pxPerMs = this.fitPxPerMs;
      }
    }

    xOf(summary) {
      return this.originX + T.at(summary, this.driver) * this.pxPerMs;
    }

    // Arrival, left and right edge of a gate's block along the axis. Track
    // assignment happens before the scale is known, so a unit scale stands in
    // there: spans are compared, never drawn.
    gateBox(group, gateId) {
      const arrival = this.placeOf(group, gateId);
      if (!STATES[this.state].timed) {
        const left = VIEW.padLeft + arrival.rank * VIEW.logicalColW;
        return {
          arrive: left,
          left,
          right: left + VIEW.logicalBlockW,
          end: left + VIEW.logicalBlockW,
          sdPx: 0,
        };
      }
      const scale = this.pxPerMs ?? 1;
      const x = (summary) => VIEW.padLeft + T.at(summary, this.driver) * scale;
      const arrive = x(arrival.arrive);
      const left = x(arrival.start);
      const end = x(arrival.total);
      return {
        arrive,
        left,
        right: Math.max(end, left + VIEW.blockMinW),
        end,
        sdPx: arrival.total.sd * scale,
      };
    }

    // The time a gate occupies on its track, wait included.
    spanOf(group, gateId) {
      const box = this.gateBox(group, gateId);
      return [box.arrive, box.end];
    }

    rowY(group, gateId) {
      return group.y0 + group.rowOf.get(gateId) * VIEW.trackH + VIEW.trackH / 2;
    }

    // Groups stack down the page, each under its header.
    layoutGroups() {
      let y = this.originY;
      this.visibleGroups().forEach((group) => {
        group.headerY = y;
        group.y0 = y + VIEW.groupHeaderH;
        group.y1 = group.y0 + group.rows.length * VIEW.trackH;
        y = group.y1 + VIEW.groupGap;
      });
      return y - VIEW.groupGap;
    }

    // ── Render ──────────────────────────────────────────────────────────────────

    // keepView redraws under the current viewport, for a change of scale
    // alone, and keeps the toolbar as it is; otherwise the page opens at its
    // top under a fresh toolbar.
    render({ keepView = false } = {}) {
      this.prepareScale();
      const toolbar = keepView
        ? this.controlsRoot().querySelector(".seq-toolbar")
        : null;
      const { layer } = this.createCanvas();
      this.container.classList.add("sequence-diagram-container");

      this.trackLayer = document.createElementNS(SVG_NS, "g");
      this.axisLayer = document.createElementNS(SVG_NS, "g");
      this.hopLayer = document.createElementNS(SVG_NS, "g");
      this.gateLayer = document.createElementNS(SVG_NS, "g");
      this.labelLayer = document.createElementNS(SVG_NS, "g");
      this.rulerLayer = document.createElementNS(SVG_NS, "g");
      [
        this.trackLayer,
        this.axisLayer,
        this.hopLayer,
        this.gateLayer,
        this.labelLayer,
        this.rulerLayer,
      ].forEach((g) => layer.appendChild(g));

      const groups = this.visibleGroups();
      let right = this.originX + VIEW.logicalColW;
      groups.forEach((group) => {
        group.boxes = new Map();
        group.gates.forEach((gate) => {
          const box = this.gateBox(group, gate.id);
          group.boxes.set(gate.id, box);
          right = Math.max(right, box.right + box.sdPx);
        });
        group.ends.terminals.forEach((terminal) => {
          const leaf = group.boxes.get(terminal.gate);
          if (leaf) right = Math.max(right, leaf.right + 2 * VIEW.endStubW);
        });
      });
      this.width = right + VIEW.padRight;
      this.height = this.layoutGroups() + VIEW.padBottom;

      const note = this.emptyNote(groups);
      groups.forEach((group) => this.drawGroup(group));
      if (note) this.axisRuler = null;
      else this.drawAxis();
      groups.forEach((group) => {
        group.hops.forEach((hop) => this.drawHop(group, hop));
        group.gates.forEach((gate) => this.drawGate(group, gate));
        this.drawEnds(group);
        this.fitLabels(group);
        this.applyEmphasis(group);
      });
      this.activeGroup?.element?.classList.add("seq-group-active");

      if (!toolbar) this.renderToolbar();
      else if (!this.controlsSlot) this.container.appendChild(toolbar);
      if (note) {
        const box = document.createElement("div");
        box.className = "seq-empty";
        box.textContent = note;
        this.container.appendChild(box);
      }
      this.placeCanvas();
      if (keepView) this.updateTransform();
      else this.fitToScreen();
      if (this.selectedId) this.select(this.selectedId, false);
    }

    // A group is its header line and a stripe per track, the spine's tinted.
    drawGroup(group) {
      const g = document.createElementNS(SVG_NS, "g");
      g.classList.add("seq-group");
      g.dataset.group = group.index;
      group.element = g;

      const header = document.createElementNS(SVG_NS, "text");
      header.setAttribute("x", this.originX);
      header.setAttribute("y", group.headerY + VIEW.groupHeaderH - 6);
      header.classList.add("seq-group-title");
      header.style.fontSize = `${VIEW.fontSize}px`;
      const title = document.createElementNS(SVG_NS, "tspan");
      title.textContent = group.title;
      header.appendChild(title);
      const detail = document.createElementNS(SVG_NS, "tspan");
      detail.classList.add("seq-group-detail");
      detail.textContent = ` · ${this.describeGroup(group)}`;
      header.appendChild(detail);
      header.style.cursor = "pointer";
      header.onclick = (e) => {
        if (this.hasDragged) return;
        e.stopPropagation();
        this.selectGroup(group);
      };
      const tip = document.createElementNS(SVG_NS, "title");
      tip.textContent = `${group.title}\nto ${this.graph.ownerOf(group.sinkId)?.path || ""}:${this.graph.events.get(group.sinkId)?.name || ""}`;
      header.appendChild(tip);
      g.appendChild(header);

      group.rows.forEach((row) => {
        const rect = document.createElementNS(SVG_NS, "rect");
        rect.setAttribute("x", this.originX - VIEW.padLeft / 2);
        rect.setAttribute("y", group.y0 + row.index * VIEW.trackH);
        rect.setAttribute("width", this.width - this.originX);
        rect.setAttribute("height", VIEW.trackH);
        rect.classList.add("seq-track");
        if (row.spine) rect.classList.add("seq-track-spine");
        else if (row.index % 2) rect.classList.add("seq-track-alt");
        g.appendChild(rect);
      });
      this.trackLayer.appendChild(g);
    }

    describeGroup(group) {
      const sink = group.solution.arrivals.get(group.sinkId);
      const parts = [];
      if (group.rate) parts.push(group.rate);
      const observed = [
        ...new Set(
          [...group.sources]
            .map((id) => this.measuredRate(this.graph.events.get(id)))
            .filter(Boolean),
        ),
      ];
      if (observed.length) parts.push(`measured ${observed.join(" / ")}`);
      if (group.sources.size > 1) parts.push(`${group.sources.size} sources`);
      parts.push(`${group.gates.length} gates`);
      if (STATES[this.state].timed) {
        parts.push(`total ${T.formatSummary(sink.total)}`);
      } else {
        parts.push(`depth ${sink.rank}`);
      }
      const measured = this.measuredChain(group);
      if (measured && STATES[this.state].timed) {
        parts.push(`measured ${T.formatSummary(measured.summary)}`);
      }
      const stamp = this.groupStamp(group);
      if (stamp?.sink)
        parts.push(`stamp age ${T.formatMs(stamp.sink.mean_ms)}`);
      const terminal = group.ends.terminals.find(
        (end) => end.sinkId === group.sinkId,
      );
      parts.push(
        !terminal
          ? "loop end"
          : { open: "open end", queued: "queued end" }[terminal.kind] ||
              "hop limit",
      );
      if (group.endIds.length > 1) parts.push(`${group.endIds.length} ends`);
      if (group.solution.loopEdges.size) {
        parts.push(`${group.solution.loopEdges.size} loop cut`);
      }
      return parts.join(" · ");
    }

    // The measured end-to-end record matching a group: from a timer of the
    // source's node to the sink's node and topic. An input sink is reached
    // through the output feeding it, since chains end at publishes.
    measuredChain(group) {
      if (!this.measured?.chainFor) return null;
      const { path: toNode, topics } = this.sinkEndpoint(group);
      for (const sourceId of group.sources) {
        const fromNode = this.graph.ownerOf(sourceId)?.path;
        const hit = this.measured.chainFor(fromNode, toNode, topics[0] ?? null);
        if (hit) return hit;
      }
      return null;
    }

    // The node and output topics a group's sink publishes on: an input sink
    // through the output feeding it, a process gate through the outputs it
    // feeds.
    sinkEndpoint(group) {
      let sinkId = group.sinkId;
      let sink = this.graph.events.get(sinkId);
      if (sink?.kind === "input") {
        const feeder = (this.graph.pred.get(sinkId) || []).find(
          (id) => this.graph.events.get(id)?.kind === "output",
        );
        if (feeder) {
          sinkId = feeder;
          sink = this.graph.events.get(sinkId);
        }
      }
      let topics = [];
      if (sink?.kind === "output") {
        topics = [this.topicOf(sink)].filter(Boolean);
      } else if (sink?.kind === "process" && window.LatencySource) {
        topics = window.LatencySource.outputTopicsOf(this.graph, sink);
      }
      return { sinkId, path: this.graph.ownerOf(sinkId)?.path, topics };
    }

    // The stamp chains ending at a group's sink, each with the time the
    // group composes over the same stretch where its origin is on the group.
    groupStampChains(group) {
      if (this.state !== "measured" || !this.measured?.stampChainsTo) return [];
      const { sinkId, path, topics } = this.sinkEndpoint(group);
      const sinkArrival = group.solution.arrivals.get(sinkId);
      return this.measured.stampChainsTo(path, topics).map((chain) => {
        const origin = this.endpointEvent(chain.from, chain.record.from_take);
        const arrival = origin && group.solution.arrivals.get(origin.id);
        const composed =
          arrival && sinkArrival
            ? sinkArrival.total.mean - arrival.total.mean
            : null;
        return { ...chain, composed };
      });
    }

    // The output event of a node on a topic, or its input when `input`.
    endpointEvent({ node, topic }, input = false) {
      const kind = input ? "input" : "output";
      for (const event of this.graph.events.values()) {
        if (event.kind !== kind || this.topicOf(event) !== topic) continue;
        if (this.graph.ownerOf(event.id)?.path === node) return event;
      }
      return null;
    }

    measuredRows(group) {
      const measured = this.measuredChain(group);
      const rows = [];
      if (measured) {
        rows.push({
          label: `measured e2e${measured.hops ? ` (${measured.hops} hops)` : ""}`,
          value: T.formatSummary(measured.summary),
          source: "measured",
          count: measured.summary.count,
        });
      }
      return [
        ...rows,
        ...this.groupStampRows(group),
        ...this.groupStampChainRows(group),
      ];
    }

    // The sink's stamp age and where it counts from: the last spine gate that
    // set a stamp of its own, else the chain's source.
    groupStampRows(group) {
      const stamp = this.groupStamp(group);
      if (!stamp) return [];
      const rows = [];
      if (stamp.sink) {
        rows.push({
          label: "stamp age at sink",
          value: this.ageText(stamp.sink),
          source: "measured",
          count: stamp.sink.count,
        });
      }
      if (stamp.anchor) {
        const { gate, stamp: check } = stamp.anchor;
        rows.push({
          label: "stamp from",
          value: `${this.graph.ownerOf(gate.id)?.path || ""}:${gate.name} (${this.stampText(check)})`,
        });
      } else if (stamp.sink && stamp.checked) {
        const sink = group.solution.arrivals.get(group.sinkId);
        const before = stamp.sink.mean_ms - (sink?.total?.mean ?? 0);
        rows.push({
          label: "stamp from",
          value: `the chain's source · ${T.formatMs(before)} before it published`,
        });
      }
      if (stamp.checked) {
        rows.push({
          label: "stamp checks",
          value: `${stamp.carried}/${stamp.checked} gates carried the stamp`,
        });
      }
      return rows;
    }

    // Stamp chains into the sink: the measured time from where the stamp
    // entered, beside the time the group composes over that stretch.
    groupStampChainRows(group) {
      return this.groupStampChains(group)
        .slice(0, 4)
        .map((chain) => {
          const composed =
            chain.composed === null
              ? ""
              : ` · composed ${T.formatMs(chain.composed)}`;
          const how = [`${chain.hops} hops`];
          if (chain.joined) how.push("joined across units");
          return {
            label: `stamp chain (${how.join(", ")})`,
            value: `from ${chain.from.node}:${chain.from.topic} · ${T.formatSummary(chain.summary)}${composed}`,
            source: "measured",
            count: chain.summary.count,
          };
        });
    }

    // "mean 1.2 MB · 12 MB/s": the mean size and the load, the size times the
    // observed rate for a record without one.
    sizeText(hit) {
      const bytes = hit.size.mean_bytes;
      const rated = hit.rate_hz === null ? null : bytes * hit.rate_hz;
      const load = hit.size.bytes_per_s ?? rated;
      const flow = load === null ? "" : ` · ${SD.sizeLabel(load)}/s`;
      return `mean ${SD.sizeLabel(bytes)}${flow}`;
    }

    ageText(age) {
      const p99 =
        typeof age.p99_ms === "number"
          ? ` · p99 ${T.formatMs(age.p99_ms)}`
          : "";
      return `mean ${T.formatMs(age.mean_ms)}${p99} · max ${T.formatMs(age.max_ms)}`;
    }

    stampText(check) {
      const shift = T.formatMs(Math.abs(check.shift));
      return {
        carried: "carried",
        renewed: `renewed, ${shift} newer than the input's`,
        older: `${shift} older than the input's`,
      }[check.verdict];
    }

    // Ticks along the top: milliseconds in a timed state, ranks otherwise, each
    // with a hairline down through every group. The hairlines belong to the
    // page; the ruler with the labels is pinned to the top of the viewport.
    drawAxis() {
      const g = document.createElementNS(SVG_NS, "g");
      g.classList.add("seq-axis");
      const ruler = document.createElementNS(SVG_NS, "g");
      ruler.classList.add("seq-axis-ruler");
      const y = this.originY - 4;
      const bg = document.createElementNS(SVG_NS, "rect");
      bg.setAttribute("x", 0);
      bg.setAttribute("y", 0);
      bg.setAttribute("width", this.width);
      bg.setAttribute("height", this.originY - 2);
      bg.classList.add("seq-axis-bg");
      ruler.appendChild(bg);
      const axis = document.createElementNS(SVG_NS, "line");
      axis.setAttribute("x1", this.originX);
      axis.setAttribute("x2", this.width - VIEW.padRight / 2);
      axis.setAttribute("y1", y);
      axis.setAttribute("y2", y);
      axis.classList.add("seq-axis-line");
      ruler.appendChild(axis);

      const tick = (x, label) => {
        const hair = document.createElementNS(SVG_NS, "line");
        hair.setAttribute("x1", x);
        hair.setAttribute("x2", x);
        hair.setAttribute("y1", this.originY - 2);
        hair.setAttribute("y2", this.height - VIEW.padBottom / 2);
        hair.classList.add("seq-axis-tick");
        g.appendChild(hair);
        const mark = document.createElementNS(SVG_NS, "line");
        mark.setAttribute("x1", x);
        mark.setAttribute("x2", x);
        mark.setAttribute("y1", y - 3);
        mark.setAttribute("y2", y + 2);
        mark.classList.add("seq-axis-line");
        ruler.appendChild(mark);
        const text = document.createElementNS(SVG_NS, "text");
        text.setAttribute("x", x);
        text.setAttribute("y", y - 6);
        text.setAttribute("text-anchor", "middle");
        text.textContent = label;
        text.classList.add("seq-axis-label");
        text.style.fontSize = `${VIEW.subSize}px`;
        ruler.appendChild(text);
      };

      const spanPx = this.width - VIEW.padRight - this.originX;
      if (!STATES[this.state].timed) {
        const columns = Math.round(spanPx / VIEW.logicalColW);
        for (let rank = 0; rank <= columns; rank += 1) {
          tick(this.originX + rank * VIEW.logicalColW, `rank ${rank}`);
        }
      } else {
        const spanMs = spanPx / this.pxPerMs;
        const step = niceStep(spanMs / 10);
        const zero = this.zeroMs(this.activeGroup);
        const first = Math.ceil(-zero / step - 1e-9) * step;
        for (let ms = first; ms <= spanMs - zero + 1e-9; ms += step) {
          tick(
            this.originX + (ms + zero) * this.pxPerMs,
            T.formatMs(Math.abs(ms) < 1e-9 ? 0 : ms, 1),
          );
        }
      }
      const title = document.createElementNS(SVG_NS, "text");
      title.setAttribute("x", this.width - VIEW.padRight / 2);
      title.setAttribute("y", y - 6);
      title.setAttribute("text-anchor", "end");
      title.textContent = STATES[this.state].timed
        ? `${this.driverLabel()} · ${this.state}`
        : "rank · logical";
      title.classList.add("seq-axis-label", "seq-axis-title");
      title.style.fontSize = `${VIEW.subSize}px`;
      ruler.appendChild(title);
      this.axisLayer.appendChild(g);
      this.rulerLayer.appendChild(ruler);
      this.axisRuler = ruler;
      this.pinAxis();
    }

    driverLabel() {
      return DRIVERS.find(([key]) => key === this.driver)?.[1] || this.driver;
    }

    // A hop runs from the end of one block to the arrival at the next gate:
    // straight along a shared track, a curve between tracks, dashed when both
    // gates belong to one node. A hop landing after its block started is late:
    // the gate fired from another branch. The topic labels the gap.
    drawHop(group, hop) {
      const fromBox = group.boxes.get(hop.from);
      const toBox = group.boxes.get(hop.to);
      if (!fromBox || !toBox) return;
      const timed = STATES[this.state].timed;
      const y1 = this.rowY(group, hop.from);
      const y2 = this.rowY(group, hop.to);
      const x1 = fromBox.right;
      const arrive = timed ? this.xOf(this.hopArrival(group, hop)) : toBox.left;
      const x2 = Math.max(arrive, x1 + 4);
      const same = y1 === y2;
      // A message taken before its gate runs is held there: the wire runs
      // on along its source's track and bends into the gate's start, a tick
      // where it arrived.
      const held = timed && x2 < toBox.left - 0.5;
      const xg = toBox.left;
      const bend = Math.max(10, Math.min(40, (xg - x1) / 2));
      const xs = same ? xg : Math.max(x1, xg - 2 * bend);
      const tick = (x) => (x <= xs ? `M ${x} ${y1 - 3} L ${x} ${y1 + 3} ` : "");

      const path = document.createElementNS(SVG_NS, "path");
      path.setAttribute("id", hop.id);
      if (held) {
        const into = same
          ? ""
          : ` C ${xs + bend / 2} ${y1}, ${xg - bend / 2} ${y2}, ${xg} ${y2}`;
        path.setAttribute("d", `${tick(x2)}M ${x1} ${y1} L ${xs} ${y1}${into}`);
      } else if (same) {
        path.setAttribute("d", `M ${x1} ${y1} L ${x2} ${y2}`);
      } else {
        const dx = Math.max(10, (x2 - x1) / 2);
        path.setAttribute(
          "d",
          `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`,
        );
      }
      const fromOwner = this.graph.events.get(hop.from).ownerId;
      const toOwner = this.graph.events.get(hop.to).ownerId;
      if (fromOwner === toOwner) path.classList.add("seq-hop-internal");
      if (hop.comm?.source === "intra_process")
        path.classList.add("seq-hop-intra");
      if (hop.info?.response) path.classList.add("seq-hop-sampled");
      if (hop.arrival?.dead) path.classList.add("seq-hop-dead");
      if (timed && arrive > toBox.left + 0.5)
        path.classList.add("seq-hop-late");
      path.classList.add("seq-hop");
      path.setAttribute("marker-end", "url(#arrowhead-step-0)");
      hop.element = path;
      // A held wire's label sits under its run along the source's track.
      hop.gap = held ? [x1, xs, true] : [x1, x2, same];

      const title = document.createElementNS(SVG_NS, "title");
      title.textContent = this.describeHop(group, hop);
      path.appendChild(title);
      path.onclick = (e) => {
        if (this.hasDragged) return;
        e.stopPropagation();
        this.select(hop.id);
      };
      this.hopLayer.appendChild(path);

      // A wider transparent stroke keeps thin arrows clickable.
      const hit = path.cloneNode(false);
      hit.removeAttribute("id");
      hit.removeAttribute("marker-end");
      hit.classList.add("seq-hop-hit");
      hit.onclick = path.onclick;
      hit.appendChild(title.cloneNode(true));
      this.hopLayer.appendChild(hit);

      if (hop.topic) {
        const label = document.createElementNS(SVG_NS, "text");
        const [lx1, lx2, flat] = hop.gap;
        label.setAttribute("x", (lx1 + lx2) / 2);
        label.setAttribute(
          "y",
          flat ? y1 + VIEW.blockH / 2 + VIEW.subSize : (y1 + y2) / 2 - 3,
        );
        label.setAttribute("text-anchor", "middle");
        label.textContent = this.shortName(hop.topic, 30);
        label.classList.add("seq-hop-label");
        label.style.fontSize = `${VIEW.subSize}px`;
        hop.label = label;
        this.labelLayer.appendChild(label);
      }
    }

    // A loop exit is a return wire: out of the end of its gate, down under
    // the track and back along it, up into the start of the gate it rejoins.
    // An open terminal is a stub with an end stop after the last gate of its
    // chain, named under the block for the message nobody takes; at the hop
    // limit the stub trails off instead.
    drawEnds(group) {
      const dip = VIEW.loopDip;
      const hook = VIEW.endStubW;
      group.ends.loops.forEach((loop, index) => {
        const fromBox = group.boxes.get(loop.from);
        if (!fromBox) return;
        const toBox = loop.to ? group.boxes.get(loop.to) : null;
        const y1 = this.rowY(group, loop.from);
        const y2 = toBox ? this.rowY(group, loop.to) : y1;
        const x1 = fromBox.right;
        const x2 = toBox ? toBox.left : x1 - 2 * hook;
        const path = document.createElementNS(SVG_NS, "path");
        loop.id = `sq_end_${group.index}_${index}`;
        path.setAttribute("id", loop.id);
        path.setAttribute(
          "d",
          `M ${x1} ${y1} h ${hook} V ${y1 + dip} H ${x2 - hook} V ${y2} h ${hook}`,
        );
        path.classList.add("seq-hop", "seq-loop");
        if (loop.atSink) path.classList.add("seq-loop-sink");
        path.setAttribute("marker-end", "url(#arrowhead-step-0)");
        loop.element = path;
        const title = document.createElementNS(SVG_NS, "title");
        title.textContent = this.describeEnd(group, loop);
        path.appendChild(title);
        path.onclick = (e) => {
          if (this.hasDragged) return;
          e.stopPropagation();
          this.select(loop.id);
        };
        this.hopLayer.appendChild(path);
        const hit = path.cloneNode(false);
        hit.removeAttribute("id");
        hit.removeAttribute("marker-end");
        hit.classList.add("seq-hop-hit");
        hit.onclick = path.onclick;
        hit.appendChild(title.cloneNode(true));
        this.hopLayer.appendChild(hit);

        const label = document.createElementNS(SVG_NS, "text");
        label.setAttribute("x", x1 + hook + 3);
        label.setAttribute("y", y1 + dip - 2);
        label.classList.add("seq-hop-label", "seq-loop-label");
        label.style.fontSize = `${VIEW.subSize}px`;
        const toName = loop.to
          ? this.graph.events.get(loop.to).name
          : this.graph.events.get(loop.head).name;
        this._truncateSVGText(label, `↺ ${toName}`, 160, VIEW.subSize);
        loop.label = label;
        this.labelLayer.appendChild(label);
      });

      group.ends.terminals.forEach((terminal, index) =>
        this.drawTerminal(group, terminal, index),
      );
    }

    // One terminal: its stop after the gate it leaves, and its label.
    drawTerminal(group, terminal, index) {
      const box = group.boxes.get(terminal.gate);
      if (!box) return;
      const y = this.rowY(group, terminal.gate);
      const x0 = Math.max(box.right, box.end + box.sdPx) + 2;
      const x1 = x0 + VIEW.endStubW;
      const stop = document.createElementNS(SVG_NS, "path");
      terminal.id = `sq_end_${group.index}_t${index}`;
      stop.setAttribute("id", terminal.id);
      stop.classList.add("seq-end");
      if (terminal.kind === "limit") {
        stop.setAttribute("d", `M ${x0} ${y} L ${x1} ${y}`);
        stop.classList.add("seq-end-limit");
      } else if (terminal.kind === "queued") {
        // The stub runs into a slotted box: the queue the message is parked in.
        const s = 3;
        stop.setAttribute(
          "d",
          `M ${x0} ${y} L ${x1} ${y} ` +
            `M ${x1} ${y - 5} h ${3 * s} v 10 h ${-3 * s} Z ` +
            `M ${x1 + s} ${y - 5} v 10 M ${x1 + 2 * s} ${y - 5} v 10`,
        );
        stop.classList.add("seq-end-queue");
      } else {
        stop.setAttribute(
          "d",
          `M ${x0} ${y} L ${x1} ${y} M ${x1} ${y - 5} L ${x1} ${y + 5}`,
        );
      }
      terminal.element = stop;
      const title = document.createElementNS(SVG_NS, "title");
      title.textContent = this.describeEnd(group, terminal);
      stop.appendChild(title);
      stop.onclick = (e) => {
        if (this.hasDragged) return;
        e.stopPropagation();
        this.select(terminal.id);
      };
      this.gateLayer.appendChild(stop);
      const hit = stop.cloneNode(false);
      hit.removeAttribute("id");
      hit.classList.add("seq-hop-hit");
      hit.onclick = stop.onclick;
      hit.appendChild(title.cloneNode(true));
      this.gateLayer.appendChild(hit);

      const label = document.createElementNS(SVG_NS, "text");
      label.setAttribute("x", x1);
      label.setAttribute("y", y + VIEW.blockH / 2 + VIEW.subSize + 1);
      label.setAttribute("text-anchor", "end");
      label.classList.add("seq-hop-label", "seq-end-label");
      if (terminal.kind === "queued")
        label.classList.add("seq-end-queue-label");
      label.style.fontSize = `${VIEW.subSize}px`;
      // The label may reach back to the middle of the gap before the block.
      const row = group.rows[group.rowOf.get(terminal.gate)];
      const before = row.gates
        .map((gate) => group.boxes.get(gate.id))
        .filter((other) => other.left < box.left)
        .reduce((edge, other) => Math.max(edge, other.right), -Infinity);
      const room = Number.isFinite(before)
        ? Math.min(160, x1 - (before + box.left) / 2 - 2)
        : 160;
      if (room < VIEW.labelMin) label.classList.add("seq-label-hidden");
      else this._truncateSVGText(label, terminal.label, room, VIEW.subSize);
      terminal.labelElement = label;
      this.labelLayer.appendChild(label);
    }

    // A gate is a block on its track: the wait segment leads into it, the
    // whisker trails its end, and the line above carries the trigger glyph,
    // node, process and the time it completes.
    drawGate(group, gate) {
      const box = group.boxes.get(gate.id);
      if (!box) return;
      const y = this.rowY(group, gate.id);
      const arrival = group.solution.arrivals.get(gate.id);
      const instance = this.graph.instances.get(gate.ownerId)?.data || {};
      const guide = instance.vis_guide;
      const defaults = this.isDarkMode()
        ? this.styleDefaults.dark
        : this.styleDefaults.light;
      const style = { cornerR: 2 };

      const g = document.createElementNS(SVG_NS, "g");
      g.setAttribute("id", `sq_gate_${group.index}_${gate.id}`);
      g.classList.add("seq-gate");
      g.dataset.eventId = gate.id;
      g.style.cursor = "pointer";
      gate.element = g;

      if (box.arrive < box.left - 0.5) {
        const wait = document.createElementNS(SVG_NS, "rect");
        wait.setAttribute("x", box.arrive);
        wait.setAttribute("y", y - VIEW.blockH / 6);
        wait.setAttribute("width", box.left - box.arrive);
        wait.setAttribute("height", VIEW.blockH / 3);
        wait.classList.add("seq-wait");
        g.appendChild(wait);
      }

      const block = document.createElementNS(SVG_NS, "rect");
      block.setAttribute("x", box.left);
      block.setAttribute("y", y - VIEW.blockH / 2);
      block.setAttribute(
        "width",
        Math.max(VIEW.blockMinW, box.right - box.left),
      );
      block.setAttribute("height", VIEW.blockH);
      block.setAttribute("rx", 1.5);
      block.setAttribute(
        "fill",
        this.themed(guide, "medium_color", defaults.nodeBg),
      );
      block.setAttribute(
        "stroke",
        this.themed(guide, "color", defaults.stroke),
      );
      block.classList.add("seq-bar");
      // A placeholder run: nothing known, a run the trace missed, or the
      // design's expectation standing in for a sample the measurement lacks.
      const placeholder =
        arrival.exec.source === "unmeasured" ||
        arrival.exec.source === "untraced" ||
        (this.state === "measured" && arrival.exec.source === "expected");
      if (placeholder && STATES[this.state].timed) {
        block.classList.add("seq-unmeasured");
      }
      if (arrival.exec.dead) block.classList.add("seq-dead");
      g.appendChild(block);

      // A gate whose output stamp is not its input's: the stamp age of the
      // chain counts from here.
      const stamp = group.stamps?.get(gate.id);
      if (stamp && stamp.verdict !== "carried") {
        const mark = document.createElementNS(SVG_NS, "path");
        const top = y + VIEW.blockH / 2 + 1;
        const x = box.left;
        mark.setAttribute("d", `M ${x} ${top} l 3 4 l -6 0 z`);
        mark.classList.add("seq-stamp-mark", `seq-stamp-${stamp.verdict}`);
        g.appendChild(mark);
      }

      if (box.sdPx > 0.5) {
        const whisker = document.createElementNS(SVG_NS, "path");
        const x0 = Math.max(box.left, box.end - box.sdPx);
        const x1 = box.end + box.sdPx;
        const w = 3;
        whisker.setAttribute(
          "d",
          `M ${x0} ${y} L ${x1} ${y} M ${x0} ${y - w} L ${x0} ${y + w} M ${x1} ${y - w} L ${x1} ${y + w}`,
        );
        whisker.classList.add("seq-whisker");
        if (arrival.total.missingSd)
          whisker.classList.add("seq-whisker-partial");
        g.appendChild(whisker);
      }

      const labelY = y - VIEW.blockH / 2 - 3;
      const glyph = this.buildTypeShape(
        gate.type,
        VIEW.glyphW,
        VIEW.glyphH,
        style,
      );
      glyph.setAttribute(
        "transform",
        `translate(${box.left},${labelY - VIEW.glyphH + 1})`,
      );
      glyph.classList.add("logic-process", "seq-glyph");
      if (!gate.type) glyph.classList.add("logic-process-unknown");
      g.appendChild(glyph);

      const label = document.createElementNS(SVG_NS, "text");
      label.setAttribute("x", box.left + VIEW.glyphW + 3);
      label.setAttribute("y", labelY);
      label.classList.add("seq-gate-name");
      label.style.fontSize = `${VIEW.subSize}px`;
      const tail = STATES[this.state].timed
        ? `@${T.formatMs(T.at(this.placeOf(group, gate.id).total, this.driver) - this.zeroMs(group), 1)}`
        : this.rateLabel(gate.frequency);
      gate.label = {
        element: label,
        x: box.left + VIEW.glyphW + 3,
        y: labelY,
        node: this.shortName(instance.name || gate.ownerId),
        process: gate.name,
        tail,
      };
      this.setLabel(gate.label, true);
      label.style.cursor = "pointer";
      label.style.pointerEvents = "auto";
      label.onclick = (e) => {
        if (this.hasDragged) return;
        e.stopPropagation();
        this.selectNode(gate.ownerId);
      };
      const tip = document.createElementNS(SVG_NS, "title");
      tip.textContent = instance.path || "";
      label.appendChild(tip);
      g.appendChild(label);

      this.drawReads(gate, box, y, g);

      const title = document.createElementNS(SVG_NS, "title");
      title.textContent = this.describeGate(group, gate);
      g.appendChild(title);
      g.onclick = (e) => {
        if (this.hasDragged) return;
        e.stopPropagation();
        this.select(gate.key);
      };
      this.gateLayer.appendChild(g);
    }

    // The queues a gate reads are drawn under its block: a slotted box with a
    // dotted arrow up into the run, named for the queues. The read is off every
    // chain, so nothing on the axis is measured by it.
    drawReads(gate, box, y, g) {
      const queueIds = this.graph.queuesReadBy(gate.id);
      if (!queueIds.length) return;
      const s = 3;
      const x = box.left + Math.min(6, Math.max(2, (box.right - box.left) / 2));
      const y0 = y + VIEW.blockH / 2;
      const y1 = y0 + VIEW.readDrop;
      const queueBox = document.createElementNS(SVG_NS, "path");
      queueBox.setAttribute(
        "d",
        `M ${x - 1.5 * s} ${y1} h ${3 * s} v 5 h ${-3 * s} Z ` +
          `M ${x - 0.5 * s} ${y1} v 5 M ${x + 0.5 * s} ${y1} v 5`,
      );
      queueBox.classList.add("seq-read");
      g.appendChild(queueBox);
      // the stem is a path of its own, so the arrowhead sits at its top
      const stem = document.createElementNS(SVG_NS, "path");
      stem.setAttribute("d", `M ${x} ${y1} L ${x} ${y0 + 1}`);
      stem.classList.add("seq-read");
      stem.setAttribute("marker-end", "url(#arrowhead-step-0)");
      g.appendChild(stem);

      const label = document.createElementNS(SVG_NS, "text");
      label.setAttribute("x", x + 1.5 * s + 3);
      label.setAttribute("y", y1 + 5);
      label.classList.add("seq-hop-label", "seq-read-label");
      label.style.fontSize = `${VIEW.subSize}px`;
      this._truncateSVGText(
        label,
        `⇥ ${this.graph.eventNames(queueIds)}`,
        120,
        VIEW.subSize,
      );
      const title = document.createElementNS(SVG_NS, "title");
      title.textContent = this.readLines(gate.id).join("\n");
      label.appendChild(title);
      queueBox.appendChild(title.cloneNode(true));
      stem.appendChild(title.cloneNode(true));
      this.labelLayer.appendChild(label);
    }

    // One line per queue an event reads: the queue, what fills it and at what rate.
    readLines(eventId) {
      return this.graph.queuesReadBy(eventId).map((queueId) => {
        const queue = this.graph.events.get(queueId);
        const fillers = (this.graph.pred.get(queueId) || [])
          .map((id) => this.graph.events.get(id)?.name)
          .filter(Boolean)
          .join(", ");
        const rate = this.rateLabel(queue?.frequency);
        return `reads queue ${queue?.name}${fillers ? ` · filled by ${fillers}` : ""}${rate ? ` · ${rate}` : ""}`;
      });
    }

    // The names of the events reading a queue.
    readerNames(queueId) {
      return this.graph.eventNames(this.graph.readersOfQueue(queueId));
    }

    // node · process @time as three spans; the node span is dropped first when
    // the room is short.
    setLabel(label, withNode) {
      const text = label.element;
      [...text.querySelectorAll("tspan")].forEach((span) => span.remove());
      const tip = text.querySelector("title");
      const span = (content, cls) => {
        const el = document.createElementNS(SVG_NS, "tspan");
        el.textContent = content;
        if (cls) el.classList.add(cls);
        text.insertBefore(el, tip);
      };
      if (withNode) span(`${label.node} · `, "seq-gate-node");
      span(label.process);
      if (label.tail) span(` ${label.tail}`, "seq-gate-rate");
    }

    labelWidth(label, withNode) {
      const text = `${withNode ? `${label.node} · ` : ""}${label.process}${label.tail ? ` ${label.tail}` : ""}`;
      return this.measureTextWidth(text, VIEW.subSize);
    }

    // Labels sit on two tiers above the blocks of a track. A label takes the
    // lower tier when it fits before the next block, the upper tier when it
    // fits before the block after that; otherwise the node part goes first,
    // then the process name is clipped, then the label is hidden. Hop labels
    // are clipped to their gap the same way.
    fitLabels(group) {
      group.rows.forEach((row) => {
        const tierEnd = [-Infinity, -Infinity];
        row.gates.forEach((gate, index) => {
          const label = gate.label;
          if (!label) return;
          const startOf = (offset) => {
            const next = row.gates[index + offset];
            return next ? group.boxes.get(next.id).left : Infinity;
          };
          const full = this.labelWidth(label, true);
          const short = this.labelWidth(label, false);
          const room = [startOf(1), startOf(2)].map((edge, tier) =>
            label.x < tierEnd[tier] ? -1 : edge - label.x - 4,
          );
          const tier =
            full <= room[0] ? 0 : full <= room[1] || room[1] > room[0] ? 1 : 0;
          const available = room[tier];
          label.element.setAttribute(
            "y",
            label.y - (tier ? VIEW.labelTierH : 0),
          );
          label.element.classList.toggle("seq-gate-name-upper", tier === 1);
          label.element.classList.remove("seq-label-hidden");
          if (full <= available) {
            this.setLabel(label, true);
            tierEnd[tier] = label.x + full;
          } else if (short <= available) {
            this.setLabel(label, false);
            tierEnd[tier] = label.x + short;
          } else if (available < VIEW.labelMin) {
            label.element.classList.add("seq-label-hidden");
          } else {
            const chars = Math.max(
              3,
              Math.floor((label.process.length * available) / short),
            );
            this.setLabel(
              { ...label, process: `${label.process.slice(0, chars - 1)}…` },
              false,
            );
            tierEnd[tier] = label.x + available;
          }
        });
      });
      group.hops.forEach((hop) => {
        if (!hop.label || !hop.gap) return;
        const [x1, x2, same] = hop.gap;
        const room = same ? x2 - x1 - 4 : Math.max(x2 - x1, 40);
        if (room < VIEW.labelMin) {
          hop.label.classList.add("seq-label-hidden");
        } else {
          this._truncateSVGText(
            hop.label,
            this.shortName(hop.topic, 30),
            room,
            VIEW.subSize,
          );
        }
      });
    }

    rateLabel(frequency) {
      if (frequency === null || frequency === undefined) return "";
      if (frequency === 0) return "once";
      return `${Number(frequency.toFixed(3))}Hz`;
    }

    // The run the design expects of a gate and where the figure comes from.
    expectedRunText(event) {
      const run = T.expectedRun(event);
      if (run === null) return undefined;
      const origin =
        event.expected_latency_ms === null ||
        event.expected_latency_ms === undefined
          ? `default, ${Math.round(T.DEFAULT_RUN_SHARE * 100)}% of the interval`
          : "declared";
      return `${T.formatMs(run, 1)} (${origin})`;
    }

    // Declared rate, with the observed one after it in the measured state.
    rateText(event) {
      const declared = this.rateLabel(event.frequency) || "no clock";
      const observed = this.measuredRate(event);
      return observed ? `${declared} · measured ${observed}` : declared;
    }

    // The three chains of a group at full strength, the branches held at their
    // joins marked, everything else dimmed; an enumerated chain on show takes
    // the place of all three in its group and dims the rest.
    applyEmphasis(group) {
      const highlight = group === this.activeGroup ? this.highlightEdges : null;
      const chainOf = (hop) => {
        if (highlight) {
          return hop.edges.every((id) => highlight.has(id)) ? "max" : null;
        }
        if (hop.on.max) return "max";
        if (hop.on.min) return "min";
        if (hop.on.mean) return "mean";
        return null;
      };
      const onGate = new Map();
      group.hops.forEach((hop) => {
        const component = chainOf(hop);
        const element = hop.element;
        if (!element) return;
        element.classList.remove(
          ...Object.values(CHAIN_CLASS),
          "seq-dim",
          "seq-held",
          "seq-on-mean-too",
          "seq-mean-diverges",
        );
        hop.label?.classList.remove(
          ...Object.values(CHAIN_CLASS),
          "seq-dim",
          "seq-held",
        );
        if (component) {
          element.classList.add(CHAIN_CLASS[component]);
          hop.label?.classList.add(CHAIN_CLASS[component]);
          element.setAttribute(
            "marker-end",
            `url(#arrowhead-highlighted-${CHAIN_COLOR[component]}-step-0)`,
          );
          if (hop.on.mean && component !== "mean" && !highlight) {
            element.classList.add("seq-on-mean-too");
          }
          onGate.set(hop.to, true);
          onGate.set(hop.from, true);
        } else {
          const style = hop.held && !highlight ? "seq-held" : "seq-dim";
          element.classList.add(style);
          hop.label?.classList.add(style);
          element.setAttribute("marker-end", "url(#arrowhead-step-0)");
        }
        if (hop.on.mean && !hop.on.max && !hop.on.min && !highlight) {
          element.classList.add("seq-mean-diverges");
        }
      });
      group.gates.forEach((gate) => {
        const held =
          !highlight && !onGate.get(gate.id) && group.heldGates.has(gate.id);
        gate.element?.classList.toggle("seq-held", held);
        gate.element?.classList.toggle(
          "seq-dim",
          !held &&
            !onGate.get(gate.id) &&
            !group.sources.has(gate.id) &&
            !group.endIds.includes(gate.id),
        );
      });
    }

    // ── Navigation ──────────────────────────────────────────────────────────────

    // The page reads like a document: the wheel scrolls it, shift+wheel or a
    // sideways swipe moves along the axis, ctrl+wheel and a pinch zoom the
    // time scale about the pointer. The drawing keeps its size on screen.
    onWheel(e, svgRoot) {
      e.preventDefault();
      const unit =
        e.deltaMode === 1
          ? WHEEL_LINE_PX
          : e.deltaMode === 2
            ? this.viewRect().height
            : 1;
      if (e.ctrlKey || e.metaKey) {
        const anchorX = e.clientX - svgRoot.getBoundingClientRect().left;
        this.zoomTimeAt(Math.exp(-e.deltaY * unit * WHEEL_ZOOM_RATE), anchorX);
        return;
      }
      let dx = e.deltaX * unit;
      let dy = e.deltaY * unit;
      if (e.shiftKey && dx === 0) [dx, dy] = [dy, 0];
      this.transform.x -= dx;
      this.transform.y -= dy;
      this.updateTransform();
    }

    // Time under a viewport x at the current scale.
    msAt(viewX) {
      return (
        ((viewX - this.transform.x) / this.transform.k - this.originX) /
        this.pxPerMs
      );
    }

    // Rescales the axis with the time under `anchorX` held in place. Wheel
    // events arrive faster than a render, so factors accumulate and the page
    // is redrawn once per frame.
    zoomTimeAt(factor, anchorX) {
      if (!STATES[this.state].timed || !(this.pxPerMs > 0)) return;
      const pending = this._timeZoom || { factor: 1 };
      pending.factor *= factor;
      pending.anchorX = anchorX;
      pending.ms = this.msAt(anchorX);
      this._timeZoom = pending;
      if (pending.frame) return;
      pending.frame = requestAnimationFrame(() => {
        this._timeZoom = null;
        const floor = (this.fitPxPerMs || this.pxPerMs) * TIME_ZOOM_MIN;
        this.pxPerMs = Math.min(
          Math.max(this.pxPerMs * pending.factor, floor),
          TIME_ZOOM_MAX,
        );
        this.render({ keepView: true });
        this.transform.x =
          pending.anchorX -
          (this.originX + pending.ms * this.pxPerMs) * this.transform.k;
        this.updateTransform();
      });
    }

    // A toolbar on the canvas takes the top of the container and the canvas
    // is laid out below it, so nothing is drawn or scrolled under the menu.
    // Re-run whenever the toolbar changes height.
    placeCanvas() {
      const bar = this.container.querySelector(".seq-toolbar");
      const svg = this.currentSvgRoot;
      if (!bar || !svg) return;
      const top = Math.ceil(
        bar.getBoundingClientRect().bottom -
          this.container.getBoundingClientRect().top +
          TOOLBAR_GAP,
      );
      svg.style.position = "absolute";
      svg.style.top = `${top}px`;
      svg.style.height = `calc(100% - ${top}px)`;
      if (!this._toolbarObserver && typeof ResizeObserver !== "undefined") {
        this._toolbarObserver = new ResizeObserver(() => {
          this.placeCanvas();
          this.updateTransform();
        });
      }
      this._toolbarObserver?.disconnect();
      this._toolbarObserver?.observe(bar);
    }

    // The visible canvas, in screen pixels.
    viewRect() {
      return (this.currentSvgRoot || this.container).getBoundingClientRect();
    }

    // The viewport never leaves the page: the page's top-left corner sits at
    // the view's origin, its far side stops at the page edge, and a page
    // smaller than the view stays at the origin.
    clampViewport() {
      if (!(this.width > 0 && this.height > 0)) return;
      const k = this.transform.k;
      const view = this.viewRect();
      const minX = Math.min(0, view.width - this.width * k);
      const minY = Math.min(0, view.height - this.height * k);
      this.transform.x = Math.min(0, Math.max(minX, this.transform.x));
      this.transform.y = Math.min(0, Math.max(minY, this.transform.y));
    }

    updateTransform(svg) {
      this.clampViewport();
      super.updateTransform(svg);
    }

    // The page opens at its top-left corner, at screen scale.
    fitToScreen() {
      this.transform = { x: 0, y: 0, k: 1 };
      this.updateTransform();
    }

    // The ruler stays at the top of the viewport while the page scrolls under it.
    pinAxis() {
      if (!this.axisRuler) return;
      const y = Math.max(0, -this.transform.y / this.transform.k);
      this.axisRuler.setAttribute("transform", `translate(0,${y})`);
    }

    onTransform() {
      this.pinAxis();
    }

    updateTheme() {
      this.render();
    }

    // ── Descriptions ────────────────────────────────────────────────────────────

    describeGate(group, gate) {
      const arrival = group.solution.arrivals.get(gate.id);
      const observed = this.measuredRate(gate);
      const lines = [
        `${this.graph.ownerOf(gate.id)?.path || ""}:${gate.name}`,
        `${gate.type || "type not declared"} · ${this.rateLabel(gate.frequency) || "no clock"}${observed ? ` · measured ${observed}` : ""}`,
        `chain ${group.title}`,
      ];
      if (STATES[this.state].timed) {
        lines.push(`cumulative ${T.formatSummary(arrival.total)}`);
      } else {
        lines.push(`rank ${arrival.rank}`);
      }
      const stamp = group.stamps?.get(gate.id);
      if (stamp) lines.push(`stamp ${this.stampText(stamp)}`);
      lines.push(...this.readLines(gate.id));
      return lines.join("\n");
    }

    describeHop(group, hop) {
      const from = this.graph.events.get(hop.from);
      const to = this.graph.events.get(hop.to);
      const lines = [
        `${this.graph.ownerOf(hop.from)?.name}:${from.name} → ${this.graph.ownerOf(hop.to)?.name}:${to.name}`,
      ];
      if (hop.topic) lines.push(hop.topic);
      if (STATES[this.state].timed) {
        lines.push(`comm ${T.formatSummary(hop.comm)}`);
        lines.push(`arrives ${T.formatSummary(hop.arrival)}`);
      }
      if (hop.info?.response) {
        lines.push(
          `response ${T.formatSummary(T.fromRecord(hop.info.response, "measured"))}`,
        );
      }
      if (hop.info?.stamp)
        lines.push(`stamp ${this.stampText(hop.info.stamp)}`);
      const held = this.heldText(hop.held);
      if (held) lines.push(held);
      return lines.join("\n");
    }

    // A held branch: the join it waits at, and how long the hop into the
    // join is held there.
    heldText(held) {
      if (!held) return null;
      const join = this.graph.events.get(held.joinId);
      const at = `${this.graph.ownerOf(held.joinId)?.name}:${join?.name}`;
      return held.ms === null
        ? `held at ${at}: a later input released its run`
        : `held ${T.formatMs(held.ms)} at ${at}: a later input released its run`;
    }

    // How a chain stops: the loop it closes, or what its last message met.
    describeEnd(group, end) {
      if (end.edgeId) {
        const tail = this.graph.events.get(end.tail);
        const head = this.graph.events.get(end.head);
        const lines = [
          `loop end: ${this.graph.ownerOf(end.tail)?.name}:${tail.name} → ${this.graph.ownerOf(end.head)?.name}:${head.name}`,
        ];
        if (end.topic) lines.push(end.topic);
        lines.push(
          "the chain rejoins itself here; the edge is cut from the solve",
        );
        return lines.join("\n");
      }
      const sink = this.graph.events.get(end.sinkId);
      const owner = this.graph.ownerOf(end.sinkId)?.name || "";
      if (end.kind === "limit") {
        return `cut at the hop limit after ${owner}:${sink.name}`;
      }
      if (sink.kind === "queue") {
        const readers = this.readerNames(end.sinkId);
        return [
          `queued end: ${owner}:${sink.name} is read by ${readers || "no process"}`,
          "the message waits in the queue; each reader takes it on its own trigger, so the chain hands off here without pacing it",
        ].join("\n");
      }
      if (sink.kind === "output") {
        return `open end: nothing subscribes to ${this.topicOf(sink)}`;
      }
      if (sink.kind === "input") {
        return `open end: ${owner}:${sink.name} triggers no process`;
      }
      return `open end: ${owner}:${sink.name} publishes nothing`;
    }

    // ── Selection / info panel ──────────────────────────────────────────────────

    findHop(id) {
      for (const group of this.groups) {
        const hop = group.hops.find((h) => h.id === id);
        if (hop) return { group, hop };
      }
      return null;
    }

    findGate(key) {
      for (const group of this.groups) {
        const gate = group.gates.find((g) => g.key === key);
        if (gate) return { group, gate };
      }
      return null;
    }

    findEnd(id) {
      for (const group of this.groups) {
        const { loops, terminals } = group.ends;
        const end =
          loops.find((loop) => loop.id === id) ||
          terminals.find((terminal) => terminal.id === id);
        if (end) return { group, end };
      }
      return null;
    }

    // Selecting anything in a group makes it the group enumeration acts on.
    select(id, focus = true) {
      this.container
        .querySelectorAll(".seq-selected")
        .forEach((el) => el.classList.remove("seq-selected"));
      this.selectedId = id;
      const hopHit = this.findHop(id);
      if (hopHit) {
        this.setActiveGroup(hopHit.group);
        hopHit.hop.element?.classList.add("seq-selected");
        this.updateInfoPanel(
          this.describeHopPanel(hopHit.group, hopHit.hop),
          "Hop",
        );
        return;
      }
      const endHit = this.findEnd(id);
      if (endHit) {
        this.setActiveGroup(endHit.group);
        endHit.end.element?.classList.add("seq-selected");
        this.updateInfoPanel(
          this.describeEndPanel(endHit.group, endHit.end),
          "Chain end",
        );
        return;
      }
      const gateHit = this.findGate(id);
      if (!gateHit) return;
      this.setActiveGroup(gateHit.group);
      gateHit.gate.element?.classList.add("seq-selected");
      this.updateInfoPanel(
        this.describeGatePanel(gateHit.group, gateHit.gate),
        "Event",
      );
      if (focus) this.focusElement(gateHit.gate.element);
    }

    // Drops the selected element; the active group stays for enumeration.
    clearSelection() {
      this.container
        .querySelectorAll(".seq-selected")
        .forEach((el) => el.classList.remove("seq-selected"));
      this.selectedId = null;
    }

    setActiveGroup(group) {
      if (this.activeGroup === group) return;
      const previous = this.activeGroup;
      this.activeGroup = group;
      if (this.highlightEdges) {
        this.highlightEdges = null;
        this.enumerated = null;
        if (previous) this.applyEmphasis(previous);
      }
      this.container
        .querySelectorAll(".seq-group-active")
        .forEach((el) => el.classList.remove("seq-group-active"));
      group.element?.classList.add("seq-group-active");
      this.updateCounters();
      this.updateZeroPicker();
      if (this.zeroMs(previous) !== this.zeroMs(group)) {
        this.render({ keepView: true });
      }
    }

    selectGroup(group) {
      this.setActiveGroup(group);
      const sink = group.solution.arrivals.get(group.sinkId);
      const sinkEvent = this.graph.events.get(group.sinkId);
      const sourceIds = [...group.sources];
      this.updateInfoPanel(
        {
          name: group.title,
          from: sourceIds
            .map(
              (id) =>
                `${this.graph.ownerOf(id)?.path || ""}:${this.graph.events.get(id).name}`,
            )
            .join(", "),
          to: `${this.graph.ownerOf(group.sinkId)?.path || ""}:${sinkEvent.name}`,
          latency: {
            state: this.state,
            rank: sink.rank,
            rows: [...this.latencyRows(sink), ...this.measuredRows(group)],
            branches: [],
          },
          chain: this.chainReport(
            this.graph.walk(sourceIds, "up"),
            this.graph.walk(sourceIds, "down"),
            sourceIds,
          ),
        },
        "Chain",
      );
    }

    selectNode(ownerId) {
      const instance = this.graph.instances.get(ownerId)?.data || {};
      const gates = new Set();
      this.groups.forEach((group) =>
        group.gates.forEach((gate) => {
          if (gate.ownerId === ownerId) gates.add(gate.id);
        }),
      );
      const measurement = this.measured?.nodeRecord?.(instance.path) || null;
      this.updateInfoPanel(
        { ...instance, gates: gates.size, measurement },
        "Node",
      );
    }

    latencyRows(arrival, comm) {
      const timed = STATES[this.state].timed;
      const row = (label, summary) => ({
        label,
        value: timed ? T.formatSummary(summary) : "—",
        source: summary?.source,
        count: summary?.count,
      });
      const rows = [];
      if (comm) rows.push(row("comm", comm));
      rows.push(row("wait", arrival.wait));
      rows.push(row("exec", arrival.exec));
      rows.push(row("cumulative", arrival.total));
      return rows;
    }

    // The records behind a measured hop: the link's own transport, the node's
    // in→out response from the input to the publish, the run it contains, and
    // the wait left between them.
    recordRows(hop) {
      const info = hop.info;
      if (!info) return [];
      const rows = [];
      const row = (label, summary) =>
        summary &&
        rows.push({
          label,
          value: T.formatSummary(summary),
          source: summary.source,
          count: summary.count,
        });
      if (info.link) row("link", T.fromRecord(info.link, "measured"));
      if (info.intra) rows.push({ label: "link", value: "intra-process" });
      if (info.link?.transport && info.link.transport !== "ros")
        rows.push({ label: "transport", value: info.link.transport });
      if (info.link?.publisher_unit) {
        rows.push({
          label: "units",
          value: `${info.link.publisher_unit} → ${info.link.compute_unit ?? "?"}`,
        });
      }
      if (info.response) {
        const response = T.fromRecord(info.response, "measured");
        const run = info.run ? T.fromRecord(info.run, "measured") : null;
        row(`in→out (${info.response.from})`, response);
        if (run) {
          row("run", run);
          row("wait", T.sampling(response, run));
        }
      }
      if (info.size) {
        rows.push({
          label: "message size",
          value: this.sizeText(info.size),
          source: "measured",
          count: info.size.size.count,
        });
      }
      if (info.link?.stamp_age) {
        rows.push({
          label: "stamp age at take",
          value: this.ageText(info.link.stamp_age),
          source: "measured",
          count: info.link.stamp_age.count,
        });
      }
      if (info.stamp) {
        rows.push({
          label: "stamp age in → out",
          value: `${T.formatMs(info.stamp.in.mean_ms)} → ${T.formatMs(info.stamp.out.mean_ms)}`,
          source: "measured",
        });
        rows.push({ label: "stamp", value: this.stampText(info.stamp) });
      }
      return rows;
    }

    // Why a gate never ran, or why nothing arrives over a hop, when the record
    // says so; a gate seen only through the runs downstream of it ran untraced.
    stateRows(arrival, hopArrival = null) {
      const rows = [];
      if (arrival?.exec?.source === "untraced") {
        rows.push({
          label: "state",
          value: `ran untraced: ${arrival.exec.reason || "no run recorded"}; a gate downstream ran on it`,
        });
      } else if (arrival?.exec?.dead) {
        rows.push({
          label: "state",
          value: `never ran: ${arrival.exec.reason || "no run recorded"}`,
        });
      } else if (hopArrival?.dead) {
        rows.push({
          label: "state",
          value: `never arrives: ${hopArrival.reason || "upstream never ran"}`,
        });
      }
      return rows;
    }

    // The compute unit that measured a gate's node, the size and stamp age of
    // the output it feeds, and how the gate stamped it.
    gateStampRows(group, gate) {
      if (this.state !== "measured" || !this.measured?.ageOf) return [];
      const hit = this.measured.ageOf(this.graph, gate);
      const rows = [];
      const unit = this.measured.unitOf?.(this.graph.ownerOf(gate.id)?.path);
      if (unit) rows.push({ label: "compute unit", value: unit });
      const size = this.measured.sizeOf?.(this.graph, gate);
      if (size) {
        rows.push({
          label: `size (${size.topic})`,
          value: this.sizeText(size),
          source: "measured",
          count: size.size.count,
        });
      }
      if (hit) {
        rows.push({
          label: `stamp age (${hit.topic})`,
          value: this.ageText(hit.age),
          source: "measured",
          count: hit.age.count,
        });
      }
      const check = group.stamps?.get(gate.id);
      if (check) rows.push({ label: "stamp", value: this.stampText(check) });
      return rows;
    }

    // The trigger the run detected for the output a gate feeds.
    triggerRows(gate) {
      if (this.state !== "measured" || !this.measured?.triggerOf) return [];
      const trigger = this.measured.triggerOf(this.graph, gate);
      if (!trigger) return [];
      const what =
        trigger.kind === "timer"
          ? `timer ${trigger.period_ms ?? "?"} ms`
          : trigger.kind === "input"
            ? `input ${trigger.topic}${trigger.intra_process ? " (intra-process)" : ""}`
            : "not visible on the publishing thread";
      const share =
        trigger.share === null ? "" : ` · ${Math.round(trigger.share * 100)}%`;
      return [{ label: "trigger", value: `${what}${share}` }];
    }

    describeGatePanel(group, gate) {
      const arrival = group.solution.arrivals.get(gate.id);
      const owner = this.graph.ownerOf(gate.id) || {};
      const upstream = this.graph.walk([gate.id], "up");
      const downstream = this.graph.walk([gate.id], "down");
      return {
        name: gate.name,
        path: owner.path || "",
        source_file: owner.source_file,
        event: {
          kind: gate.kind,
          type: gate.type || "not declared",
          rate: this.rateLabel(gate.frequency) || "no clock",
          measured_rate: this.measuredRate(gate) || undefined,
          rate_warn: this.rateWarning(gate),
          warn_rate: gate.warn_rate,
          error_rate: gate.error_rate,
          timeout: gate.timeout,
          expected_run: this.expectedRunText(gate),
          mismatch: this.graph.rateMismatch(gate),
          reads: this.queueNames(this.graph.queuesReadBy(gate.id)) || undefined,
          fills: this.queueNames(this.filledQueues(gate.id)) || undefined,
        },
        latency: {
          state: this.state,
          rank: arrival.rank,
          fold: arrival.fold,
          rows: [
            ...this.stateRows(arrival),
            ...(group.heldGates.has(gate.id)
              ? [
                  {
                    label: "held",
                    value: this.heldText({
                      joinId: group.heldGates.get(gate.id),
                      ms: null,
                    }),
                  },
                ]
              : []),
            ...this.triggerRows(gate),
            ...this.gateStampRows(group, gate),
            ...this.latencyRows(arrival),
          ],
          branches: arrival.branches.map((branch) => ({
            name: this.branchName(branch),
            value: T.formatSummary(branch.summary),
            via: Object.entries(arrival.via)
              .filter(([, key]) => key === branch.key)
              .map(([component]) => component),
          })),
          unknownType: gate.kind === "process" && !gate.type,
          diff: this.declaredDiff(owner.path, gate),
        },
        chain: this.chainReport(upstream, downstream, gate.id),
      };
    }

    // The queues among the events a gate fires: what it fills.
    filledQueues(eventId) {
      return (this.graph.succ.get(eventId) || []).filter(
        (id) => this.graph.events.get(id)?.kind === "queue",
      );
    }

    // "queue a (→ x, y), queue b (→ z)": each queue with the events reading it.
    queueNames(queueIds) {
      return queueIds
        .map((id) => {
          const readers = this.readerNames(id);
          return `${this.graph.events.get(id)?.name || id}${readers ? ` → ${readers}` : ""}`;
        })
        .join(", ");
    }

    // The measurement's declared-versus-observed rows for the outputs a gate feeds.
    declaredDiff(path, gate) {
      if (!this.measured?.diffFor || !path || gate.kind !== "process")
        return [];
      const topics = window.LatencySource.outputTopicsOf(this.graph, gate);
      return topics.length ? this.measured.diffFor(path, topics) : [];
    }

    describeHopPanel(group, hop) {
      const from = this.graph.events.get(hop.from);
      const to = this.graph.events.get(hop.to);
      const arrival = group.solution.arrivals.get(hop.to);
      return {
        name: `${from.name} → ${to.name}`,
        from: `${this.graph.ownerOf(hop.from)?.path}:${from.name}`,
        to: `${this.graph.ownerOf(hop.to)?.path}:${to.name}`,
        topic: hop.topic || undefined,
        latency: {
          state: this.state,
          fold: arrival.fold,
          rows: [
            ...this.stateRows(arrival, hop.arrival),
            ...(hop.held
              ? [{ label: "held", value: this.heldText(hop.held) }]
              : []),
            ...this.hopRateRows(hop),
            ...this.recordRows(hop),
            ...this.latencyRows(arrival, hop.comm),
          ],
          arrives: T.formatSummary(hop.arrival),
          on: Object.entries(hop.on)
            .filter(([, yes]) => yes)
            .map(([component]) => component),
          branches: arrival.branches.map((branch) => ({
            name: this.branchName(branch),
            value: T.formatSummary(branch.summary),
            via: Object.entries(arrival.via)
              .filter(([, key]) => key === branch.key)
              .map(([component]) => component),
          })),
        },
      };
    }

    describeEndPanel(group, end) {
      const [summary, ...notes] = this.describeEnd(group, end).split("\n");
      const eventId = end.edgeId ? end.tail : end.sinkId;
      const arrival = group.solution.arrivals.get(eventId);
      const event = this.graph.events.get(eventId);
      const panel = {
        name: summary,
        from: `${this.graph.ownerOf(eventId)?.path}:${event.name}`,
        topic: end.topic || undefined,
        latency: {
          state: this.state,
          rank: arrival?.rank,
          rows: [
            ...notes.map((note) => ({ label: "end", value: note })),
            ...(arrival ? this.latencyRows(arrival) : []),
          ],
          branches: [],
        },
      };
      if (end.edgeId) {
        const head = this.graph.events.get(end.head);
        panel.to = `${this.graph.ownerOf(end.head)?.path}:${head.name}`;
      } else if (end.kind === "queued") {
        panel.to = (end.readers || [])
          .map(
            (id) =>
              `${this.graph.ownerOf(id)?.path}:${this.graph.events.get(id)?.name}`,
          )
          .join(", ");
      }
      return panel;
    }

    // The rate the run observed on the ports a hop folds: the input the gate
    // took the message on, and the output it was published from.
    hopRateRows(hop) {
      if (this.state !== "measured") return [];
      const rows = [];
      const seen = new Set();
      hop.edges.forEach((edgeId) => {
        const edge = this.graph.edgeById.get(edgeId);
        if (!edge) return;
        [edge.from, edge.to].forEach((id) => {
          const event = this.graph.events.get(id);
          if (!event || seen.has(id) || event.kind === "process") return;
          seen.add(id);
          const observed = this.measuredRate(event);
          if (!observed) return;
          rows.push({
            label: `${event.kind} rate`,
            value: `${observed}${event.frequency ? ` (declared ${this.rateLabel(event.frequency)})` : ""}`,
            source: "measured",
          });
        });
      });
      return rows;
    }

    branchName(branch) {
      const from = this.graph.events.get(branch.fromId);
      const owner = this.graph.ownerOf(branch.fromId);
      return `${owner?.name || ""}:${from?.name || branch.fromId}`;
    }

    chainReport(upstream, downstream, eventIds) {
      const clockIds = new Set(
        []
          .concat(eventIds)
          .flatMap((id) => [...(this.graph.clocksOf.get(id) || [])]),
      );
      const entry = (id, hops) => {
        const item = this.graph.events.get(id);
        const instance = this.graph.ownerOf(id) || {};
        return {
          name: item.name,
          path: instance.path || instance.name || "",
          type: item.type || "—",
          rate: this.rateText(item),
          hops: hops.get(id) || 0,
        };
      };
      const list = (walk) =>
        walk.order.slice(0, CHAIN_LIST_LIMIT).map((id) => entry(id, walk.hops));
      return {
        clocks: [...clockIds].map((id) => {
          const clock = this.graph.events.get(id);
          return {
            name: clock.name,
            path: this.graph.ownerOf(id)?.path || "",
            rate: this.rateText(clock),
          };
        }),
        upstream: list(upstream),
        downstream: list(downstream),
        upstream_total: upstream.order.length,
        downstream_total: downstream.order.length,
        limit: CHAIN_LIST_LIMIT,
      };
    }

    focusElement(element) {
      if (!element) return;
      const target = element.getBoundingClientRect();
      const view = this.viewRect();
      this.transform.x +=
        view.x + view.width / 2 - (target.x + target.width / 2);
      this.transform.y +=
        view.y + view.height / 2 - (target.y + target.height / 2);
      this.updateTransform();
    }

    // ── Chain enumeration ───────────────────────────────────────────────────────

    // Every distinct chain of the active group, ranked by max.
    enumerate() {
      const group = this.activeGroup;
      if (!group) return;
      const { chains, total } = T.enumerateChains(
        group.solution,
        group.sinkId,
        { limit: ENUMERATE_LIMIT },
      );
      this.enumerated = chains;
      this.updateInfoPanel(
        {
          name: `chains of ${group.title}`,
          chains: {
            title: `Chains (${chains.length} of ${total})`,
            total,
            items: chains.map((chain, index) => ({
              label: `#${index + 1} ${STATES[this.state].timed ? T.formatSummary(chain.summary) : `${chain.events.size} events`}`,
              detail: `${[...chain.events].filter((id) => group.gateIds.has(id)).length} gates`,
              onSelect: () => this.showChain(index),
            })),
          },
        },
        "Chains",
      );
      this.showChain(0);
    }

    showChain(index) {
      const chain = this.enumerated?.[index];
      this.highlightEdges = chain ? new Set(chain.edges) : null;
      if (this.activeGroup) this.applyEmphasis(this.activeGroup);
      this.updateCounters();
    }

    clearChain() {
      this.highlightEdges = null;
      this.enumerated = null;
      if (this.activeGroup) this.applyEmphasis(this.activeGroup);
      this.updateCounters();
    }

    // ── Measurement ─────────────────────────────────────────────────────────────

    // A measurement file dropped on the canvas replaces the loaded one.
    async loadMeasurement(file) {
      if (!window.LatencySource) return;
      try {
        this.attachMeasurement(await window.LatencySource.fromFile(file), {
          fromFile: true,
        });
        this.pxPerMs = null;
        this.solveAndRender();
      } catch (error) {
        console.error("Failed to load measurement:", error);
        this._setStatus(`measurement rejected: ${error.message}`);
      }
    }

    // ── Toolbar ─────────────────────────────────────────────────────────────────

    setState(state) {
      if (this.state === state) return;
      if (state === "measured" && !this.measured) return;
      this.state = state;
      this.pxPerMs = null;
      this.solveAndRender();
    }

    setDriver(driver) {
      if (this.driver === driver) return;
      this.driver = driver;
      this.pxPerMs = null;
      this.groups.forEach((group) => this.buildView(group));
      this.render();
    }

    destroy() {
      this._toolbarObserver?.disconnect();
      this._toolbarObserver = null;
      super.destroy();
    }

    // Toolbar zoom, about the centre of the viewport.
    zoomTime(factor) {
      this.zoomTimeAt(factor, this.viewRect().width / 2);
    }

    // Back to the scale that fits the longest chain, at the top of the page.
    resetScale() {
      this.pxPerMs = null;
      this.render();
    }

    renderToolbar() {
      const bar = document.createElement("div");
      bar.className = "logic-toolbar seq-toolbar";

      const row = (...children) => {
        const div = document.createElement("div");
        div.className = "logic-toolbar-row";
        children.forEach((child) => div.appendChild(child));
        return div;
      };
      const label = (text) => {
        const span = document.createElement("span");
        span.className = "logic-toolbar-label";
        span.textContent = text;
        return span;
      };
      const button = (text, onClick, active = false, disabled = false) => {
        const btn = document.createElement("button");
        btn.className = "logic-btn";
        btn.textContent = text;
        btn.classList.toggle("active", active);
        btn.disabled = disabled;
        btn.onclick = onClick;
        return btn;
      };

      bar.appendChild(
        row(
          label("State"),
          ...Object.entries(STATES).map(([state, spec]) =>
            button(
              state === "measured" && !this.measured
                ? `measured (${this.measuring ? `${this.measuring}…` : "drop a latency file"})`
                : spec.button,
              () => this.setState(state),
              this.state === state,
              state === "measured" && !this.measured,
            ),
          ),
        ),
      );

      bar.appendChild(
        row(
          label("Axis"),
          ...DRIVERS.map(([driver, text]) =>
            button(
              text,
              () => this.setDriver(driver),
              this.driver === driver,
              !STATES[this.state].timed,
            ),
          ),
          button(
            "time +",
            () => this.zoomTime(2),
            false,
            !STATES[this.state].timed,
          ),
          button(
            "time −",
            () => this.zoomTime(0.5),
            false,
            !STATES[this.state].timed,
          ),
        ),
      );

      bar.appendChild(
        row(
          label("Chains"),
          this.buildTrivialToggle(),
          this.buildHopLimit(),
          button("enumerate chains", () => this.enumerate()),
          button(
            "three chains",
            () => this.clearChain(),
            false,
            !this.highlightEdges,
          ),
          button("fit", () => this.resetScale()),
        ),
      );

      this.zeroPicker = document.createElement("select");
      this.zeroPicker.className = "logic-select";
      this.zeroPicker.onchange = () => {
        if (this.activeGroup) {
          this.setZero(this.activeGroup, this.zeroPicker.value || null);
        }
      };
      this.zeroTimeline = label("");
      bar.appendChild(row(label("t₀"), this.zeroPicker, this.zeroTimeline));
      this.updateZeroPicker();

      bar.appendChild(this.buildCounters());
      bar.appendChild(this.buildLegend());
      this.mountControls(bar);
      this.installDropZone();
    }

    // The events the active group's time may count from: on a timeline, its
    // sources and the anchor's gate; the row is off without a timeline.
    updateZeroPicker() {
      const picker = this.zeroPicker;
      if (!picker) return;
      const group = this.activeGroup;
      picker.replaceChildren();
      const option = (value, text) => {
        const el = document.createElement("option");
        el.value = value;
        el.textContent = text;
        picker.appendChild(el);
      };
      if (!group?.placed) {
        option("", "earliest event (no timeline)");
        picker.disabled = true;
        this.zeroTimeline.textContent = "";
        return;
      }
      picker.disabled = false;
      option("", "earliest event");
      const name = (id) =>
        `${this.graph.ownerOf(id)?.path || ""}:${this.graph.events.get(id)?.name || id}`;
      const anchorGate = group.gates.find(
        (gate) =>
          this.graph.ownerOf(gate.id)?.path === group.timeline.anchor.node &&
          (
            window.LatencySource?.outputTopicsOf(this.graph, gate) || []
          ).includes(group.timeline.anchor.topic),
      );
      const ids = [
        ...(anchorGate ? [anchorGate.id] : []),
        ...[...group.sources].filter((id) => group.placed.has(id)),
      ];
      ids.forEach((id) =>
        option(id, `${id === anchorGate?.id ? "joint " : ""}${name(id)}`),
      );
      picker.value = this.zeroIds.get(group.key) || "";
      this.zeroTimeline.textContent =
        `timeline of ${group.timeline.anchor.node}:${group.timeline.anchor.topic}` +
        ` · ${group.timeline.runs} runs`;
    }

    buildTrivialToggle() {
      const trivial = this.groups.filter((group) => group.trivial).length;
      const wrap = document.createElement("label");
      wrap.className = "logic-toggle";
      const input = document.createElement("input");
      input.type = "checkbox";
      input.checked = this.showTrivial;
      input.disabled = trivial === 0;
      input.onchange = () => {
        this.showTrivial = input.checked;
        this.pxPerMs = null;
        if (this.activeGroup?.trivial && !this.showTrivial) {
          this.activeGroup = this.visibleGroups()[0] || this.activeGroup;
        }
        this.render();
      };
      wrap.appendChild(input);
      wrap.appendChild(
        document.createTextNode(` single-node chains (${trivial})`),
      );
      return wrap;
    }

    buildHopLimit() {
      const wrap = document.createElement("label");
      wrap.className = "logic-toggle";
      wrap.appendChild(document.createTextNode("hops ≤ "));
      const input = document.createElement("input");
      input.type = "number";
      input.min = "1";
      input.className = "seq-hop-limit";
      input.value = this.hopLimit ?? "";
      input.placeholder = "∞";
      input.onchange = () => {
        const value = Number(input.value);
        this.hopLimit = input.value === "" || !(value > 0) ? null : value;
        this.pxPerMs = null;
        this.solveAndRender();
      };
      wrap.appendChild(input);
      return wrap;
    }

    _setStatus(text) {
      const counters = this.controlsRoot().querySelector(".logic-counters");
      if (counters) counters.textContent = text;
    }

    countersText() {
      const groups = this.visibleGroups();
      const trivial = this.groups.filter(
        (group) => group.trivial && !this.showTrivial,
      ).length;
      const unmeasured =
        this.state === "measured"
          ? this.groups.filter(
              (group) =>
                !group.measured && (this.showTrivial || !group.trivial),
            ).length
          : 0;
      const hidden = [
        trivial && `${trivial} single-node`,
        unmeasured && `${unmeasured} unmeasured`,
      ].filter(Boolean);
      const nodes = new Set();
      let gates = 0;
      let hops = 0;
      let loops = 0;
      let unknown = 0;
      groups.forEach((group) => {
        group.gates.forEach((gate) => nodes.add(gate.ownerId));
        gates += group.gates.length;
        hops += group.hops.length;
        loops += group.solution.loopEdges.size;
        unknown += group.solution.unknownGates.length;
      });
      const parts = [
        `${groups.length} chain${groups.length === 1 ? "" : "s"}${hidden.length ? ` (${hidden.join(", ")} hidden)` : ""}`,
        `${nodes.size} nodes`,
        `${gates} gates`,
        `${hops} hops`,
        `${loops} loop edge${loops === 1 ? "" : "s"} cut`,
      ];
      if (unknown) parts.push(`${unknown} gates without a type (folded as or)`);
      if (this.activeGroup) parts.push(`active: ${this.activeGroup.title}`);
      if (this.highlightEdges) parts.push("showing one enumerated chain");
      if (this.measuring) parts.push(`system measurement: ${this.measuring}`);
      if (this.measured) {
        const units = this.measured.units || [];
        parts.push(
          `measurement: ${this.measured.label}${units.length > 1 ? ` (${units.join(", ")})` : ""}`,
        );
      }
      return parts.join(" · ");
    }

    buildCounters() {
      const div = document.createElement("div");
      div.className = "logic-counters";
      div.textContent = this.countersText();
      return div;
    }

    updateCounters() {
      this._setStatus(this.countersText());
    }

    buildLegend() {
      const details = document.createElement("details");
      details.className = "logic-legend";
      details.open = this.legendOpen;
      details.ontoggle = () => {
        this.legendOpen = details.open;
      };
      const summary = document.createElement("summary");
      summary.textContent = "Legend";
      details.appendChild(summary);

      LEGEND.forEach(([kind, text]) => {
        const rowEl = document.createElement("div");
        rowEl.className = "logic-legend-row";
        const svg = document.createElementNS(SVG_NS, "svg");
        svg.setAttribute("width", "26");
        svg.setAttribute("height", "14");
        svg.setAttribute("viewBox", "0 0 26 14");
        svg.appendChild(this.legendGlyph(kind));
        rowEl.appendChild(svg);
        const span = document.createElement("span");
        span.textContent = text;
        rowEl.appendChild(span);
        details.appendChild(rowEl);
      });
      LEGEND_NOTES.forEach((text) => {
        const note = document.createElement("div");
        note.className = "logic-legend-note";
        note.textContent = text;
        details.appendChild(note);
      });
      return details;
    }

    legendGlyph(kind) {
      const make = (tag) => document.createElementNS(SVG_NS, tag);
      if (kind === "block" || kind === "dead") {
        const rect = make("rect");
        rect.setAttribute("x", 2);
        rect.setAttribute("y", 3);
        rect.setAttribute("width", 22);
        rect.setAttribute("height", 8);
        rect.setAttribute("rx", 1.5);
        rect.classList.add("seq-bar", "seq-legend-bar");
        if (kind === "dead") rect.classList.add("seq-dead");
        return rect;
      }
      if (kind === "wait") {
        const rect = make("rect");
        rect.setAttribute("x", 3);
        rect.setAttribute("y", 5.5);
        rect.setAttribute("width", 20);
        rect.setAttribute("height", 3);
        rect.classList.add("seq-wait");
        return rect;
      }
      if (kind === "whisker") {
        const path = make("path");
        path.setAttribute("d", "M 3 7 L 23 7 M 3 4 L 3 10 M 23 4 L 23 10");
        path.classList.add("seq-whisker");
        return path;
      }
      if (kind === "loop") {
        const arc = make("path");
        arc.setAttribute("d", "M 22 4 C 26 13, 0 13, 4 4");
        arc.classList.add("seq-hop", "seq-loop");
        return arc;
      }
      if (kind === "end") {
        const stop = make("path");
        stop.setAttribute("d", "M 2 7 L 20 7 M 20 2 L 20 12");
        stop.classList.add("seq-end");
        return stop;
      }
      if (kind === "queued") {
        const stop = make("path");
        stop.setAttribute(
          "d",
          "M 2 7 L 14 7 M 14 2 h 9 v 10 h -9 Z M 17 2 v 10 M 20 2 v 10",
        );
        stop.classList.add("seq-end", "seq-end-queue");
        return stop;
      }
      if (kind === "stamp") {
        const mark = make("path");
        mark.setAttribute("d", "M 13 3 l 5 8 l -10 0 z");
        mark.classList.add("seq-stamp-mark", "seq-stamp-renewed");
        return mark;
      }
      if (kind === "held") {
        const wire = make("path");
        wire.setAttribute("d", "M 9 4 L 9 10 M 2 7 L 24 7");
        wire.classList.add("seq-hop");
        return wire;
      }
      if (kind === "read") {
        const mark = make("path");
        mark.setAttribute(
          "d",
          "M 4 2 h 9 v 5 h -9 Z M 7 2 v 5 M 10 2 v 5 M 13 7 L 24 7",
        );
        mark.classList.add("seq-read");
        return mark;
      }
      const line = make("path");
      line.setAttribute("d", "M 2 7 L 24 7");
      line.classList.add("seq-hop");
      if (kind === "late") line.classList.add("seq-hop-late");
      else if (kind === "branch") line.classList.add("seq-held");
      else if (kind === "sampled") line.classList.add("seq-hop-sampled");
      else line.classList.add(CHAIN_CLASS[kind]);
      return line;
    }

    // Drop a measurement file anywhere on the canvas.
    installDropZone() {
      const zone = this.container;
      zone.ondragover = (e) => {
        e.preventDefault();
        zone.classList.add("seq-dropping");
      };
      zone.ondragleave = () => zone.classList.remove("seq-dropping");
      zone.ondrop = (e) => {
        e.preventDefault();
        zone.classList.remove("seq-dropping");
        const file = e.dataTransfer?.files?.[0];
        if (file) this.loadMeasurement(file);
      };
    }
  }

  // 1 / 2 / 5 × 10^k at or above a raw step.
  function niceStep(raw) {
    if (!(raw > 0)) return 1;
    const power = Math.pow(10, Math.floor(Math.log10(raw)));
    const unit = raw / power;
    const nice = unit <= 1 ? 1 : unit <= 2 ? 2 : unit <= 5 ? 5 : 10;
    return nice * power;
  }

  SD.diagrams.register("sequence_diagram", SequenceDiagramModule);
})();
