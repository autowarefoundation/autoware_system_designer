# Copyright 2026 TIER IV, inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Web bundle shipped with the studio: its files and the load order of each page."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

WEB_ROOT = Path(__file__).resolve().parent.parent / "web"

# Directory of a site that holds the bundle, keeping the web/ layout below it.
BUNDLE_DIR = "assets"
# Bundle subdirectories a site carries.
BUNDLE_SUBDIRS = ("css", "js", "img")

# Tab icon of every page, per colour scheme of the browser.
FAVICONS = {"light": "img/favicon_light.svg", "dark": "img/favicon_dark.svg"}
# Studio mark beside the studio title on the systems index and the workbench top bar, per studio theme.
BRAND_ICONS = {"light": "img/awsd_icon_light.svg", "dark": "img/awsd_icon_dark.svg"}
# Studio mark of a canvas while its drawing loads: per studio theme, one frame per box in the order they
# light, each lit as the node diagram highlights a selected node.
LOADING_FRAMES = ("a", "w", "s", "d")
LOADING_ICONS = {
    theme: {box: f"img/awsd_loading_{theme}_{box}.svg" for box in LOADING_FRAMES} for theme in ("light", "dark")
}

# Window variable a mode's data script fills: the exported system structure, keyed by mode.
DATA_GLOBAL = "systemStructureData"

# Diagrams of the Explore activity, in rail order: the rail label and icon (SVG path data), the
# module script loaded when the diagram is first shown, whether the module locates entities
# (``focusEntity``), which Explore search needs, and whether it draws the design hierarchy cut at
# a depth chosen per component (the ``componentDepth`` option). ``subsystems`` marks a diagram
# offered to a subsystem and to a system that declares its components as subsystems.
DIAGRAMS = {
    "node_diagram": {
        "label": "Node Diagram",
        "short": "Nodes",
        "icon": "M3 4h6v4H3zM11 12h6v4h-6zM6 8v6h5",
        "script": "js/diagrams/node_diagram.js",
        "searchable": True,
        "layered": True,
    },
    "logic_diagram": {
        "label": "Logic Diagram",
        "short": "Logic",
        "icon": "M2 8h5v4H2zM13 3h5v4h-5zM13 13h5v4h-5zM7 10h3M10 5v10M10 5h3M10 15h3",
        "script": "js/diagrams/logic_diagram.js",
        "searchable": True,
        "layered": False,
    },
    "sequence_diagram": {
        "label": "Sequence Diagram",
        "short": "Sequence",
        "icon": "M5 3v14M15 3v14M5 7h9M12 5l2 2-2 2M15 13H6M8 11l-2 2 2 2",
        "script": "js/diagrams/sequence_diagram.js",
        "searchable": False,
        "layered": False,
    },
    "subsystem_interface": {
        "label": "Subsystems",
        "short": "Subsystems",
        "icon": "M3 5V3h14v5M17 12v5H3v-2M3 11V9M1 5h4v4H1zM1 11h4v4H1zM15 8h4v4h-4z",
        "script": "js/diagrams/subsystem_interface.js",
        "searchable": False,
        "layered": False,
        "subsystems": True,
    },
}

DEFAULT_DIAGRAM_TYPE = "node_diagram"

# Page core every page loads first: the SD namespace, theme and editor links.
CORE_SCRIPTS = (
    "js/core/sd.js",
    "js/core/structure.js",
    "js/core/editor_link.js",
    "js/core/build_guide.js",
)

# Workbench shell and the widgets its activities build on, in load order.
SHELL_SCRIPTS = (
    "js/shell/layout.js",
    "js/shell/statusbar.js",
    "js/shell/popover.js",
    "js/shell/system_menu.js",
    "js/shell/mode_matrix.js",
    "js/shell/shell.js",
    "js/widgets/controls.js",
    "js/widgets/terminal.js",
    "js/widgets/main_view.js",
    "js/widgets/popup.js",
    "js/widgets/path_picker.js",
    "js/widgets/namespace_tree.js",
    "js/widgets/run_state.js",
)

