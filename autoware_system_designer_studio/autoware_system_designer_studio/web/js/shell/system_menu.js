// System selector of the top bar: the shown system as a button, and the site's
// systems grouped by package in its popover, subsystems tagged. A system opens on
// the activity shown here. While a launch holds the selection, only the
// launched system opens, on its launched mode. With a daemon, the systems of its
// workspace that the site does not export follow; their package opens its build command.
(function () {
  const SD = window.SD;

  const el = (id) => document.getElementById(id);

  function node(tag, className, text) {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text !== undefined) item.textContent = text;
    return item;
  }

  let links = [];
  let siteRoot = "";
  // { system, mode } of the launch holding the selection, else null.
  let held = null;

  function renderLinks() {
    const activity = encodeURIComponent(SD.store.get("activity"));
    const launchedName =
      held &&
      (links.find(([, s]) => s.id === held.system)?.[1].name || held.system);
    links.forEach(([link, system]) => {
      const closed = !!held && system.id !== held.system;
      link.classList.toggle("disabled", closed);
      link.setAttribute("aria-disabled", String(closed));
      if (closed) {
        link.removeAttribute("href");
        link.title = `${launchedName} is launched; selectable once it has shut down.`;
        return;
      }
      link.title = "";
      const mode = held ? `&mode=${encodeURIComponent(held.mode)}` : "";
      link.href = `${siteRoot}${system.page}?activity=${activity}${mode}`;
    });
  }

  // Workspace packages narrowed to the systems absent from `exported` (system ids),
  // packages left with none dropped.
  function unbuiltPackages(packages, exported) {
    return packages
      .map((pkg) => ({
        ...pkg,
        systems: pkg.systems.filter(
          (system) => !exported.has(`${pkg.package}:${system.name}`),
        ),
      }))
      .filter((pkg) => pkg.systems.length);
  }

  async function showUnbuilt(menu, exported) {
    let result;
    try {
      result = await SD.daemon.rpc("systems.sources");
    } catch (error) {
      return;
    }
    const packages = unbuiltPackages(result.packages, exported);
    if (!packages.length) return;
    menu.appendChild(node("div", "system-menu-section", "Not built"));
    packages.forEach((pkg) => {
      const header = node("div", "system-menu-package");
      header.appendChild(SD.buildGuide.packageButton(pkg.package));
      menu.appendChild(header);
      pkg.systems.forEach((system) => {
        const item = node("div", "system-menu-item unbuilt");
        item.setAttribute("aria-disabled", "true");
        const icon = node("img", "system-icon");
        icon.alt = "";
        icon.src = SD.buildGuide.systemIconUrl(system.icon);
        item.append(icon, node("span", "system-menu-name", system.name));
        if (system.kind === "subsystem")
          item.appendChild(node("span", "kind-tag", "subsystem"));
        menu.appendChild(item);
      });
    });
  }

  function hold(launched) {
    held = launched;
    renderLinks();
  }

  function init(config) {
    const button = el("system-menu-button");
    const menu = el("system-menu");
    const own = config.systems.find((s) => s.id === config.systemId);
    el("system-name").textContent = config.deploymentName;
    if (config.kind === "subsystem")
      el("system-name").appendChild(node("span", "kind-tag", "subsystem"));
    el("system-package").textContent = config.packageName;
    if (own) el("system-icon").src = config.siteRoot + own.icon;

    links = [];
    siteRoot = config.siteRoot;
    let lastPackage = null;
    config.systems.forEach((system) => {
      if (system.package !== lastPackage) {
        lastPackage = system.package;
        menu.appendChild(node("div", "system-menu-package", system.package));
      }
      const link = node("a", "system-menu-item");
      link.setAttribute("role", "menuitem");
      const icon = node("img", "system-icon");
      icon.alt = "";
      icon.src = config.siteRoot + system.icon;
      link.append(icon, node("span", "system-menu-name", system.name));
      if (system.kind === "subsystem")
        link.appendChild(node("span", "kind-tag", "subsystem"));
      if (system.id === config.systemId) {
        link.classList.add("current");
        link.setAttribute("aria-current", "page");
      }
      menu.appendChild(link);
      links.push([link, system]);
    });

    SD.popover(button, menu, {
      onOpen() {
        // The menu hangs below the system button, whatever precedes it in the bar.
        menu.style.left = `${button.getBoundingClientRect().left}px`;
        renderLinks();
      },
    });
    SD.storage.set(SD.LAST_SYSTEM_KEY, config.systemId);
    SD.on("daemon.probed", (health) => {
      if (health && SD.daemon.offers("systems.sources"))
        showUnbuilt(menu, new Set(config.systems.map((s) => s.id)));
    });
  }

  SD.systemMenu = { init, hold, unbuiltPackages };
})();
