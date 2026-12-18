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

"""The studio site rendered from exports, and pack writing it for file://."""

import json

import pytest

from autoware_system_designer_studio import exports
from autoware_system_designer_studio.pack import MARKER, PackError, pack
from autoware_system_designer_studio.pages import assets, system_icon
from autoware_system_designer_studio.pages.render import Site, data_script_text

from .test_serve import PKG, SYSTEM, UNITS, _install_tree

SITE = f"systems/{PKG}/{SYSTEM}"
LATENCY = {"schema": "autoware_system_designer/latency/2", "run": {"window_s": 1.0}}


def _system(tmp_path):
    install = _install_tree(tmp_path, compute_units=UNITS)
    (system,), _ = exports.discover_systems(install)
    return install, system


def _script_object(text, global_name):
    head, _, body = text.partition(" = ")
    assert head == f"window.{global_name}"
    _, _, assignment = body.partition("\n")
    return json.loads(assignment.partition(" = ")[2].rstrip().rstrip(";"))


def test_site_lists_pages_and_the_data_of_modes_with_a_structure(tmp_path):
    _, system = _system(tmp_path)
    paths = list(Site([system], record_root=tmp_path / "records").paths())
    assert paths == [
        "index.html",
        f"{SITE}/index.html",
        f"{SITE}/config.js",
        f"{SITE}/icon.svg",
        f"{SITE}/data/Runtime.js",
    ]


def test_data_script_of_another_schema_version_carries_the_load_error(tmp_path):
    _, system = _system(tmp_path)
    path = system.structure_path("Runtime")
    payload = json.loads(path.read_text())
    payload["schema_version"] = "1.7"
    path.write_text(json.dumps(payload))

    data = _script_object(Site([system]).render(f"{SITE}/data/Runtime.js"), assets.DATA_GLOBAL)

    assert list(data) == ["load_error"]
    assert "schema version '1.7'" in data["load_error"] and "Rebuild the system" in data["load_error"]


def test_data_script_carries_the_structure_with_vis_guides_and_units(tmp_path):
    _, system = _system(tmp_path)
    text = Site([system]).render(f"{SITE}/data/Runtime.js")
    data = _script_object(text, assets.DATA_GLOBAL)
    assert data["path"] == "/"
    assert data["mode"] == "Runtime"
    assert [u["name"] for u in data["compute_units"]] == ["main_ecu", "sub_ecu", "infra"]
    assert "vis_guide" in data
    assert data["domain_bridges"] == []


def test_data_script_carries_the_domain_bridges_of_the_mode(tmp_path):
    _, system = _system(tmp_path)
    bridge = {
        "name": "mrm_bridge",
        "domains": [{"name": "main"}, {"name": "mrm", "id": 3}],
        "topics": [{"topic": "/a", "message_type": "std_msgs/msg/Bool", "from": "main", "to": "mrm"}],
    }
    path = system.structure_path("Runtime")
    structure = json.loads(path.read_text())
    structure["metadata"]["domain_bridges"] = [bridge]
    path.write_text(json.dumps(structure))
    data = _script_object(Site([system]).render(f"{SITE}/data/Runtime.js"), assets.DATA_GLOBAL)
    assert data["domain_bridges"] == [bridge]


def test_data_script_keeps_declaration_key_order():
    text = data_script_text("w", "default", {"zeta": 1, "alpha": 2})
    assert '{"zeta": 1, "alpha": 2}' in text


def test_data_script_quotes_the_mode_as_json():
    hostile = '"]; alert(1); //'
    text = data_script_text("w", hostile, {})
    assert f"window.w[{json.dumps(hostile)}] = " in text


def test_latency_prefers_the_newest_record_over_the_exported_reference(tmp_path):
    _, system = _system(tmp_path)
    (system.export_dir / "latency").mkdir()
    (system.export_dir / "latency" / "Runtime_latency.json").write_text(json.dumps(LATENCY))
    site = Site([system], record_root=tmp_path / "records")
    assert '"window_s": 1.0' in site.render(f"{SITE}/data/Runtime_latency.js")
    assert 'latencyModes: ["Runtime"]' in site.render(f"{SITE}/config.js")

    record_dir = tmp_path / "records" / PKG / SYSTEM / "latency" / "Runtime"
    record_dir.mkdir(parents=True)
    (record_dir / "20261105-120000.json").write_text(json.dumps({**LATENCY, "run": {"window_s": 9.0}}))
    assert '"window_s": 9.0' in site.render(f"{SITE}/data/Runtime_latency.js")


