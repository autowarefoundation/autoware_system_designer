# `autoware_system_designer_studio` — views and control over exported systems

The studio draws every view from the designer's export artifacts
(`<pkg>/share/<pkg>/exports/<system>/{deployment.json, system_structure/, launcher/, latency/}`) and the
runtime's measurement records. The designer build writes no pages; the studio renders them, live
from a loopback daemon or packed to a directory on demand.

| Package                            | Role                                                     |
| ---------------------------------- | -------------------------------------------------------- |
| `autoware_system_designer`         | design → exports                                         |
| `autoware_system_designer_runtime` | runs exports, writes measurement records                 |
| `autoware_system_designer_studio`  | views, build and launch control over exports and records |

The studio reads exports, records and run logs by file contract through the runtime's `export_tree`,
`records`, `measurement_schema`, `rates_record` and `run_log` modules; it imports nothing from the designer.

## Pack

```bash
autoware-system-designer-studio pack -o /tmp/studio \
    [--install-root install] [--system TypeAlpha] [--record-dir DIR]
xdg-open /tmp/studio/index.html
```

`pack` writes the site of the selected systems (default: all) with its bundle. Data travels as
scripts, so the directory opens from `file://` and can be copied anywhere. Pack only rewrites a
directory it wrote itself (marked by `.autoware_system_designer_studio`) or an empty one.

## Site layout

```text
index.html                                         opens the system shown last, else the first one
assets/{css,js}/...                                web bundle
systems/<package>/<system>/index.html              workbench; ?activity=explore|launch|replay|build opens that activity
systems/<package>/<system>/config.js               workbench config
systems/<package>/<system>/icon.svg                the system's icon
systems/<package>/<system>/data/<mode>.js          system_structure/<mode>.json with vis guides attached
systems/<package>/<system>/data/<mode>_latency.js  newest system measurement of the mode, else the exported reference
```

Links are relative, so `serve` and `pack` produce the same pages.

A system's icon is `<System>.icon.svg` beside its `<System>.system.yaml`; a system without one gets
a default tile with its monogram, coloured by its id.

## Web bundle

`web/` holds plain scripts (no build step, `file://` compatible) under the `SD` namespace and one
stylesheet per area; `pages/assets.py` declares the load order of each page.

| Path                               | Role                                                                                   |
| ---------------------------------- | -------------------------------------------------------------------------------------- |
| `js/core/`                         | `SD` namespace, page events, theme, editor links, selection store, daemon client       |
| `js/diagrams/`                     | `DiagramBase`, the three diagram modules (registered on `SD.diagrams`), `SD.wiring`    |
| `js/inspector/`                    | info panel of the selected element                                                     |
| `js/shell/`                        | workbench frame: activity registry and rail, system menu, panel layout, status bar     |
| `js/widgets/`                      | building blocks activities share: controls, main view, terminal, namespace tree, marks |
| `js/activities/<id>/`              | one directory per rail activity: its parts, then `index.js` registering it             |
| `js/pages/`                        | page drivers                                                                           |
| `css/tokens.css`                   | colours (light/dark) and run-state tokens; every other stylesheet reads them           |
| `css/shell.css`, `css/widgets.css` | the frame and the shared widgets                                                       |
| `css/activities/<id>.css`          | the activity's own styles                                                              |

An activity of the workbench owns one view per slot, shown and hidden together: its options in the
side panel, its content in the main area and, when it selects elements, the inspector. The rail
lists the main views of every activity in captioned groups: Analyze, Launch, Monitor, Test, Experimental. The top bar holds the system
selector, which holds the mode, which every activity reads, and the debug level, then the launch bar; other selections
live in the activity that uses them, as store keys mirrored in the URL. The system selector shows the
system name and lists the systems of the site by package, each with its icon; a system opens on the rail item shown.
The mode and debug level open a matrix of the modes by the debug levels, the debug columns shown when a mode
offers more than one level, each marking what its level runs: debug nodes, debug topics over the domain bridges. A cell takes a level at or below the one the
mode was built at (store key `debug`, empty for the built level): the node and logic diagrams fade
what that level does not run, whether the mode was built at it or a launch lowers it, debug nodes and their links at `off`, the bridge entries carrying
debug connections only at `local` and `off`, and a launch runs at it.

| Activity | Rail items                                                   | Side panel                                                                              | Main area                                                                                                                                      |
| -------- | ------------------------------------------------------------ | --------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| Explore  | Diagrams: Nodes, Logic, Sequence (`?diagram=`)               | diagram controls, component list with depth per component, entity search, link switches | diagram canvas with the image download (PNG, SVG) in its corner; inspector shows the selected element, else the system and its definition file |
| Launch   | Launch: Control; Monitor: Logs, Topics, Resources (`?view=`) | none                                                                                    | the view of the mode                                                                                                                           |
| Replay   | Replay                                                       | scope tree (`?scope=`)                                                                  | boundary, bag match, configuration, run (daemon)                                                                                               |
| E/E      | Wiring, Flows (`?ee=`)                                       | architecture, highlight, flows, environments                                            | wiring or flows diagram; inspector shows the selected element                                                                                  |
| Build    | Build                                                        | target, compute unit, start; job list (daemon)                                          | log of the selected job (`?job=`)                                                                                                              |

The E/E activity draws an E/E architecture the system is declared for (`?architecture=`) from the
record in the system's `deployment.json`, laid out from the record alone. Devices hosting an
environment form the middle row, each with the interfaces its connections leave by; a device made
of parts shows them inside. A switch or router joining several of them is a rail above the row,
with the devices reached only through it over the rails. Buses and links between the hosting
devices run under the row, and every other device hangs below the device it is wired to. Each
connection carries its capacity, a dash where the description gives none. The side panel's
highlight lights, with `?highlight=sync`,
the paths of the time sync domains from each grandmaster to its members (`?domain=` for one), and
with `?highlight=networks` the connections each network is carried by, those whose endpoint
interfaces are attached to it (`?network=` for one, with its subnet, VLAN, traffic and attached
interfaces in the inspector); the inspector of a connection names its networks.
Compute units are listed per environment in the side panel and in the inspector of a device. An
architecture without connections is drawn with its devices joined by their networks. With the
analysis of the top bar's mode, the inspector of a connection gives its load and lists the flows
on it, each a link to the flow on the flows diagram.