# Rail activities: each one's scripts (its parts, then the entry that registers it) and stylesheet.
# The shell orders the rail by each activity's declared order.
ACTIVITIES = {
    "explore": {
        "scripts": (
            "js/activities/explore/diagram_host.js",
            "js/activities/explore/entity_search.js",
            "js/activities/explore/depth_selector.js",
            "js/activities/explore/measure_follow.js",
            "js/activities/explore/index.js",
        ),
        "styles": ("css/activities/explore.css",),
    },
    "architecture": {
        "scripts": (
            "js/diagrams/wiring_model.js",
            "js/diagrams/wiring_layout.js",
            "js/diagrams/wiring_diagram.js",
            "js/diagrams/unit_diagram.js",
            "js/activities/architecture/index.js",
        ),
        "styles": ("css/activities/architecture.css",),
    },
    "launch": {
        "scripts": (
            "js/activities/launch/sessions.js",
            "js/activities/launch/units.js",
            "js/activities/launch/member_tree.js",
            "js/activities/launch/launch_control.js",
            "js/activities/launch/launch_bar.js",
            "js/activities/launch/state_monitor.js",
            "js/activities/launch/resources.js",
            "js/diagrams/treemap_layout.js",
            "js/diagrams/treemap.js",
            "js/activities/launch/state_map.js",
            "js/activities/launch/member_actions.js",
            "js/activities/launch/topic_model.js",
            "js/activities/launch/topic_rates.js",
            "js/activities/launch/topic_flow.js",
            "js/activities/launch/resource_trace.js",
            "js/activities/launch/resource_map.js",
            "js/activities/launch/index.js",
        ),
        "styles": ("css/activities/launch.css",),
    },
    "replay": {
        "scripts": (
            "js/activities/replay/scope_model.js",
            "js/activities/replay/scope_tree.js",
            "js/activities/replay/scope_diagram.js",
            "js/activities/replay/lists.js",
            "js/activities/replay/bag_file.js",
            "js/activities/replay/bag_source.js",
            "js/activities/replay/commands.js",
            "js/activities/replay/run_panel.js",
            "js/activities/replay/setups.js",
            "js/activities/replay/zones.js",
            "js/activities/replay/index.js",
        ),
        "styles": ("css/activities/replay.css",),
    },
    "build": {
        "scripts": (
            "js/activities/build/job_log.js",
            "js/activities/build/index.js",
        ),
        "styles": ("css/activities/build.css",),
    },
}


def _activity_files(kind: str) -> tuple[str, ...]:
    return tuple(path for activity in ACTIVITIES.values() for path in activity[kind])


# Scripts the workbench loads in its head, in load order; diagram modules load on demand.
WORKBENCH_SCRIPTS = (
    CORE_SCRIPTS
    + (
        "js/core/store.js",
        "js/core/daemon.js",
        "js/diagrams/diagram_base.js",
        "js/diagrams/elk_canvas.js",
        "js/diagrams/event_graph.js",
        "js/diagrams/timing_model.js",
        "js/diagrams/latency_source.js",
        "js/diagrams/link_load.js",
        "js/diagrams/link_transport.js",
        "js/inspector/info_panel.js",
    )
    + SHELL_SCRIPTS
    + _activity_files("scripts")
)

# Script that drives the workbench once its body is parsed.
WORKBENCH_ENTRY = "js/pages/workbench_page.js"

# Stylesheets in cascade order: tokens first, then the areas reading them.
WORKBENCH_STYLESHEETS = (
    "css/tokens.css",
    "css/base.css",
    "css/shell.css",
    "css/widgets.css",
    "css/inspector.css",
    "css/node_diagram.css",
    "css/logic_diagram.css",
    "css/sequence_diagram.css",
    "css/treemap.css",
) + _activity_files("styles")

# Content pages (systems index, status pages).
PAGE_STYLESHEETS = (
    "css/tokens.css",
    "css/base.css",
    "css/pages.css",
)

PAGE_SCRIPTS = ("js/core/sd.js", "js/core/build_guide.js")


def bundle_files() -> list[str]:
    """Every bundled file a site carries, relative to WEB_ROOT."""
    return sorted(
        path.relative_to(WEB_ROOT).as_posix()
        for subdir in BUNDLE_SUBDIRS
        for path in (WEB_ROOT / subdir).rglob("*")
        if path.is_file() and not path.name.startswith(".")
    )


def web_file(relative_path: str) -> Optional[Path]:
    """File under WEB_ROOT named by a slash-separated relative path, None when it is not one.

    Empty, dot and hidden segments are refused, and so is any path resolving outside WEB_ROOT.
    """
    parts = relative_path.split("/")
    if any(p in ("", ".", "..") or p.startswith(".") or "\\" in p or "\0" in p for p in parts):
        return None
    candidate = WEB_ROOT.joinpath(*parts)
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(WEB_ROOT.resolve(strict=True))
    except (OSError, ValueError):
        return None
    return resolved if resolved.is_file() else None
