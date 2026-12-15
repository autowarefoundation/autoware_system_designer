// Readers of the system structure tree.
(function () {
  const SD = window.SD;
  const indexes = new WeakMap();

  // Every port under `root` by its unique id.
  function portsById(root) {
    if (!root) return new Map();
    if (!indexes.has(root)) {
      const ports = new Map();
      const walk = (instance) => {
        [...(instance.in_ports || []), ...(instance.out_ports || [])].forEach(
          (port) => {
            const id = String(port.unique_id);
            if (!ports.has(id)) ports.set(id, port);
          },
        );
        (instance.children || []).forEach(walk);
      };
      walk(root);
      indexes.set(root, ports);
    }
    return indexes.get(root);
  }

  // `link` with the topic and message type of its source port; a link that
  // names its own keeps them. A link from a server is a service: its client
  // calls the server.
  function linkView(link, ports) {
    const source = ports.get(String(link.from_port_id));
    return {
      topic: source?.topic || "",
      message_type: source?.message_type || "",
      ...(source?.role === "server" ? { service: true } : {}),
      ...link,
    };
  }

  SD.structure = { portsById, linkView };
})();
