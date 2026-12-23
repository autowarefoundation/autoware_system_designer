# Sequence Diagram: Event-Chain Latency View

The sequence diagram of the deployment overview draws every event chain of the system as a timeline: time left to right, every process a block as wide as its run, one group per chain stacked down the page. It answers two questions about a design: which sequential path is the shortest or the most critical, and what the system's end-to-end latency is.

The chains are the design's: the trigger relation the node designs declare, node by node, port by port. A measurement file supplies the time along them, at node unit: the run of every gate from the exec of the output it feeds, the wait of every input before that run from the node's measured in→out response, and the transport of every link from the take it was matched with. Where the file holds a timeline of a gate the group joins at, the group is drawn at the measured offsets of its events from that gate's runs instead (see [Timeline placement](#timeline-placement)).

## What is drawn

- **Block**: a process gate executing, as wide as its run. Its colour is the top-level component of the node; the line above it carries the trigger glyph of the logic diagram (`and`, `or`, clock, `once`), the node, the process and the time the run completes. A dashed glyph marks a gate whose type is not declared. Under a block that reads a queue (`reads: from_queue`) a slotted box with a dotted arrow up into the run names the queues, `⇥ imu, twist`: the run takes what they hold at its own pace, so the read is off every chain and adds no wait.
- **Wait**: the thin segment leading into a block is the time between the trigger arriving and the run starting: in the rates state the time to a timer-paced gate's next tick, or the rest of a run already under way at any other gate; in the measured state the skew an `and` gate waits out or the wait an input's response shows.
- **Whisker**: ±1 standard deviation at the end of a block.
- **Hop**: an arrow from the end of one block to the arrival at the next gate, labelled with the topic. Its length is the transport time; a hop between two gates of one node (`to_trigger`) is dashed. A hop that lands after its block has started is drawn dotted: the gate is an `or` and fired from another branch. In the measured state a long-dashed hop is _sampled_: its length includes the measured wait between the input's arrival and the run that answered it (the node's in→out response less the run).
- **Held hop**: on a timeline, a message taken before its gate runs (a cloud buffered by a concatenation, a detection queued by a tracker) is held there: its wire runs on along the source's track and bends into the start of the gate, with a tick where the message arrived. The input taken last before the run is the one that released it and lands on the gate directly.
- **Group**: the chains from a source gate (a clock-driven process) to its deepest ends, under a title line with its rate, gate count and total. The sink, the end the axis opens on, is the end the run completed, then the deepest, then the longest; every other end of the same depth is drawn with it, so a fork (one cloud into two detectors, the odometry it feeds back) keeps each branch to its own end. There is one group per clock root, deepest first, analyzed from the event graph: no chain is declared in the design; each starts at its own source firing and all share the axis. Clocks whose streams one gate merges share a group: when a gate takes two or more inputs of one message type, the clocks at the head of each input's stream (the walk upstream that stays on that message type, through links and the gates that publish them) are _peers_ and are solved together, so their chains meet at that gate and continue as one. Three lidar decoders feeding a concatenation are one group titled `/sensing/lidar/{left,right,top}/lidar:decoder_0`; the IMU and twist the distortion correctors also take are inputs of another type, side inputs of the stream, and keep their own groups. Two inputs that carry the same clocks (a fork that rejoins, such as the raw and the segmented cloud into an occupancy grid) pair nothing. Clocks whose chain never leaves their own node are hidden behind the `single-node chains` toggle. Clicking a title, block or hop makes its group the active one; `enumerate chains` acts on it.
- **Track**: one row of blocks within a group. The chain into the sink the axis is driven by is the spine on the tinted track; the last gate before each other end opens a track of its own; every other gate continues the track of the gate it feeds, or takes the nearest free track. On a timeline, branches keep their measured phase and seldom overlap, so a branch that does not continue a track opens one of its own. Rows run down the page in the order their tracks start: the earliest at the top.
- **Emphasis**: the maximum chain (red, the critical path), the minimum chain (green, the sequential shortest path) and the mean chain (orange, dashed where it leaves the other two), each into every end. A branch off the three chains that delivers into a chain gate before its run starts is _held_ there (slate blue): it ran, and its message waited at the join for a later input to release the run; the hop into the join gives how long it was held, and the gates and hops behind it on no chain are held at the same join. Everything else off the chains is dimmed, as is everything but the chain an enumerated chain shows. Nodes the source reaches but the chain does not pass are counted in the toolbar.
- **Loop edge**: the event graph is cyclic (vehicle → localization → planning → control → vehicle). Events are ranked by their distance from the group's sources and edges are kept in that order; an edge that does not lead further from the sources is kept only while it closes no cycle, so a loop is cut where the long way round rejoins a chain, never on a source's own short way to a merging gate. The toolbar counts the cut edges.
- **Chain end**: how a group's chain stops is drawn at its last gate and named in the title. A _loop end_ is a return wire: out of the end of the gate, under the track and back along it, up into the start of the gate its message rejoins, labelled `↺` with that gate's name; the same wire leaves any gate on the chain whose message closes a loop further up. An _open end_ is a short stub with an end stop after the last gate, labelled under the block with the message nobody takes: an output no node subscribes to, an input that triggers no process, or a gate that publishes nothing. A _queued end_ is a stub into a slotted box: the last gate filled a queue (`to_queue`), and the chain hands off there to the processes reading it, named after `⇥`; those readers run on their own triggers, so no time is composed across the queue. A chain the hop limit cuts trails off without a stop. Clicking any of them opens a panel naming the two events of the loop, the readers of the queue, or the reason the chain is open.
- **Rate**: the design's declared rate, propagated from the clocks, labels every gate in the logical state. In the measured state the group title, the gate tooltip and the panels put the rate the run observed beside it: a port's from its take or publish count, a periodic gate's from the timer nearest its declared period, any other gate's from the first output it feeds. The design propagates the fastest trigger's rate through `and` and `or` gates alike, so a distortion corrector that declares a 50 Hz IMU among its triggers is declared at 50 Hz while the run shows the lidar rate; the panel flags a difference of more than a fifth. A queue stops the propagation: a corrector that queues the IMU and reads the queue on the cloud callback is declared at the lidar rate.