def test_invalid_latency_is_not_served(tmp_path):
    _, system = _system(tmp_path)
    (system.export_dir / "latency").mkdir()
    (system.export_dir / "latency" / "Runtime_latency.json").write_text('{"schema": "other"}')
    assert Site([system], record_root=tmp_path / "records").render(f"{SITE}/data/Runtime_latency.js") is None


def test_config_quotes_strings_as_json(tmp_path):
    _, system = _system(tmp_path)
    hostile = 'x"; alert(1); //'
    system.manifest["system_file"] = hostile
    text = Site([system]).render(f"{SITE}/config.js")
    assert f"systemDefinitionFile: {json.dumps(hostile)}" in text
    assert 'dataBase: "data/"' in text
    assert "latencyModes: []" in text
    diagrams = json.loads(text.partition("diagrams: ")[2].partition(",\n")[0])
    assert diagrams[0] == {
        "type": "node_diagram",
        "label": "Node Diagram",
        "short": "Nodes",
        "icon": assets.DIAGRAMS["node_diagram"]["icon"],
        "script": "../../../assets/js/diagrams/node_diagram.js",
        "searchable": True,
        "layered": True,
    }
    assert [d["type"] for d in diagrams] == [name for name, d in assets.DIAGRAMS.items() if not d.get("subsystems")]
    assert "treemap" not in assets.DIAGRAMS
    assert "js/diagrams/treemap.js" in assets.WORKBENCH_SCRIPTS


def test_config_carries_the_selection_scope_and_launch_commands(tmp_path):
    _, system = _system(tmp_path)
    system.manifest["deploy_variants"] = []
    text = Site([system]).render(f"{SITE}/config.js")
    assert f"systemId: {json.dumps(system.id)}" in text
    assert 'siteRoot: "../../../"' in text
    assert "deployNames: []" in text
    assert 'processTopics: ["/clock", "/parameter_events", "/rosout"]' in text
    assert 'ambientTopics: ["/tf", "/tf_static"]' in text
    replay = json.loads(text.partition("replayRuntime: ")[2].partition(",\n")[0])
    assert replay["command"] == "autoware-system-designer-replay" and replay["configFile"] == "replay.yaml"
    assert replay["structurePaths"]["Runtime"].endswith(f"exports/{system.name}/system_structure/Runtime.json")
    units = json.loads(text.partition("computeUnits: ")[2].partition(",\n")[0])
    assert [u["name"] for u in units] == [u["name"] for u in system.compute_units()]
    commands = json.loads(text.partition("launchCommands: ")[2].rpartition("\n};")[0])
    main = next(c for c in commands if c["unit"] == "main_ecu")
    assert main["mode"] == "Runtime" and main["deploy"] == ""
    assert main["xml"].endswith("launcher/Runtime/main_ecu/main_ecu.launch.xml")
    assert "--compute-unit main_ecu" in main["native"]


def test_workbench_loads_the_shell_before_its_activities(tmp_path):
    _, system = _system(tmp_path)
    workbench = Site([system]).render(f"{SITE}/index.html")
    for element_id in ("topbar", "rail", "side-panel", "main-area", "inspector-body", "statusbar"):
        assert f'id="{element_id}"' in workbench
    shell = workbench.index("js/shell/shell.js")
    assert workbench.index("js/core/store.js") < shell
    assert workbench.index("js/shell/layout.js") < shell
    assert workbench.index("js/shell/statusbar.js") < shell
    widgets = workbench.index("js/widgets/controls.js")
    assert shell < widgets
    for activity, files in assets.ACTIVITIES.items():
        entry = workbench.index(f"js/activities/{activity}/index.js")
        assert widgets < entry
        for script in files["scripts"]:
            assert workbench.index(script) <= entry
        for style in files["styles"]:
            assert style in workbench


