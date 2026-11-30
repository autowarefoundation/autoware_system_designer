// Build guide of a workspace package whose systems are not built: its package
// name as a button opening a popup with the build command, which copies on click.
(function () {
  const SD = window.SD;

  function buildCommand(pkg) {
    return `colcon build --packages-up-to ${pkg}`;
  }

  // Icon of a system not built, from the SVG text its export will carry.
  function systemIcon(svg) {
    const icon = document.createElement("img");
    icon.className = "system-icon";
    icon.alt = "";
    icon.src = `data:image/svg+xml,${encodeURIComponent(svg)}`;
    return icon;
  }

  // Workspace packages narrowed to the systems absent from `exported` (system
  // ids), packages left with none dropped.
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

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (error) {
      // Clipboard API is refused outside secure contexts; a selected textarea copies there.
      const area = document.createElement("textarea");
      area.value = text;
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      let copied = false;
      try {
        copied = document.execCommand("copy");
      } catch (fallbackError) {
        copied = false;
      }
      area.remove();
      return copied;
    }
  }

  // The popup open on the page, at most one.
  let openPopup = null;

  function close() {
    if (!openPopup) return;
    openPopup.button.setAttribute("aria-expanded", "false");
    openPopup.popup.remove();
    openPopup = null;
  }

  function open(button, pkg) {
    const popup = document.createElement("div");
    popup.className = "build-guide-popup";
    popup.setAttribute("role", "dialog");
    const hint = document.createElement("div");
    hint.className = "build-guide-hint";
    hint.textContent = "Not built. Build with:";
    const command = document.createElement("button");
    command.type = "button";
    command.className = "build-guide-command";
    command.textContent = buildCommand(pkg);
    command.title = "Copy";
    const status = document.createElement("div");
    status.className = "build-guide-status";
    status.textContent = "Click to copy";
    command.addEventListener("click", async (event) => {
      event.stopPropagation();
      const copied = await copyText(command.textContent);
      status.textContent = copied
        ? "Copied"
        : "Copy refused; select the command";
      command.classList.toggle("copied", copied);
    });
    popup.append(hint, command, status);
    popup.addEventListener("click", (event) => event.stopPropagation());
    // Inside a top-bar popover, so a press on the popup stays a press inside that panel.
    (button.closest(".topbar-popover") || document.body).appendChild(popup);
    place(button, popup);
    button.setAttribute("aria-expanded", "true");
    openPopup = { button, popup };
  }

  // Fixed below the button, kept inside the viewport; a scrolling ancestor does not clip it.
  function place(button, popup) {
    const margin = 8;
    const rect = button.getBoundingClientRect();
    const width = popup.offsetWidth;
    const height = popup.offsetHeight;
    const left = Math.max(
      margin,
      Math.min(rect.right - width, window.innerWidth - width - margin),
    );
    const below = rect.bottom + 4;
    const top =
      below + height > window.innerHeight - margin
        ? Math.max(margin, rect.top - height - 4)
        : below;
    popup.style.left = `${left}px`;
    popup.style.top = `${top}px`;
  }

  // A button naming `pkg`; a click toggles its build command popup below it.
  function packageButton(pkg, className) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `build-guide-package ${className || ""}`.trim();
    button.textContent = pkg;
    button.title = "Show the build command";
    button.setAttribute("aria-expanded", "false");
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      const shown = openPopup && openPopup.button === button;
      close();
      if (!shown) open(button, pkg);
    });
    return button;
  }

  document.addEventListener("click", close);
  window.addEventListener("resize", close);
  document.addEventListener("scroll", close, true);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") close();
  });

  SD.buildGuide = {
    buildCommand,
    systemIcon,
    unbuiltPackages,
    packageButton,
    close,
  };
})();