## States

The vertices are the process, queue and port events the node designs declare; clock roots are the `periodic` gates. A queue read is kept beside the trigger edges as its own relation and never walked. Every chain is analyzed from the design graph in every state; what changes is the time on it.

| State    | x axis                               | Numbers                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| -------- | ------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| logical  | rank (process gates from the source) | none; the default while nothing is measured                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| rates    | milliseconds                         | every paced gate runs for its expected latency (`expected_latency_ms` of the process, else a tenth of its interval); a timer-paced gate first waits for its next tick, any other gate waits out a run under way; a gate with no rate and no declared latency is an unmeasured placeholder of zero width                                                                                                                                                                                                  |
| measured | milliseconds                         | a loaded measurement file; a run without a sample stays the placeholder and is drawn faint; a gate the record says never ran is dead, drawn dashed, and delivers nothing downstream; a gate the run observed waits nothing of its own, its inputs carry the measured wait; a group a timeline covers is placed by it; only a group with a measured run is drawn, and without one the canvas names why: a window of the mode still recording or analyzing, or a record with no measured run of the design |

The axis is driven by one component of every summary: `min`, `mean`, `max`, or `mean + kσ` (k = 1, 2, 3); it opens on `mean`.

## Navigation

The page reads like a document at screen scale. The scroll wheel moves down and up the page, shift+scroll (or a sideways swipe) moves along the axis, and dragging pans. Ctrl+scroll, a pinch, or `time +` / `time −` zoom the millisecond scale, about the pointer or the centre of the view: blocks and hops stretch along the axis while tracks, glyphs and labels keep their size, and the ruler stays pinned to the top of the view. The scale opens with the longest sink chain fitted to the width of the view; `fit` returns to it.

## Timing model

Every cost and every arrival is a distribution summary `{ min, mean, max, sd, count }`, never a single number.

