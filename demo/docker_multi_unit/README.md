# Multi-unit environment on Docker

One studio daemon per execution environment of the compute units, each in its own container,
standing in for a multi-ECU bench.
The containers build the system designer packages of this checkout and run the demo system
`autoware_system_designer_demo_systems:TypeAlpha`: the nodes of
[`autoware_system_designer_demo_nodes`](../autoware_system_designer_demo_nodes/README.md) on five onboard
units, exchanging `std_msgs` messages, every unit subscribing topics published on the others.

| Unit                 | Components                                 | Daemon port |
| -------------------- | ------------------------------------------ | ----------- |
| `sensing_perception` | sensing, perception, robot state publisher | 8781        |
| `map_localization`   | map, localization                          | 8782        |
| `planning_control`   | planning, control                          | 8783        |
| `vehicle_system`     | vehicle, system monitor, mrm monitor       | 8784        |
| `mrm`                | minimal risk maneuver, mrm bridge          | 8784        |

The units run in the communication domains of the system design, `main` (1) and `mrm` (3), whatever
`ASD_ROS_DOMAIN_ID` is. `mrm` runs in the environment of `vehicle_system`; the
domain bridge `mrm_bridge` on `mrm` carries its inputs and its control command between the domains,
and, at debug level `full` (mode `simulation`; mode `runtime` runs at `off`), its maneuver state to the mrm monitor, a debug node.

In `TypeAlphaSharedEnvironment` one daemon on port 8782 serves `map_localization` and `planning_control`.

This directory holds what every architecture shares: the image, its entry point, the compose
services (`compose.base.yaml`), the runner and the tests. Which units run where, on which devices,
ports and addresses, and which daemon serves the others is the content of the
[E/E architecture descriptions](../../autoware_system_designer.instructions.md) of the system, in
[`autoware_system_designer_demo_systems/design/ee_architecture`](../autoware_system_designer_demo_systems/design/ee_architecture).
A description added there and listed in the deployments table is a new architecture to run;
`ASD_SYSTEM` and `ASD_ARCHITECTURE_DIR` select the descriptions of another system.

## Architectures

| Architecture                 | Stands for                                                   | Network                                              | `sensing_perception` reaches its peers by  |
| ---------------------------- | ------------------------------------------------------------ | ---------------------------------------------------- | ------------------------------------------ |
| `TypeAlphaHost`              | containers of one ECU                                        | host network and IPC, DDS on loopback                | the shared loopback                        |
| `TypeAlphaNativeMain`        | one ECU: its operating system and three containers           | host network and IPC, DDS on loopback                | the shared loopback                        |
| `TypeAlphaBridge`            | separate ECUs                                                | bridge network `172.30.87.0/24`, fixed addresses     | their peer listeners, with mutual TLS      |
| `TypeAlphaLocalPair`         | two containers of the main ECU and two more ECUs             | the same network, two units in one network namespace | the shared loopback, a peer listener       |
| `TypeAlphaRemotePair`        | the main ECU, two containers of a second ECU and a third ECU | the same network, two peers behind one address       | two peer listeners on one address          |
| `TypeAlphaSharedEnvironment` | the main ECU, one environment of two units and a third ECU   | the same network, one daemon serving two units       | one peer listener, one link for both units |

`run.py` builds the workspace in a container, reads each architecture from the export
(`autoware-system-designer-studio environment --ee-architecture <name>`) and derives a Compose
project from it, written under the state directory:

| In the description                          | In the stand-in                                                              |
| ------------------------------------------- | ---------------------------------------------------------------------------- |
| An environment with compute units           | a service, its daemon given the architecture and the environment only        |
| A device                                    | the service holding a network namespace, with the device's addresses         |
| An environment on the device's network      | joins that namespace (`network_mode: service:<holder>`)                      |
| An environment with its own network         | holds a namespace of its own at its address                                  |
| `shared_memory` on environments of a device | one IPC namespace for them                                                   |
| `networks` with a subnet                    | bridge networks                                                              |
| The only device, or `ASD_HOST_DEVICE`       | this machine: host network and IPC for its containers                        |
| Its environment of kind `host`              | a daemon started on this machine, from the install tree `ASD_NATIVE_INSTALL` |
| Its interface address                       | this machine's address on the bridge network (the gateway)                   |
| `provides: [gpu]` on an environment         | the GPUs of this machine in its container (`gpus: all`)                      |