def test_every_workbench_asset_is_in_the_bundle():
    for relative in assets.WORKBENCH_SCRIPTS + assets.WORKBENCH_STYLESHEETS + (assets.WORKBENCH_ENTRY,):
        assert assets.web_file(relative) is not None, relative


def test_pages_link_the_bundle_relative_to_the_site_root(tmp_path):
    _, system = _system(tmp_path)
    site = Site([system])
    assert 'href="assets/css/tokens.css"' in site.render("index.html")
    index = site.render("index.html")
    assert f'href="{SITE}/index.html"' in index
    assert f'src="{SITE}/icon.svg"' in index
    assert (
        '<link rel="icon" type="image/svg+xml" href="assets/img/favicon_dark.svg" media="(prefers-color-scheme: dark)">'
        in index
    )
    assert 'src="assets/img/awsd_icon_light.svg"' in index
    assert 'src="assets/img/awsd_icon_dark.svg"' in index
    workbench = site.render(f"{SITE}/index.html")
    assert (
        '<link rel="icon" type="image/svg+xml" href="../../../assets/img/favicon_light.svg" media="(prefers-color-scheme: light)" />'
        in workbench
    )
    assert 'src="../../../assets/js/core/sd.js"' in workbench
    assert 'src="../../../assets/img/awsd_icon_dark.svg"' in workbench
    assert 'src="../../../assets/js/pages/workbench_page.js"' in workbench


def test_config_lists_the_systems_of_the_site_for_the_selector(tmp_path):
    _, system = _system(tmp_path)
    text = Site([system]).render(f"{SITE}/config.js")
    systems = json.loads(text.partition("\n    systems: ")[2].partition(",\n")[0])
    assert systems == [
        {
            "id": system.id,
            "name": SYSTEM,
            "package": PKG,
            "kind": "system",
            "page": f"{SITE}/index.html",
            "icon": f"{SITE}/icon.svg",
        }
    ]


SUBSYSTEM = "sensing"
SUBSYSTEM_RECORD = {
    "launch_file": "launch/sensing.launch.xml",
    "arguments": [{"name": "vehicle_id", "default": None, "description": "vehicle"}, {"name": "rate", "default": 10}],
    "subscribers": [{"name": "velocity", "topic": "/vehicle/status/velocity_status"}],
    "publishers": [{"name": "pointcloud", "topic": "/sensing/lidar/pointcloud"}],
    "servers": [{"name": "reset", "topic": "/sensing/reset"}],
    "system_launches": [
        {"package": "loader", "file": "launch/params.launch.py", "arguments": [{"name": "sim", "value": True}]}
    ],
}


def _subsystem(install):
    """A subsystem export beside the system of the install tree."""
    export = install / PKG / "share" / PKG / "exports" / SUBSYSTEM
    (export / "system_structure").mkdir(parents=True)
    structure = {"schema_version": "2.0", "metadata": {"compute_units": []}, "data": {"path": "/", "in_ports": []}}
    (export / "system_structure" / "default.json").write_text(json.dumps(structure))
    manifest = {
        "kind": "subsystem",
        "subsystem": SUBSYSTEM_RECORD,
        "deployment_package_name": "sensing_designs",
        "default_mode": "default",
        "mode_keys": ["default"],
        "launch_units": {"default": []},
    }
    (export / "deployment.json").write_text(json.dumps(manifest))
    systems, _ = exports.discover_systems(install)
    return next(s for s in systems if s.name == SUBSYSTEM), systems