- **Series**: along a chain, `min`, `mean` and `max` add and _variances_ add (`sd = √Σsd²`).
- **`and` gate**: arrival folds as componentwise `max` over its branches.
- **`or` gate**: arrival folds as componentwise `min`. A gate with no declared type folds as `or` and is reported.
- **Expected run**: a process gate paced at `f` Hz runs for its expected latency `L`: the process's `expected_latency_ms` when declared, else a tenth of its interval `1/f`. A nested trigger condition (the `periodic` of an `and`/`or`, exported as a gate of its own) runs nothing.
- **Tick wait**: a gate a timer paces (a `periodic` gate, or an `and` gate with a `periodic` condition) waits for its next tick; a message lands at a random phase, so the wait is uniform on `[0, 1/f]`: `min 0`, `mean 1/2f`, `max 1/f`, `sd 1/(f·√12)`. A chain through three 10 Hz timer gates is at most 300 ms plus their runs.
- **Busy wait**: any other gate is one process that may still be running when its trigger arrives: with probability `L·f` a run is under way and what is left of it is uniform over the run, so the wait is `min 0`, `mean L²·f/2`, `max L`. A longer run waits longer.
- **Execution, wait and transport**: measured where the file has a sample, the design's expectation where it has none. A process run without a sample takes the expected run and is marked `expected` (drawn faint in the measured state); a gate with no rate and no declared latency, or a link without a sample, costs zero and is marked `unmeasured`. Both count as placeholders: at an `or` gate a branch that is fully measured takes precedence over one summing them. A gate whose node was never observed, whose process exited inside the window or never got past construction, or whose every declared output was never published is **dead**: its run is marked `dead` with the reason, nothing arrives downstream of it, an `or` gate folds the live branches only and an `and` gate waiting on it is dead itself. The gate panel names the reason. A group opens on the deepest chain the run completed; a dead chain stays in view as a side branch where it feeds the live one, and the title reads `never ran` only when no sink of the group is live. An input's wait before a measured run is the node's in→out response less the run, taken so that wait + run reproduces the response in min, mean and max; a gate the run observed has no sampling delay of its own, since that wait sits on its inputs and a timer's phase is not part of a measured chain.
- **`once` gate**: initialization, excluded from steady-state chains.
- **queue**: a chain end and no gate; its filler's chain stops at it with the filler's time, and a reader's chain starts from the reader's own trigger with nothing carried across.
- **`and` / `or` with a `periodic` condition**: the condition is a clock root of its own group, and a chain arriving over the gate's input pays the gate's design wait and run as any other paced gate does.
- **Three chains from one solve**: each fold records which branch supplied each component, so walking back from the sink yields the minimum, mean and maximum chain. They often differ.
- **Untraced gate**: a measured gate whose every branch is dead, over inputs its node never took, was fed through a transport the tracer does not see (such as a GPU blackboard). The dead gates behind it become unmeasured placeholders with a state row. A branch whose input was taken from a publisher outside the design stays dead.

What the marks in the panel mean:

- `≈` after a mean: the value was folded at an `and`/`or` gate and describes one branch, not the set. An `and` gate's mean is a lower bound.
- `?` after a spread: hops without an `sd` were skipped; the chain's `sd` is an estimate, never a bound. `max` remains the bound.
- At an `or` gate the folded number describes only the fastest branch; every branch is listed with its own summary, and **enumerate chains** expands the `or` choices into separate chains (every `and` branch kept), ranked by `max` and capped.

## Timeline placement

The composed solve starts every source of a group at zero and sums per-hop summaries along each branch, so branches meet at a joining gate by their sums: two free-running sensors keep no phase to each other. A timeline keeps that phase; it is measured from event instances, never composed.