In every architecture the daemon of `sensing_perception` is in the main environment and has the
others as [peers](../../autoware_system_designer_studio/README.md#peers): its workbench and API on
port 8781 launch, observe and shut down every unit. Each daemon takes its compute units, port,
peers and peer listener from the [architecture](../../autoware_system_designer_studio/README.md#ee-architecture);
no site file is written.

Every daemon binds the loopback of its network namespace, and a daemon the main daemon reaches from
another network namespace also keeps a [peer listener](../../autoware_system_designer_studio/README.md#peers)
at the address of the description. `run.py` makes a peer certificate authority per `up`, keeps its
key in the state directory, and gives every environment a certificate of it naming the
environment's address; the main daemon and its peers know each other by those. A container holding
a network namespace runs an `sshd` on port 2222 as the unprivileged user `asd`, with the host's key
of the `up`, with which `run.py` forwards the main daemon's port to the same port on the host (a
daemon answers only requests whose `Host` names its port). DDS crosses the bridge network without
shared memory.

A main daemon in a container also serves the network of its device: its
[network listener](../../autoware_system_designer_studio/README.md#network-listener) is on the address
the architecture gives its environment, which this machine reaches as a unit of that network would.
`run.py` makes a certificate for that address per `up`, signed by itself, and the daemon has one
user, `operator` with the password `operator` (`ASD_OPERATOR`, `ASD_OPERATOR_PASSWORD`). The page
there monitors every unit; signed in, it launches and shuts them down, the units of the other
devices through the main daemon alone, whose peers have no network listener. Building, replaying
and settings stay on the loopback URL. The architectures on the host network (`TypeAlphaHost`,
`TypeAlphaNativeMain`) and a main daemon started on this machine have no network listener.

A daemon started on this machine needs the studio and the system built here for the same ROS
distribution as the image, and `ASD_NATIVE_INSTALL` naming that install tree; its output is
`native.log` in the state directory. `TypeAlphaNativeMain` has one, and so has any architecture
whose device `ASD_HOST_DEVICE` names has an environment of kind `host`:

```bash
ASD_HOST_DEVICE=ecu_a ASD_NATIVE_INSTALL=~/ws/install ./run.py up TypeAlphaBridge
```

runs `ecu_a/host` here and `ecu_b`, `ecu_c`, `ecu_d` as containers. The daemon here reaches their
peer listeners with its peer certificate from the site directory, and DDS crosses the bridge
network from this machine's address on it.

`ASD_HOST_DEVICE` names the device of the main environment: a main daemon in a container reaches
its peers by the addresses of the architecture, and this machine does not answer on one. The export of an
architecture is kept in the state directory and taken anew when a description or a device file is
newer than it; an architecture the workspace does not export is reported and left out.

## Use

```bash
./run.py architectures                # TypeAlphaBridge, TypeAlphaHost, ...
./run.py up TypeAlphaBridge           # build, start, wait until every daemon is healthy
./run.py url TypeAlphaBridge          # http://127.0.0.1:8781/ the main daemon's workbench,
                                      # https://172.30.87.11:8781/ its network listener
./run.py units TypeAlphaBridge        # environment, service, daemon port, address, network namespace, role of each unit
./run.py compose TypeAlphaBridge logs -f ecu_a-host
./run.py ssh TypeAlphaBridge ecu_b-host   # shell in a service with an sshd
./run.py down TypeAlphaBridge
```

The image holds the repositories of [`build_depends.repos`](../../build_depends.repos) as an underlay,
so this checkout alone is the workspace. One architecture runs at a time: they share the daemon
ports and the bridge subnet.

`up` runs the `build` service first: `colcon build` of the checkout (mounted read-only) into the
volume `asd-multi-unit-ws-<distro>`, which every architecture shares, so a later `up` rebuilds only
what changed, and reads the architectures from the new export. Launch a unit from the Launch activity of the workbench, or by request,
with the deploy variant built for the running architecture (`vehicle_x` is the one of `TypeAlphaBridge`; a daemon warns on
the variant of another architecture):

```bash
curl -s http://127.0.0.1:8781/api/rpc -H 'Content-Type: application/json' -H 'X-System-Designer-Client: shell' \
    -d '{"id": 1, "method": "launch.start", "params": {"system": "autoware_system_designer_demo_systems:TypeAlpha", "compute_unit": "map_localization", "mode": "runtime", "deploy": "vehicle_x"}}'
```

The network listener answers the same requests to a client that signed in, here with the session
cookie kept in a file and the certificate of the run:

```bash
site="${XDG_RUNTIME_DIR:-/tmp}/asd-multi-unit/site"
rpc() { curl -s --cacert "$site/listener.pem" -b "$site/../cookies" -c "$site/../cookies" https://172.30.87.11:8781/api/rpc \
    -H 'Content-Type: application/json' -H 'X-System-Designer-Client: shell' -d "$1"; }
rpc '{"id": 1, "method": "launch.shutdown", "params": {"compute_unit": "map_localization"}}'   # forbidden
rpc '{"id": 2, "method": "auth.login", "params": {"user": "operator", "password": "operator"}}'
rpc '{"id": 3, "method": "launch.shutdown", "params": {"compute_unit": "map_localization"}}'
```

A browser asks once to accept the certificate, which no authority signed.

With `ASD_STARTUP_SYSTEM` every daemon launches its own compute units of that system as it starts,
the way an ECU does at boot, and `health` of each reports the outcome under `startup`:

```bash
ASD_STARTUP_SYSTEM=autoware_system_designer_demo_systems:TypeAlpha ASD_STARTUP_MODE=runtime ASD_STARTUP_DEPLOY=vehicle_x \
    ./run.py up TypeAlphaBridge
```

| Variable                 | Default                             | Role                                            |
| ------------------------ | ----------------------------------- | ----------------------------------------------- |
| `ASD_ROS_DISTRO`         | `humble`                            | ROS distribution of the image                   |
| `ASD_ROS_DOMAIN_ID`      | `1`                                 | DDS domain of the containers' own tools         |
| `ASD_RMW_IMPLEMENTATION` | the distribution's                  | RMW implementation, e.g. `rmw_cyclonedds_cpp`   |
| `ASD_UID`, `ASD_GID`     | the calling user's                  | ids of the container user                       |
| `ASD_STATE_DIR`          | `$XDG_RUNTIME_DIR/asd-multi-unit`   | keys, known hosts, exports, derived projects    |
| `ASD_PACKAGES`           | studio, demo systems                | packages the `build` service builds up to       |
| `ASD_SYSTEM`             | `TypeAlpha`                         | system whose architectures are run              |
| `ASD_ARCHITECTURE_DIR`   | the demo systems' `ee_architecture` | directory of `<system>*.ee_architecture.yaml`   |
| `ASD_NATIVE_INSTALL`     | none                                | install tree of the daemon run on this machine  |
| `ASD_HOST_DEVICE`        | the only device of the architecture | device of the architecture that is this machine |
| `ASD_HOST_WORKSPACE`     | none                                | workspace of this machine to run instead        |
| `ASD_GPUS`               | passed to `provides: [gpu]`         | `none` runs those environments without a GPU    |
| `ASD_OPERATOR`           | `operator`                          | user of the main daemon's network listener      |
| `ASD_OPERATOR_PASSWORD`  | `operator`                          | password of that user                           |
| `ASD_STARTUP_SYSTEM`     | none                                | system every daemon launches its units of       |
| `ASD_STARTUP_MODE`       | the system's default                | mode of that launch                             |
| `ASD_STARTUP_DEPLOY`     | none                                | deploy variant of that launch                   |

The variables are the environment's own: `ROS_DISTRO` and `ROS_DOMAIN_ID` of the calling shell are
not read. Daemon ports and addresses are the description's.

## Another system

`ASD_HOST_WORKSPACE` names a colcon workspace built on this machine. Nothing is built in a
container then: the architectures are read from the export of that workspace, the containers mount
it read-only at its own path and their daemons serve its install tree, and so does the daemon
started here. With `ASD_SYSTEM` and `ASD_ARCHITECTURE_DIR` it stands in for the architecture of
any system of that workspace:

```bash
ASD_HOST_WORKSPACE=~/autoware ASD_SYSTEM=MySystem ASD_ARCHITECTURE_DIR=~/autoware/src/my_system/design/ee_architecture \
    ASD_HOST_DEVICE=main ./run.py up MySystem
```

The daemons need nothing but Python; a launch in a container needs what the system's nodes need,
which this image does not hold. An environment that provides `gpu` needs the NVIDIA container
toolkit on this machine; `ASD_GPUS=none` starts it without a GPU.

## Faults

A device other than the main daemon's can be cut off the way an ECU fails, with every unit on it.
The main daemon reports them `unreachable` within about 15 s and reads them anew once their daemons
answer again:

```bash
./run.py compose TypeAlphaBridge pause ecu_c-host                        # frozen ECU
./run.py compose TypeAlphaBridge unpause ecu_c-host
./run.py compose TypeAlphaBridge kill ecu_c-host                         # power loss
./run.py compose TypeAlphaBridge start ecu_c-host                        # power back, launch gone
docker network disconnect asd-typealphabridge_vehicle asd-typealphabridge-ecu_c-host-1
docker network connect --ip 172.30.87.13 asd-typealphabridge_vehicle asd-typealphabridge-ecu_c-host-1
./run.py compose TypeAlphaBridge exec -u root ecu_c-host tc qdisc add dev eth0 root netem delay 50ms loss 5%
```

## Tests

```bash
python3 -m pytest demo/docker_multi_unit/test            # --keep leaves the last architecture up
```

The tests carry the marker `docker` and are skipped without a Docker daemon. They bring up each
architecture in turn and drive every unit through its main daemon alone: the peers connect without
mismatch, a peer on another device on its peer listener, every unit launches, each
unit receives a topic of another unit, a client of the network listener watches and launches only once signed in, member output is readable, a shutdown ends one unit's
processes and leaves the others running, and the past runs of all units are listed and read. The
units of a device other than the main daemon's also stay reachable over a slow, lossy link, and are
reported `unreachable` and then read anew when the device is paused, taken off the network, or
killed and started again. The units, their services and devices are read from `run.py`; the
system and the topics listened to are the tests' own; the deploy is the one built for the architecture. `TypeAlphaNativeMain` is skipped
without `ASD_NATIVE_INSTALL`; with `ASD_HOST_DEVICE`, only the architecture `ASD_HOST_ARCHITECTURE`
names is run. They are not part of
`colcon test`.

## Limits

Docker does not reproduce NIC and switch timing, time synchronisation, GPU or Jetson targets, or
the start order of system services. `docker network disconnect` removes the container's interface,
where a pulled cable leaves it in place: the daemons find each other again, the DDS participants of
a running launch do not, and the unit needs a new launch. The same holds, some of the time, for
a device frozen longer than the discovery lease under Fast DDS, whose participants then never
match their peers again; CycloneDDS (`ASD_RMW_IMPLEMENTATION=rmw_cyclonedds_cpp`) finds them
within seconds. The tests launch the units of such a device anew, except after a freeze under
CycloneDDS.