def test_subsystem_export_carries_its_launch_file_interface(tmp_path):
    install, system = _system(tmp_path)
    subsystem, _ = _subsystem(install)
    assert system.kind == "system" and system.subsystem() is None
    assert subsystem.kind == "subsystem"
    assert subsystem.subsystem() == {
        "launch_file": "launch/sensing.launch.xml",
        "launch_file_path": str(install / PKG / "share" / PKG / "launch" / "sensing.launch.xml"),
        "launch_command": "ros2 launch sensing_designs sensing.launch.xml",
        "arguments": [
            {"name": "vehicle_id", "default": None, "description": "vehicle"},
            {"name": "rate", "default": "10", "description": ""},
        ],
        "subscribers": [{"name": "velocity", "topic": "/vehicle/status/velocity_status"}],
        "publishers": [{"name": "pointcloud", "topic": "/sensing/lidar/pointcloud"}],
        "servers": [{"name": "reset", "topic": "/sensing/reset"}],
        "clients": [],
        "system_launches": [
            {
                "package": "loader",
                "file": "launch/params.launch.py",
                "scoped": True,
                "arguments": [{"name": "sim", "value": "True"}],
            }
        ],
    }
    assert subsystem.to_view(None, {})["kind"] == "subsystem"
    # Its one unit is local to a daemon serving other units.
    assert subsystem.to_view(["main_ecu"], {})["compute_units"] == [
        {"name": SUBSYSTEM, "kind": "onboard", "description": "", "status": "available"}
    ]


def test_subsystem_pages_carry_the_kind_and_the_interface_view(tmp_path):
    install, system = _system(tmp_path)
    subsystem, systems = _subsystem(install)
    site = Site(systems)
    base = f"systems/{PKG}/{SUBSYSTEM}"

    text = site.render(f"{base}/config.js")
    assert 'kind: "subsystem"' in text
    assert json.loads(text.partition("subsystem: ")[2].partition(",\n")[0]) == subsystem.subsystem()
    diagrams = json.loads(text.partition("diagrams: ")[2].partition(",\n")[0])
    assert [d["type"] for d in diagrams] == list(assets.DIAGRAMS)
    assert (diagrams[-1]["type"], diagrams[-1]["short"]) == ("subsystem_interface", "Subsystems")
    assert "componentSubsystems: {}" in text
    data = site.render(f"{base}/data/default.js")
    assert '"compute_units": [{"name": "sensing", "kind": "onboard", "description": ""}]' in data
    # The structure shown holds the launching side the subsystem launches with.
    assert '"unique_id": "system_launch:loader/launch/params.launch.py"' in data
    # The subsystem launches as one unit of its own name, by its launch file or its structure alone.
    assert json.loads(text.partition("launchCommands: ")[2].rpartition("\n};")[0]) == [
        {
            "mode": "default",
            "unit": SUBSYSTEM,
            "deploy": "",
            "xml": "ros2 launch sensing_designs sensing.launch.xml",
            "native": "ros2 run autoware_system_designer_runtime autoware-system-designer-launch "
            f"install/{PKG}/share/{PKG}/exports/{SUBSYSTEM}/system_structure/default.json",
        }
    ]
    # Systems precede the subsystems of their package in the selector.
    listed = json.loads(text.partition("\n    systems: ")[2].partition(",\n")[0])
    assert [(s["name"], s["kind"]) for s in listed] == [(SYSTEM, "system"), (SUBSYSTEM, "subsystem")]

    system_config = site.render(f"{SITE}/config.js")
    assert 'kind: "system"' in system_config and "subsystem: null" in system_config
    system_diagrams = json.loads(system_config.partition("diagrams: ")[2].partition(",\n")[0])
    assert "subsystem_interface" not in [d["type"] for d in system_diagrams]

    index = site.render("index.html")
    assert index.count('class="kind-tag"') == 1


def test_subsystem_page_names_the_argument_its_launching_side_lacks(tmp_path):
    install, _ = _system(tmp_path)
    subsystem, systems = _subsystem(install)
    manifest_file = subsystem.export_dir / "deployment.json"
    manifest = json.loads(manifest_file.read_text())
    manifest["subsystem"]["system_launches"][0]["arguments"] = [{"name": "id", "value": "$(var vehicle_id)"}]
    manifest_file.write_text(json.dumps(manifest))
    systems, _ = exports.discover_systems(install)

    data = Site(systems).render(f"systems/{PKG}/{SUBSYSTEM}/data/default.js")

    assert "system_launch:" not in data
    assert '"launching_side_error": ' in data and "vehicle_id" in data.partition('"launching_side_error": ')[2]