- **Anchor**: an output the design fires from two or more input topics (a joining gate: a tracker, a concatenation). Every publish of it is one run.
- **Walk**: from a run, each declared trigger input back to the message the node last took on it, to that message's publish, and on through the publisher's declared triggers, up to events without a traced upstream (a bag player, a clock, another compute unit).
- **Bridge**: an input the node never took rides a transport the tracer does not see. The walk continues to the publish on that topic with the same header stamp, else the latest publish before the run within the response horizon, else through the design's publisher of the topic, which has no event of its own. Samples past a bridge count as `inferred`.
- **Offset**: event time minus run time, one sample per run; an event two branches reach in different instances keeps the latest. An event's offset is its median over the runs: the typical run, unmoved by a branch that sometimes delivers an older frame.

The studio places a group on the timeline that covers most of its ports (at least two):

1. Ports sit at their median offsets; a gate sits between its placed inputs and outputs, its run ending at its earliest placed output.
2. Events the timeline misses are composed from placed neighbours by the solved per-hop times, forward downstream and backward upstream.
3. A final pass in design order moves every event after its latest feeder, since medians of separate events come from separate runs and a gate drawn back from its publish by its solved run may start before its input. A run shrinks before its measured end moves.
4. The chain into the sink follows, at each gate, the branch whose arrival released it: the latest placed no later than the gate's start. The minimum, mean and maximum chains are this one chain: a timeline places only the typical run.
5. The axis counts from the group's earliest event; the `t₀` row counts from the joining gate or any placed source instead. Groups other than the active one keep their own zero.

The panels and the group title keep the composed numbers, which the stamp check and the stamp chains compare against. A record without `timelines[]` draws every group composed.

## Assumptions

The analysis takes these as given; where one fails, the view is silently wrong unless a guard is named.

Trace and matching:

- Data between nodes moves only through rmw publish and take. A transport outside rmw (GPU blackboard, shared memory, a custom IPC) is invisible; untraced gates and timeline bridges stand in for it.
- A take matches its publish by topic and DDS source timestamp, which is set inside the publish call; the hosts of a multi-host launch share a synchronized wall clock.
- One analysis clock serves every duration: ROS time when the system ran on `/clock`, else wall time; the replay rate holds over the window.
- The window holds every record: `overwritten_records` is zero.

Attribution:

- A callback runs on one thread; its publish is triggered by the latest take or timer fire on that thread, or by a recent intra-process upstream publish. Work handed to another thread, or a timer republishing cached data, breaks the attribution of `exec`.
- The response of an output to an input is the age of the latest arrival on that input: the node answers its newest message.

Design:

- The node designs declare the real trigger relation (which inputs fire which output, with `and`, `or`, `periodic`, `once` and queues); groups, folds and timeline walks come from it. `declared_diff` is the guard.
- Node paths and topics of the design are the names at run time.
- A stream keeps its message type except through a gate fed only by inputs of other types, which converts it; the clocks of streams one gate merges are peers.
- The window is steady state: initialization (`once`) is excluded and a loop is cut where it closes.

Timelines:

- The message that fed a run on an input is the last one the node took on it before the run. A node picking by stamp window or from a buffer (an approximate-time synchronizer, a concatenation matching by time) breaks this.
- A message keeps its header stamp across a hop the tracer does not see; the latest-publish bridge beyond it is a guess and is counted `inferred`.
- Branches hold one dominant phase to each other over the window, so the medians compose one typical run; sensors that drift in phase spread the offsets.
- A gate fires on the last of the inputs it waits for; the placed chain takes the latest input placed no later than its start.

Stamps:

- `header.stamp` (or a top-level `stamp`) is the data time, and a gate either carries an input's stamp or renews it.
- Equal stamp values joined by a causal walk through takes are one message; equal values without one are separate messages, and a value held by more than 64 endpoints is no message's.
- A stamp age outside 0 to 10 s comes from an unrelated clock and is dropped.

Composition:

- Hops along a chain are independent: means and variances add. A shared load correlates them, so `sd` is an estimate; `max` stays a bound.
- An `and` gate folds componentwise as `max`, an `or` gate as `min`; the folded mean describes one branch (`≈`).
- In the rates state, a message lands at a random phase of a timer, and a gate runs one process at a time.

Compute units:

- A topic that crosses units has one publishing node in the other unit; the merge names it as `publisher_unit`.
- A stamp chain across units is the sum of the two units' chains and the link (`joined`). Timelines are not joined across units.

