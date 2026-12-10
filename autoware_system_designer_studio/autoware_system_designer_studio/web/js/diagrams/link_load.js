// Link load: the bit rates a system measurement gives the outputs of a mode,
// and the one scale every diagram draws a bit rate with. The load feed is a
// Map of output key (`<node path>|<topic>`, the keys of the measurement
// record) to bit/s; a diagram takes it beside the system structure, which
// stays as exported. Line width stands for the bit rate alone, on a log
// scale; an unknown rate has no width of its own.
(function () {
  const SD = window.SD;
  const NS = "http://www.w3.org/2000/svg";

  // Bit rates at the ends of the width scale, and the levels between them.
  const FLOOR = 1e4;
  const LEVELS = 5;
  // Bit rates the legend draws, one per level above the floor.
  const LEGEND_RATES = [1e5, 1e6, 1e7, 1e8, 1e9];

  const rate = (value) =>
    typeof value === "number" && value >= 0 ? value : null;

  const outputKey = (node, topic) => `${node}|${topic}`;

  // Short label of a bit rate in bits/s: "10G", "500k"; empty without one.
  function formatBitrate(bitrate) {
    if (typeof bitrate !== "number" || !(bitrate > 0)) return "";
    const steps = [
      [1e9, "G"],
      [1e6, "M"],
      [1e3, "k"],
    ];
    for (const [scale, unit] of steps) {
      if (bitrate >= scale)
        return `${Number((bitrate / scale).toFixed(2))}${unit}`;
    }
    return String(bitrate);
  }

  // Bit rate of each output (node and topic) by a system measurement: the
  // load it put out over the window, its mean size at its rate for a record
  // without loads.
  function outputBitrates(measurement) {
    const bitrates = new Map();
    measurement.sizes.forEach((size, key) => {
      const hz = rate(measurement.outputRates.get(key));
      const sized = hz === null ? null : rate(size.mean_bytes * hz);
      const bytes = rate(size.bps) ?? sized;
      if (bytes !== null) bitrates.set(key, Math.round(bytes * 8));
    });
    return bitrates;
  }

  // Peak bit rate of each output whose record holds one: its highest load
  // over one reading span of the window.
  function outputPeaks(measurement) {
    const peaks = new Map();
    measurement.sizes.forEach((size, key) => {
      const bytes = rate(size.peak_bps);
      if (bytes !== null) peaks.set(key, Math.round(bytes * 8));
    });
    return peaks;
  }

  // Bit rate of each topic: the sum of its measured outputs.
  function topicBitrates(bitrates) {
    const topics = new Map();
    bitrates.forEach((bits, key) => {
      const topic = key.slice(key.indexOf("|") + 1);
      topics.set(topic, (topics.get(topic) || 0) + bits);
    });
    return topics;
  }

  // Level of a bit rate on the width scale, 0 at the floor and below; null for an unknown rate.
  function level(bitrate) {
    if (rate(bitrate) === null) return null;
    if (bitrate <= FLOOR) return 0;
    return Math.min(LEVELS, Math.log10(bitrate / FLOOR));
  }

  // Stroke width of a bit rate: `base` at the floor, `step` more per decade; `base` for an unknown rate.
  function width(bitrate, base, step) {
    return base + (level(bitrate) || 0) * step;
  }

  // Legend of the width scale: one sample line per decade with its bit rate.
  function legend(base, step) {
    const rowH = 14;
    const lineW = 34;
    const root = document.createElementNS(NS, "svg");
    root.setAttribute("class", "load-legend");
    root.setAttribute("width", 150);
    root.setAttribute("height", LEGEND_RATES.length * rowH);
    LEGEND_RATES.forEach((bitrate, index) => {
      const y = index * rowH + rowH / 2;
      const line = document.createElementNS(NS, "line");
      line.setAttribute("x1", 2);
      line.setAttribute("x2", lineW);
      line.setAttribute("y1", y);
      line.setAttribute("y2", y);
      line.setAttribute("stroke-width", width(bitrate, base, step));
      line.setAttribute("class", "load-legend-line");
      const label = document.createElementNS(NS, "text");
      label.setAttribute("x", lineW + 8);
      label.setAttribute("y", y + 3.5);
      label.setAttribute("class", "load-legend-text");
      label.textContent = `${formatBitrate(bitrate)}bit/s`;
      root.append(line, label);
    });
    return root;
  }

  SD.linkLoad = {
    FLOOR,
    LEVELS,
    outputKey,
    formatBitrate,
    outputBitrates,
    outputPeaks,
    topicBitrates,
    level,
    width,
    legend,
  };
})();