def test_system_icon_is_its_own_file_else_a_default_per_system(tmp_path):
    _, system = _system(tmp_path)
    site = Site([system])
    default = site.render(f"{SITE}/icon.svg")
    assert default.startswith("<svg ") and f">{system_icon.monogram(SYSTEM)}</text>" in default
    assert default == system_icon.default_icon(system.id, SYSTEM)
    assert default != system_icon.default_icon("other:System", SYSTEM)

    design = tmp_path / "design"
    design.mkdir()
    system.manifest["system_file"] = str(design / f"{SYSTEM}.system.yaml")
    (design / f"{SYSTEM}.icon.svg").write_text("<svg id='own'/>")
    assert site.render(f"{SITE}/icon.svg") == "<svg id='own'/>"


def test_oversized_system_icon_falls_back_to_the_default_with_a_warning(tmp_path, monkeypatch):
    warnings = []
    monkeypatch.setattr(exports.logger, "warning", lambda *args: warnings.append(args[0] % args[1:]))
    _, system = _system(tmp_path)
    design = tmp_path / "design"
    design.mkdir()
    system.manifest["system_file"] = str(design / f"{SYSTEM}.system.yaml")
    (design / f"{SYSTEM}.icon.svg").write_text("<svg>" + " " * exports.ICON_MAX_BYTES + "</svg>")
    assert Site([system]).render(f"{SITE}/icon.svg") == system_icon.default_icon(system.id, SYSTEM)
    assert len(warnings) == 1 and "system icon ignored" in warnings[0]


@pytest.mark.parametrize(
    ("name", "letters"),
    [("PilotAutoX2Gen2", "PA"), ("AutowareSample", "AS"), ("demo_system", "DS"), ("Solo", "S"), ("", "?")],
)
def test_default_icon_monogram_takes_the_first_two_words(name, letters):
    assert system_icon.monogram(name) == letters


def _launch_commands(site):
    text = site.render(f"{SITE}/config.js")
    return json.loads(text.partition("launchCommands: ")[2].rpartition("\n};")[0])


def test_launch_commands_list_declared_onboard_units_per_deploy(tmp_path):
    _, system = _system(tmp_path)
    system.manifest["deploy_variants"] = []
    launch = system.export_dir / "launcher" / "Runtime"
    (launch / "sub_ecu").mkdir()
    (launch / "sub_ecu" / "sub_ecu.launch.xml").write_text("<launch/>")
    (launch / "infra").mkdir()
    (launch / "infra" / "infra.launch.xml").write_text("<launch/>")
    commands = _launch_commands(Site([system]))
    assert [c["unit"] for c in commands] == ["main_ecu", "sub_ecu"]
    assert commands[0]["xml"] == (
        f"ros2 launch install/{PKG}/share/{PKG}/exports/{SYSTEM}/launcher/Runtime/main_ecu/main_ecu.launch.xml"
    )

    hostile = "<script>alert(1)"
    system.manifest["deploy_variants"] = [{"name": hostile, "arguments": []}]
    (system.export_dir / "launcher" / "deployments" / hostile / "Runtime" / "main_ecu").mkdir(parents=True)
    (
        system.export_dir / "launcher" / "deployments" / hostile / "Runtime" / "main_ecu" / "main_ecu.launch.xml"
    ).write_text("")
    site = Site([system])
    assert "<script>" not in site.render(f"{SITE}/config.js")
    (command,) = _launch_commands(site)
    assert command["deploy"] == hostile
    assert command["native"].endswith(f"--deploy {hostile}")


def test_launch_commands_keep_the_declared_unit_order(tmp_path):
    _, system = _system(tmp_path)
    system.manifest["deploy_variants"] = []
    system.manifest["compute_units"] = [
        {"name": "sub_ecu", "kind": "onboard"},
        {"name": "main_ecu", "kind": "onboard"},
    ]
    launch = system.export_dir / "launcher" / "Runtime"
    (launch / "sub_ecu").mkdir()
    (launch / "sub_ecu" / "sub_ecu.launch.xml").write_text("<launch/>")
    assert [c["unit"] for c in _launch_commands(Site([system]))] == ["sub_ecu", "main_ecu"]


