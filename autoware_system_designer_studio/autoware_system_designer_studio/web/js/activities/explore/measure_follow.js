// Explore: the measurement of the shown mode as it is made. The state of a
// window of the mode not yet recorded (waiting, recording, closed or
// analyzing) reaches the diagram shown, which names it where it has no
// measured data to draw; a new record of the mode reloads the diagram's
// measurement.
(function () {
  const SD = window.SD;
  const explore = (SD.activities.explore ||= {});

  // Window states whose record has not landed, by their label.
  function pendingLabel(measure) {
    switch (measure?.state) {
      case "armed":
        return measure.auto_open ? "waiting for a stable system" : null;
      case "running":
        return "recording";
      case "closed":
        return "window closed";
      case "analyzing":
        return "analyzing";
      default:
        return null;
    }
  }

  function measureFollow(config, store, host) {
    // The label of the first window of the shown mode not yet recorded.
    function pending() {
      const sessions = SD.activities.launch?.sessions;
      if (!sessions) return null;
      for (const session of sessions.values()) {
        if (session.system !== config.systemId) continue;
        if (session.mode !== store.get("mode")) continue;
        const label = pendingLabel(session.control?.measure);
        if (label) return label;
      }
      return null;
    }

    const update = () => host.setMeasuring(pending());

    // A new record of the shown mode replaces the loaded measurement; a mode
    // that had none now has latency for the diagrams loaded later.
    function onRecord(change) {
      if (change.system !== config.systemId) return;
      if (!config.latencyModes.includes(change.mode))
        config.latencyModes.push(change.mode);
      if (change.mode !== store.get("mode")) return;
      host.reloadMeasurement();
    }

    SD.on("launch.sessions", update);
    SD.on("daemon.records.changed", onRecord);
    store.onChange("mode", update);
    update();
  }

  explore.measureFollow = measureFollow;
  explore.pendingLabel = pendingLabel;
})();