The Flows diagram (`?ee=flows`) draws the flows of the mode over the wiring they take. The compute units sit
inside their devices; each device carries on its edges the ports (interfaces) its flows leave and
enter by and the switches it holds, with the device's own port to such a switch before the units.
The switches and buses between devices stand beside them and the peripheral hardware beyond,
hardware traffic on the left and the topics between units on the right. A peripheral lies level
with the port it reaches the devices by, the peripherals bound to one device are rows of that
device's box with one line per interface they send by, and a peripheral's flow ends on the gateway
port of the node that drives it. A peripheral that reaches a unit by several interfaces has a row
and a line per interface, each at the rate of that interface. An interface of a peripheral's device
sends its rate once, to every unit that takes it: its line and a bus carry that rate once, however
many flows share it. The peripheral focused in the Explore activity (`?peripheral=`) stays marked,
and lights its flows while nothing else is selected.
Every stretch of a flow's way (a link, a tap of a bus, the way inside a device or through a
switch) is one line per direction with its rate. The diagram reads as a Sankey diagram:
a line is as wide as the bit rates of its sources together on a linear scale, so the
lines that merge at a point add up to the line that leaves it; a line takes the room of its rate
there and is drawn at a least width; their ends stack side by side at the point, the lines into its box
apart from those out of it, which a port shows as a bar of the height of the stack. A source keeps a band
of its own inside every line, the share of its rate of the line's width, in the order the lines before it bring the sources. A line between two columns is a band of its width in height, and a
line between two points of one edge (the ways through a switch with its ports on one side, a link
between two ports of the device column, the dashed line between units of one device) turns in a
channel of its own, so lines cross only at right angles; the ways through a switch keep further
apart and turn by wider corners. The legend under the diagram shows sample lines at the widths and the zoom
the diagram draws them at: a line at the rate nine in ten of the rated lines stay within has a
fixed width, the others the share of their rate of it, with a least width, so a few busy lines
leave the rest their width. The wheel with Control held zooms either diagram about the pointer. A line without a known rate is pale and units of one device are joined by a dashed line. A link
is marked from 70 % of its capacity in one direction, and the taps of a bus from 70 % of its
capacity by all its senders together. A flow without a route on the
wiring joins its ends directly. Selecting a flow (`?flow=`, listed busiest first in the side
panel), a unit, a device, a switch, a port of a device, a peripheral, a gateway port, a bus or a
line lights the flows concerned: each line they go over turns pale at its full width and the bands
of the sources of those flows are filled, the label giving their rate over the total, while the rest dims;
width stands for the rate alone. The fill is coloured by direction, one colour for the flows away
from the selection and another for those towards it: the flows from and to a unit or a device, the
way of each flow up to a switch or a bus and on from it, the flows out of and into the device of a
port. Of a flow with several routes, a switch, bus, port or line lights the routes it is on. A line names its two directions from its unit, else its device port, else its peripheral;
the inspector shows what each colour stands for. Escape drops the selection. The
inspector of a line lists per direction its rate, utilization (of a tap, that of its bus) and flows
with the share of each,
that of a flow its topics with their frequency (bit rate only when measured), and that of a unit
its flows in and out. The mode's newest system measurement
rates the topics between units: each takes the load its publishing nodes on the sending unit put out over the measurement's
window, message bytes without protocol overhead, and the connections add those flows to their load;
a record with peak loads adds the peak of each topic, and to a flow the sum of its topics' peaks, a
bound its own peak stays under;
a check in the side panel takes the rates off, with the count of measured topics beside it and the
reading of the rates in its tooltip.

The node diagram is drawn on a canvas from a scene (`SD.nodeScene`): the boxes, ports, links and
texts of the laid-out graph as flat marks in one coordinate space, each with the least zoom it
is drawn from. A frame draws the marks in the viewport that are large enough to read; under that
size the ports of a box side are one bar, a name is a label of fixed size on screen, and a dash
pattern is a faint line. The topic stars and observation lines of a selection are an SVG layer
over the canvas. The layout runs in stages: each component, an entity directly in the system or
in a compute unit, is laid out alone, several side by side on workers, and the system then places
the components as boxes of that size. The layouts are cached per component, so a change of depth
lays out the changed component and the system only, and the drawing is redrawn in place: the
selection stays, and the changed component stays where it was on the screen.

A click selects a box, a port or a link and lights what it connects to; the marks outside the
selection sink behind it, and marks move along the lit links towards their ends ("Flow" under
"Links" in the side panel, `?flow=1` or `0`, off under the reduced-motion preference). A selected box lights
1, 2, 3 or all hops up and down ("Trace hops", keys `[` and `]`), each hop paler than the one
before. A double click on a box opens its inside or closes it, which sets the depth of its
component. A pointer resting on a mark shows its card: name, topic, message type and what is
measured on it. The search of the side panel fades every mark the words typed do not all match: the
name, path, package, compute unit and domain of a box, the name, topic, message type and domain of a
port and a link; under the entities found it lists the topics, message types and compute units that
stay, and a click on one searches for it. A map of the whole drawing in the upper right corner, sized with the diagram down to a least
size, frames the part in view, and a press or drag on it moves the view. Keys: F or 0 fits the
drawing, + and - zoom, the arrows move the view, Escape drops the selection.

The node diagram draws the same loads on request (`?loads=1`, "Loads" under "Links" in the Explore
side panel, offered while the mode's measurement holds message sizes): each link takes
the width of the bit rate of the output published into it, or of its topic where it leaves a
module, on a log scale of a step per decade from 10 kbit/s to 10 Gbit/s; a link without a measured
rate is pale, and a highlight changes its colour only. A box drawn without its inside shows a gauge
along its bottom on the same scale, the bit rate into it on the left and out of it on the right,
each the sum of its rated ports; the cards of boxes and ports state the rates, and the marks on a
lit link move faster the higher its bit rate. The diagram is fed the rates beside the system structure, as a map of
`<node path>|<topic>` to bit/s (`SD.linkLoad`); the structure data is not changed.
It marks the links measured on agnocast the same way (`?transports=1`, "Agnocast" under "Links",
offered while the measurement holds one): a filled dot at the start of a link on
agnocast, a hollow one on a link bridged to ROS or standing for links of several transports, and the
transports in its card and the inspector (`SD.linkTransport`). A link the measurement saw on ROS
keeps its colour; a topic link whose two ends it did not see is pale and reads "not seen".

The launch bar is the Launch activity's part of the top bar, shown on every activity: its drawer
toggle, with a daemon launch of every unit of the shown mode and deploy and shutdown of every
launched unit, and the launch state of the system with its mode, followed by that of each compute
unit. The state is of the mode launched, whatever mode is shown. The drawer holds the deploy, the launch options, the RViz start, and one row per
compute unit with the unit's controls. "Launch commands" in the drawer opens a popup with the
command of each unit, by launch method (designer runtime or XML launcher).

A subsystem launches as one unit named after it, run alone under the designer runtime. The drawer
then also holds a field per launch argument; an empty field keeps the argument's default, and the
values set are kept per subsystem and shown in the launch commands.

Launch has three main views. Control is the treemap of the
mode, every block coloured by its live member state and marked, before its name, with the state, a
busy log and, on a node, its restart count, its resource levels and an A when it runs on agnocast;
the unit's head counts its members on agnocast. Launch and Shutdown of each compute unit (and the
measurement window of a session whose runtime preloads the tracer) are in the unit's head bar;
"Start system measurement" records latency, message sizes and stamp ages; the launch option
"Start system measurement once stable" starts it once every member started and every design node
with an output published, or no new node published for 30 s (at most 600 s). The head bar shows
the record state and times, then its analysis, which runs in its own process after a shutdown. A unit served by a peer daemon shows that daemon
beside them, by its SSH destination or else its address, coloured by the link state and marked when
the peer differs from this daemon; an `unreachable` unit offers no control until its daemon answers
again, except Forget, which drops the session that daemon last reported so the system can run another
mode. The status bar counts the connected peers and names the units of the others. Every declared unit has its own
section, a head alone when the mode places no node on it; a launcher of an undeclared unit gets the
same controls in a row above the map. A bar between the head and the map holds the selected
entity and the only actions on a launched member: Stop, Restart and Kill of a node outside a
container, each in the member states it applies to while the session of the mode is connected, sent
with `exact` so they reach that member alone; each is confirmed in the bar. A composable
node links to its container there, and a module has no actions. Logs is the member tree beside the
selected member's log, read only. Topics is one row per topic of the mode: the design's publisher,
subscribers and declared rate (the output port's `frequency_hz`, with the system monitor's
`warn_rate_hz` and `error_rate_hz`), beside the publish rate, mean callback time and mean communication time the
runtimes count. A row's status is `silent` (no message), `error` or `slow` (below the declared
error or warn rate, else below 0.8 of the rate), `fast` (above 1.25 of it), `ok`, `once` (declared
to publish once), `intra` (intra-process only, which rcl does not count), `new`, `unseen` or
`offline` (every node of the topic on a unit that is not running). The list is one of three: Nodes,
the nodes in their namespace tree, each with the worst status of its outputs (else of its inputs);
Topics, the topic rows in the topic namespace tree; Table, the topic rows flat. Above the Nodes and
Topics lists a viewer draws the selected one left to right: a node with its ports between the
topics it subscribes and the topics it publishes, each with its status, rate, declared rate, type
and the node's own communication or callback time; a topic's detail between its publishers
and its subscribers, each with its own rate and time. Nodes are square blocks and topics
rounded tinted ones. A port of role `server` or `client` (else of a `/srv/` type, on an export
without roles) is a service: status `service`, no rate, since its calls are not counted. Services
sit in a Services group under the topic tree, below the topics on each side of a node as Client
and Server, dashed and of another tint, and a selected service is drawn between its server and its
clients. A topic card opens the topic in Topics, a node card the node in Nodes. The groups of a
tree start closed at the top and open below it, the Services group open with its sub-groups closed.
The view opens on the list of the selection with its row unfolded, and a port selected on an
Explore diagram selects its topic (the store's `topic`) in Topics. The view follows the rates of every connected session of the mode while shown, and
keeps the last rates of a launch that ended until its unit is launched again. A selector beside the
Topics title shows a past run of the mode instead, from the rates record in its log directory, over
a span brushed on a strip of the run's event density (counted events per second per 10 s sample
interval, scaled to the peak): the whole run at first, then any span between two samples. Topics, nodes and endpoints on agnocast carry an A, hollow for
a topic with endpoints on ROS too, whose messages the bridge carries. The Sizes & ages
switch of the Topics toolbar adds the mean message size, bandwidth and stamp age columns; it asks the
runtimes for size sampling and stamp ages, which run inside the nodes, only while it is on and the
view shows the live sessions, and is never remembered. Resources is the map sized by each process's CPU, memory or
GPU memory over a window of 5, 10, 30 or 60 s (CPU in cores, memory as RSS with the peak and PSS in
the tooltip), laid out again once per window (at most every 10 s); nodes under 0.2 % of their unit
gather in one low block per module, and a unit's head carries its host's CPU, RAM and GPU load.
A composable node has no process of its own, so its container's block holds its use. The Control
map marks each process's block with its resource levels: a letter (C, M, G) and up to three bars,
from 0.25 / 0.5 / 1 core of CPU and 2 / 5 / 10 % of the device's memory or GPU memory, none below
the first.
The resource readings run only while the Control or Resources view is shown. All four select the
store's `entity`, and a double click on a node of the map opens it in Logs.

