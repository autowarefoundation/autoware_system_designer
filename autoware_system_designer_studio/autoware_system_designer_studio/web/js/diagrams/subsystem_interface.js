// Subsystem interface: the launch-file interface of a subsystem as one sheet. The
// command launching it, its launch arguments with their defaults, the
// interface ports (subscribers, publishers, clients, servers) with the topic
// or service name and the launch argument each is reached by, the launch
// files included ahead of the instance, and the instance. A port row reports the boundary port of the mode's structure
// as the selected element. A system shows the sheet of one of the components
// it declares as subsystems: the component stands for the structure, its
// boundary ports for the interface.
(function () {
  const SD = window.SD;

  function el(tag, className, text) {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text !== undefined && text !== null) item.textContent = text;
    return item;
  }

  // Monospace text that may wrap after each slash.
  function code(text) {
    const item = el("code");
    String(text ?? "")
      .split(/(?<=\/)/)
      .forEach((part, index) => {
        if (index) item.appendChild(document.createElement("wbr"));
        item.appendChild(document.createTextNode(part));
      });
    return item;
  }

  // Table of `columns` ({ title, cell(row) -> node | string }) over `rows`.
  function table(columns, rows, onSelect) {
    const tableEl = el("table", "subsystem-table");
    const head = tableEl.createTHead().insertRow();
    columns.forEach((column) => head.appendChild(el("th", "", column.title)));
    const body = tableEl.createTBody();
    rows.forEach((row) => {
      const tr = body.insertRow();
      columns.forEach((column) => {
        const content = column.cell(row);
        const td = tr.insertCell();
        if (content instanceof Node) td.appendChild(content);
        else td.textContent = content ?? "";
      });
      if (!onSelect) return;
      tr.classList.add("selectable");
      tr.addEventListener("click", () => {
        tableEl
          .closest(".subsystem-sheet")
          .querySelectorAll("tr.selected")
          .forEach((other) => other.classList.remove("selected"));
        tr.classList.add("selected");
        onSelect(row);
      });
    });
    return tableEl;
  }

  function section(title, count, content, className = "") {
    const box = el("section", `subsystem-section ${className}`.trim());
    const heading = el("h3", "subsystem-section-title", title);
    if (count !== null)
      heading.appendChild(el("span", "subsystem-count", count));
    box.append(heading, content);
    return box;
  }

  const empty = (text) => el("p", "subsystem-empty", text);

  // Nodes within an instance of the structure.
  function countNodes(instance) {
    if (instance.entity_type === "node") return 1;
    return (instance.children || []).reduce((n, c) => n + countNodes(c), 0);
  }

  // Declared interface ports of one direction (`input` or `output`), each
  // with the structure's boundary port of its name and the paths of the
  // instance ports linked to it.
  function portRows(prefix, declared, boundary, root) {
    const byName = new Map(boundary.map((port) => [port.name, port]));
    const ports = SD.structure.portsById(root);
    const peers = new Map();
    (root.links || []).forEach((link) => {
      const [own, other] =
        prefix === "input"
          ? [link.from_port_id, link.to_port_id]
          : [link.to_port_id, link.from_port_id];
      const peer = ports.get(String(other))?.port_path;
      if (!own || !peer) return;
      const id = String(own);
      if (!peers.has(id)) peers.set(id, []);
      peers.get(id).push(peer);
    });
    return declared.map((port) => {
      const data = byName.get(port.name) || null;
      return {
        ...port,
        data,
        msgType: data?.message_type || "",
        peers: data ? peers.get(String(data.unique_id)) || [] : [],
      };
    });
  }

  // Record of the component named `name` among the component subsystems of a
  // mode; the first one when none carries the name.
  function componentRecord(records, name) {
    return records.find((record) => record.name === name) || records[0] || null;
  }

  class SubsystemInterfaceModule extends DiagramBase {
    constructor(container, options = {}) {
      super(container, options);
      this.ready = this.init();
    }

    async init() {
      try {
        this.render(await this.loadModeData(this.options.mode));
      } catch (error) {
        console.error("Error loading subsystem interface:", error);
        this.showError(`Error loading subsystem interface: ${error.message}`);
      }
    }

    render(root) {
      const components = this.options.componentSubsystems;
      if (components) return this.renderComponent(root, components);
      const subsystem = this.options.subsystem || {};
      const sheet = el("div", "subsystem-sheet");
      const header = this.header(subsystem, this.options.deployment);
      if (root.launching_side_error)
        header.appendChild(
          el(
            "div",
            "subsystem-launch-file subsystem-required",
            `Shown without its launching side: ${root.launching_side_error}`,
          ),
        );
      sheet.append(
        header,
        section(
          "Arguments",
          (subsystem.arguments || []).length,
          this.argumentTable(subsystem.arguments || []),
        ),
      );
      sheet.append(
        this.portSection(
          "Subscribers",
          "input",
          subsystem.subscribers || [],
          root.in_ports || [],
          root,
        ),
        this.portSection(
          "Publishers",
          "output",
          subsystem.publishers || [],
          root.out_ports || [],
          root,
        ),
      );
      // Service sections appear when the subsystem declares such ports.
      if ((subsystem.clients || []).length)
        sheet.appendChild(
          this.portSection(
            "Clients",
            "input",
            subsystem.clients,
            root.in_ports || [],
            root,
            "Service",
          ),
        );
      if ((subsystem.servers || []).length)
        sheet.appendChild(
          this.portSection(
            "Servers",
            "output",
            subsystem.servers,
            root.out_ports || [],
            root,
            "Service",
          ),
        );
      // The launching side added to the structure is no instance.
      const instances = (root.children || []).filter(
        (child) => !SD.NamespaceTree.launchingSide(child),
      );
      sheet.append(
        section(
          "System launches",
          (subsystem.system_launches || []).length,
          this.systemLaunchTable(subsystem.system_launches || []),
        ),
        section("Instance", instances.length, this.instanceTable(instances)),
      );
      this.container.replaceChildren(sheet);
    }

    // Sheet of the selected component of a system, one of `records`.
    renderComponent(root, records) {
      const record = componentRecord(records, this.options.component);
      const sheet = el("div", "subsystem-sheet");
      if (!record) {
        sheet.appendChild(empty("No component of this mode is a subsystem."));
        this.container.replaceChildren(sheet);
        return;
      }
      const component =
        (root.children || []).find((child) => child.name === record.name) || {};
      const header = this.header(record, record.name);
      if (record.compute_unit)
        header.appendChild(
          el(
            "div",
            "subsystem-launch-file",
            `Compute unit: ${record.compute_unit}`,
          ),
        );
      sheet.append(
        header,
        section(
          "Arguments",
          record.arguments.length,
          this.argumentTable(record.arguments),
        ),
        this.portSection(
          "Subscribers",
          "input",
          record.subscribers,
          component.in_ports || [],
          component,
        ),
        this.portSection(
          "Publishers",
          "output",
          record.publishers,
          component.out_ports || [],
          component,
        ),
      );
      if (record.clients.length)
        sheet.appendChild(
          this.portSection(
            "Clients",
            "input",
            record.clients,
            component.in_ports || [],
            component,
            "Service",
          ),
        );
      if (record.servers.length)
        sheet.appendChild(
          this.portSection(
            "Servers",
            "output",
            record.servers,
            component.out_ports || [],
            component,
            "Service",
          ),
        );
      const instances = component.name ? [component] : [];
      sheet.appendChild(
        section("Instance", instances.length, this.instanceTable(instances)),
      );
      this.container.replaceChildren(sheet);
    }

    header(subsystem, name) {
      const box = el("header", "subsystem-header");
      const title = el("div", "subsystem-title");
      title.append(
        el("span", "kind-tag", "subsystem"),
        el("span", "subsystem-name", name),
      );
      box.appendChild(title);
      if (subsystem.launch_command) {
        const command = el("div", "subsystem-command");
        command.append(
          code(subsystem.launch_command),
          SD.widgets.copyButton(subsystem.launch_command),
        );
        box.appendChild(command);
      }
      if (subsystem.launch_file) {
        const file = el(
          "div",
          "subsystem-launch-file",
          "Generated launch file: ",
        );
        if (subsystem.launch_file_path) {
          const link = SD.editor.sourceLink(subsystem.launch_file_path, 1);
          link.textContent = subsystem.launch_file;
          file.appendChild(link);
        } else file.append(subsystem.launch_file);
        box.appendChild(file);
      }
      if (subsystem.subsystem_file) {
        const file = el("div", "subsystem-launch-file", "Subsystem file: ");
        const link = SD.editor.sourceLink(subsystem.subsystem_file_path, 1);
        link.textContent = subsystem.subsystem_file;
        file.appendChild(link);
        box.appendChild(file);
      }
      return box;
    }

    argumentTable(args) {
      if (!args.length) return empty("No launch arguments.");
      return table(
        [
          { title: "Argument", cell: (a) => code(a.name) },
          {
            title: "Default",
            cell: (a) =>
              a.default === null || a.default === undefined
                ? el("span", "subsystem-required", "required")
                : code(a.default),
          },
          { title: "Description", cell: (a) => a.description },
        ],
        args,
      );
    }

    // Interface ports of one kind; `prefix` names the launch argument that
    // rebinds the topic or service name.
    portSection(title, prefix, declared, boundary, root, nameTitle = "Topic") {
      const rows = portRows(prefix, declared, boundary, root);
      const content = rows.length
        ? table(
            [
              { title: "Argument", cell: (r) => code(`${prefix}/${r.name}`) },
              { title: nameTitle, cell: (r) => code(r.topic) },
              { title: "Type", cell: (r) => code(r.msgType) },
              {
                title: "Instance port",
                cell: (r) => {
                  const list = el("div", "subsystem-peers");
                  r.peers.forEach((path) => list.appendChild(code(path)));
                  return list;
                },
              },
            ],
            rows,
            (row) => {
              if (row.data) this.updateInfoPanel(row.data, "Port");
            },
          )
        : empty(`No ${title.toLowerCase()}.`);
      return section(title, rows.length, content, `subsystem-${prefix}`);
    }

    systemLaunchTable(launches) {
      if (!launches.length) return empty("No system launches.");
      return table(
        [
          { title: "Package", cell: (l) => code(l.package) },
          { title: "File", cell: (l) => code(l.file) },
          { title: "Scoped", cell: (l) => (l.scoped ? "yes" : "no") },
          {
            title: "Arguments",
            cell: (l) => {
              const list = el("div", "subsystem-peers");
              (l.arguments || []).forEach((a) =>
                list.appendChild(code(`${a.name}:=${a.value}`)),
              );
              return list;
            },
          },
        ],
        launches,
      );
    }

    instanceTable(instances) {
      if (!instances.length) return empty("No instance.");
      return table(
        [
          { title: "Instance", cell: (c) => c.name },
          { title: "Path", cell: (c) => code(c.path || "") },
          { title: "Kind", cell: (c) => c.entity_type || "" },
          { title: "Nodes", cell: (c) => String(countNodes(c)) },
          {
            title: "Design",
            cell: (c) =>
              c.source_file ? SD.editor.sourceLink(c.source_file, 1) : "",
          },
        ],
        instances,
        (instance) => this.updateInfoPanel(instance, "Node", instance),
      );
    }

    clearSelection() {
      this.container
        .querySelectorAll("tr.selected")
        .forEach((row) => row.classList.remove("selected"));
    }
  }

  SubsystemInterfaceModule.portRows = portRows;
  SubsystemInterfaceModule.componentRecord = componentRecord;

  SD.diagrams.register("subsystem_interface", SubsystemInterfaceModule);
})();