## Measurement file

A run is loaded with the page when the mode has one, or by dropping a file (`.js` or `.json`) on the canvas. The studio serves the mode's newest measurement record, else the reference measurement the export carries, as `data/<mode>_latency.js`: the script `window.latencyData["<mode>"] = {...};`, which a page opened from `file://` can load where it cannot fetch JSON. A reference measurement is `latency/<mode>_latency.json` (or `.js`) beside the system definition file; the build copies it into `exports/<system>/latency/` unchanged, and the studio validates it before serving.

The runtime writes the file (schema `autoware_system_designer/latency/2`) from a traced run of the system, by default as a new record under the record root (`<package>/<system>/latency/<mode>/<stamp>.json`, or one part per compute unit under `<launch id>/` for a launch of several units, which the studio reads as one merged record); see the [runtime README](../../autoware_system_designer_runtime/README.md#system-measurement) for the command and the record layout. It is keyed by node path and topic, never by process name or `unique_id`: ids are name hashes and change whenever the design is edited.

```json
{
  "schema": "autoware_system_designer/latency/2",
  "mode": "Runtime",
  "run": {
    "window_s": 60.0,
    "window_wall_s": 120.0,
    "clock": { "base": "ros", "rate": 0.5, "samples": 6000 },
    "probe": true,
    "tracer": "0.1.0",
    "processes": 55,
    "overwritten_records": 0
  },
  "summary": {
    "design_nodes": 102,
    "observed_nodes": 100,
    "unobserved_nodes": 2,
    "nodes_exited": 1,
    "nodes_not_initialized": 1,
    "nodes_not_in_design": 12,
    "outputs_by_status": {
      "match": 28,
      "mismatch": 40,
      "rate_mismatch": 37,
      "unobserved": 105,
      "undeclared": 169,
      "unknown": 5
    },
    "links_by_transport": { "agnocast": 120, "bridged": 14, "ros": 61 }
  },
  "nodes": [
    {
      "node_path": "/localization/pose_twist_fusion_filter/ekf_localizer",
      "process": {
        "pids": [4242],
        "state": "running",
        "last_record": "2026-09-18T02:36:53+00:00"
      },
      "inputs": [
        {
          "topic": "/localization/pose_estimator/pose_with_covariance",
          "rate_hz": 10.0
        }
      ],
      "timers": [{ "period_ms": 20.0, "rate_hz": 49.9 }],
      "outputs": [
        {
          "topic": "/localization/kinematic_state",
          "rate_hz": 49.9,
          "trigger": { "kind": "timer", "period_ms": 20.0, "share": 0.998 },
          "exec": {
            "count": 2990,
            "min_ms": 0.9,
            "mean_ms": 1.4,
            "max_ms": 6.2,
            "sd_ms": 0.4
          },
          "response": [
            {
              "from": "/localization/pose_estimator/pose_with_covariance",
              "mean_ms": 51.2,
              "min_ms": 1.0,
              "max_ms": 104.0,
              "sd_ms": 29.0
            }
          ]
        }
      ],
      "declared_diff": [
        {
          "output": "/localization/kinematic_state",
          "declared": "periodic 50 Hz",
          "observed": "timer 20 ms @ 49.9 Hz",
          "status": "match"
        }
      ],
      "notes": {
        "declared_input_never_subscribed": ["<topic>"],
        "declared_trigger_never_taken": ["<topic>"],
        "declared_output_never_advertised": ["<topic>"]
      }
    }
  ],
  "links": [
    {
      "topic": "...",
      "publisher": "...",
      "subscriber": "...",
      "transport": "ros",
      "count": 600,
      "min_ms": 0.2,
      "mean_ms": 0.4,
      "max_ms": 3.0,
      "sd_ms": 0.3
    },
    {
      "topic": "...",
      "publisher": "...",
      "subscriber": "...",
      "intra_process": true
    }
  ],
  "chains": [
    {
      "from": "<node_path>:timer:<period_ms>",
      "to": "<node_path>:<topic>",
      "hops": 4,
      "terminal": true,
      "count": 580,
      "min_ms": 12.0,
      "mean_ms": 18.5,
      "max_ms": 41.0,
      "sd_ms": 4.2
    }
  ],
  "unobserved_nodes": ["<node_path>"],
  "unmatched_nodes": [
    { "node": "<fqn>", "pids": [1234], "publishes": 600, "takes": 0 }
  ]
}
```

- `run.clock` is the time base of every duration and rate: `ros` when the system ran on `/clock` (`use_sim_time`), with its rate against wall time and the number of `/clock` samples, else `wall`. `window_s` is the window in that base, `window_wall_s` the same window in wall time; measured rates and the design's declared rates then speak the same time.
- `nodes[].inputs[].rate_hz`, `nodes[].timers[].rate_hz` and `nodes[].outputs[].rate_hz` are the rates the run observed; the measured state shows them beside the design's declared rates in the group title, the gate tooltip and the panels.
- `nodes[].outputs[].response[]` supplies the wait of an input→gate edge: the row whose `from` is the input's topic, under the output the gate feeds, is the node's in→out time from that input's arrival to the publish; less the output's `exec` it is the wait the message spent before the run.
- `nodes[].outputs[].exec` supplies the execution cost of a process gate: the gate takes the record of the output topic it feeds (ports are trusted, process names are not). `trigger` is the dominant detected trigger of that output and `response` the age each input has when the output leaves. The gate panel names the detected trigger; the hop panel shows the link, the in→out response, the run and the wait left between them, and a group's title puts the composed total beside the record's own end-to-end chain (`chains[]`).
- `nodes[].outputs[].stamp_age` and `links[].stamp_age`, present when the run counted stamp ages, are the publish (take) time minus the message's stamp, with `p99_ms`: the data's age since it was stamped, upstream stages included. A link whose takes carry no valid communication time holds `stamp_age` alone. The view composes no chains from them; it checks each measured input→gate edge. Output stamp less input stamp, the in→out response less the age gained (output age less take age, means), is near zero (within 0.1 ms or a tenth of the response) when the gate carried its input's stamp, confirming the edge as the message's path; positive when the output was stamped at or near the run or from a newer input (renewed); negative when an older input's stamp was chosen. The hop panel shows the take age, the ages in and out and the verdict; the gate panel shows its output's stamp age, and a gate whose output does not carry the stamp is marked under its block. A group's panel and title show the stamp age at the sink, counted from the last spine gate that did not carry the stamp or, when every checked gate carried it, from before the chain's source published, by the age less the composed total.
- `stamp_chains[]`, present when the run counted stamp ages, are the chains the stamps identify: from a publish back through its node's earlier take of the same stamp to that message's publish (or through the intra-process publish that triggered it), up to where the stamp entered: a publish by a node that did not take it (it stamped it, or took the value under another stamp), or a take (`from_take`) from a publisher outside the trace (a bag player, another compute unit) or from a node that took messages on agnocast, whose stamps are not recorded, and may have carried one of theirs. `from` and `to` are `<node_path>:<topic>`, `path` the nodes between, and the summary the time from entry to publish. A group's panel lists the stamp chains into its sink, each beside the group's composed time over the same stretch where the entry lies on the group: event trace and stamps measure one path two ways, so a stamp chain checks the composed total; a renewing gate (a tracker stamping its extrapolation time) ends the stamp chain where the event trace continues.
- `timelines[]` places the events upstream of a joining gate at their offsets from its runs (see [Timeline placement](#timeline-placement)). `anchor` is the gate's output as `<node_path>:<topic>` and `runs` the publishes walked. Each of `events[]` is a `node`, `topic` and `kind` (`publish` or `take`) with the summary of its offset in ms (negative before the run), `median_ms`, and `inferred`, the samples found past a bridge. A record merged from several compute units keeps, per anchor, the timeline with the most runs.
- `nodes[].compute_unit` and `links[].compute_unit` name the unit that measured them in a record merged from several compute units; `run.units` holds each unit's run, and the toolbar lists the units. A link with `publisher_unit` crossed units: the taking unit did not trace the publisher, and the merge named the one node of another unit publishing the topic; the hop panel shows both units. A stamp chain with `joined` runs across units: one unit's stamp chain into a topic, the link, and the other unit's chain from the take of that topic, so its spread is composed, never measured.
- `nodes[].outputs[].size`, present when the run measured sizes (the tracer's `sizes` switch), is the number of publishes measured over the window, their `mean_bytes` and `bytes_per_s`, the load of the output as that mean times the rate of all its publishes in the window, read from the live counters at the window's open and close, and `peak_bytes_per_s`, the highest load over one second of a window read every second. The gate panel shows it with the load, the hop panel as the message size of the link, the Node panel beside the output's stamp age.
- `links[].untimed_takes` stands in place of the times on a link whose messages were taken on agnocast from a publisher outside the trace (another compute unit of the host): agnocast hands over no source time, so the link has a number of takes and no communication time. A merged record names its publisher as for any other link; the view draws the hop as not measured.
- `links[].transport` is how the messages went from the publisher to the subscriber, by the endpoints the two nodes created: `ros`, `agnocast`, or `bridged` when one of them is on agnocast and the other on ROS. A bridged link is measured from the publish of the publisher to the take of the subscriber; the bridge is no node of the file. A take over a bridge the unit did not trace (the units of a host share one) has no valid communication time when the unit traced the agnocast publisher; when another unit did, the time counts from the bridge's publish. A design link whose two ends were seen and that carried no message has a record of `topic`, `publisher`, `subscriber` and `transport` alone; a link without `transport` had an end the unit did not see, so its transport is not known. `summary.links_by_transport` counts the design links whose two ends were seen, those without a hop as `intra_process`. The hop panel shows a transport other than `ros`.
- `links[]` supplies the transport cost of a topic between an output and the input it feeds, keyed by `topic`; `publisher` and `subscriber` narrow the match and may be left out. A link marked `intra_process` crossed no DDS hop: it is drawn as a zero-length hop and its time is part of the downstream node's `exec`.
- `chains[]` is the measured end-to-end time from a detected timer to a publish, following the message flow. A group's title shows the measured record of its clock-root node to its sink beside the total composed from `exec` and `links`; the two are measured separately and never derived from one another.
- `declared_diff` compares each output's declared trigger (from the node design's process events) with the observed one; the rows appear in a gate's info panel and in the Node panel.
- `process` says what became of the node's process over the window: `state` is `running`, `exited` (the runtime saw the process end inside the window; `exit` carries the wall time, the exit code and the actor) or `not_initialized` (the process traced only the endpoints every node creates — `/rosout`, `/parameter_events`, `/clock` — so the node never got past construction; not judged for a node whose design declares no topic port). `last_record` is the wall time of the process's last trace record. Exits are known to the runtime only; an offline re-analysis of the trace directory reports `running` for a process it cannot see end.
- `notes` separates a declared trigger topic the node never subscribed to (`declared_input_never_subscribed`, the node never asked for it) from one it subscribed to and never received (`declared_trigger_never_taken`), and lists declared outputs it never advertised (`declared_output_never_advertised`), inputs it took that the design does not name and inputs that feed nothing declared.
- `sd_ms` and `count` are optional. A record without `sd_ms` is drawn without a whisker and excluded from the chain's `sd`, with the skipped hops counted.
- `summary` gives the run-level counts (design nodes observed, exited or never initialized, traced nodes outside the design, declared outputs per `declared_diff` status) so a consumer can judge a run without walking the records; `unobserved_nodes` lists the design nodes that produced no record and `unmatched_nodes` the traced nodes the design does not contain. An observed node is one with any trace record, so `observed_nodes` counts an exited or uninitialized node too; the state counts say how many of them were alive.

The first shape, `autoware_system_designer/latency/1` (`processes[]` keyed by node path and process name, `links[]`), stays readable.

The toolbar reports how many records of the file matched the design. There are no deadlines: a chain reports its minimum, mean and maximum; it asserts nothing.