An activity is one `SD.workbench.registerActivity(def)` call from its `index.js`, with its parts
attached to `SD.activities.<id>` by the scripts before it. `def` names the activity (`id`, `title`,
`icon`, `order`), its rail group (`group`) and main views (`views(config)`, each a rail item under
one store key), its daemon needs (`daemon`, `requires`), whether it owns side-panel options (`side`)
and an inspector view (`inspector`), what it adds to the status bar (`status(store)`), its part of
the top bar (`bar(slots, ctx)`, filled at startup), and `mount(slots, ctx)`, called on
first show with `{ side, main, inspector? }` and `{ config, store, daemon }`. `mount` may return
`{ show(), hide() }`: `show` runs on every later show, `hide` when another activity takes over. Adding
an activity is that directory, its stylesheet and one entry in `pages/assets.py` `ACTIVITIES`.

## Serve

`serve` renders the studio from the exports of an install tree per request, over HTTP, together
with a request API and an event stream that build, launch and live monitoring extend. It imports no
ROS module, so its `bin/` copy runs without any setup script sourced.

```bash
autoware-system-designer-studio serve \
    --install-root install \       # default: first COLCON_PREFIX_PATH entry
    --record-dir ~/records \       # measurement records (default: records/ of the config root)
    --bag-dir /data/bags \         # where the bag of a dropped file is searched, beside the replay logs (repeatable)
    --log-root /data/asd_logs \    # run logs: launch/, replay/ (default: /tmp/autoware_system_designer_logs)
    --config-root ~/asd \          # kept files: records/, replay_setups/ (default: ~/.autoware/system_designer)
    --port 8780 \                  # 0 picks a free port (default: the environment's daemon port, else 8780)
    --ee-architecture TypeAlphaBridge \  # E/E architecture the systems are deployed on, see E/E architecture
    --environment ecu_a/host \     # execution environment of the architecture this daemon runs in
    --workspace . \                # colcon workspace builds run in (default: install parent holding src/)
    --compute-unit main_ecu \      # units local to this daemon (repeatable; default: the environment's, else every onboard unit)
    --peer sub_ecu=http://127.0.0.1:8782 \  # daemon serving another unit (repeatable), see Peers
    --peer-cert daemon.pem \       # certificate (and key) identifying this daemon to its peers
    --peer-ca peer_ca.pem \        # authority whose certificates identify the daemons to each other
    --peer-listen 192.0.2.21 \     # address the main daemon reaches this one at (default: the environment's)
    --peer-plain \                 # peers on other devices over plain HTTP, in place of --peer-cert/--peer-ca, see Peers
    --peer-main 192.0.2.11 \       # address the main daemon connects from, the peer listener's only client (default: the main environment's)
    --peer-ssh sub_ecu=sub-ecu \   # SSH destination a peer on 127.0.0.1 is forwarded from
    --ssh-config ~/asd/ssh_config \  # SSH configuration of those forwards (default: the user's)
    --site-file bench.site.yaml \  # architecture, environment, peer bindings and startup launch of a site (default: $AUTOWARE_SYSTEM_DESIGNER_SITE_FILE)
    --startup-system demo_deployment:Demo \  # system launched once the daemon serves, see Startup launch
    --listen 192.0.2.11 \         # address of the device the studio is also served on for monitoring, see Network listener
    --env-script install/setup.bash \  # sourced once into the environment launch jobs run in
    --rviz-config autoware.rviz    # opened by rviz.start (default: autoware_launch's autoware.rviz)
```

