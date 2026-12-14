# autoware_system_designer_demo_nodes

Dummy nodes of the demo systems. Each node design under `design/node` is built into a node
that does what its design declares, with generated messages:

- every subscriber and publisher exists with the design's message type and quality of service;
- every process publishes its outputs when its trigger conditions fire: at the `periodic` rate,
  on each `on_input` message, on the first message of `once: <input>`, at start for `once`;
- a process with `on_input` conditions of two or more inputs joins them: it runs once every input
  that has delivered a message has a new one, as a concatenation waits for each of its clouds;
- `to_trigger` and `on_trigger` run the triggered process;
- a run lasts the process's `expected_latency_ms`, else a processing time of 1 to 5 ms fixed per
  node and process, each run spread by ±25 %; a `Header` carries the time the run started;
- a node starts its timers after a random launch delay of up to 1 s, and each `periodic` timer
  first ticks after a further random phase within its period (`launch delay`, `timer of <process>`
  in the log);
- a `bool` parameter defaulting to `${debug [output ...]}` switches the named debug outputs, every
  debug output of the node without names: they publish only while it is `true` (`debug switch
<parameter>` in the log);
- an observer subscribes the topics its delivery parameters name, the list of `${observed topics}`
  or the one of `${observed topic}`, with the type of `${observed message_type}` or, without one,
  the type the graph shows once the topic is published (`subscribed <topic>` in the log);
- each port logs one message every five seconds (`said <port> #<count>`, `heard <port> #<count>`).

The message types are `std_msgs` (text, numbers, arrays, `Header`, `ColorRGBA`), `tf2_msgs` for
`/tf` and `std_srvs` for services, so a system of these nodes runs on a ROS base installation.

| Message field `data` | Published value                  |
| -------------------- | -------------------------------- |
| string               | `<node> <port> #<count>`         |
| number               | the count (integers modulo 100)  |
| boolean              | alternating                      |
| array                | four numbers following the count |

`scripts/generate_dummy_nodes.py` generates one `DummyNode` subclass per design at configure time
and registers it as the component and executable named in the design's `launch`. In an `and`
condition the periodic conditions fire, or the input conditions when there is none, once every
other condition has received a message.