@pytest.mark.parametrize(
    "path",
    ["systems", f"{SITE}", f"{SITE}/other.html", f"{SITE}/launch.html", f"{SITE}/data/x/y.js", "systems/a/b/c.html"],
)
def test_unknown_site_paths_render_nothing(tmp_path, path):
    _, system = _system(tmp_path)
    assert Site([system]).render(path) is None


def test_pack_writes_the_site_and_the_bundle(tmp_path):
    install, _ = _system(tmp_path)
    out = tmp_path / "out"
    written, errors = pack(install, out, record_root=tmp_path / "records")
    assert errors == []
    assert f"{SITE}/data/Runtime.js" in written
    assert (out / "index.html").is_file()
    assert (out / SITE / "config.js").is_file()
    for relative in assets.bundle_files():
        assert (out / assets.BUNDLE_DIR / relative).is_file()
    assert (out / MARKER).is_file()


def test_pack_rewrites_its_own_directory_and_refuses_others(tmp_path):
    install, _ = _system(tmp_path)
    out = tmp_path / "out"
    pack(install, out)
    stale = out / "systems" / "gone" / "Old" / "index.html"
    stale.parent.mkdir(parents=True)
    stale.write_text("old")
    pack(install, out)
    assert not stale.exists()

    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "notes.txt").write_text("keep")
    with pytest.raises(PackError):
        pack(install, foreign)
    assert (foreign / "notes.txt").read_text() == "keep"


def test_pack_selects_systems_by_name(tmp_path):
    install, _ = _system(tmp_path)
    written, _ = pack(install, tmp_path / "out", systems=[SYSTEM])
    assert f"{SITE}/index.html" in written
    with pytest.raises(PackError):
        pack(install, tmp_path / "out2", systems=["Missing"])


def test_index_without_systems_shows_the_studio_mark_with_the_workspace_system_packages():
    text = Site([]).render("index.html")
    assert "No exported systems found" in text
    assert "classList.add('opening')" in text and "has('list')" not in text
    assert "/api/system_sources" in text and "/api/systems" in text


def test_index_with_systems_also_lists_unbuilt_workspace_systems(tmp_path):
    _, system = _system(tmp_path)
    text = Site([system]).render("index.html")
    assert 'class="system-sources" hidden' in text and "/api/system_sources" in text
    assert "joins the list above" in text


def test_config_carries_the_e_e_architectures_of_the_system(tmp_path):
    _, system = _system(tmp_path)
    text = Site([system]).render(f"{SITE}/config.js")
    assert "eeArchitectures: []" in text
    record = {"name": "Bridge", "wiring": {"devices": [{"id": "ecu_a"}], "connections": []}}
    system.manifest["ee_architectures"] = [record, "not a record", {"description": "nameless"}]
    text = Site([system]).render(f"{SITE}/config.js")
    assert json.loads(text.partition("eeArchitectures: ")[2].partition(",\n")[0]) == [record]


def test_config_maps_each_deploy_to_the_e_e_architecture_it_names(tmp_path):
    _, system = _system(tmp_path)
    system.manifest["deploy_variants"] = [
        {"name": "bridge", "arguments": [], "ee_architecture": "Bridge"},
        {"name": "bench", "arguments": []},
    ]
    text = Site([system]).render(f"{SITE}/config.js")
    assert json.loads(text.partition("deployArchitectures: ")[2].partition(",\n")[0]) == {"bridge": "Bridge"}


def test_config_lists_the_system_arguments_each_deploy_leaves_unbound(tmp_path):
    _, system = _system(tmp_path)
    system.manifest["argument_names"] = ["vehicle_id", "bag_dir"]
    system.manifest["deploy_variants"] = [
        {"name": "car_a", "arguments": [{"name": "vehicle_id", "value": "car_a"}]},
        {"name": "car_b", "arguments": [{"name": "vehicle_id", "value": "car_b"}, {"name": "bag_dir", "value": "/b"}]},
    ]
    text = Site([system]).render(f"{SITE}/config.js")
    assert json.loads(text.partition("unboundArguments: ")[2].partition(",\n")[0]) == {
        "car_a": ["bag_dir"],
        "car_b": [],
    }
    system.manifest["deploy_variants"] = []
    text = Site([system]).render(f"{SITE}/config.js")
    assert json.loads(text.partition("unboundArguments: ")[2].partition(",\n")[0]) == {"": ["vehicle_id", "bag_dir"]}