Open `http://127.0.0.1:8780/`. Pages follow the [site layout](#site-layout) and reflect the exports
as they are at each request, so a finished build shows on reload. The workbench Build activity
starts, follows and cancels builds. Nothing else of the install tree is served.

| Route              | Content                                                                                                      |
| ------------------ | ------------------------------------------------------------------------------------------------------------ |
| `GET /`            | Site entry, opening the system shown last                                                                    |
| `GET /<site path>` | Page or data script of the [site layout](#site-layout)                                                       |
| `GET /assets/<f>`  | Web bundle shipped with this package (`css/`, `js/`)                                                         |
| `GET /api/health`  | Daemon status, including `workspace`, `record_root`, `restart_required`, `heartbeat_s`, `peers`, `startup`   |
| `GET /api/systems` | Exported systems: modes, compute units with their status, build scripts per mode, deploy variants, page URLs |
| `GET /api/jobs`    | Jobs, newest first                                                                                           |
| `GET /api/launch`  | Launch sessions with their members                                                                           |
| `GET /api/events`  | Server-Sent Events with daemon-wide sequence numbers as event ids (topics below)                             |
| `POST /api/rpc`    | Request envelope `{"id", "method", "params"}` for any method below                                           |

| Method                                            | Params                                                                                                                                  | Result                                                  |
| ------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------- |
| `health`                                          | -                                                                                                                                       | Daemon status                                           |
| `systems.list`                                    | -                                                                                                                                       | Exported systems                                        |
| `jobs.list`                                       | -                                                                                                                                       | `{"jobs": [job]}`                                       |
| `jobs.get`                                        | `job`, `since` (log seq, default 0), `limit`                                                                                            | `{"job", "log": {"first_seq", "lines"}}`                |
| `jobs.cancel`                                     | `job`                                                                                                                                   | job                                                     |
| `build.start`                                     | `system` (`<pkg>:<name>`), `target`, `mode`, `compute_unit`                                                                             | job                                                     |
| `launch.start`                                    | `system`, `compute_unit`, `mode`, `deploy`, `args`, `policy`, `measure`, `respawn`, `debug_level`, `agnocast`, `rclcpp_nodes`, `launch` | session                                                 |
| `launch.status`                                   | `compute_unit` (optional)                                                                                                               | `{"sessions": [session]}`, members included             |
| `launch.stop`, `launch.restart`, `launch.kill`    | `compute_unit`, `pattern`, `exact` (optional: the member named `pattern` only)                                                          | `{"members": [path]}` acted on                          |
| `launch.follow`                                   | `compute_unit`, `path`, `system` and `mode` (optional: the session of that mode)                                                        | `{"path", "out": [lines], "err": [lines]}`              |
| `launch.unfollow`                                 | `compute_unit`, `path` (optional: every follow), `system` and `mode` (optional)                                                         | `{"released": [path]}`                                  |
| `launch.runs`                                     | `system` (optional)                                                                                                                     | `{"runs": [run]}`, newest first                         |
| `launch.run`                                      | `run`                                                                                                                                   | run with `members: [{"path", "slug"}]` and `moved`      |
| `launch.run_tail`                                 | `run`, `member` (its directory name)                                                                                                    | `{"run", "member", "out", "err"}`                       |
| `launch.run_rates`                                | `run`, `start`, `sample`, `span_s` (optional: the span between two sample numbers)                                                      | run with `moved`, `times`, `density`, rates of the span |
| `launch.shutdown`                                 | `compute_unit`                                                                                                                          | `{"shutting_down": true}`                               |
| `measure.start`, `measure.stop`, `measure.status` | `compute_unit`                                                                                                                          | `{"state", "message"}` of the window                    |
| `monitor.follow`, `monitor.unfollow`              | `compute_unit`, `client` (optional: the caller's name)                                                                                  | `{"interval_s"}`, `{"released"}`                        |
| `monitor.sample`                                  | `compute_unit`, `interval` (seconds, default 1, at most 20)                                                                             | rates over the interval                                 |
| `monitor.options`                                 | `compute_unit`, `client` (optional), `sizes`, `ages` (optional booleans)                                                                | `{"sizes", "ages"}` the runtime reports                 |
| `resources.follow`, `resources.unfollow`          | `compute_unit`, `client` (optional: the caller's name)                                                                                  | `{"interval_s"}`, `{"released"}`                        |
| `resources.sample`                                | `compute_unit`, `interval` (seconds, default 1, at most 20)                                                                             | resource use over the interval                          |
| `rviz.start`                                      | -                                                                                                                                       | job                                                     |

| Event topic       | Data                                                                                                              |
| ----------------- | ----------------------------------------------------------------------------------------------------------------- |
| `hello`           | Sent first on each stream; no replay, so clients resynchronise by request                                         |
| `heartbeat`       | `{"time"}`                                                                                                        |
| `job`             | Job record on every state change                                                                                  |
| `job.log`         | `{"job", "first_seq", "lines"}`, contiguous log lines                                                             |
| `systems.changed` | A build rebuilt an export package (`finished` once its build finished), or a peer changed; re-read `systems.list` |
| `daemon`          | `{"restart_required": true}`, or `{"peer": peer}` on a change of a peer                                           |
| `launch`          | Session view (without members) on every change of a launch                                                        |
| `member`          | `{"compute_unit", "system", "mode", "path", "state", "detail", "time", "restarts", "respawns"}`                   |
| `member.log`      | `{"compute_unit", "path", "stream", "lines"}`, new lines of a followed member                                     |
| `member.activity` | `{"compute_unit", "system", "mode", "window", "rates": {path: bytes/s}}`, output growth per window                |
| `monitor`         | `{"compute_unit", "system", "mode", "interval_s", "nodes": [{"node", "inputs", "outputs", "timers"}]}`            |
| `resources`       | `{"compute_unit", "system", "mode", "interval_s", "host", "gpu", "members": {path: use}}`                         |
| `records.changed` | `{"system", "mode", "record"}`: a new system measurement of the mode is complete                                  |

Responses use one envelope: `{"ok": true, "result": ...}` or
`{"ok": false, "error": {"code", "message"}}`, with `id` echoed on `/api/rpc`. Error codes are
stable strings (`bad_request`, `forbidden`, `not_found`, `method_not_allowed`,
`unsupported_media_type`, `payload_too_large`, `unknown_method`, `invalid_params`, `conflict`,
`refused`, `unavailable`, `internal`), each mapped to one HTTP status. Compute unit `status` is
open-ended; current values are `available`, `running` (an available unit with a launch active),
`remote_unsupported` (an onboard unit of another daemon that is not bound as a peer, or that the
bound peer does not serve), `unreachable` (the unit's peer does not answer), `offboard` and
`unsupported`.

Access rules: the loopback listener binds `127.0.0.1` only (a [network listener](#network-listener) and a
[peer listener](#peers) take an address of the device); the `Host` header must name it (`127.0.0.1:<port>`
or `localhost:<port>`); API requests the browser marks cross-site are refused; `POST /api/rpc` needs
`Content-Type: application/json` and an `X-System-Designer-Client` header, and a present `Origin`
must be the daemon's own. Request heads are capped at 16 KiB and bodies at 64 KiB.

### Jobs and builds

A job is one supervised child process in its own process group, stdout and stderr merged into a
ring of the last 5000 numbered lines. One job per key runs at a time (`conflict` otherwise); the
last 20 finished jobs stay listed. Cancel sends SIGINT to the group, SIGTERM after 10 s and SIGKILL
5 s later; daemon shutdown cancels every job. Job `state` is `running`, `succeeded`, `failed` or
`cancelled`.

`build.start` runs `colcon build` in the workspace against the served install tree
(`--install-base`, `--merge-install` for a merged tree). All builds share one key, since colcon builds
of one workspace cannot overlap.

| `target`     | Packages                                                                                                       |
| ------------ | -------------------------------------------------------------------------------------------------------------- |
| `deployment` | `--packages-select <pkg>` of the export package (regenerates the export)                                       |
| `workspace`  | `--packages-up-to` the packages of `build_scripts/<mode>/build_<compute_unit>.sh` (default mode: the system's) |

The generated script is parsed, not executed; package names are checked. `compute_unit` must be
available on this daemon. Job `detail` holds `packages` (selection), `built_packages` (from
colcon's `Starting >>>` lines) and `finished_packages` (from its `Finished <<<` lines). When a build rebuilds `autoware_system_designer_studio` or
`autoware_system_designer_runtime` inside the install tree this daemon runs from, the daemon keeps
running its loaded code and reports `restart_required`.

### Replay

The Replay activity prepares a deterministic replay of the runtime (`autoware-system-designer-replay`,
see the runtime README) on any page and runs it where a daemon serves the page. Its side panel is the namespace tree of the mode with a
checkbox per entry: a checked entry selects every launched node at or under its path, and the
selection is kept as the fewest such paths (`?scope=`, comma separated), the runtime's `--scope`.
A node placed at a module's own path has an entry of its own below that path, named `<path>/<name>`.
Containers of the selected composable nodes join the scope: their entries are checked and locked.
With a daemon, **saved setups** sit above the tree: a setup is the shown replay saved by name
(system, mode, deploy, bag path, configuration, the bag topic each input resolved to, the recorded
outputs and run options) as `<name>.yaml` in the replay setups of the config root (see Storage), and
loading one shows it again, switching the mode and deploy it names. The recorded list decides the
outputs on load: a boundary output missing from it stays unrecorded. The Rosbag "Browse" button
picks the bag on the daemon's host with a path selector.

The top of the main area keeps the scope diagram, at a height set by dragging the divider below it
(kept across visits). The diagram is drawn from the boundary the runtime computes, by topic:

- the **replay boundary** is a frame around the scope's nodes and containers, nested in one box per
  namespace (a namespace holding only one namespace shares its box), the outer a box the larger its
  label. Nodes and boxes take the colours of their component, as on the node diagram. Each node
  shows its topic ports, joined where one node of the scope publishes what another reads;
- each **boundary input**, a topic a node outside the scope publishes, is a chip on the left side of
  the frame, joined to the ports that subscribe to it and coloured by its match against the bag;
- the **bag** block left of the frame lists the recorded topics that feed the scope, each joined to
  the input it feeds and named by its last two segments while the input bears the same name. A topic recorded under another name than its input is a remap, drawn dashed;
- an **output** port of a node is filled where its topic is recorded: a boundary output unless left
  unrecorded, a topic internal to the scope once chosen. The boundary outputs are not drawn.

A click on an input chip or its bag topic lists the sources of the input: the bag topics of its type
(choosing one recorded under another name remaps it onto the input), and for an input the bag lacks,
leaving it unfed or accepting it unfed. A click on an output port of a node toggles the
recording of its topic. The pointer on a port, chip or bag topic lights
the whole topic. The diagram follows every change of the scope, bag and choices: a view the viewer
zoomed or panned keeps the boundary frame in place, an untouched one is fitted again.

Below it, the **Bag** block takes the bag whose topics the boundary is matched against:

- files dropped on the view or picked with "Open file": a `metadata.yaml`, or `.mcap` files, whose
  topics, types and message counts are read in the page from their summary sections; the splits of
  one bag are read as one, their counts summed. A dropped directory gives its `metadata.yaml`, else
  its `.mcap` files. Compressed messages and chunks leave the summary readable; a file compressed as
  a whole (`.mcap.zstd`, `.db3.zstd`) and a `.db3` file are not read in the page: with a daemon the
  bag is found and read by its path, without one the page asks for the `metadata.yaml`. A browser
  gives no path of a dropped file: a daemon finds it by the file's name and size (`replay.find`),
  else the path for the command is typed in the Bag field;
- a path or `file://` URI dropped as text, or typed: it fills the Bag field and, with a daemon, is
  read there ("Read"). The path is absolute (`/...`, `~/...` or a `file://` URI): a relative one is
  refused, by the page and by the daemon.

Then comes the **Inputs and outputs** block, one scrolled column of inputs, outputs and services
with the same choices as the diagram:

- **Inputs**: the boundary inputs with their match against the bag, those not fed (not in the bag,
  recorded with another type, without publisher) first, and after them the topics of the bag a
  replay feeds beside the inputs (the runtime's `ambient_inputs` and the `companions` of the
  inputs), which have no source to pick. Each input has a pulldown of its sources:
  the bag topics of its type (any bag topic for an input of no design type), one recorded under
  another name remapping it, and for an input the bag lacks, leaving it unfed or accepting it unfed.
  "Accept unfed" at the head accepts every input not in the bag.
- **Outputs**: the boundary outputs, recorded unless unchecked (`skip_outputs`), then the topics
  internal to the scope, recorded once checked (`outputs`). The checkbox at the head clears every
  topic, or checks them all once none is, so one click replays without recording.
- **Services leaving the scope**: service ports whose other side is outside, unaccepted clients
  first, each accepted once checked.

Below them are the replay configuration these choices and the run options give (`scope`, `remap`,
`accept`, `outputs`, `skip_outputs`, `lead_in`, `driver`), the one a run through the daemon gets,
to copy or download as `replay.yaml`, and the pre-flight and replay commands on the mode's structure
file with the bag path typed in the Bag field and the deploy of the top bar.

With a daemon, "Read" reads the topics of the bag at the typed path (`replay.bag`), from its
`metadata.yaml`, else from the storage file the path names; reading writes nothing into the bag. The Run
block starts the replay as a job (`replay.start`): "Pre-flight" checks the bag against the boundary
and stops, "Run replay" replays the scope, over the first seconds of the bag when a duration is
given and with the outputs kept as the reference when asked. "Driver settings", folded under the run
options, lists the driver settings of the runtime (`replay.settings`) with their descriptions; an
empty field shows the default and leaves it to the run, a value goes into the run's configuration
(`driver`). The block shows the selected replay
job: its outcome (pre-flight passed or failed, outputs match or differ from the reference, no
reference yet, saved as the reference), the counts of the run, the pre-flight and endpoint problems,
the violations of the granted order, the topics that differ, the run directory and the job's log.

`replay.bag` takes `path` (an absolute path or `file://` URI of the bag directory or one of its
files; `invalid_params` for a relative one); its result names the `path`, the `storage`, the time
span, the `topics` and where they were read from as `metadata` (`file` or `storage`).

`replay.settings` gives the `driver` settings of the runtime: the `name`, `unit` (`s` or `count`),
`description` and `default` of each.

`replay.find` takes the `name` and `size` (bytes) of a bag file and `directories` to search, and
gives the `path` of the newest such file under them, under the daemon's `--bag-dir` directories or
under the replay logs of the log root, four levels deep at most. The page calls it for a file dropped or opened without a path, with the
typed path and the directories of the bags it read by path before (kept by the browser), then reads
the bag at the path found.

`replay.start` takes `system`, `mode`, `bag`, `deploy`, `scope` (design paths), `remap` (recorded
topic to fed topic), `accept`, `outputs`, `skip_outputs`, `lead_in`, `driver` (driver setting to
value), `check`, `save_reference`, `duration` and `domain_id`. The
daemon writes the configuration into a new run directory `<log root>/replay/<stamp>` and runs the
replay command of the launch environment on it; one replay runs per daemon (`conflict` while one
runs), and `jobs.cancel` ends it. The job's `detail` names the `run_dir` and, once the job ended,
carries the pre-flight `problems`, the `fed` and `recorded` topics, the `result` counts and the
`verdict` from the run's replay files. A replay shares its ROS domain with the units launched on the
daemon, which would answer the scope's requests and feed its topics: while one is launched, a
replay without a `domain_id` of its own answers `conflict` (a pre-flight starts no node and runs).

`replay.setups` lists the saved setups (`<config root>/replay_setups`): their `name`, `modified`
time, `system`, `mode` and `scope`, or the `error` of one that does not read. `replay.setup.get`,
`replay.setup.save` (with the `setup`) and `replay.setup.delete` take its `name` (letters, digits,
`_`, `.`, `-`). A setup holds `system`, `mode`, `deploy`,
`bag`, `config` (the replay configuration: `scope`, `remap`, `accept`, `outputs`, `skip_outputs`,
`lead_in`, `driver`), `inputs` (each boundary input to the bag topic it is fed from, `null` when accepted
unfed), `recorded` (the outputs recorded) and `run` (`duration`, `domain_id`, `save_reference`).

`fs.list` lists one directory for the path selectors: `path` (absolute; its nearest existing
directory, else the home directory), `files` (list files too) and `hidden` (names starting with
`.`). Its result names the `path`, the `parent`, whether the directory holds a rosbag (`bag`) and the
`entries`, directories first, each directory with `bag`, each file with its `size`.

`fs.list`, `replay.bag` and `replay.find` reach every directory and file the daemon's user can read:
the daemon restricts them to no root, so whoever reaches it (its loopback port, or a forward to it)
lists them.

### Storage

The daemon writes under two roots, each function in a subdirectory of its own:

| Root        | Default                              | Subdirectories                                                |
| ----------- | ------------------------------------ | ------------------------------------------------------------- |
| log root    | `/tmp/autoware_system_designer_logs` | `launch/` launch runs, `replay/` replay runs                  |
| config root | `~/.autoware/system_designer`        | `records/` measurement records, `replay_setups/` saved setups |

A launch gets its run directory under `launch/` (the launcher's `--log-dir`) and the record root in
`$AUTOWARE_SYSTEM_DESIGNER_RECORD_DIR`; `--record-dir` or that variable set for the daemon fixes the
record root apart from the config root. The workbench settings show both roots and the
subdirectories; a root is chosen with a path selector, or set back to its default, through
`settings.set` (`log_root`, `config_root`: an absolute path,
or empty for the default); `health` (`storage`) gives the same view. Roots set so are kept in the settings file
(`$AUTOWARE_SYSTEM_DESIGNER_STUDIO_SETTINGS`, else `studio.yaml` of the user home,
`$AUTOWARE_SYSTEM_DESIGNER_HOME` or `~/.autoware/system_designer`) and used at the next start;
`--log-root` and `--config-root` win over it. The view also names the user's config directory and
the files in it that override a config file of the runtime (`user_config_dir`, `config_overrides`).

### Launch

`launch.start` runs the designer runtime launcher (`autoware-system-designer-launch`, found on the
launch environment's PATH or under the install tree's `bin/`) on the mode's system structure as a
job, one job key per compute unit, with `--compute-unit`, `--deploy`, one `--arg NAME=VALUE` per
`args` entry, `--measure`, `--respawn` (default) or `--no-respawn` and `--debug-level` as requested (a level at or below the one the
mode was built at, which the system record lists per mode as `debug_levels`), `--agnocast` or `--no-agnocast` as
`agnocast` says (left to the environment without it), one `--rclcpp-node` per `rclcpp_nodes` path, and `--control <socket>` on a private socket
under `$XDG_RUNTIME_DIR`. The daemon connects to the socket once the runtime serves it, forwards the
runtime's `member`, `member.log` and `member.activity` events and relays `launch.stop|restart|kill`
(a member `pattern`: the exact path, else, without `exact`, every path containing it), `launch.shutdown` and
`measure.*` as requests. A shutdown asked before the channel is up cancels the job. The runtime
writes its own output to `launcher.log` in its run directory, which the job's log follows.

A compute unit runs one launch at a time, and the daemon one mode of one system at a time across its
units: a start on a running unit, or of another system or mode while a unit runs, answers `conflict`.
The daemon
keeps the last session of each mode of a system on a unit, with its member states, until that mode
is launched there again; requests by `compute_unit` alone address the unit's running session, else
its latest.

Member output is tailed on demand: `launch.follow` asks the runtime to tail one member's `out` and
`err` files and answers with their current tails, after which the member's new lines arrive as
`member.log` events until `launch.unfollow`. The daemon is one runtime client, so follows are shared
by every event stream; they are released once the last stream closes, and a runtime's follows end
with its channel. Once the channel is gone, a follow answers the tails of the member's files in the
runtime's log directory (`log_dir` of the session view, from the runtime's hello), with no lines to
come.

Topic rates are followed the same way: `monitor.follow` makes its `client` a follower of a unit and
asks the runtime for its per-node rates (the tracer's counters, see the runtime README), which
arrive as `monitor` events every 2 s; `monitor.unfollow` ends that client's follow and the last one
releases them. Following twice under one name is following once, so a page follows again after its
event stream reconnected. Every follow ends with the last event stream, and a reconnected channel is
followed again. `resources.follow` does the same for the runtime's resource use (`resources` events
every second). `monitor.options` sets the tracer switches a client wants (`sizes`, `ages`); the daemon
asks the runtime for the union over its clients, drops every want with the last event stream, and
the session's `control.tracer_options` holds the state the runtime reports. A system measurement holds both on while it runs.

The Logs view follows the selected node (a composable node through its container) while
it is shown, keeps the followed log once the launcher ended and marks where it ended.

A selector beside the Logs title shows a past launch instead of the live sessions. A run is
a directory under the launch logs of the log root (`<log root>/launch`, and the parents of the
sessions' log directories) holding a `run.json`; a directory without one is not a run. The
daemon lists the runs of the system that no active session is writing, newest first, labelled by
start time, mode, deploy variant and compute unit from the manifest. A run is one runtime, so one
compute unit. A session and its
run name their launch (`launch`): a unit started while another unit of the system runs or starts the
mode joins that unit's launch, a peer's units as last reported, and the first unit opens a new one;
`launch.start` takes `launch` to name it. The Logs selector lists one entry per launch, labelled by
its first start, mode, deploy variant and compute units, and shows the members of all its runs on
one tree; the log files stay per run on their unit and are read from there. A member with a
directory in several runs of the launch, its unit started again within it, shows their tails in
start order, each under its run's label. A run naming no launch is an entry of its own. The Topics
selector lists the runs, grouped by launch. `launch.run` gives
a run's members, the manifest's member paths that have a directory, each with its directory name,
under `agnocast` those that ran on agnocast, and under `moved` the composable nodes among them that ran
as processes of their own;
`launch.run_tail` the tails of one directory's `out` and `err` files. The tree keeps the mode's
structure: members the run holds no log for are dimmed, its members outside the mode are listed
below the tree by path, and a selected member shows its tail. Run states are not recorded, so the
monitor shows none for a past run.

A session is `starting` until the channel connects, then `running`, `stopping` once the runtime
closed the channel for a requested shutdown, and `exited`; its view carries
the job, `connected`, the runtime's `control` facts (pid, `policy`, `measure_armed`, `measure`: the
runtime's `measure` event, kept after the job exited while the daemon reads the status file of an
analysis that outlives the launch), its `log_dir`,
`launch_ready` and `shutting_down`. Member records are the runtime's: `state` one of `pending`, `running`,
`stopped`, `respawning`, `failed`, `done`, `loading`, `loaded`, with a `detail` such as `pid` or
`exit_code`; the daemon adds `restarts`, the times the member was started again within the launch,
and `respawns`, the respawns among them. `policy` is `guard` (default: stop, restart, kill and shutdown are refused with
`refused` while the operation mode is autonomous or in transition) or `open`.

The Logs view lists composable nodes under their container, whose process holds
their output and whose exit they follow; a module or container shows the severest state among its
members. Failed members are listed with their error above the tree, in the order they failed, and
stay listed until the unit is launched again; one node failure shuts the whole runtime down, so
this list is what explains an exited launcher. A member whose output grows by 4 KB/s or more carries
a busy-log mark (a container's covers its composable nodes, whose output it holds), a folded entry
the mark of the busiest member within, and the selected member's head shows its rate. A member on
agnocast carries an A, on a past launch too; its tooltip names the container a composable node runs
outside of. The legend at
the foot of the tree gives each mark's shape and colour.

### Startup launch

A daemon kept by a service manager launches its compute units by itself. The launch is named by the
`startup` block of the site file:

```yaml
ee_architecture: TypeAlphaBridge
environment: ecu_a/host
startup:
  system: demo_deployment:Demo # <package>:<system>
  mode: Runtime # default: the system's default mode
  deploy: vehicle_x
  args: { map_path: /maps/site }
  compute_units: [main_ecu] # default: every compute unit local to the daemon
  policy: guard
  respawn: true # default
  debug_level: local
  agnocast: true # default: as ENABLE_AGNOCAST of the daemon's environment says
  rclcpp_nodes: [/planning/planner] # kept on rclcpp while agnocast is on
```

`--startup-system`, `--startup-mode`, `--startup-deploy`, `--startup-arg NAME=VALUE` (repeatable)
and `--startup-respawn` / `--no-startup-respawn` replace the block field by field, an argument by its name, and name a
startup launch alone when the site file has none. Once the listener is up the daemon starts each
unit as a `launch.start` request of its own, in declared order, so the units join one launch and
every rule of [Launch](#launch) holds. The units of its peers are left to their own daemons: each
daemon of a site carries its own startup launch and needs no other daemon to start.

`health` reports the startup launch under `startup`: its fields, `done`, `error` (the system is not
exported, or has no unit on the daemon) and per unit `compute_unit`, `state` (`pending`, `started`,
`failed`, `ended`), `job`, `error`, `exit_code` (of an ended launch) and `failed_members`, the `path`
and `error` of each member that failed to start or load. A unit that cannot be started is logged and
reported, and the daemon keeps serving. A startup launch runs once per daemon start; its sessions are
stopped, restarted and launched again like any other, and end with a daemon that stops. A unit whose
system and mode are launched again reports that launch. A `launch.start` of the system that leaves out
`agnocast` or `rclcpp_nodes` takes the startup launch's. Of its nodes, those the mode launches are kept
on rclcpp, in the startup launch too; the others are logged.

A launcher does not depend on the daemon that started it: its socket and a record of its launch
(`<daemon port>-<network namespace>-<compute unit>.launch.json` beside the socket) are named by the
daemon's port and network namespace, so a daemon started again on that port in that namespace after
it ended without stopping its launches (a crash, a kill) adopts each launch whose launcher still
runs, and daemons of other namespaces sharing the socket directory leave them alone. An adopted session is the same session to every
client: its job (`adopted` in the job view) follows `launcher.log` from near its end, signals the
launcher's process group and takes its exit code from the run directory's `exit_code`. The
startup launch keeps a unit whose launch it adopted, reported with `state` `running`. When a
launcher ends, by itself or while no daemon ran, the member process groups it leaves running (the
`pid` files of its run directory, started after it) get `SIGINT` and, 5 s later, `SIGKILL`.

A systemd service of one execution environment:

```ini
[Unit]
Description=Autoware System Designer daemon
After=network-online.target

[Service]
Environment=AUTOWARE_SYSTEM_DESIGNER_SITE_FILE=/etc/autoware_system_designer/site.yaml
ExecStart=/opt/ws/install/autoware_system_designer_studio/bin/autoware-system-designer-studio serve \
    --install-root /opt/ws/install --env-script /opt/ws/install/setup.bash
KillMode=process
KillSignal=SIGINT
TimeoutStopSec=60
Restart=on-failure
User=ros

[Install]
WantedBy=multi-user.target
```

On `SIGINT` or `SIGTERM` the daemon interrupts its launches, which shut their members down, escalates
to `SIGTERM` and `SIGKILL` for the launchers still running 10 s and 15 s later, stops the members
they leave and exits within about 25 s. `KillMode=process` signals the daemon alone, so a stop goes
through that sequence and a daemon that fails leaves its launches running for the restarted daemon
to adopt; with systemd's default `KillMode=control-group` every process of the service ends with
the daemon.

### Network listener

`--listen ADDRESS[:PORT]` (repeatable) serves the studio on an address of the device as well, for
monitoring by the other units of its network: `http://192.0.2.11:8781/` from any of them, the port
being the daemon's unless one is given. What a client may call depends on the listener it reaches:

| Access    | Who                                          | Methods                                                              |
| --------- | -------------------------------------------- | -------------------------------------------------------------------- |
| `monitor` | every client of a network listener           | the monitoring methods below                                         |
| `peer`    | the main daemon on a [peer listener](#peers) | those, the operating methods below, `jobs.cancel` and any policy     |
| `control` | a client of the loopback listener            | every method: also builds, replays, RViz, settings and file browsing |

Monitoring methods read the daemon or follow a launch: `health`, `systems.list`,
`systems.sources`, `jobs.list`, `jobs.get`, `launch.status`, `launch.follow`, `launch.unfollow`,
`launch.runs`, `launch.run`, `launch.run_tail`, `launch.run_rates`, `measure.status`,
`monitor.follow`, `monitor.unfollow`, `monitor.sample`, `resources.follow`, `resources.unfollow`,
`resources.sample`. Operating methods launch, stop and measure compute units: `launch.start`,
`launch.stop`, `launch.restart`, `launch.kill`, `launch.shutdown`, `launch.forget`,
`measure.start`, `measure.stop`, `monitor.options`. A method outside the caller's access answers
`forbidden`. `health` answers each caller with its `access`, the certificate subject of a peer as
its `user`, and the methods it is granted; the workbench offers what its page is granted and names
monitoring access in the status bar.

The daemon authenticates no user. Whoever launches and stops compute units reaches the loopback
listener over SSH, with a forward that keeps the daemon's port:

```bash
ssh -N -L 8781:127.0.0.1:8781 user@192.0.2.11   # then open http://127.0.0.1:8781/
```

The compute units of [peers](#peers) are monitored and operated through the daemon that has the
others as peers, so one forward to it reaches every unit.

A network listener is named in `Host` by its own address and port only, and takes the address of
one interface, never a wildcard. On a device whose daemon also keeps a [peer listener](#peers) at the
same address, as on a single network carrying both the daemons and the clients, the network listener
needs a port of its own (`--listen 192.0.2.21:8794`): one at the peer listener's address and port is
left out with an error, and the peer listener stays. An address the device does not hold yet is tried again every 5 s
while the daemon serves, and `health` lists the listeners that are up under `listeners`. A network
listener is plain HTTP: whoever reaches the address reads the member logs, the topic rates and the
design of the systems unencrypted. Every client of a network listener can hold event streams up to
the daemon's limit.

### Live monitoring

The live state of the launched members is drawn by the Launch views (Control and Resources maps,
the Logs member tree). While a window of the shown mode is not yet recorded, the sequence diagram's
measured state names its state where it has no measured chain to draw.

The daemon polls the record root while an event stream is open (one directory listing per
`<package>/<system>/latency/<mode>`, every 2 s) and publishes `records.changed` once a new record
has held its size over two polls, whether the measuring runtime was launched by the daemon or from
a shell. Explore reloads the mode's latency file on that event, so a measure window's result
reaches the sequence diagram without a page reload; `health` reports the `record_root` watched.

`rviz.start` runs `rviz2` from the launch environment as a job of its own, one per daemon
(`conflict` while it runs), on the `--rviz-config` file, else on `autoware_launch`'s `autoware.rviz`
under the environment's ament prefixes, else on no configuration. It joins the communication
domain of the launched units: the domain `id` of the launched unit its system declares first, among
those having one, else the domain of the launch environment. The workbench offers it as
"Launch RViz" in the launch bar's drawer.

Launch jobs need the ROS environment the daemon itself does without: start `serve` from a sourced
shell, or pass `--env-script` with a setup script, sourced once at start into the job environment.
Without `ROS_DISTRO` in that environment `launch.start` and `rviz.start` answer `unavailable`. RViz
also needs the display of that environment (`DISPLAY` or `WAYLAND_DISPLAY`).

### E/E architecture

An export carries the [E/E architectures](../autoware_system_designer.instructions.md) its
deployments table lists, with every compute unit bound to an execution environment. A daemon told
the architecture and the environment it runs in takes its place from them:

```bash
autoware-system-designer-studio serve --ee-architecture TypeAlphaBridge --environment ecu_a/host
```

| From the architecture | The daemon                                                                                       |
| --------------------- | ------------------------------------------------------------------------------------------------ |
| Bindings              | serves the compute units bound to its environment, over every system declared for it             |
| `daemon_port`         | listens on its environment's port                                                                |
| `main_environment`    | in that environment, has the daemons of the other environments as [peers](#peers)                |
| Network namespace     | reaches a peer sharing its own on the peer's loopback port, any other on its peer listener       |
| `--peer-plain`        | reaches the peer listeners at `http://` in place of `https://`                                   |
| Addresses             | the environment's address on a network that carries `daemon` traffic, where its peer listener is |

The same two names come from the site file (`ee_architecture`, `environment`), which the flags
replace. `--port`, `--compute-unit`, `--peer` and `--peer-ssh` and the site file's `peers` replace
what the architecture gives, unit by unit. Without an architecture the daemon serves every onboard
unit, or the ones `--compute-unit` names; an architecture or environment the exports do not hold
warns and the daemon runs without one, serving only the units `--compute-unit` names. `health` reports the place under `ee_architecture`
(`name`, `environment`, `main`, `port`, `compute_units`, `peers`, `peer_listen`, `main_address`), and

```bash
autoware-system-designer-studio environment --ee-architecture TypeAlphaBridge --environment ecu_a/host
```

prints the same record without serving. Without `--environment` it prints the architecture itself:
`name`, `main_environment`, `networks`, `devices` and every environment with its device, kind, network
namespace, address, `daemon_port`, `provides` and compute units, which is what a tool that sets the
environments up reads.

### Peers

One daemon runs per execution environment and serves the compute units in it. A daemon given the
others as peers serves their units as well, so a client talks to it alone:

```bash
autoware-system-designer-studio serve --port 8781 --compute-unit main_ecu \
    --peer sub_ecu_1=http://127.0.0.1:8782 --peer sub_ecu_2=http://127.0.0.1:8783
```

A binding names a compute unit and the address its daemon answers on: `http://127.0.0.1:<port>` for a
daemon of this network namespace, `https://<address>:<port>` for the peer listener of a daemon on
another device, `http://<address>:<port>` for it with [plain peers](#plain-peers). A peer checks `Host` like any daemon, so a loopback address is the peer's own port or a
forward that keeps the port, and never the port of the daemon given the binding. Bindings come from the
[E/E architecture](#ee-architecture) when the daemon is given one, and from a site file; a site
file's binding replaces the architecture's, a `--peer` of the same unit both:

```yaml
peers:
  sub_ecu_1: http://127.0.0.1:8782
  sub_ecu_2: { url: "http://127.0.0.1:8783", ssh: sub-ecu-2 }
  sub_ecu_3: https://192.0.2.21:8784
```

A peer on another device is reached on its peer listener, over the network that carries `daemon`
traffic, with mutual TLS. Every daemon holds a certificate of one peer certificate authority
(`--peer-cert`, with `--peer-key` unless the file holds both, and `--peer-ca`): the main daemon
presents its own and accepts the peer's only when the authority signed it and it names the address
connected to (`subjectAltName`). The peer listener accepts no client without a certificate of the
authority, and answers the main daemon alone: a connection from the main environment's address in the
architecture, or from each `--peer-main ADDRESS`, under a certificate that names that address. It
grants the main daemon the `peer` access of the [network listener](#network-listener) table, naming
it by the certificate's common name, and refuses any other client as `forbidden`, logging each
refused client once; a daemon that knows no main daemon address keeps no peer listener and warns at
start. A daemon whose environment the main daemon
reaches from another network namespace keeps a peer listener at its environment's address and the
daemon's port, or at each `--peer-listen ADDRESS[:PORT]`; `health` lists the ones that are up under
`peer_listeners`. The main daemon reaches it at the environment's `daemon_port`, so a network
listener on the same address takes another port. Without a peer certificate a daemon keeps no peer listener and its links to
`https://` peers stay `unreachable`; both are warned about at start. One way to make the certificates:

```bash
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 -subj /CN=peer-ca \
    -addext basicConstraints=critical,CA:TRUE -addext keyUsage=critical,keyCertSign -keyout peer_ca.key -out peer_ca.pem
openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -subj /CN=ecu_b -keyout ecu_b.key -out ecu_b.csr
printf 'subjectAltName=IP:192.0.2.21\nextendedKeyUsage=serverAuth,clientAuth\n' >ecu_b.ext
openssl x509 -req -in ecu_b.csr -CA peer_ca.pem -CAkey peer_ca.key -CAcreateserial -days 365 -extfile ecu_b.ext -out ecu_b.pem
```

The key of the authority stays off the devices. A peer on this device's loopback may instead be
forwarded from an SSH destination the daemon keeps a forward to. A binding with an SSH destination
(`ssh` in the site file, or `--peer-ssh <unit>=<destination>`) has a loopback URL, and the daemon runs

```bash
ssh -N -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=5 -o ServerAliveCountMax=3 \
    -L 127.0.0.1:8783:127.0.0.1:8783 -- sub-ecu-2
```

as a job of kind `tunnel`, one per peer address, started again 1 s to 15 s after it ends. Only the
running tunnel job stays in `jobs.list`; its log is the output of `ssh`. The destination is a host
of the SSH configuration of the daemon's user or `[user@]host`; user, port, keys and host key
checking come from that configuration, or from the file `--ssh-config` names in its place, and
nothing is ever prompted for. A forward that carries no
traffic for 15 s ends, so a frozen or disconnected device turns `unreachable` within that time.

A unit is either local (`--compute-unit`) or bound to a peer. The daemon keeps one link per peer
address: it reads the peer's health, systems, sessions and jobs, follows its event stream, and
reconnects with backoff from 0.5 s up to 10 s. A stream silent for three of the peer's heartbeat
intervals counts as lost.

| Where           | With peers                                                                                                |
| --------------- | --------------------------------------------------------------------------------------------------------- |
| `health`        | `peers`: `[{"units", "url", "state", "error", "version", "mismatch", "ssh", "tunnel"}]`, `peer_listeners` |
| `systems.list`  | A peer's unit is `available`, `running` or `unreachable`, with the peer record under `daemon`             |
| Unit methods    | `launch.*`, `measure.*` and `monitor.*` naming a peer's unit are forwarded                                |
| Lists           | `launch.status`, `jobs.list` and `launch.runs` include the answering peers' sessions, launch jobs, runs   |
| Ids             | A peer's job and run ids read `<unit>/<id>`; `jobs.get`, `jobs.cancel` and `launch.run*` take them        |
| Events          | `launch`, `member`, `member.log`, `member.activity`, `monitor`, and `job`/`job.log` of launch jobs        |
| Follows         | Released on the peer once this daemon's last event stream closes; rate follows return after a reconnect   |
| Modes           | One mode of one system runs at a time across all daemons, by each peer's last reported sessions           |
| `launch.forget` | `{"compute_unit"}` of an unanswering peer: drops its last reported sessions, answers them as `forgotten`  |
| `build.start`   | Refused for a peer's unit; a unit is built by its own daemon                                              |

Peer `state` is `connecting`, `connected` or `unreachable`. `mismatch` lists where a connected peer
differs from this daemon: version, method set, units it serves, and the modes, compute units and
deploy variants of the exported systems that have a unit on it. A mismatch is shown, not enforced.
While a peer is unreachable, requests for its units answer `unavailable`, `jobs.list` and
`launch.runs` leave it out, and `launch.status` lists its last reported sessions without members,
marked `stale`. Those sessions still hold their system to their mode until the peer answers again
or `launch.forget` drops them, which publishes each as a `launch` event marked `forgotten`; the
unit itself may still be running. The mode rule holds for launches made through the daemon that
has the others as peers: a peer knows only its own units, so a client of a peer alone is not held
to it. `ssh` is the peer's SSH destination and `tunnel` the id of its current tunnel job, both null
for a peer reached directly.

#### Plain peers

On a network only the daemons' devices are on, `--peer-plain` on every daemon replaces the
certificates: the peer listeners serve plain HTTP, and the main daemon reaches the peers of the
architecture at `http://<address>:<port>`. A peer listener answers the main daemon's address alone,
as with certificates, and the address is then the only identity: it holds as far as no other device
of the network can take the main daemon's address.
`--peer-plain` goes without `--peer-cert` and `--peer-ca`, and a daemon of the other kind answers
no link, which stays `unreachable`.

### Multi-unit environment

[`demo/docker_multi_unit`](../demo/docker_multi_unit/README.md) runs one daemon per execution
environment of the demo system `TypeAlpha` in Docker containers, on the stand-in of each of its
E/E architectures: containers of one ECU, separate ECUs reached on their peer listeners, and mixes of both. Each
daemon is given its architecture and environment only, with tests that drive the units through the
main daemon's API and cut devices off.
