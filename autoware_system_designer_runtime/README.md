# `autoware_system_designer_runtime` — Actor-based system supervisor

A Python actor runtime that **runs** an Autoware system_structure JSON directly: each node (regular, container, composable, ros2_launch_file include) becomes a supervised subprocess with its own state machine. Inspired by [play_launch](https://github.com/tier4/play_launch), reimplemented in Python with no play_launch import and no external binary.

Each member is a first-class task: you can inspect, stop, and restart nodes individually without tearing down the whole system.

---

## Why

`launch.LaunchService` hides every spawned process behind a single event loop.
You cannot tell which node crashed, kill one without killing all, or restart a single component. This runtime mirrors play_launch's actor pattern so each member is a first-class task with:

- explicit state (`Pending → Running → Stopped | Respawning | Failed → Done`)
- per-member control queue (`Stop`, `Restart`, `Kill`, `ToggleRespawn`)
- per-member state-event stream (`Started`, `Exited`, `Failed`, …)
- a dedicated log directory (`out`, `err`, `pid`, `cmdline`)
- graceful shutdown: `SIGINT` to the process group, 5s grace, then `SIGKILL`

---

## Quickstart

### 1. Build & source the workspace

```bash
cd ~/workspace/awf/autoware
colcon build --packages-up-to autoware_system_designer autoware_system_designer_demo_systems autoware_sample_designs
source install/setup.bash
```

### 2. Launch a system_structure JSON

```bash
autoware-system-designer-launch \
    /path/to/system_structure/MySystem.json --deploy my_vehicle
```

System arguments (`$(var vehicle_id)` and friends) are bound at launch time from the
deploy variant named by `--deploy`, read from the `deployment.json` beside
`system_structure/`; `--arg NAME=VALUE` binds or overrides one argument directly.
A system that declares no arguments needs neither.

The file is read through `structure.load_structure`, which checks its `schema_version`: a file of
another major version is refused with both versions named, a newer minor version is read with a
warning. A node instance is launched when its `launched` flag is true.

The structure of a subsystem launches alone: its launch arguments take their defaults unless
bound by `--arg`, and the launching side its launch file expects is added from the
`subsystem` record of `deployment.json`, a container per `external` node group and a
launch-file wrapper per system launch. A system launch runs in a process of its own, so what
it sets reaches no node of the subsystem. The two settings of the global parameter loader are
carried over: its `use_sim_time` argument is set on every node and launch file that sets none,
and the vehicle info of its `vehicle_model` argument is loaded; without that argument the
loader is not run. Every argument the launching side uses must be bound.

Each command of this package is installed twice: as a console script under
`lib/<package>/`, reached with `ros2 run autoware_system_designer_runtime <command>`, and under
`install/autoware_system_designer_runtime/bin/`, which `install/setup.bash` puts on `PATH`. The
`bin/` copy locates its own Python package, so it also runs by absolute path from a shell that has
not sourced the workspace (the launcher still needs ROS 2 sourced for `rclpy`).

`Ctrl+C` triggers graceful shutdown: the coordinator sets the shutdown event every
actor waits on, each actor `SIGINT`s its process group, waits 5s, then `SIGKILL`s.
rclcpp and rclpy leave the ROS graph on `SIGINT`; a glog failure handler takes `SIGTERM` as a crash.
A member is its whole process group: it has stopped once its leader has exited and
no process of the group is left, so the children of a launch file that ends before
them are waited for and killed the same way. A member whose leader exits by itself
takes what is left of its group with it.

### 3. Useful flags

```bash
autoware-system-designer-launch SYSTEM.json \
    --compute-unit main_ecu \           # only launch nodes with compute_unit=main_ecu
    --deploy my_vehicle \               # deploy variant whose arguments bind $(var ...)
    --arg map_path=/data/map \          # bind/override one system argument (repeatable)
    --log-dir /tmp/run1 \               # per-node logs land in /tmp/run1/<member>/
    --launch-id 20260521_153012-ab12 \  # launch this run belongs to, recorded in run.json
    --debug-level local \               # off | local | full, at or below the level the mode was built at
    --agnocast \                        # run on agnocast, --no-agnocast: not; default: as ENABLE_AGNOCAST says
    --rclcpp-node /planning/planner \   # keep this node on rclcpp while agnocast is on (repeatable)
    --no-respawn \                      # leave a node that exits abnormally (non-zero) exited, end the run at a failed load; default: respawn, retry the load
    --respawn-delay 1.0 \
    --max-respawn-attempts 5 \
    --graceful-shutdown-timeout 10 \    # seconds SIGINT→SIGKILL grace
    --interactive \                     # enable stdin REPL (see below)
    --control /run/user/1000/asd.sock \ # control channel on a Unix socket (see below)
    --control-policy guard \            # guard (default) | open: interlock on the operation mode
    --no-tracer \                       # no rate counters and no measurement (see Live rates)
    --trace-sizes \                     # sample message sizes for the whole run (see Live rates)
    --trace-ages \                      # count message stamp ages for the whole run (see Live rates)
    --log-level DEBUG
```

`--debug-level` launches at a debug level below the one the system structure was built at:
parameters defaulting to `${debug}` take their value of that level; at `local` and `off` each domain
bridge runs on a copy of its configuration, written to the log directory, without the topics and
services that carry debug connections only; at `off` debug nodes, and node containers holding debug
nodes only, are not launched.

With agnocast on, the launcher sets the form each node runs in; the design does not describe it:

| Node                              | Launched as                                                                                             |
| --------------------------------- | ------------------------------------------------------------------------------------------------------- |
| registered as built with agnocast | a process of its own on agnocast, a composable one too: no container can hold its class                 |
| node container                    | its agnocast counterpart where installed; not launched when all its nodes run as processes of their own |
| pinned by `--rclcpp-node`         | on rclcpp; a composable node keeps its whole container there, a launch file its processes               |
| any other node                    | on rclcpp                                                                                               |
| launch file (`ros2_launch_file`)  | as is: its processes inherit `ENABLE_AGNOCAST` and preload nothing                                      |

Nodes built with agnocast are those `autoware_agnocast_wrapper_register_node()` registers in the ament
index. Before the launch, one short process checks that agnocast starts: its device and the versions of
its kernel module, heaphook and library. The launch ends with the reason when it does not. `run.json`
and the `hello` of the control channel give under `agnocast` the `members` on it and, under `moved`, the
container of each composable node launched outside it. The tracer counts
agnocast publishes, takes and timers like those of `rcl`; agnocast's bridge to ROS, which repeats the messages
of its topics, does not count. A replay runs with agnocast off, since its gate holds `rcl` calls. The names (variable, library,
index, containers, bridge nodes) come from `config/agnocast.yaml`.

A compute unit in a communication domain of the system design is launched in that domain: the
launcher sets the domain's `id` for itself and its members, over the value of its environment, as
the variable `domain_id_variable` of the middleware configuration names (`ROS_DOMAIN_ID`). Units
launched by one launcher share one domain; units of different domains are launched one per
launcher with `--compute-unit`.

A domain bridge of the system design is a member of its compute unit like a node. Its arguments
name the configuration file the designer generated beside the launch files.

### 4. Interactive control (`--interactive`)

With `--interactive`, the launcher reads commands from stdin while running:

```text
autoware runtime [? for help] > status
  /perception/object_recognition/detector_a1/node_filter  running
  /perception/object_recognition/node_tracker  running
  /pointcloud_container  running
autoware runtime [? for help] > stop /perception/object_recognition/detector_a1
[console] stop -> /perception/object_recognition/detector_a1/node_filter
autoware runtime [? for help] > restart /pointcloud_container
[console] restart -> /pointcloud_container
autoware runtime [? for help] > quit
```

Commands: `status`, `stop <name>`, `restart <name>`, `kill <name>`, `measure start|stop|status`
(see [System measurement](#system-measurement)), `rates [name]`, `trace sizes|ages on|off` (see
[Live rates](#live-rates)), `resources [name]` (see [Resource use](#resource-use)), `quit`, `help` / `?`.

A member is named by its structural path in the design; a node without one is named
`<fully qualified name>#<launch state>`.

`<name>` matches the member named exactly so, else as a **substring of the member name**, so namespace prefixes are natural targets (`stop /perception` stops everything under that subtree).

### 5. Control channel (`--control SOCKET`)

`--control` serves the same command set on a Unix socket (mode `0600`, removed on exit), as JSON
lines, for a supervising process such as the studio daemon. The runtime sends events; a client sends
requests and gets one response each:

```text
→ {"event":"hello","pid":4242,"methods":[...],"policy":"guard","measure_armed":true,"monitor":true,
   "log_dir":"/tmp/autoware_system_designer_logs/launch/20260521_153012",
   "members":[{"path":"/sensing/lidar/driver","state":"pending","detail":{},"time":0,"restarts":0,"respawns":0}],
   "launch_ready":false,"shutting_down":false}
→ {"event":"member","path":"/sensing/lidar/driver","state":"running","detail":{"pid":4310},"time":1793930000.1,"restarts":0,"respawns":0}
→ {"event":"launch_ready"}
→ {"event":"member.log","path":"/sensing/lidar/driver","stream":"out","lines":["[INFO] ready"]}
→ {"event":"member.activity","window":2.0,"rates":{"/sensing/lidar/driver":5120}}
→ {"event":"measure","state":"running","message":"recording 12.0 s, ...","auto_open":true,
   "records_from":1793930006.0,"closes_at":null,"closed_at":null,"latency_out":"...","analysis_status":null}
→ {"event":"monitor","time_ns":1793930002000000000,"interval_s":2.0,"processes":12,"untracked_endpoints":0,
   "nodes":[{"node":"/sensing/lidar/driver","inputs":[],
             "outputs":[{"topic":"/sensing/lidar/points","hz":10.0,"callback_ms":3.1}],
             "timers":[{"period_ms":100.0,"hz":10.0}]}]}
← {"id":1,"method":"stop","params":{"pattern":"/perception"}}
→ {"id":1,"ok":true,"result":{"members":["/perception/detector"]}}
← {"id":2,"method":"shutdown"}
→ {"id":2,"ok":false,"error":{"code":"refused","message":"shutdown refused: operation mode is autonomous"}}
```

| Method                                            | Params              | Result                                                                       |
| ------------------------------------------------- | ------------------- | ---------------------------------------------------------------------------- |
| `status`                                          | -                   | `{"members": [record], "launch_ready", "shutting_down"}`                     |
| `stop`, `restart`, `kill`                         | `pattern`, `exact`? | `{"members": [matched names]}`; `exact` names one member, no substring match |
| `log.follow`                                      | `path`              | `{"path", "out": [lines], "err": [lines]}`, the tails                        |
| `log.unfollow`                                    | `path`?             | `{"released": [paths]}` (every follow without `path`)                        |
| `measure.start`, `measure.stop`, `measure.status` | -                   | `{"state", "message"}` (needs the tracer)                                    |
| `monitor.sample`                                  | `interval`?         | rates over `interval` seconds (default 1), the `monitor` event's body        |
| `monitor.follow`                                  | -                   | `{"interval_s"}`; `monitor` events every interval until unfollowed           |
| `monitor.unfollow`                                | -                   | `{"released": bool}`                                                         |
| `monitor.options`                                 | `sizes`?, `ages`?   | `{"sizes", "ages"}`, the switches this client wants on; on while any wants   |
| `resources.sample`                                | `interval`?         | resource use over `interval` seconds (default 1), the `resources` body       |
| `resources.follow`                                | -                   | `{"interval_s"}`; `resources` events every second until unfollowed           |
| `resources.unfollow`                              | -                   | `{"released": bool}`                                                         |
| `shutdown`                                        | -                   | `{"shutting_down": true}`                                                    |

A member record is `{"path", "state", "detail", "time", "restarts", "respawns"}`; `path` is the
member name (the node's structural path), `state` one of `pending`, `running`, `stopped`,
`respawning`, `failed`, `done`, `loading`, `loaded`, `detail` carries the state's data (`pid`,
`exit_code`, `attempt`, `delay`, `error`, `unique_id`), `restarts` counts the starts after the first within
the run and `respawns` the respawns among them. Member output stays in the per-member `out` and `err` files; a client that follows a
member (`log.follow`) gets the files' current tails in the reply and new lines as `member.log`
events until it unfollows or disconnects. Unfollowed members cost the channel nothing. While a
client is connected, `member.activity` reports once per window (2 s) the bytes per second each
member's files grew by, leaving quiet members out; a window without growth is reported once. A
client that follows the monitor gets per-node rates (see [Live rates](#live-rates)) every 2 s; the
counters are read only while some client follows them. A client whose hello reported
`launch_ready` false gets one `launch_ready` event once every member has started, or once one has
failed to start; member states tell the two apart. The
hello's `log_dir` names the run's log directory, where the files outlive the runtime. Error codes
are stable strings: `bad_request`, `invalid_params`, `unknown_method`, `not_found`,
`unavailable`, `refused`, `payload_too_large`, `internal`.

**Safe-state interlock.** With `--control-policy guard` (the default, also for `--interactive`), the
runtime subscribes to `/api/operation_mode/state` and refuses `stop`, `restart`, `kill` and
`shutdown` while the operation mode is autonomous or in transition. A report stamped more than 10 s
from its publication time is a replayed recording or comes from a system on simulated time, so it
is ignored: a logging simulation replaying an autonomous drive is not interlocked. A system that
never reports a live operation mode is not interlocked, and neither is a signal sent to the runtime
process itself. `--control-policy open` disables the interlock.

---

## Logs

Each member gets its own directory under `--log-dir`:

```text
/tmp/autoware_system_designer_logs/launch/20260521_153012/
├── run.json           the run: system, mode, compute unit, deploy, launch, communication domain of the design, structure path, start time, member paths
├── rates.jsonl        counters per node and topic over the run (see Live rates)
├── exit_code          exit code of the launcher, written as it ends when --log-dir names the directory
├── trace/             tracer files of the run's processes
└── <member>/          the member name with every character outside letters, digits, _ - . as _
    ├── cmdline        full argv used to spawn the process
    ├── pid            the process group leader's PID
    ├── out            stdout
    └── err            stderr
```

The log base is `/tmp/autoware_system_designer_logs/`, with a subdirectory per kind of run:
`launch/` for launches, `replay/` for replays. A timestamped directory is created there per run
unless `--log-dir` names the run's directory. `run.json` names what the
directory holds, so a reader can map a member directory back to its member path. `--launch-id`
sets its `launch`: the runs of a system's compute units launched together carry one id, each in its
own directory on its own unit. A restarted or respawned member appends to its `out` and `err`.
`autoware_system_designer_runtime.run_log` (no ROS import) holds this layout for other tools: the
log base, the manifest, the member directory name and the tail of a member file.

---

## Architecture

```text
                      ┌────────────────────────────────────────┐
                      │  Coordinator (asyncio main loop)       │
                      │   - signal handlers (SIGINT → shutdown)│
                      │   - state_queue (fan-in)               │
                      │   - shutdown_event / launch_ready      │
                      └───────────┬────────────────────────────┘
                                  │
        ┌─────────────────────────┼────────────────────────────────────────────┐
        │                         │                    │                       │
   RegularNodeActor       RegularNodeActor     RegularNodeActor    ComposableNodeActor
   (single_node)          (node_container)     (ros2_launch_file)  (loaded into container)
       │                          │                    │                       │
       │ cmdline from             │ cmdline from       │ cmdline from          │ awaits container answer
       │ single_node.py           │ container.py       │ launch_file.py        │ call_async(LoadNode)
       │                          │                    │                       │
       ▼                          ▼                    ▼                       │
   direct binary or         direct binary or       python3 -m …                │
   ros2 run pkg exe         ros2 run pkg ctn       launch_file.py              │
                                                  (LaunchService)              ▼
                                                                          RosWorker
                                                                          (rclpy node on
                                                                           worker thread)
```

| File                                  | Role                                                                                                    |
| ------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| `__init__.py`                         | Public names (`populate_builder`, `ActorConfig`, `Coordinator`, …), loaded on first use                 |
| `system_runner.py`                    | CLI entry point (`autoware-system-designer-launch`)                                                     |
| `measure_analyze.py`                  | CLI entry point (`autoware-system-designer-measure-analyze`)                                            |
| `replay.py`                           | CLI entry point (`autoware-system-designer-replay`), see [Deterministic replay](#deterministic-replay)  |
| `replay_record.py`                    | Files of a replay run and the topics of a bag, for other tools (no ROS import with a bag metadata file) |
| `export_tree.py`                      | Layout of an export tree: manifest, system structure paths (no ROS import)                              |
| `structure.py`                        | Reader of the system structure: version check, path expansion, launched nodes (no ROS import)           |
| `records.py`                          | Layout of the measurement records (no ROS import)                                                       |
| `rates_record.py`                     | Rates record of a run: writer, reader, rates between two samples (no ROS import)                        |
| `run_log.py`                          | Layout of a run's log directory: log base, manifest, member directory, file tail (no ROS import)        |
| `control_protocol.py`                 | Member actions, measure verbs and interlock policies of the control surfaces (no ROS import)            |
| `special_topics.py`                   | Roles of the topics no design declares, read from `config/special_topics.yaml` (no ROS import)          |
| `user_home.py`                        | User home of the tools and the user's config files layered over the package's (no ROS import)           |
| `communication_domain.py`             | Communication domain of a launch, for tools beside the runtime (no ROS import)                          |
| `agnocast.py`                         | Launch of a system structure on agnocast: the form of each node, the switch, the preflight              |
| `debug_level.py`                      | Launch of a system structure below the debug level it was built at (no ROS import)                      |
| `latency_merge.py`                    | One measurement record of a launch from the parts of its compute units                                  |
| `measurement_schema.py`               | Schema ids of the measurement record (no ROS import)                                                    |
| `_impl/core/config.py`                | `ActorConfig` (respawn, output dir, shutdown timeout)                                                   |
| `_impl/core/domain.py`                | Communication domain of a launch, from the compute units of the system structure                        |
| `_impl/core/events.py`                | Control commands (`Stop`, `Restart`, `KillSignal`, `ToggleRespawn`) and state events of the actors      |
| `_impl/core/state.py`                 | State dataclasses: `NodePending/Running/Respawning/Stopped/Done/Failed`, `Composable*`, `BlockReason`   |
| `_impl/core/process.py`               | `spawn_pgrp()`, `graceful_kill()` and the end of a process group                                        |
| `_impl/core/aio.py`                   | asyncio helpers: first of several waits, cancel and wait, future resolved from another thread           |
| `_impl/core/regular_actor.py`         | One asyncio task per regular node / container / launch-file include                                     |
| `_impl/core/coordinator.py`           | `CoordinatorBuilder`, `Coordinator`, `MemberHandle`                                                     |
| `_impl/core/stdin_console.py`         | Optional stdin REPL                                                                                     |
| `_impl/core/commands.py`              | Command surface shared by the REPL and the control channel; member run states from the state hook       |
| `_impl/core/control_channel.py`       | Unix socket serving member states, logs and the command set as JSON lines                               |
| `_impl/ros2/operation_mode.py`        | Interlock on the ADAPI operation mode                                                                   |
| `_impl/ros2/builder.py`               | system_structure JSON → populated `CoordinatorBuilder` (ROS 2)                                          |
| `_impl/ros2/launching_side.py`        | External containers and system launches of a subsystem, as nodes of its structure                       |
| `_impl/ros2/launchers/single_node.py` | Cmdline builder for `single_node` launch type (`node_cmdline`)                                          |
| `_impl/ros2/launchers/container.py`   | Cmdline builder for `node_container` (`container_cmdline`) + `RosWorker`                                |
| `_impl/ros2/launchers/composable.py`  | `ComposableSpec`, `ComposableNodeActor`, `ContainerLoader`; YAML param flattening for `LoadNode`        |
| `_impl/ros2/launchers/launch_file.py` | Cmdline builder + subprocess runner for `ros2_launch_file` includes                                     |
| `_impl/ros2/common/params.py`         | `resolve_value`, `build_cmd`, `parameter_layers`, `remap_pairs`                                         |
| `_impl/ros2/common/namespace.py`      | `parent_namespace`, `node_fqn`, `join_fqn`, `unique_node_name`                                          |
| `_impl/ros2/common/substitutions.py`  | Launch-time substitutions and the binding of system arguments                                           |
| `_impl/measure/tracer.py`             | Arming of the tracer: preload library, trace directory, control word                                    |
| `_impl/measure/stats_reader.py`       | Reader of the tracer's counters (`<pid>.stats`)                                                         |
| `_impl/measure/monitor.py`            | Live rates from two reads of the counters; recorder of the rates record                                 |
| `_impl/measure/resources.py`          | CPU, memory and GPU use of the running members                                                          |
| `_impl/measure/session.py`            | Measurement window: settle, record, close, analyze                                                      |
| `_impl/measure/analysis_job.py`       | Analysis of a window closed by the shutdown, in a process of its own with a status file                 |
| `_impl/measure/trace_reader.py`       | Reader of the tracer's event records (`<pid>.trace`) and name tables                                    |
| `_impl/measure/clock.py`              | Mapping of wall time onto ROS time                                                                      |
| `_impl/measure/node_graph.py`         | Nodes, ports and topic links of the design the analysis matches against                                 |
| `_impl/measure/node_stats.py`         | Per-node rates, process time and response from the records                                              |
| `_impl/measure/detect.py`             | Trigger detection and the diff against the declared process events                                      |
| `_impl/measure/chains.py`             | Event chains across nodes                                                                               |
| `_impl/measure/stamp_chains.py`       | Chains identified by message stamps                                                                     |
| `_impl/measure/timelines.py`          | Upstream events of a run of a joining gate, relative to the run                                         |
| `_impl/measure/probe.py`              | Probe subscriptions on intra-process-only topics                                                        |
| `_impl/measure/writer.py`             | Latency file                                                                                            |
| `_impl/replay/scope.py`               | Scope selection by design path, boundary inputs and outputs, the scope's structure                      |
| `_impl/replay/config.py`              | Replay configuration file                                                                               |
| `_impl/replay/middleware.py`          | Middleware settings of a replay, read from `config/replay_middleware.yaml`                              |
| `_impl/replay/bag.py`                 | Bag metadata, messages in recorded order, writer of the recorded outputs                                |
| `_impl/replay/preflight.py`           | Bag against boundary, real endpoints against the design                                                 |
| `_impl/replay/link.py`                | Socket link to the gated processes                                                                      |
| `_impl/replay/driver.py`              | Replay driver: steps, settling, tie order                                                               |
| `_impl/replay/recorder.py`            | Recorded outputs in publish order and driver time                                                       |
| `_impl/replay/ros_io.py`              | The driver's publishers of bag topics and subscriptions to outputs                                      |
| `_impl/replay/verdict.py`             | Comparison of recorded outputs with a reference                                                         |
| `_impl/replay/reference.py`           | Reference key and location                                                                              |

---

## Library use

The CLI in `system_runner.py` is one consumer of the package.
For programmatic use:

```python
import asyncio
from autoware_system_designer_runtime import (
    populate_builder, ActorConfig, ensure_output_dir,
)
from autoware_system_designer_runtime.structure import load_structure

async def main():
    data = load_structure("system_structure/MySystem.json")

    config = ActorConfig(
        respawn_enabled=True,
        respawn_delay=1.0,
        output_dir=ensure_output_dir(),
    )

    builder, worker = populate_builder(data["data"], ecu="main_ecu", config=config)
    coord = builder.build()
    await worker.start()            # rclpy node on worker thread (async)
    try:
        return await coord.run()    # blocks until SIGINT or all actors terminate
    finally:
        await worker.stop()         # async

asyncio.run(main())
```

### Sending commands to a member

```python
handle = coord.handle("/pointcloud_container")
await handle.stop()                # graceful shutdown
await handle.restart()             # stop + respawn
await handle.kill(signal.SIGKILL)  # immediate kill on pgid
await handle.set_respawn(False)    # disable auto-respawn for this one
```

### Consuming state events

The coordinator drives its own state-event loop. A sidecar that follows the stream (e.g. to feed a UI) registers a callback with `builder.add_state_hook(hook)` before `build()`; the loop calls it with every actor state event. `coord.state_queue` is the queue the actors write to, read by the coordinator alone.

---

## Comparison with `play_launch`

| Concept                   | play_launch (Rust)                                            | this runtime (Python)                                                           |
| ------------------------- | ------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| Actor                     | `RegularNodeActor` / `ContainerActor` / `ComposableNodeActor` | `RegularNodeActor` (also for containers) / `ComposableNodeActor`, asyncio tasks |
| Coordinator               | `MemberCoordinator{Builder,Runner,Handle}`                    | `Coordinator{Builder,Handle}`                                                   |
| Process kill              | SIGTERM → 5s → SIGKILL on pgid                                | `process.py::graceful_kill`: SIGINT → 5s → SIGKILL on pgid                      |
| Composable load           | direct LoadNode service call                                  | identical, via `composition_interfaces/srv/LoadNode`                            |
| YAML param inlining       | `LoadNodeRecord` builder strips params_files                  | `composable.py::flatten_for_fqn`                                                |
| Launch file include       | `ros2 launch` CLI subprocess                                  | `launch_file.py` runner (direct LaunchService, with global param injection)     |
| Input format              | `record.json`                                                 | `system_structure.json` (Autoware-native)                                       |
| Web UI / SSE / REST       | yes                                                           | in `autoware_system_designer_studio`, over the control channel                  |
| Resource monitoring       | yes (CSV per-node)                                            | CPU, memory and GPU per member, over the control channel (see Resource use)     |
| LD_PRELOAD interception   | yes                                                           | `autoware_system_designer_tracer`, for rates and latency                        |
| Container isolation modes | yes (`stock`/`observable`/`isolated`)                         | **no** (uses whatever container is in the JSON)                                 |

The two systems share the design pattern but not code. When play_launch's parser-side behavior is needed, run that tool directly; this runtime exists to keep autoware_system_designer's runtime layer self-contained.

---

## Caveats

- **Components** are loaded into every run of their container: once a restarted or respawned container answers `list_nodes`, its components are loaded again, one at a time. While a load is unanswered the container is asked for its nodes every 5 s: a component it lists counts as loaded, and a load whose component is missing from two listings in a row is a failed load. With respawn enabled a failed load is tried again every 5 s (`ActorConfig.load_retry_delay`, at most `--max-respawn-attempts` retries) while the other members keep running, and the component stays `failed` with its `error` until it loads. A container that exits while it loads a component counts as a failed load of that component, and the retries add up over the runs of the container, until a load succeeds or the container is stopped on request. With `--no-respawn`, when the retries are used up, when the container is not respawned (clean exit, respawn turned off), or when the package, library or plugin of the component cannot be loaded, a failed load ends the run. A killed container stays stopped until it is restarted, and respawns again from then on. A run that ends with a component still `failed` has a non-zero exit code. A component whose container is down is `pending`.
- **Composable params** are flattened from YAML in the actor; rclpy is on a worker thread and the wait for the container and the LoadNode call are unbounded as in launch_ros, with a warning past 30 s each
  (`warn_s` of `RosWorker.wait_for_container`, `load_call_warn_s` of `ComposableNodeActor.__init__`).
- **`ros2_launch_file` entities** are wrapped as a single Python subprocess that runs `LaunchService` directly (not the `ros2 launch` CLI). Global parameters (`vehicle_info.param.yaml`) are injected as `SetParameter` actions before the include so all nodes in the subtree receive them — even though each wrapper runs in a separate process from the `global_parameter_loader`. You lose per-leaf-node visibility _inside_ the include — by design.
- **Empty / placeholder nodes** (single_node entries whose `executable` is empty) are silently skipped during build; check the log at startup.
- **Direct binary spawn**: `build_cmd` resolves the executable path via `ros2run.api.get_executable_path` to deliver `SIGINT` directly to rclcpp rather than through a Python wrapper. Falls back to `ros2 run <pkg> <exe>` with a warning if resolution fails.
- **`$(command '...')` values** are deprecated, and the designer build warns of each; generate the value at build time. They run the command as an argument list without a shell, as ROS 2 launch's `Command` substitution does; pipes, redirections, globs and `$VAR` expansion are not interpreted.
- **Namespace data convention**: system_structure stores `namespace` as the full path of the entity (including its own name as the last segment when the entity sits under a same-named module). The builder strips that last segment if it equals `name`. See `common/namespace.py::parent_namespace`.

---

## Live rates

Every launch preloads a small C recorder (`autoware_system_designer_tracer`, an `LD_PRELOAD` interposer over the `rcl` C API) into every spawned process. It keeps one counter slot per publisher, subscription and timer in a shared-memory file (`<log-dir>/trace/<pid>.stats`), bumped with atomic adds on each publish, take and timer fire; nothing subscribes to a topic and no message is copied. A process that never calls rcl leaves no file, and the slot of a finalized endpoint serves the next one created, so a node that keeps creating and destroying endpoints stays counted. The measured cost is tens of nanoseconds per publish or take. `--no-tracer` launches without it (and without measurement).

The runtime turns two reads of the counters into per-node rates: input topics with take rate and mean communication time (take time minus the DDS source timestamp), output topics with publish rate and mean callback time (publish minus the thread's latest take or timer fire), and timers with fire rate. A timer has a row of its own; it is listed under its process until a fire of it leads to a publish, from then on under the node of that publish with the fires since. A topic whose rate is zero carries `silent_s`, the time since its last message, and one on agnocast `transport`. Nodes are keyed by design path, else by their fully qualified name. Rates are in wall time.

```text
[console] rates /sensing                    # --interactive; over one second
rates over 1 s, 12 traced processes
/sensing/lidar/driver
  -> /sensing/lidar/points                                         10.00 Hz  callback 3.100 ms
  timer 100 ms                                                     10.00 Hz
```

Over the control channel: `monitor.sample` once, `monitor.follow` for a `monitor` event every 2 s. A sample is answered after its interval; the requests behind it are answered meanwhile.

Message sizes count inside the nodes and are off unless asked for: `--trace-sizes` keeps them on for the whole run, `monitor.options {"sizes": true}` switches them for one control client while it wants them (the hello's `tracer_options` and the `monitor.options` event give the state). With sizes on, an output row gains `size_b`, the mean serialized size of one sampled publish per second (computed from the message type, nothing is serialized), and `bps`, rate times size; serialized publishes always carry their size.

Message stamp ages count inside the nodes too and are off the same way: `--trace-ages`, `monitor.options {"ages": true}`. With ages on, every publish and take reads its message's stamp (`header.stamp`, else a top-level `stamp`) in place, and an input or output row gains `age_ms`, the mean of the take or publish time minus the stamp, in the process's ROS time. Stamps travel along a pipeline, so the age of an output covers everything since the data was stamped, the sensor and every upstream node included; the age at a take adds the transport, measured on the host that uses the data. Ages beyond 10 s, before the stamp or across unsynchronized hosts are dropped.

Every run also keeps its rates: `<log-dir>/rates.jsonl` records the counters per node and topic every 10 s and once more at shutdown, cumulative over the run (a process that ends or respawns keeps its counts), so the rates over any span of a past run are the difference of two samples. A sample line lists only the counters that changed since the previous one. `autoware_system_designer_runtime.rates_record` (no ROS import) reads it back: `RatesRecord.load(path).rates(until_ns=..., span_s=...)`, or `rates(start=..., sample=...)` between two sample numbers, the whole run by default; `density()` gives the counted events per second over each sample interval. A publish whose every matched reader is intra-process does not reach `rcl_publish`, so it is not counted; the measurement window's probe subscriptions cover that case.

## Resource use

The runtime reads the CPU, memory and GPU use of its running members from `/proc` and the GPU driver, only while a control client follows it (`resources.follow`, a `resources` event every second) or asks once (`resources.sample`); nothing runs inside the nodes. A member is its whole process group, so a `ros2 run` leader and its node add up. Per member: `cpu` in cores over the interval, `rss_kb` every reading, `pss_kb` every 10 s, `threads`, `procs`, and, where the GPU reports processes, `gpu_mem_kb` and `gpu_util`. Per unit: `host` (`cpus`, `cpu`, `mem_total_kb`, `mem_used_kb`) and `gpu` (`source` `nvml` | `sysfs` | null, `per_process`, `note`, `devices`). NVML (`libnvidia-ml.so.1` through ctypes) gives device load and memory and per-process use; it reports host pids, so in a nested pid namespace only the device totals are shown. A Jetson has no NVML: its device load comes from sysfs and its GPU memory is the unified RAM in each process's RSS. A composable node shares its container's process, so its use is the container's.

## System measurement

The same tracer records one event per publish, take, timer fire and ROS time override while a measurement window is open (a `control` word in the trace directory, read by every traced process, switches recording), and the analysis turns the recording into per-node process time, topic communication time and event-chain end-to-end time, measured separately and never derived from one another. No CARET, no rclcpp fork, no rebuild of Autoware.

The record refers to the system structure by name only: a node by its path, an output by node path and topic (`<node_path>:<topic>` where one string names it). `measurement_schema` holds the record's schema ids.

```bash
autoware-system-designer-launch SYSTEM.json \
    --measure --measure-duration 60      # settle 5 s, record 60 s, shut down, analyze
    [--measure-settle S]                 # seconds after the window opens left out of it (default 5)
    [--measure-keep-running]             # analyze with the system still up and keep it running
    [--no-probe]                         # do not add probe subscriptions on intra-process-only topics
    [--measure-clock auto|wall|ros]      # time base of durations and rates (default auto: ros when the system runs on /clock)
    [--latency-out FILE]                 # JSON; default: a new record of the export (below), else <log-dir>/latency/<Mode>_latency.json
```

The session logs every step under the `measure:` prefix: the window opening (with the wall-clock time it closes), a heartbeat every 10 s with the phase (`settling` / `recording x/y s`) and the trace counters, the window closing with its reason, the shutdown it requests, and the analysis start and result. With `--measure-duration` the system is shut down as soon as the window closes. A shutdown from elsewhere (signal, actor failure) closes the window at that moment. A window closed by the shutdown is analyzed in a detached process once the actors have terminated: it writes `analysis.json` in the trace directory (`state` `analyzing` with its `pid`, then `done` with `latency_out` or `failed`, and a `message`) and logs to `analysis.log`. A window closed by `measure stop` or with `--measure-keep-running` is analyzed in the launch. The control channel's `measure` event (also in `hello`) carries the state, the status line and the window times in epoch seconds: `records_from` (after the settle time), `closes_at` of a timed window, `closed_at`, and `analysis_status`, the status file of a detached analysis.

With `--measure` the window opens once the system is stable: every member started (`launch_ready`), then every design node with an output published once, or no further node started publishing for 30 s, and at most 600 s after `launch_ready`; `status` says what it still waits for. While open, the window reads the counters every second, so each sized output of the record carries `size.peak_bytes_per_s`, its highest load over one of those seconds, beside the window mean `size.bytes_per_s`; the time left between the last of those readings and the close counts in the mean alone. It also switches on event recording, message-size sampling and stamp ages, and switches the latter two back off when it closes unless `--trace-sizes` / `--trace-ages` keep them on for the run. Without `--measure-duration` the window closes at shutdown or on the console verb `measure stop` (`--interactive`: `measure start | stop | status`; `status` prints the heartbeat line on demand). Without `--measure` the window opens on `measure start` (console or control channel); one window per launch. A window is 30 min at most: a longer `--measure-duration` is cut to it, and of a recording that ran longer the last 30 min are analyzed. Each process keeps its events in a ring (`ASD_TRACE_CAPACITY` records, 256 MiB by default), so a process busier than about 2300 events/s holds less than 30 min and the window starts where every process still holds its records. Trace files stay under `<log-dir>/trace/` and can be re-analyzed offline:

```bash
autoware-system-designer-measure-analyze <log-dir>/trace SYSTEM.json -o FILE
```

The `run.json` of `<log-dir>` tells which composable nodes ran as processes of their own on agnocast; of a trace
directory without one beside it, every node counts as launched the way the design places it.

### What is measured

The unit of analysis is the node. Ports and inter-node topic links come from the design and are trusted; the design's process events are a claim that the analysis diffs against what was observed, output by output (`declared_diff`).

A system on `/clock` (`use_sim_time`, every simulation mode) declares its rates and runs its timers in ROS time, so its durations and rates are counted there: the tracer records every ROS time override a process receives, the analysis maps wall time onto that curve, and `run.clock` names the base (`ros` with the rate against wall time and the sample count, or `wall`). Records stay ordered and matched in wall time; only durations change. A paused bag keeps publishing its frozen `/clock` value; the tracer flags the last sighting of a value held longer than twice the gap before it, the curve stays flat across it, and nothing inside the pause counts. `--measure-clock wall` measures a simulation in wall time; `auto` falls back to wall time when the trace holds no `/clock` samples.

| Quantity                       | Definition                                                                                                                                                                                                              |
| ------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Rates                          | takes, publishes and timer fires per second, per topic or timer                                                                                                                                                         |
| Process time (`exec`)          | trigger → publish on the same thread; the trigger is the take, timer fire or (intra-process) upstream publish immediately preceding on that thread                                                                      |
| Response                       | `publish − latest take of input i` on any thread of the node: the age the node adds when it samples `i` instead of being triggered by it                                                                                |
| Trigger                        | the dominant class of what preceded an output over the run: `timer(period)`, `input(topic)`, `input(topic, intra_process)`, `unknown`                                                                                   |
| Communication (`links[]`)      | `take − source_timestamp` per topic, publisher node and subscriber node; a take is matched to its publish by topic and a source timestamp inside the publish call                                                       |
| Stamp age (`stamp_age`)        | with stamp ages on: `publish − stamp` per output and `take − stamp` per link, with the 99th percentile; the stamp is the message's own, so the age spans every stage since the data was stamped                         |
| Chain (`chains[]`)             | per instance: detected timer fire → same-thread publish → matched takes → the publishes they trigger → … → terminal publish; where a node samples, the chain continues at its next publish                              |
| Stamp chain (`stamp_chains[]`) | with stamp ages on: from where a stamp entered (a publish of a node that did not take it, or a take, `from_take`, from an untraced publisher or from a node with unstamped agnocast inputs) to each later publish of it |

Intra-process communication stays on. rclcpp skips `rcl_publish` when every matched reader is intra-process, so the runtime's own rclpy node adds one best-effort **probe subscription** to each such topic during the window; the publish is then recorded and the hop is folded into the downstream node's process time (`links[]` marks it `intra_process`, the inter-process duplicate the subscription still receives is dropped from every statistic). Approximations are recorded, not hidden: a publish from a thread that never took or fired has an `unknown` trigger, a node that never publishes has no `exec`, dropped records are counted in `run`, design nodes without records and traced nodes outside the design are listed (`unobserved_nodes`, `unmatched_nodes`), and `summary` holds the run-level counts. Each node record also says what became of its process (`process.state`: `running`, `exited` with the exit the runtime saw inside the window, or `not_initialized` when the process created only the endpoints every node owns), and its notes separate a declared input the node never subscribed to from one it subscribed to and never received. The latency file is the only output; it is meant to be consumed by tooling (the studio, diagnostics), not read.

The latency file (`autoware_system_designer/latency/2`) is documented in [doc/latency_view.md](../autoware_system_designer/doc/latency_view.md#measurement-file). The file is one JSON object. By default each run adds a **record** of the export the JSON belongs to:

```text
<record root>/<package>/<system>/latency/<Mode>/<YYYYmmdd-HHMMSS>.json
<record root>/<package>/<system>/latency/<Mode>/<launch id>/<compute unit>.json
```

The record root is `$AUTOWARE_SYSTEM_DESIGNER_RECORD_DIR`, else `records/` of the config root, the user home (see [User home](#user-home)): outside the install tree, which every rebuild replaces, and outside the per-run log directories. A JSON outside an export tree writes `<log-dir>/latency/<Mode>_latency.json` instead. A run given `--launch-id` (every unit the studio launches) writes its compute unit's part into the launch's directory (`system.json` without `--compute-unit`); `autoware_system_designer_runtime.latency_merge` reads the parts back as one record, each node and link naming its `compute_unit`, with cross-unit links (`publisher_unit`) and joined stamp chains (`joined`, `units`). A unit re-measured in the same launch replaces its part. The studio shows the newest record of a mode, else the reference measurement the export carries (`latency/<Mode>_latency.json` beside the system definition file, copied into `exports/<system>/latency/` by the build). `autoware_system_designer_runtime.records` holds this layout for other tools.

## User home

The tools keep the user's files under `$AUTOWARE_SYSTEM_DESIGNER_HOME`, else `~/.autoware/system_designer`:

```text
<user home>/studio.yaml          # studio settings
<user home>/config/<name>.yaml   # overrides of the package's config/<name>.yaml
<user home>/records/             # measurement records
<user home>/replay_setups/       # saved replay setups
```

Each of `special_topics.yaml`, `replay_middleware.yaml` and `replay_defaults.yaml` is read from `config/` of this package, with every top-level key the user's file of the same name sets replaced by the user's value. The `driver` mapping of `replay_defaults.yaml` is layered entry by entry. A user file holds only the keys it changes; a file that changed, appeared or went is read again on the next use, also in a running daemon.

## Deterministic replay

`autoware-system-designer-replay` runs a part of a system (a _scope_ of nodes or modules) from a rosbag, one callback at a time in a fixed order, so two runs of the same scope, bag and parameters record the same outputs. It serves regression tests, debugging and bisecting of a partial pipeline without the whole system up. The node binaries run as they are: the same preloaded tracer gates them at the `rcl` boundary.

```bash
autoware-system-designer-replay SYSTEM.json \
    --scope /perception/object_recognition \   # node or module path of the design (repeatable)
    --bag /data/bags/drive_01 \                # holds the scope's boundary inputs
    --deploy my_vehicle \
    --save-reference                           # first run: keep the outputs as the reference
autoware-system-designer-replay SYSTEM.json --scope /perception/object_recognition \
    --bag /data/bags/drive_01 --deploy my_vehicle    # later runs: exit 1 when the outputs differ
```

`--bag` takes a bag directory or one of its files. A bag without `metadata.yaml` is read from its `.db3` or `.mcap` file, a directory of split files in the order of their start times; the replay writes nothing into the bag.

| Term                              | Meaning                                                                                |
| --------------------------------- | -------------------------------------------------------------------------------------- |
| scope                             | the selected nodes, with the containers of the selected composable nodes               |
| boundary inputs, boundary outputs | topics a node outside the scope publishes (fed from the bag); topics the scope outputs |
| replay driver                     | the one owner of time and input, inside the runtime process                            |
| step                              | one granted callback, one bag message published, or one clock advance                  |
| reference, verdict                | stored expected outputs; the result of comparing a run with them                       |

### Scope and boundary

`--scope PATH` selects every node at or under a design path. A node placed at a module's own path (a player node at `/sensing` beside the `sensing` module) is under that path, and is named alone as `<path>/<name>`. The boundary comes from the export: an input topic of a scope node with a publisher outside the scope is a boundary input, an output topic with a subscriber outside the scope (or none inside) is a boundary output. The scope's members are launched as in `autoware-system-designer-launch`, each with `use_sim_time: true` and without intra-process delivery.

The topics no design declares take their role from `config/special_topics.yaml` of this package, layered with the user's (see [User home](#user-home)); measurement and the studio read the same file:

| Key                  | Role                                                                           | Topics                                                    |
| -------------------- | ------------------------------------------------------------------------------ | --------------------------------------------------------- |
| `infrastructure`     | Carried by every process; no boundary, check or measurement counts them        | `/rosout`, `/parameter_events`                            |
| `clock`              | Time source of a process on simulated time; treated as infrastructure          | `/clock`                                                  |
| `companions`         | Subscribed together with the key topic, without a port of their own            | `/tf_static` with `/tf`                                   |
| `ambient_inputs`     | Bag topics fed to every scope, beside its boundary inputs                      | `/tf`, `/tf_static`                                       |
| `nested_callbacks`   | Topics whose callbacks a running callback of the same process may wait on      | `/tf`, `/tf_static`                                       |
| `handshake_suffixes` | Suffixes of the handshake topics a publisher creates beside a negotiated topic | `/_supported_types`                                       |
| `hidden_suffixes`    | Suffixes of the topics a service or an action carries beside its design ports  | `/_service_event`, `/_action/feedback`, `/_action/status` |

What a replay sets on the middleware of its scope comes from `config/replay_middleware.yaml` of this package, layered with the user's:

| Key                     | Role                                                                                                    | Value                                                                                  |
| ----------------------- | ------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `node_parameters`       | Parameters set on every node of the scope                                                               | `use_sim_time: true`                                                                   |
| `launcher`              | Launcher settings set on every member of the scope                                                      | `use_intra_process_comms: false`                                                       |
| `distro_variable`       | Environment variable that names the distribution                                                        | `ROS_DISTRO`                                                                           |
| `isolation_environment` | Environment of a replay whose discovery stays on this host, by distribution; `default` is for any other | `humble`: `ROS_LOCALHOST_ONLY=1`, `default`: `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST` |
| `domain_id_variable`    | Environment variable that carries a domain `id`                                                         | `ROS_DOMAIN_ID`                                                                        |
| `identifier_types`      | Identifier message types `uuid_order` ranks, with the field of the bytes                                | `unique_identifier_msgs/msg/UUID: uuid`                                                |
| `qos_value_names`       | Quality of service values a bag's metadata writes as numbers, each with its rmw name, by policy         | `durability`: `1: transient_local`, `2: volatile`                                      |

The run starts with two checks:

- **Bag against boundary** (`--check` stops after it): every boundary input is in the bag with the design's message type and a type the workspace can load. An input the design gives no publisher, an input also published inside the scope (the bag then carries the scope's own recorded messages) and a service server without a client in scope are warnings; a service client without a server in scope is an error.
- **Real endpoints against the design**, once the scope is up (`--check-endpoints` stops after it and needs no bag): the subscriptions, publishers and timers each process created, reported by the tracer, against the declared ports and periodic events. A subscription no port of its process declares is a missing boundary input and fails the run (`--allow-undeclared` runs anyway); the ambient inputs of the bag (`/tf`, `/tf_static`) are fed to every scope and accepted as subscriptions, since a node may create its transform listener inside a callback (without a bag, the ambient inputs are accepted as well); an undeclared publisher, a declared port without an endpoint and a declared rate without a timer are warnings.

The replay configuration (`--config FILE`, YAML) declares what the ports do not say:

```yaml
scope: [/perception/object_recognition] # beside --scope
inputs: [/vehicle/status/velocity_status] # bag topics fed beside the boundary inputs
remap: # recorded topic: topic it is fed as
  /sensing/lidar/top/pointcloud: /perception/input/pointcloud
accept: [/map/vector_map] # inputs, services or subscriptions that stay unfed
outputs: [/perception/object_recognition/tracking/objects] # internal topics recorded beside the boundary outputs
skip_outputs: [/perception/object_recognition/debug/image] # boundary outputs left unrecorded
lead_in: 0.5 # seconds from the bag's start over which only the ambient inputs and the last message of each latched topic are fed; unset, the value of config/replay_defaults.yaml
driver: # driver settings, each unset one takes the value of config/replay_defaults.yaml
  callback_timeout: 60
compare:
  default: exact # exact | fields | ignore
  topics:
    /perception/object_recognition/objects:
      rule: fields # field by field
      abs_tolerance: 1.0e-6
      rel_tolerance: 0.0
      ignore_fields: [header.stamp] # paths without indices, fnmatch patterns
      uuid_order: true # UUIDs compare by order of first appearance
    /diagnostics: { rule: ignore }
```

### Driver settings

The timings and limits of the driver and of the gate are the `driver` mapping of `config/replay_defaults.yaml`, layered with the user's file. The `driver` mapping of the replay configuration sets them for one run, and `--driver NAME=VALUE` (repeatable) over it. `replay/options.json` holds the values a run used.

| Setting            | Default | Role                                                                                                     |
| ------------------ | ------- | -------------------------------------------------------------------------------------------------------- |
| `startup_timeout`  | 60 s    | The scope has to be up within it                                                                         |
| `startup_settle`   | 2 s     | The scope is up once no endpoint was created for this long                                               |
| `match_timeout`    | 10 s    | Publishers have this long to match the subscriptions of the scope                                        |
| `callback_timeout` | 30 s    | A granted callback has to return within it                                                               |
| `nested_after`     | 0.2 s   | Wall time a callback runs before the nested callbacks of its process run beside it                       |
| `delivery_timeout` | 2 s     | A published message has this long to show as work, a due timer to become ready, a publish to be recorded |
| `burst_settle`     | 0.005 s | Pause before a callback whose subscription holds several messages in flight                              |
| `miss_limit`       | 3       | A subscription that missed this many deliveries in a row is no longer waited for                         |
| `gate_hold`        | 0.002 s | Longest stay of an executor in its wait with ready work and no grant                                     |
| `take_timeout`     | 2 s     | A take waits this long for a message in flight                                                           |
| `process_grants`   | 4       | Threads of a process that hold a grant at once                                                           |

### Topic remap

A bag recorded under other topic names feeds the scope through a remap: `remap` of the configuration, and `--remap RECORDED:=TOPIC` (repeatable) over it. The recorded topic is checked, fed and keyed under the name it is fed as, with its recorded type and quality of service. A remap onto a name the bag also holds shadows that recorded topic, with a warning; a remap of a topic the bag does not hold, or of two topics onto one name, stops the run. A missing boundary input names the bag topics of its type that no input takes, and `boundary.json` lists the remaps in use under `remap`.

```bash
autoware-system-designer-replay SYSTEM.json --scope /perception/object_recognition --bag /data/bags/drive_01 \
    --remap /sensing/lidar/top/pointcloud:=/sensing/lidar/concatenated/pointcloud
```

### How a run is made deterministic

```text
   bag ──▶ replay driver ──publish──▶ boundary inputs ──▶ ┌───────────────── scope ─────────────────┐
              │  ▲                                        │ process: executor ─ rcl_wait ─ [gate]   │
   time, grant│  │ready, take, publish, done              │ process: executor ─ rcl_wait ─ [gate]   │
              ▼  │                                        └─────────────────────────────────────────┘
           Unix socket, one connection per process ◀───────────── tracer (LD_PRELOAD) ──┘
              │
              └── subscriptions on the outputs ──▶ replay/outputs (rosbag, driver time)
```

- **Gate.** In every scope process the tracer's `rcl_wait` reports which subscriptions and timers have work, hides all of them from the executor and hands back the one the driver grants. One callback runs at a time across the whole scope. It ends when rclcpp's `Executor::execute_any_executable` returns, else when its thread calls `rcl_wait` again (rclpy, other executors). A process tells in its first line which of the tracer's rclcpp hooks did not resolve in its rclcpp; the run goes on with the fallback and lists the process under `anomalies` of `result.json`.
- **Time.** The driver sets ROS time through the tracer (`rcl_set_ros_time_override` inside each process) and waits for every process to confirm. No `/clock` is published and an override from elsewhere is dropped. Every ROS clock reads driver time from its creation, and a timer created on a wall clock is created on a driver-timed clock instead (`--free-wall-timers` leaves those alone). `now()` does not advance inside a callback.
- **Steps.** (1) While a callback is ready, grant the first in the tie order. (2) Else, when the earliest timer expiry is not after the next bag message, set the clocks exactly to it. (3) Else set the clocks to the next bag message's recorded time and publish it. A bag that recorded `/clock` gives each message the time of that clock: the value last recorded plus the time recorded since, held at the next value; the span, `--start` and the output stamps are in that time. A bag without it keeps the recorded time.
- **Startup and length.** The scope is up once no endpoint was created for `startup_settle` seconds; the run fails when that takes longer than `startup_timeout` (see [Driver settings](#driver-settings)). `--start S` begins S seconds after the bag's start, with the last message of each latched topic before it fed first; `--duration S` replays S seconds from there. The lead-in counts from the start.
- **Settling.** Before each step the driver waits until no callback runs, every process holds its time, every message published to a subscription shows as ready work there, every due timer is ready and every recorded publish was heard. All of it is counted from the `rcl` calls the tracer observes; the declared event chains play no part, so a wrong chain cannot break the order.
- **Nested callbacks.** A callback that waits for a transform holds the scope while the listener that brings it is gated. Once a callback has run for `nested_after` of wall time, the ready callbacks of its process on the nested callback topics (`/tf`, `/tf_static`) are granted one at a time beside it; the result counts them as `nested_callbacks`.
- **Tie order.** Callbacks ready together run by the design order of their node, then by creation order of the endpoint. `--tie-break-seed N` draws among them instead, repeatably per seed, to exercise other fan-in orders.
- **Isolation.** The run sets the isolation environment of its distribution (`ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST`, on Humble `ROS_LOCALHOST_ONLY=1`; `--no-isolate` keeps discovery as it is); `--domain-id` gives it a domain of its own.

A publish, take or timer fire by a thread that holds no grant (a worker thread, a service callback) breaks the order. The run counts them per node and endpoint as `violations` in the result; `--strict` turns any into exit code 1.

### Output and verdict

```text
<log-dir>/replay/
├── options.json    command options and the replay configuration of the run
├── boundary.json   scope, boundary inputs and outputs, services, fed and recorded topics, pre-flight problems
├── outputs/        rosbag of the recorded outputs, stamped with the driver time of their publish
├── result.json     counts (lost_outputs: recorded publishes never heard), violations, anomalies, endpoint problems, last stderr lines of the member at fault (member_logs, failed runs), digest of the outputs, verdict summary
├── verdict.json    per topic: rule, counts, first difference (written when a reference exists)
└── steps.log       every step and every tracer event, with --step-log
```

A reference is the `outputs/` of a run kept by `--save-reference`. It lives under the record root, keyed by a hash over the scope's structure (deploy arguments and parameter values included), the content of its parameter files, the scope, the bag's metadata and the run options:

```text
<record root>/<package>/<system>/replay/<Mode>/<key>/{reference.json, outputs/}
```

`--reference DIR` names the directory directly (required for a JSON outside an export tree). Each topic compares message by message in publish order, driver time included, by its rule; `--warmup S` leaves the first seconds out. `exact` compares the field values without tolerance, `fields` with the tolerance, exclusions and UUID ranking of the rule. Serialized bytes are not compared: the padding between aligned fields is left unset by the publisher. The digest in `result.json` is over the field values too, topic by topic in recorded order.

| Exit code | Meaning                                                                                 |
| --------- | --------------------------------------------------------------------------------------- |
| 0         | the run completed and matches its reference, or no reference exists yet                 |
| 1         | the outputs differ from the reference, or `--strict` found violations                   |
| 2         | the replay did not run to its end: pre-flight, startup, a callback that does not return |

### Limits

- **Blocking calls in a callback.** A callback that waits on ROS time or on another callback (a TF lookup with a timeout, `spin_until_future_complete`, `Rate::sleep`, `wait_for_message`) blocks while the driver holds both. The run fails after `callback_timeout` and names the callback. A transform lookup for a message stamped before the bag's first transform is such a wait; `lead_in` in the replay configuration feeds only the ambient inputs over the first seconds of the bag, and of each latched (transient-local) topic the last message recorded before its end.
- **Services and actions** pass the gate unordered; their callbacks count as violations when they publish.
- **Intra-process delivery set per endpoint.** The tracer turns intra-process communication off at the node options. A publisher or subscription created with `rclcpp::IntraProcessSetting::Enable` in its own options keeps it: its messages reach their callbacks without an rcl call, so they are not gated, not counted as publishes and not waited for.
- **Polled subscriptions** (taken inside another callback, never waited on) are not gated. A take that finds nothing while a published message is still in flight waits for it, so a poll sees what was published before it.
- **Several messages in flight to one subscription** (a callback that publishes twice on a topic) are waited for by a fixed pause, not by observation; with a keep-last depth below the burst, which messages survive is not checked.
- **Startup is not gated.** The scope starts freely and is held at the bag's start time; the subscriptions on the infrastructure and clock topics pass the gate until the first step, so parameter events published during startup are handled as they arrive, in an order that follows the startup. What a node publishes before the first step is not recorded.
- **Node-level nondeterminism** (unseeded random numbers, wall-clock reads in logic, GPU inference) is the node's own; replay shows it as a differing verdict. A tolerance and `uuid_order` cover part of it in the comparison.
- **Executors that do not wait through `rcl_wait`** (rclcpp's `EventsExecutor`) are not gated. Nodes of a `ros2_launch_file` member keep the launch file's own `use_sim_time`.
- The loop is open against the bag: a loop that closes through a node outside the scope replays the recorded messages, not the reaction to the scope's new outputs.
