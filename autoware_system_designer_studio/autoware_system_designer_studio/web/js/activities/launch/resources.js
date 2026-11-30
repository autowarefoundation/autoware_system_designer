// Launch: CPU, memory and GPU use of the launched members of a mode, filtered
// over a window. The runtimes read it only while followed: the feed follows
// every connected session of the mode while some view wants it, and releases
// them once none does. Per member the window gives the mean CPU in cores, the
// mean and peak RSS, the latest PSS and, where the GPU reports processes, the
// mean GPU memory and utilization; per unit the same for the host and its GPU
// devices. Readings of an earlier launch of a unit are dropped once it is
// launched again. Beside the window the feed holds a trace per unit: every
// reading reduced to the capacity, the host's use and the use per top
// namespace of each resource, kept for TRACE_MS across pauses of the feed.
// Page event: "launch.resources" after every reading.
(function () {
  const SD = window.SD;
  const launch = (SD.activities.launch ||= {});

  const WINDOWS = [5, 10, 30, 60];
  const DEFAULT_WINDOW = 10;
  const WINDOW_KEY = "launch.resources.window";
  // Readings kept per unit, past the longest window.
  const HISTORY_MS = (WINDOWS[WINDOWS.length - 1] + 5) * 1000;
  // Level thresholds of the icons: CPU in cores, memory and GPU memory as a
  // share of the device's.
  const LEVELS = {
    cpu: [0.25, 0.5, 1],
    mem: [0.02, 0.05, 0.1],
    gpu: [0.02, 0.05, 0.1],
  };

  // Span of the trace kept per unit.
  const TRACE_MS = 3600 * 1000;
  const TRACE_RESOURCES = ["cpu", "mem", "gpu", "gpu_util"];
  // Group of a member without a path segment.
  const ROOT_NAMESPACE = "/";

  function storedWindow() {
    const value = Number(SD.storage.get(WINDOW_KEY));
    return WINDOWS.includes(value) ? value : DEFAULT_WINDOW;
  }

  // Readings of one unit within `windowS` seconds of its latest, oldest first.
  function within(readings, windowS) {
    if (!readings.length) return [];
    const last = readings[readings.length - 1].time_ns;
    const from = last - windowS * 1e9;
    return readings.filter((reading) => reading.time_ns > from);
  }

  // Mean of `values` weighted by `weights`; null without any.
  function weightedMean(values, weights) {
    let sum = 0;
    let total = 0;
    values.forEach((value, i) => {
      if (value === undefined || value === null) return;
      sum += value * weights[i];
      total += weights[i];
    });
    return total > 0 ? sum / total : null;
  }

  // Use of the member at `path` over `readings`: null when none holds it.
  function memberUsage(readings, path) {
    const held = readings.filter((reading) => reading.members?.[path]);
    if (!held.length) return null;
    const entries = held.map((reading) => reading.members[path]);
    const spans = held.map((reading) => reading.interval_s || 0);
    const ones = held.map(() => 1);
    const latest = entries[entries.length - 1];
    const pss = entries
      .map((entry) => entry.pss_kb)
      .filter((value) => value !== undefined);
    return {
      procs: latest.procs,
      threads: latest.threads,
      cpu: weightedMean(
        entries.map((entry) => entry.cpu),
        spans,
      ),
      rss_kb: weightedMean(
        entries.map((entry) => entry.rss_kb),
        ones,
      ),
      rss_peak_kb: Math.max(...entries.map((entry) => entry.rss_kb || 0)),
      pss_kb: pss.length ? pss[pss.length - 1] : null,
      gpu_mem_kb: weightedMean(
        entries.map((entry) => entry.gpu_mem_kb),
        ones,
      ),
      gpu_util: weightedMean(
        entries.map((entry) => entry.gpu_util),
        ones,
      ),
      span_s: (held[held.length - 1].time_ns - held[0].time_ns) / 1e9,
    };
  }

  // Host and GPU use of one unit over `readings`: null without any.
  function hostUsage(readings) {
    if (!readings.length) return null;
    const latest = readings[readings.length - 1];
    const spans = readings.map((reading) => reading.interval_s || 0);
    const ones = readings.map(() => 1);
    const devices = (latest.gpu?.devices || []).map((device) => ({
      ...device,
      util: weightedMean(
        readings.map(
          (reading) =>
            (reading.gpu?.devices || []).find((d) => d.index === device.index)
              ?.util,
        ),
        ones,
      ),
    }));
    return {
      cpus: latest.host?.cpus || 1,
      cpu: weightedMean(
        readings.map((reading) => reading.host?.cpu),
        spans,
      ),
      mem_total_kb: latest.host?.mem_total_kb || 0,
      mem_used_kb: weightedMean(
        readings.map((reading) => reading.host?.mem_used_kb),
        ones,
      ),
      gpu: {
        source: latest.gpu?.source || null,
        per_process: !!latest.gpu?.per_process,
        note: latest.gpu?.note || "",
        devices,
      },
    };
  }

  // First segment of a member path, the component the diagrams colour it by.
  function topNamespace(path) {
    return String(path).split("/").find(Boolean) || ROOT_NAMESPACE;
  }

  // One reading as, per resource, the capacity `total`, the host's use
  // `used` and the members' use per top namespace `groups`: CPU in cores,
  // memory in KB (PSS where read, RSS otherwise), GPU memory in KB over all
  // devices, GPU use in percent as the mean of the devices, without groups.
  // A resource the reading does not hold is null.
  function traceSample(reading) {
    const groups = { cpu: {}, mem: {}, gpu: {} };
    Object.entries(reading.members || {}).forEach(([path, entry]) => {
      const namespace = topNamespace(path);
      const add = (resource, value) => {
        if (value > 0)
          groups[resource][namespace] =
            (groups[resource][namespace] || 0) + value;
      };
      add("cpu", entry.cpu);
      add("mem", entry.pss_kb ?? entry.rss_kb);
      add("gpu", entry.gpu_mem_kb);
    });
    const host = reading.host || {};
    const devices = reading.gpu?.devices || [];
    const sum = (key) =>
      devices.reduce((total, device) => total + (device[key] || 0), 0);
    const gpuTotal = sum("mem_total_kb");
    const known = (value) => value !== undefined && value !== null;
    const utils = devices.map((device) => device.util).filter(known);
    return {
      time_ns: reading.time_ns,
      cpu: known(host.cpu)
        ? { total: host.cpus || 1, used: host.cpu, groups: groups.cpu }
        : null,
      mem: host.mem_total_kb
        ? {
            total: host.mem_total_kb,
            used: host.mem_used_kb || 0,
            groups: groups.mem,
          }
        : null,
      gpu: gpuTotal
        ? {
            total: gpuTotal,
            used: sum("mem_used_kb"),
            groups: groups.gpu,
            attributed: !!reading.gpu?.per_process,
          }
        : null,
      gpu_util: utils.length
        ? {
            total: 100,
            used: utils.reduce((a, b) => a + b, 0) / utils.length,
            groups: {},
            attributed: false,
          }
        : null,
    };
  }

  // Mean split of one resource over the samples of a period: the capacity
  // `total`, the use per namespace `groups`, the host's use beyond the
  // members' `other` and the rest `available`. `attributed` is false where
  // the members' share of the use is unknown.
  function traceSplit(entries) {
    if (!entries.length) return null;
    const count = entries.length;
    const latest = entries[count - 1];
    const groups = {};
    let used = 0;
    entries.forEach((entry) => {
      used += entry.used / count;
      Object.entries(entry.groups).forEach(([namespace, value]) => {
        groups[namespace] = (groups[namespace] || 0) + value / count;
      });
    });
    const members = Object.values(groups).reduce((a, b) => a + b, 0);
    return {
      total: latest.total,
      groups,
      other: Math.max(used - members, 0),
      available: Math.max(latest.total - Math.max(used, members), 0),
      attributed: latest.attributed !== false,
    };
  }

  // `samples` gathered in periods of `periodS` seconds on the wall clock,
  // oldest first; a period without samples is left out.
  function tracePeriods(samples, periodS) {
    const buckets = new Map();
    samples.forEach((sample) => {
      const key = Math.floor(sample.time_ns / (periodS * 1e9));
      if (!buckets.has(key)) buckets.set(key, []);
      buckets.get(key).push(sample);
    });
    return [...buckets].map(([key, held]) => {
      const period = {
        key,
        start_ms: key * periodS * 1000,
        samples: held.length,
      };
      TRACE_RESOURCES.forEach((resource) => {
        period[resource] = traceSplit(
          held.map((sample) => sample[resource]).filter(Boolean),
        );
      });
      return period;
    });
  }

  function levelOf(value, steps) {
    if (!(value > 0)) return 0;
    let level = 0;
    steps.forEach((step) => {
      if (value >= step) level += 1;
    });
    return level;
  }

  // Icon levels 0..3 of a member's use on a unit with `host` use.
  function levels(usage, host) {
    if (!usage) return { cpu: 0, mem: 0, gpu: 0 };
    const memTotal = host?.mem_total_kb || 0;
    const gpuTotal = (host?.gpu?.devices || []).reduce(
      (sum, device) => sum + (device.mem_total_kb || 0),
      0,
    );
    return {
      cpu: levelOf(usage.cpu, LEVELS.cpu),
      mem: memTotal ? levelOf(usage.rss_kb / memTotal, LEVELS.mem) : 0,
      gpu: gpuTotal ? levelOf(usage.gpu_mem_kb / gpuTotal, LEVELS.gpu) : 0,
    };
  }

  function bytesLabel(kb) {
    if (kb === null || kb === undefined) return "–";
    if (kb >= 1048576) return `${(kb / 1048576).toFixed(1)} GB`;
    if (kb >= 1024) return `${(kb / 1024).toFixed(kb >= 102400 ? 0 : 1)} MB`;
    return `${Math.round(kb)} KB`;
  }

  function cpuLabel(cores) {
    if (cores === null || cores === undefined) return "–";
    return `${Math.round(cores * 100)} %`;
  }

  // Lines describing a member's use, for tooltips.
  function usageLines(usage) {
    if (!usage) return [];
    const lines = [
      `CPU ${cpuLabel(usage.cpu)} of a core`,
      `memory ${bytesLabel(usage.rss_kb)} RSS (peak ${bytesLabel(usage.rss_peak_kb)})` +
        (usage.pss_kb !== null ? ` · ${bytesLabel(usage.pss_kb)} PSS` : ""),
    ];
    if (usage.gpu_mem_kb !== null || usage.gpu_util !== null)
      lines.push(
        `GPU ${bytesLabel(usage.gpu_mem_kb)}` +
          (usage.gpu_util !== null ? ` · ${Math.round(usage.gpu_util)} %` : ""),
      );
    lines.push(
      `${usage.procs} process${usage.procs === 1 ? "" : "es"} · ${usage.threads} threads · over ${Math.round(usage.span_s)} s`,
    );
    return lines;
  }

  // "CPU 3.2/20 · RAM 12.1/31.0 GB · GPU 18 %": a unit's totals.
  function hostLabel(host) {
    if (!host) return "";
    const parts = [];
    if (host.cpu !== null)
      parts.push(`CPU ${host.cpu.toFixed(1)}/${host.cpus}`);
    if (host.mem_total_kb)
      parts.push(
        `RAM ${(host.mem_used_kb / 1048576).toFixed(1)}/${(host.mem_total_kb / 1048576).toFixed(1)} GB`,
      );
    host.gpu.devices.forEach((device) => {
      if (device.util !== null && device.util !== undefined)
        parts.push(
          `GPU${host.gpu.devices.length > 1 ? device.index : ""} ${Math.round(device.util)} %`,
        );
    });
    return parts.join(" · ");
  }

  function resourceFeed(config, store) {
    const daemon = SD.daemon;
    const ofMode = launch.scope(config.systemId, () => store.get("mode"));
    // Views wanting the feed.
    const wanters = new Set();
    // Units followed, and per unit the latest follow or unfollow request; the
    // next one leaves once it is answered, so the daemon sees them in order.
    const followed = new Set();
    const requests = new Map();
    // Unit -> { job, readings }.
    const units = new Map();
    // Unit -> { job, samples }: the trace, kept while the unit is not followed.
    const traces = new Map();
    let windowS = storedWindow();
    let syncQueued = false;

    function rpc(unit, method) {
      const request = (requests.get(unit) || Promise.resolve()).then(() =>
        daemon.rpc(method, { compute_unit: unit, client: daemon.clientId }),
      );
      requests.set(
        unit,
        request.catch(() => {}),
      );
      return request;
    }

    function sync() {
      const wanted = new Set();
      if (wanters.size && daemon?.offers("resources.follow"))
        ofMode.sessions.forEach((session, unit) => {
          if (
            session.state !== "exited" &&
            session.connected &&
            session.control?.resources
          )
            wanted.add(unit);
        });
      wanted.forEach((unit) => {
        if (followed.has(unit)) return;
        followed.add(unit);
        rpc(unit, "resources.follow").catch((error) => {
          followed.delete(unit);
          console.warn("resources:", error);
        });
      });
      followed.forEach((unit) => {
        if (wanted.has(unit)) return;
        followed.delete(unit);
        units.delete(unit);
        rpc(unit, "resources.unfollow").catch(() => {});
      });
    }

    function accept(event) {
      const unit = event.compute_unit;
      if (!followed.has(unit)) return;
      const job = ofMode.sessions.get(unit)?.job;
      let held = units.get(unit);
      if (!held || held.job !== job) {
        held = { job, readings: [] };
        units.set(unit, held);
      }
      held.readings.push(event);
      const from = event.time_ns - HISTORY_MS * 1e6;
      while (held.readings.length && held.readings[0].time_ns < from)
        held.readings.shift();
      let trace = traces.get(unit);
      if (!trace || trace.job !== job) {
        trace = { job, samples: [] };
        traces.set(unit, trace);
      }
      trace.samples.push(traceSample(event));
      const traceFrom = event.time_ns - TRACE_MS * 1e6;
      while (trace.samples[0].time_ns < traceFrom) trace.samples.shift();
      SD.emit("launch.resources");
    }

    SD.on("daemon.resources", (event) => {
      if (event.system !== config.systemId || event.mode !== store.get("mode"))
        return;
      accept(event);
    });
    SD.on("launch.sessions", sync);
    // The daemon drops every follow with the last event stream; a reconnected page follows anew.
    SD.on("daemon.connection", ({ connected }) => {
      if (!connected) return;
      followed.clear();
      sync();
    });
    store.onChange("mode", () => {
      followed.forEach((unit) =>
        rpc(unit, "resources.unfollow").catch(() => {}),
      );
      followed.clear();
      units.clear();
      traces.clear();
      sync();
      SD.emit("launch.resources");
    });

    // The windowed readings of `unit`.
    const windowed = (unit) => within(units.get(unit)?.readings || [], windowS);

    return {
      WINDOWS,
      // Starts or ends the want of view `id`; the feed runs while any view
      // wants it. One view handing over to another within a task keeps it.
      want(id, on) {
        if (on) wanters.add(id);
        else wanters.delete(id);
        if (syncQueued) return;
        syncQueued = true;
        queueMicrotask(() => {
          syncQueued = false;
          sync();
        });
      },
      get window() {
        return windowS;
      },
      setWindow(seconds) {
        if (!WINDOWS.includes(seconds)) return;
        windowS = seconds;
        SD.storage.set(WINDOW_KEY, String(seconds));
        SD.emit("launch.resources");
      },
      // Units with readings.
      units() {
        return [...units.keys()];
      },
      // Use of the member at `path` over the window, with its unit; null when no unit reads it.
      usage(path) {
        for (const unit of units.keys()) {
          const usage = memberUsage(windowed(unit), path);
          if (usage) return { ...usage, unit };
        }
        return null;
      },
      // Host and GPU use of `unit` over the window; null without readings.
      host(unit) {
        return hostUsage(windowed(unit));
      },
      // Units with a trace.
      traceUnits() {
        return [...traces.keys()];
      },
      // The trace of `unit` in periods of the window's length, oldest first.
      trace(unit) {
        return tracePeriods(traces.get(unit)?.samples || [], windowS);
      },
    };
  }

  let shared = null;
  launch.resourceFeed = (config, store) => {
    shared ||= resourceFeed(config, store);
    return shared;
  };
  launch.resourceUsage = {
    within,
    memberUsage,
    hostUsage,
    levels,
    usageLines,
    hostLabel,
    topNamespace,
    traceSample,
    tracePeriods,
    ROOT_NAMESPACE,
    bytesLabel,
    cpuLabel,
  };
})();