def test_compute_units_carry_the_communication_domain_of_a_unit(tmp_path):
    _, system = _system(tmp_path)
    system.manifest["compute_units"] = [
        {"name": "main_ecu", "kind": "onboard", "requires": [], "communication_domain": "main", "domain_id": 1},
        {"name": "sub_ecu"},
        {"name": "free_ecu", "communication_domain": "free"},
        {"name": "odd_ecu", "communication_domain": "odd", "domain_id": "2"},
    ]
    units = {unit["name"]: unit for unit in system.compute_units()}
    assert units["main_ecu"]["communication_domain"] == "main" and units["main_ecu"]["domain_id"] == 1
    assert "communication_domain" not in units["sub_ecu"]
    assert units["free_ecu"]["communication_domain"] == "free" and "domain_id" not in units["free_ecu"]
    assert "domain_id" not in units["odd_ecu"]
    view = {unit["name"]: unit for unit in system.to_view(None, {})["compute_units"]}
    assert view["main_ecu"]["domain_id"] == 1 and view["main_ecu"]["status"] == "available"


def test_system_pages_carry_the_component_subsystems(tmp_path):
    install, system = _system(tmp_path)
    manifest_path = system.export_dir / "deployment.json"
    manifest = json.loads(manifest_path.read_text())
    assert system.component_subsystems() == {}
    manifest["component_subsystems"] = {
        "Runtime": {
            "sensing": {
                "compute_unit": "main_ecu",
                "launch_file": f"exports/{SYSTEM}/launcher/Runtime/main_ecu/sensing/sensing.launch.xml",
                "subsystem_file": f"exports/{SYSTEM}/subsystem/Runtime/sensing.subsystem.yaml",
                "arguments": [{"name": "vehicle_id", "default": None, "description": ""}],
                "subscribers": [],
                "clients": [],
                "publishers": [{"name": "pointcloud", "topic": "/sensing/lidar/pointcloud"}],
                "servers": [],
            }
        }
    }
    manifest_path.write_text(json.dumps(manifest))
    (system,), _ = exports.discover_systems(install)
    share = system.export_dir.parents[1]

    (record,) = system.component_subsystems()["Runtime"]
    assert record == {
        "name": "sensing",
        "compute_unit": "main_ecu",
        "launch_file": f"exports/{SYSTEM}/launcher/Runtime/main_ecu/sensing/sensing.launch.xml",
        "launch_file_path": str(share / f"exports/{SYSTEM}/launcher/Runtime/main_ecu/sensing/sensing.launch.xml"),
        "subsystem_file": f"exports/{SYSTEM}/subsystem/Runtime/sensing.subsystem.yaml",
        "subsystem_file_path": str(share / f"exports/{SYSTEM}/subsystem/Runtime/sensing.subsystem.yaml"),
        "arguments": [{"name": "vehicle_id", "default": None, "description": ""}],
        "subscribers": [],
        "publishers": [{"name": "pointcloud", "topic": "/sensing/lidar/pointcloud"}],
        "servers": [],
        "clients": [],
    }

    # The system offers the subsystems view and lists no component beside the systems.
    text = Site([system]).render(f"{SITE}/config.js")
    assert json.loads(text.partition("componentSubsystems: ")[2].partition(",\n")[0]) == {"Runtime": [record]}
    diagrams = json.loads(text.partition("diagrams: ")[2].partition(",\n")[0])
    assert diagrams[-1]["type"] == "subsystem_interface"
    listed = json.loads(text.partition("\n    systems: ")[2].partition(",\n")[0])
    assert [entry["name"] for entry in listed] == [SYSTEM]
