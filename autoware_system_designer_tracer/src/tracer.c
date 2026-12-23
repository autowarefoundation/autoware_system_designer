// Copyright 2026 TIER IV, inc.
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

// LD_PRELOAD interposer over the rcl C API. Every hook forwards to the real
// function through dlsym(RTLD_NEXT) and hands what it saw to one observe_*
// function. Two tiers sit behind them:
//   counters  always on: atomic adds on the endpoint's slot of <pid>.stats;
//             a serialized publish adds its size;
//   events    while the control file says so: one fixed record in <pid>.trace.
// Two more counters follow the control file, off by default:
//   sizes     one publish per publisher and ASD_SIZE_SAMPLE_NS has its serialized
//             size computed from the type's introspection (size_probe.h, no
//             serialization or copy) and added to the publisher's slot;
//   ages      every publish and take reads its message's stamp in place
//             (stamp_probe.h) and adds its age in the process's ROS time to the
//             endpoint's slot; publish and take records carry the stamp.
// Init hooks register the endpoint's slot and append a name-table line; fini
// hooks release the slot. No hook takes a lock on the per-message path; only a
// sampled publish reads its message's lengths and, while ages are on, every message
// its stamp. The tracer is armed by ASD_TRACE_DIR; without it every hook is a plain
// forward. The files open on the first hook, so a process that never reaches rcl
// leaves none.
//
// Entry points per ROS distribution (add a row and a hook for a new one):
//   publish   rcl_publish, rcl_publish_serialized_message, rcl_publish_loaned_message
//   take      rcl_take, rcl_take_serialized_message, rcl_take_loaned_message
//   timer     rcl_timer_call (Humble); rcl_timer_call_with_info (Jazzy+, also
//             reached from rcl_timer_call)
//   init      rcl_publisher_init, rcl_subscription_init, rcl_timer_init (Humble);
//             rcl_timer_init2 (Jazzy+, also reached from rcl_timer_init)
//   fini      rcl_publisher_fini, rcl_subscription_fini, rcl_timer_fini
//   clock     rcl_set_ros_time_override
//   node      rcl_node_init, for the names of the nodes agnocast endpoints belong to
// Entry points of agnocast, which makes no rcl call: the functions behind its tracepoints,
// called after the fact with the addresses of its objects.
//   init      ros_trace_agnocast_node_init, _publisher_init, _subscription_init, _timer_init
//   publish   ros_trace_agnocast_publish
//   take      ros_trace_agnocast_take (polled), _create_callable (ahead of the callback)
//   timer     ros_trace_agnocast_create_timer_callable, then _callable_start on the executing thread
// They carry no message of a publish, no type and no end of an endpoint: agnocast endpoints have
// no sizes and ages, and keep their slot until their address serves another one.
// A process linked to a replay driver (ASD_REPLAY_SOCKET, see replay_link.c) is gated
// through the same hooks and these:
//   wait      rcl_wait
//   node      rcl_node_init
//   timer     rcl_timer_cancel, rcl_timer_reset
//   clock     rcl_clock_init, rcl_clock_fini, rcl_ros_clock_fini, rcl_enable_ros_time_override,
//             rcl_disable_ros_time_override, rcl_clock_add_jump_callback,
//             rcl_clock_remove_jump_callback
//   rclcpp    rclcpp::NodeOptions::use_intra_process_comms() const,
//             rclcpp::Executor::execute_any_executable(rclcpp::AnyExecutable &)

#include <dlfcn.h>
#include <link.h>
#include <errno.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>

#include <rcl/node.h>
#include <rcl/publisher.h>
#include <rcl/subscription.h>
#include <rcl/time.h>
#include <rcl/timer.h>
#include <rcutils/error_handling.h>
#include <rmw/rmw.h>

#include "key_map.h"
#include "replay.h"
#include "size_probe.h"
#include "stamp_probe.h"
#include "writer.h"

// ---- state -------------------------------------------------------------------

enum tracer_state { TRACER_UNSET = 0, TRACER_OFF = 1, TRACER_ON = 2 };

enum layout_state { LAYOUT_UNSET = 0, LAYOUT_PENDING = 1, LAYOUT_READY = 2 };

// Per publisher or subscription slot: its message type, the size layout once a sample
// looked it up, the time its next size is due, and the stamp layout once looked up.
typedef struct slot_info {
  const rosidl_message_type_support_t * type;
  asd_size_layout_t layout;
  int layout_state;
  uint64_t next_size_ns;
  asd_stamp_layout_t stamp;
  int stamp_state;
  int64_t last_entry;  // agnocast subscription: 1 + entry id of its latest take
} slot_info_t;

// The process's latest ROS time override and the wall time it was set at, under a
// sequence count that is odd while a writer holds g_clock_lock; seq 0: none yet.
typedef struct ros_time {
  uint64_t seq;
  int64_t ros_ns;
  uint64_t wall_ns;
} ros_time_t;

// One process's tracer. `events` opens on the first record the control file lets through.
typedef struct tracer {
  int state;
  int events_state;
  char dir[4096];
  uint64_t events_capacity;
  const asd_control_t * control;
  asd_names_t names;
  asd_stats_t stats;
  slot_info_t * slot_info;  // one per stats slot
  asd_events_t events;
  asd_key_map_t node_names;   // rcl_node_t or agnocast node base -> fully qualified name, never freed
  asd_key_map_t callbacks;    // agnocast callback id -> subscription
  asd_key_map_t callback_ids; // agnocast subscription -> callback id
  asd_key_map_t timer_calls;  // agnocast callable of a timer fire that has not run yet -> timer
} tracer_t;

static tracer_t g;
static ros_time_t g_ros_time;
static pthread_mutex_t g_state_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t g_clock_lock = PTHREAD_MUTEX_INITIALIZER;
static __thread uint32_t tls_tid = 0;
// This thread's latest take or timer fire: the start of a publish's callback time.
static __thread uint64_t tls_trigger_ns = 0;
static __thread asd_stats_slot_t * tls_trigger_slot = NULL;
// Set while a timer hook forwards to rcl; Jazzy's rcl_timer_call and rcl_timer_init reach the
// hooked rcl_timer_call_with_info and rcl_timer_init2, which then only forward.
static __thread bool tls_in_timer_hook = false;
// This thread's callable of an agnocast subscription callback that is yet to start.
static __thread const void * tls_take_callable = NULL;

static uint32_t current_tid(void)
{
  if (tls_tid == 0) {
    tls_tid = (uint32_t)syscall(SYS_gettid);
  }
  return tls_tid;
}

// Both tracer locks are held across fork() so no other thread is inside a
// locked section when the child is cut; the child starts with them released.
static void on_fork_prepare(void)
{
  pthread_mutex_lock(&g_state_lock);
  pthread_mutex_lock(&g_clock_lock);
}

static void on_fork_parent(void)
{
  pthread_mutex_unlock(&g_clock_lock);
  pthread_mutex_unlock(&g_state_lock);
}

// The files belong to one pid; a forked child starts over on its first hook.
static void on_fork_child(void)
{
  pthread_mutex_unlock(&g_clock_lock);
  pthread_mutex_unlock(&g_state_lock);
  memset(&g, 0, sizeof(g));
  tls_tid = 0;
  tls_trigger_ns = 0;
  tls_trigger_slot = NULL;
  tls_take_callable = NULL;
  asd_replay_at_fork_child();
}

static uint64_t env_count(const char * name, uint64_t fallback, uint64_t limit)
{
  const char * text = getenv(name);
  if (text == NULL || text[0] == '\0') {
    return fallback;
  }
  char * end = NULL;
  errno = 0;
  unsigned long long parsed = strtoull(text, &end, 10);
  bool is_number = text[0] >= '0' && text[0] <= '9' && *end == '\0' && errno == 0;
  if (!is_number || parsed == 0) {
    fprintf(stderr, "[asd_tracer] %s=%s is not a positive integer; using %llu\n", name, text,
            (unsigned long long)fallback);
    return fallback;
  }
  if (parsed > limit) {
    fprintf(stderr, "[asd_tracer] %s=%s exceeds %llu; capped\n", name, text, (unsigned long long)limit);
    return limit;
  }
  return parsed;
}

static int open_locked(void)
{
  const char * dir = getenv(ASD_TRACE_DIR_ENV);
  if (dir == NULL || dir[0] == '\0' || strlen(dir) >= sizeof(g.dir)) {
    return TRACER_OFF;
  }
  uint32_t pid = (uint32_t)getpid();
  uint32_t slots = (uint32_t)env_count(ASD_STATS_SLOTS_ENV, ASD_STATS_DEFAULT_SLOTS, ASD_STATS_MAX_SLOTS);
  if (asd_names_open(&g.names, dir, pid) != 0) {
    fprintf(stderr, "[asd_tracer] cannot open the name table in %s; tracing disabled\n", dir);
    return TRACER_OFF;
  }
  if (asd_stats_open(&g.stats, dir, pid, slots) != 0) {
    fprintf(stderr, "[asd_tracer] cannot open counters in %s; counters disabled\n", dir);
  } else {
    g.slot_info = calloc(g.stats.capacity, sizeof(slot_info_t));
  }
  strcpy(g.dir, dir);
  g.events_capacity = env_count(ASD_TRACE_CAPACITY_ENV, ASD_TRACE_DEFAULT_CAPACITY, ASD_TRACE_MAX_CAPACITY);
  g.control = asd_control_map(dir);
  return TRACER_ON;
}

static inline bool tracing(void)
{
  int state = __atomic_load_n(&g.state, __ATOMIC_ACQUIRE);
  if (state == TRACER_UNSET) {
    pthread_mutex_lock(&g_state_lock);
    if (g.state == TRACER_UNSET) {
      __atomic_store_n(&g.state, open_locked(), __ATOMIC_RELEASE);
    }
    state = g.state;
    pthread_mutex_unlock(&g_state_lock);
  }
  return state == TRACER_ON;
}

// Event records are wanted and the event file is open. Called only while tracing().
static inline bool recording(void)
{
  if (g.control != NULL && __atomic_load_n(&g.control->events, __ATOMIC_RELAXED) == 0) {
    return false;
  }
  int state = __atomic_load_n(&g.events_state, __ATOMIC_ACQUIRE);
  if (state == TRACER_UNSET) {
    pthread_mutex_lock(&g_state_lock);
    if (g.events_state == TRACER_UNSET) {
      int opened = TRACER_ON;
      if (asd_events_open(&g.events, g.dir, (uint32_t)getpid(), g.events_capacity) != 0) {
        fprintf(stderr, "[asd_tracer] cannot open the event file in %s; events disabled\n", g.dir);
        opened = TRACER_OFF;
      }
      __atomic_store_n(&g.events_state, opened, __ATOMIC_RELEASE);
    }
    state = g.events_state;
    pthread_mutex_unlock(&g_state_lock);
  }
  return state == TRACER_ON;
}

static inline bool sizes_on(void)
{
  return g.control != NULL && __atomic_load_n(&g.control->sizes, __ATOMIC_RELAXED) != 0;
}

static inline bool ages_on(void)
{
  return g.control != NULL && __atomic_load_n(&g.control->ages, __ATOMIC_RELAXED) != 0;
}

__attribute__((constructor)) static void tracer_init(void)
{
  pthread_atfork(on_fork_prepare, on_fork_parent, on_fork_child);
}

// Exit only turns the hooks off: a spinner thread may still be inside one, and
// the shared mappings and the flushed name table are complete without a close.
__attribute__((destructor)) static void tracer_fini(void)
{
  int on = TRACER_ON;
  __atomic_compare_exchange_n(&g.state, &on, TRACER_OFF, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
}

// ---- event records --------------------------------------------------------------

// A gid in the recorded width: the distribution's RMW_GID_STORAGE_SIZE bytes (24 on Humble,
// 16 on Jazzy and later), zero after them.
_Static_assert(RMW_GID_STORAGE_SIZE <= ASD_TRACE_GID_SIZE, "a gid fits the recorded width");

static void gid_copy(uint8_t out[ASD_TRACE_GID_SIZE], const rmw_gid_t * gid)
{
  memcpy(out, gid->data, RMW_GID_STORAGE_SIZE);
  memset(out + RMW_GID_STORAGE_SIZE, 0, ASD_TRACE_GID_SIZE - RMW_GID_STORAGE_SIZE);
}

_Static_assert(
  ASD_TRACE_TAKE_STAMP_OFFSET + sizeof(int64_t) == ASD_TRACE_GID_SIZE, "a take's stamp ends the gid");

// Whether the recorded gid leaves the bytes of a take's stamp zero.
static bool gid_tail_free(const uint8_t gid[ASD_TRACE_GID_SIZE])
{
  for (size_t i = ASD_TRACE_TAKE_STAMP_OFFSET; i < ASD_TRACE_GID_SIZE; ++i) {
    if (gid[i] != 0) {
      return false;
    }
  }
  return true;
}

static asd_trace_record_t * claim_record(uint64_t handle, uint64_t t_ns, uint64_t t2_ns, uint8_t flags)
{
  asd_trace_record_t * r = asd_events_claim(&g.events);
  if (r == NULL) {
    return NULL;
  }
  r->flags = flags;
  r->reserved = 0;
  r->tid = current_tid();
  r->t_ns = t_ns;
  r->t2_ns = t2_ns;
  r->handle = handle;
  memset(r->gid, 0, ASD_TRACE_GID_SIZE);
  r->seq = 0;
  return r;
}

static void write_clock_record(const rcl_clock_t * clock, uint64_t t_ns, int64_t ros_ns, uint8_t flags)
{
  asd_trace_record_t * r = claim_record((uint64_t)(uintptr_t)clock, t_ns, (uint64_t)ros_ns, flags);
  if (r != NULL) {
    asd_events_commit(r, ASD_REC_CLOCK);
  }
}

// ---- observers ----------------------------------------------------------------------

// Counts a take or timer fire on its slot and makes it this thread's trigger. Returns the time.
static uint64_t observe_trigger(const void * handle, asd_stats_slot_t ** slot_out)
{
  uint64_t t_ns = asd_now_realtime_ns();
  asd_stats_slot_t * slot = asd_stats_find(&g.stats, handle);
  tls_trigger_ns = t_ns;
  tls_trigger_slot = slot;
  if (slot != NULL) {
    asd_stats_count(slot, t_ns);
  }
  *slot_out = slot;
  return t_ns;
}

// The size layout of a publisher's type, looked up by the first sample, which may load
// the type's introspection library; NULL members while it is unknown or absent.
static asd_size_layout_t publisher_layout(slot_info_t * info, const rosidl_message_type_support_t * type)
{
  int state = __atomic_load_n(&info->layout_state, __ATOMIC_ACQUIRE);
  if (state == LAYOUT_READY) {
    return info->layout;
  }
  asd_size_layout_t none = {NULL, 0, 0};
  int unset = LAYOUT_UNSET;
  if (state != LAYOUT_UNSET ||
      !__atomic_compare_exchange_n(
        &info->layout_state, &unset, LAYOUT_PENDING, false, __ATOMIC_ACQUIRE, __ATOMIC_RELAXED))
  {
    return none;
  }
  info->layout = asd_size_layout(type);
  __atomic_store_n(&info->layout_state, LAYOUT_READY, __ATOMIC_RELEASE);
  return info->layout;
}

// Adds the serialized size of a publish's message when its publisher's next size is
// due; one caller claims each due time.
static void sample_size(asd_stats_slot_t * slot, const void * ros_message, uint64_t t_ns)
{
  if (g.slot_info == NULL) {
    return;
  }
  slot_info_t * info = &g.slot_info[slot - g.stats.slots];
  const rosidl_message_type_support_t * type = __atomic_load_n(&info->type, __ATOMIC_ACQUIRE);
  uint64_t due = __atomic_load_n(&info->next_size_ns, __ATOMIC_RELAXED);
  if (type == NULL || t_ns < due ||
      !__atomic_compare_exchange_n(
        &info->next_size_ns, &due, t_ns + ASD_SIZE_SAMPLE_NS, false, __ATOMIC_RELAXED, __ATOMIC_RELAXED))
  {
    return;
  }
  asd_size_layout_t layout = publisher_layout(info, type);
  if (layout.members != NULL) {
    asd_stats_bytes(slot, asd_size_of(layout, ros_message));
  }
}

// The stamp layout of an endpoint's type, looked up by its first message with ages on;
// no stamp while it is unknown or absent.
static asd_stamp_layout_t endpoint_stamp(slot_info_t * info)
{
  int state = __atomic_load_n(&info->stamp_state, __ATOMIC_ACQUIRE);
  if (state == LAYOUT_READY) {
    return info->stamp;
  }
  asd_stamp_layout_t none = {-1, -1, -1};
  const rosidl_message_type_support_t * type = __atomic_load_n(&info->type, __ATOMIC_ACQUIRE);
  int unset = LAYOUT_UNSET;
  if (type == NULL || state != LAYOUT_UNSET ||
      !__atomic_compare_exchange_n(
        &info->stamp_state, &unset, LAYOUT_PENDING, false, __ATOMIC_ACQUIRE, __ATOMIC_RELAXED))
  {
    return none;
  }
  info->stamp = asd_stamp_layout(asd_size_layout(type));
  __atomic_store_n(&info->stamp_state, LAYOUT_READY, __ATOMIC_RELEASE);
  return info->stamp;
}

// Stamp of the message an endpoint publishes or took, in ns; 0 when ages are off or the
// message has none. `ros_message` is a plain or loaned message, `serialized` a serialized one.
static int64_t message_stamp(
  const void * handle, const void * ros_message, const rcl_serialized_message_t * serialized)
{
  if (!ages_on() || g.slot_info == NULL) {
    return 0;
  }
  asd_stats_slot_t * slot = asd_stats_find(&g.stats, handle);
  if (slot == NULL) {
    return 0;
  }
  asd_stamp_layout_t layout = endpoint_stamp(&g.slot_info[slot - g.stats.slots]);
  if (serialized != NULL) {
    return asd_stamp_of_cdr(layout, serialized->buffer, serialized->buffer_length);
  }
  return asd_stamp_of(layout, ros_message);
}

// ROS time of the process at wall time `t_ns`: the latest override advanced by the wall
// time since, held as set under replay, whose driver steps it; wall time without one.
static int64_t ros_now(uint64_t t_ns)
{
  for (;;) {
    uint64_t seq = __atomic_load_n(&g_ros_time.seq, __ATOMIC_ACQUIRE);
    if (seq == 0) {
      return (int64_t)t_ns;
    }
    if (seq & 1) {
      continue;
    }
    int64_t ros_ns = __atomic_load_n(&g_ros_time.ros_ns, __ATOMIC_RELAXED);
    uint64_t wall_ns = __atomic_load_n(&g_ros_time.wall_ns, __ATOMIC_RELAXED);
    __atomic_thread_fence(__ATOMIC_ACQUIRE);
    if (__atomic_load_n(&g_ros_time.seq, __ATOMIC_RELAXED) != seq) {
      continue;
    }
    if (asd_replay_armed() || t_ns < wall_ns) {
      return ros_ns;
    }
    return ros_ns + (int64_t)(t_ns - wall_ns);
  }
}

// Called with g_clock_lock held.
static void note_ros_time(int64_t ros_ns, uint64_t wall_ns)
{
  uint64_t seq = g_ros_time.seq;
  __atomic_store_n(&g_ros_time.seq, seq + 1, __ATOMIC_RELAXED);
  __atomic_thread_fence(__ATOMIC_RELEASE);
  __atomic_store_n(&g_ros_time.ros_ns, ros_ns, __ATOMIC_RELAXED);
  __atomic_store_n(&g_ros_time.wall_ns, wall_ns, __ATOMIC_RELAXED);
  __atomic_store_n(&g_ros_time.seq, seq + 2, __ATOMIC_RELEASE);
}

// Adds the callback time of a publish to its slot and links the thread's trigger to it.
static void observe_output(asd_stats_slot_t * slot, uint64_t t_in)
{
  if (tls_trigger_ns == 0 || t_in < tls_trigger_ns || t_in - tls_trigger_ns > ASD_STATS_LATENCY_LIMIT_NS) {
    return;
  }
  asd_stats_latency(slot, (int64_t)(t_in - tls_trigger_ns));
  if (tls_trigger_slot != NULL) {
    asd_stats_link(&g.stats, tls_trigger_slot, slot);
  }
}

// `ros_message` is the message of a plain publish, `bytes` the size of a serialized one,
// `stamp` the message's stamp read before the publish (0: none).
static void observe_publish(
  const void * publisher, uint64_t t_in, uint8_t flags, const void * ros_message, uint64_t bytes, int64_t stamp)
{
  asd_stats_slot_t * slot = asd_stats_find(&g.stats, publisher);
  if (slot != NULL) {
    asd_stats_count(slot, t_in);
    if (stamp != 0) {
      asd_stats_age(slot, ros_now(t_in) - stamp);
    }
    if (flags & ASD_FLAG_SERIALIZED) {
      asd_stats_bytes(slot, bytes);
    } else if (ros_message != NULL && sizes_on()) {
      sample_size(slot, ros_message, t_in);
    }
    observe_output(slot, t_in);
  }
  if (recording()) {
    asd_trace_record_t * r = claim_record((uint64_t)(uintptr_t)publisher, t_in, asd_now_realtime_ns(), flags);
    if (r != NULL) {
      if (stamp != 0) {
        r->seq = (uint64_t)stamp;
        r->flags |= ASD_FLAG_STAMP;
      }
      asd_events_commit(r, ASD_REC_PUBLISH);
    }
  }
}

// `stamp` is the taken message's stamp (0: none).
static void observe_take(const void * subscription, const rmw_message_info_t * info, uint8_t flags, int64_t stamp)
{
  asd_stats_slot_t * slot;
  uint64_t t_ns = observe_trigger(subscription, &slot);
  if (slot != NULL && info->source_timestamp > 0) {
    asd_stats_latency(slot, (int64_t)t_ns - (int64_t)info->source_timestamp);
  }
  if (slot != NULL && stamp != 0) {
    asd_stats_age(slot, ros_now(t_ns) - stamp);
  }
  if (!recording()) {
    return;
  }
  asd_trace_record_t * r =
    claim_record((uint64_t)(uintptr_t)subscription, t_ns, (uint64_t)info->source_timestamp, flags);
  if (r == NULL) {
    return;
  }
  gid_copy(r->gid, &info->publisher_gid);
  if (stamp != 0 && gid_tail_free(r->gid)) {
    memcpy(r->gid + ASD_TRACE_TAKE_STAMP_OFFSET, &stamp, sizeof(stamp));
    r->flags |= ASD_FLAG_STAMP;
  }
  r->seq = info->publication_sequence_number;
  if (info->from_intra_process) {
    r->flags |= ASD_FLAG_FROM_INTRA;
  }
  asd_events_commit(r, ASD_REC_TAKE);
}

static void observe_timer(const void * timer)
{
  asd_stats_slot_t * slot;
  uint64_t t_ns = observe_trigger(timer, &slot);
  if (recording()) {
    asd_trace_record_t * r = claim_record((uint64_t)(uintptr_t)timer, t_ns, 0, 0);
    if (r != NULL) {
      asd_events_commit(r, ASD_REC_TIMER);
    }
  }
}

static void write_agnocast_record(const void * handle, uint64_t t_ns, uint64_t t2_ns, int64_t entry_id, uint8_t kind)
{
  asd_trace_record_t * r = claim_record((uint64_t)(uintptr_t)handle, t_ns, t2_ns, ASD_FLAG_AGNOCAST);
  if (r != NULL) {
    r->seq = (uint64_t)entry_id;
    asd_events_commit(r, kind);
  }
}

// The publish has returned: its entry time is not known, and a subscriber may already run.
static void observe_agnocast_publish(const void * publisher, int64_t entry_id)
{
  asd_stats_slot_t * slot = asd_stats_find(&g.stats, publisher);
  if (slot == NULL) {
    return;
  }
  uint64_t t_ns = asd_now_realtime_ns();
  asd_stats_count(slot, t_ns);
  observe_output(slot, t_ns);
  if (recording()) {
    write_agnocast_record(publisher, t_ns, t_ns, entry_id, ASD_REC_PUBLISH);
  }
}

// A polled subscription may be handed its latest message again; only the first take of it counts.
static void observe_agnocast_take(const void * subscription, int64_t entry_id)
{
  asd_stats_slot_t * slot = asd_stats_find(&g.stats, subscription);
  if (slot == NULL) {
    return;
  }
  if (g.slot_info != NULL) {
    int64_t * last = &g.slot_info[slot - g.stats.slots].last_entry;
    if (__atomic_exchange_n(last, entry_id + 1, __ATOMIC_RELAXED) == entry_id + 1) {
      return;
    }
  }
  uint64_t t_ns = observe_trigger(subscription, &slot);
  if (recording()) {
    write_agnocast_record(subscription, t_ns, 0, entry_id, ASD_REC_TAKE);
  }
}

// Clocks with the override enabled only (rclpy sets the value of every clock it
// attaches): keeps the latest ROS time for stamp ages and, while recording, writes one
// record per distinct value, as every node clock of a process receives the same /clock
// message. A value held longer than twice the gap before it (a paused /clock keeps
// publishing its frozen value) also records the last wall time it was seen, so the
// reader keeps the plateau flat.
static void observe_clock(const rcl_clock_t * clock, int64_t ros_ns)
{
  static int64_t held_ros_ns = -1;
  static uint64_t held_first_ns = 0;
  static uint64_t held_last_ns = 0;
  static uint64_t gap_before_ns = 0;

  bool record = recording();
  bool enabled = false;
  if (rcl_is_enabled_ros_time_override((rcl_clock_t *)clock, &enabled) != RCL_RET_OK) {
    rcutils_reset_error();
    enabled = false;
  }
  if (!enabled) {
    return;
  }
  uint64_t t_ns = asd_now_realtime_ns();
  pthread_mutex_lock(&g_clock_lock);
  note_ros_time(ros_ns, t_ns);
  if (!record) {
    pthread_mutex_unlock(&g_clock_lock);
    return;
  }
  if (ros_ns == held_ros_ns) {
    if (t_ns > held_last_ns) {
      held_last_ns = t_ns;
    }
    pthread_mutex_unlock(&g_clock_lock);
    return;
  }
  int64_t previous = held_ros_ns;
  uint64_t plateau_end = 0;
  if (previous >= 0 && gap_before_ns > 0 && held_last_ns - held_first_ns > 2 * gap_before_ns) {
    plateau_end = held_last_ns;
  }
  gap_before_ns = (previous >= 0 && t_ns > held_last_ns) ? t_ns - held_last_ns : 0;
  held_ros_ns = ros_ns;
  held_first_ns = t_ns;
  held_last_ns = t_ns;
  pthread_mutex_unlock(&g_clock_lock);

  if (plateau_end != 0) {
    write_clock_record(clock, plateau_end, previous, ASD_FLAG_CLOCK_LAST);
  }
  write_clock_record(clock, t_ns, ros_ns, 0);
}

// ---- name table ----------------------------------------------------------------------

static void gid_hex(const rmw_gid_t * gid, char out[ASD_TRACE_GID_SIZE * 2 + 1])
{
  static const char digits[] = "0123456789abcdef";
  uint8_t bytes[ASD_TRACE_GID_SIZE];
  gid_copy(bytes, gid);
  for (unsigned i = 0; i < ASD_TRACE_GID_SIZE; ++i) {
    out[2 * i] = digits[bytes[i] >> 4];
    out[2 * i + 1] = digits[bytes[i] & 0xf];
  }
  out[ASD_TRACE_GID_SIZE * 2] = '\0';
}

// Counters of `slot` as its endpoint starts: count, latency sum, latency count, latest time.
static void slot_base(int64_t slot, char out[96])
{
  if (slot < 0) {
    strcpy(out, "0\t0\t0\t0");
    return;
  }
  const asd_stats_slot_t * s = &g.stats.slots[slot];
  snprintf(
    out, 96, "%llu\t%llu\t%llu\t%llu", (unsigned long long)__atomic_load_n(&s->count, __ATOMIC_RELAXED),
    (unsigned long long)__atomic_load_n(&s->lat_sum_ns, __ATOMIC_RELAXED),
    (unsigned long long)__atomic_load_n(&s->lat_count, __ATOMIC_RELAXED),
    (unsigned long long)__atomic_load_n(&s->last_ns, __ATOMIC_RELAXED));
}

// Name-table line: time, kind, handle, node, topic, publisher gid, stats slot (-1: none),
// the slot's counters, the transport unless it is rcl (NULL). Returns the slot.
static int64_t register_endpoint(
  const char * kind, uint8_t slot_kind, const void * handle, const char * fqn, const char * topic,
  const rmw_gid_t * gid, const char * transport)
{
  int64_t slot = asd_stats_register(&g.stats, slot_kind, handle);
  char gid_text[ASD_TRACE_GID_SIZE * 2 + 1] = "";
  if (gid != NULL) {
    gid_hex(gid, gid_text);
  }
  char base[96];
  slot_base(slot, base);
  char line[4096];
  snprintf(
    line, sizeof(line), "%llu\t%s\t%llx\t%s\t%s\t%s\t%lld\t%s%s%s", (unsigned long long)asd_now_realtime_ns(), kind,
    (unsigned long long)(uintptr_t)handle, fqn != NULL ? fqn : "?", topic != NULL ? topic : "?", gid_text,
    (long long)slot, base, transport != NULL ? "\t" : "", transport != NULL ? transport : "");
  asd_names_line(&g.names, line);
  return slot;
}

// Name-table line: time, "timer", handle, period, stats slot (-1: none), the slot's counters.
static void register_timer(const void * handle, int64_t period)
{
  int64_t slot = asd_stats_register(&g.stats, ASD_SLOT_TIMER, handle);
  char base[96];
  slot_base(slot, base);
  char line[256];
  snprintf(
    line, sizeof(line), "%llu\ttimer\t%llx\t%lld\t%lld\t%s", (unsigned long long)asd_now_realtime_ns(),
    (unsigned long long)(uintptr_t)handle, (long long)period, (long long)slot, base);
  asd_names_line(&g.names, line);
}

static void note_node(const void * node, const char * fqn)
{
  char * name = fqn != NULL ? strdup(fqn) : NULL;
  if (name != NULL && !asd_key_map_put(&g.node_names, (uint64_t)(uintptr_t)node, (uint64_t)(uintptr_t)name)) {
    free(name);
  }
}

// ---- real-function lookup ---------------------------------------------------------

// Binds `real` to the next definition of `name`; the forward type is spelled out per
// hook so no hook depends on an rcl declaration that a distribution deprecates.
#define FORWARD(fn_type, name)                                     \
  static fn_type real_slot = NULL;                                 \
  fn_type real = __atomic_load_n(&real_slot, __ATOMIC_ACQUIRE);    \
  if (real == NULL) {                                              \
    real = (fn_type)dlsym(RTLD_NEXT, name);                        \
    if (real == NULL) {                                            \
      return RCL_RET_ERROR;                                        \
    }                                                              \
    __atomic_store_n(&real_slot, real, __ATOMIC_RELEASE);          \
  }

// ---- publish hooks ------------------------------------------------------------------

typedef rcl_ret_t (*publish_fn)(const rcl_publisher_t *, const void *, rmw_publisher_allocation_t *);
typedef rcl_ret_t (*publish_serialized_fn)(
  const rcl_publisher_t *, const rcl_serialized_message_t *, rmw_publisher_allocation_t *);
typedef rcl_ret_t (*publish_loaned_fn)(const rcl_publisher_t *, void *, rmw_publisher_allocation_t *);

static void after_publish(
  const rcl_publisher_t * publisher, uint64_t t_in, uint8_t flags, const void * ros_message, uint64_t bytes,
  int64_t stamp)
{
  if (tracing()) {
    observe_publish(publisher, t_in, flags, ros_message, bytes, stamp);
  }
  if (asd_replay_armed()) {
    asd_replay_publish(publisher);
  }
}

rcl_ret_t rcl_publish(
  const rcl_publisher_t * publisher, const void * ros_message, rmw_publisher_allocation_t * allocation)
{
  FORWARD(publish_fn, "rcl_publish");
  if (!tracing() && !asd_replay_armed()) {
    return real(publisher, ros_message, allocation);
  }
  int64_t stamp = tracing() ? message_stamp(publisher, ros_message, NULL) : 0;
  uint64_t t_in = asd_now_realtime_ns();
  rcl_ret_t ret = real(publisher, ros_message, allocation);
  if (ret == RCL_RET_OK) {
    after_publish(publisher, t_in, 0, ros_message, 0, stamp);
  }
  return ret;
}

rcl_ret_t rcl_publish_serialized_message(
  const rcl_publisher_t * publisher, const rcl_serialized_message_t * serialized_message,
  rmw_publisher_allocation_t * allocation)
{
  FORWARD(publish_serialized_fn, "rcl_publish_serialized_message");
  if (!tracing() && !asd_replay_armed()) {
    return real(publisher, serialized_message, allocation);
  }
  int64_t stamp = tracing() ? message_stamp(publisher, NULL, serialized_message) : 0;
  uint64_t t_in = asd_now_realtime_ns();
  rcl_ret_t ret = real(publisher, serialized_message, allocation);
  if (ret == RCL_RET_OK) {
    after_publish(publisher, t_in, ASD_FLAG_SERIALIZED, NULL, serialized_message->buffer_length, stamp);
  }
  return ret;
}

rcl_ret_t rcl_publish_loaned_message(
  const rcl_publisher_t * publisher, void * ros_message, rmw_publisher_allocation_t * allocation)
{
  FORWARD(publish_loaned_fn, "rcl_publish_loaned_message");
  if (!tracing() && !asd_replay_armed()) {
    return real(publisher, ros_message, allocation);
  }
  // A published loan goes back to the middleware: its stamp is read before.
  int64_t stamp = tracing() ? message_stamp(publisher, ros_message, NULL) : 0;
  uint64_t t_in = asd_now_realtime_ns();
  rcl_ret_t ret = real(publisher, ros_message, allocation);
  if (ret == RCL_RET_OK) {
    after_publish(publisher, t_in, ASD_FLAG_LOANED, NULL, 0, stamp);
  }
  return ret;
}

// ---- take hooks ----------------------------------------------------------------------

typedef rcl_ret_t (*take_fn)(
  const rcl_subscription_t *, void *, rmw_message_info_t *, rmw_subscription_allocation_t *);
typedef rcl_ret_t (*take_serialized_fn)(
  const rcl_subscription_t *, rcl_serialized_message_t *, rmw_message_info_t *, rmw_subscription_allocation_t *);
typedef rcl_ret_t (*take_loaned_fn)(
  const rcl_subscription_t *, void **, rmw_message_info_t *, rmw_subscription_allocation_t *);

// A caller that passes no message_info gets one of the hook's own, which rcl fills.
#define TAKE_INFO(message_info)                                  \
  rmw_message_info_t local;                                       \
  rmw_message_info_t * info = (message_info);                     \
  if (info == NULL) {                                             \
    memset(&local, 0, sizeof(local));                             \
    info = &local;                                                \
  }

// Under replay a take that finds nothing while a message is in flight waits for it.
#define TAKE(call)                                                                              \
  rcl_ret_t ret = (call);                                                                        \
  if (ret == RCL_RET_SUBSCRIPTION_TAKE_FAILED && asd_replay_armed()) {                           \
    for (unsigned attempt = 0; ret == RCL_RET_SUBSCRIPTION_TAKE_FAILED &&                        \
         asd_replay_take_retry(subscription, attempt); ++attempt) {                              \
      ret = (call);                                                                              \
    }                                                                                            \
  }

// `ros_message` is the taken plain or loaned message, `serialized` a taken serialized one.
static void after_take(
  const rcl_subscription_t * subscription, const rmw_message_info_t * info, uint8_t flags,
  const void * ros_message, const rcl_serialized_message_t * serialized)
{
  if (tracing()) {
    observe_take(subscription, info, flags, message_stamp(subscription, ros_message, serialized));
  }
  if (asd_replay_armed()) {
    asd_replay_take(subscription);
  }
}

rcl_ret_t rcl_take(
  const rcl_subscription_t * subscription, void * ros_message, rmw_message_info_t * message_info,
  rmw_subscription_allocation_t * allocation)
{
  FORWARD(take_fn, "rcl_take");
  if (!tracing() && !asd_replay_armed()) {
    return real(subscription, ros_message, message_info, allocation);
  }
  TAKE_INFO(message_info);
  TAKE(real(subscription, ros_message, info, allocation));
  if (ret == RCL_RET_OK) {
    after_take(subscription, info, 0, ros_message, NULL);
  }
  return ret;
}

rcl_ret_t rcl_take_serialized_message(
  const rcl_subscription_t * subscription, rcl_serialized_message_t * serialized_message,
  rmw_message_info_t * message_info, rmw_subscription_allocation_t * allocation)
{
  FORWARD(take_serialized_fn, "rcl_take_serialized_message");
  if (!tracing() && !asd_replay_armed()) {
    return real(subscription, serialized_message, message_info, allocation);
  }
  TAKE_INFO(message_info);
  TAKE(real(subscription, serialized_message, info, allocation));
  if (ret == RCL_RET_OK) {
    after_take(subscription, info, ASD_FLAG_SERIALIZED, NULL, serialized_message);
  }
  return ret;
}

rcl_ret_t rcl_take_loaned_message(
  const rcl_subscription_t * subscription, void ** loaned_message, rmw_message_info_t * message_info,
  rmw_subscription_allocation_t * allocation)
{
  FORWARD(take_loaned_fn, "rcl_take_loaned_message");
  if (!tracing() && !asd_replay_armed()) {
    return real(subscription, loaned_message, message_info, allocation);
  }
  TAKE_INFO(message_info);
  TAKE(real(subscription, loaned_message, info, allocation));
  if (ret == RCL_RET_OK) {
    after_take(subscription, info, ASD_FLAG_LOANED, *loaned_message, NULL);
  }
  return ret;
}

// ---- wait hook -------------------------------------------------------------------------

rcl_ret_t rcl_wait(rcl_wait_set_t * wait_set, int64_t timeout)
{
  FORWARD(asd_wait_fn, "rcl_wait");
  if (!asd_replay_armed()) {
    return real(wait_set, timeout);
  }
  return asd_replay_wait(real, wait_set, timeout);
}

// ---- timer hooks ----------------------------------------------------------------------

struct rcl_timer_call_info_s;
typedef rcl_ret_t (*timer_call_fn)(rcl_timer_t *);
typedef rcl_ret_t (*timer_call_with_info_fn)(rcl_timer_t *, struct rcl_timer_call_info_s *);
typedef rcl_ret_t (*timer_init_fn)(
  rcl_timer_t *, rcl_clock_t *, rcl_context_t *, int64_t, const rcl_timer_callback_t, rcl_allocator_t);
typedef rcl_ret_t (*timer_init2_fn)(
  rcl_timer_t *, rcl_clock_t *, rcl_context_t *, int64_t, const rcl_timer_callback_t, rcl_allocator_t, bool);

static void after_timer_call(const rcl_timer_t * timer)
{
  if (tracing()) {
    observe_timer(timer);
  }
  if (asd_replay_armed()) {
    asd_replay_timer_called(timer);
  }
}

// Under replay a timer of a wall clock is created on the process's driver clock.
static void after_timer_init(const rcl_timer_t * timer, rcl_clock_t * clock, int64_t period, bool swapped)
{
  if (tracing()) {
    register_timer(timer, period);
  }
  if (asd_replay_armed()) {
    asd_replay_timer(timer, clock, period, swapped);
  }
}

rcl_ret_t rcl_timer_call(rcl_timer_t * timer)
{
  FORWARD(timer_call_fn, "rcl_timer_call");
  tls_in_timer_hook = true;
  rcl_ret_t ret = real(timer);
  tls_in_timer_hook = false;
  if (ret == RCL_RET_OK) {
    after_timer_call(timer);
  }
  return ret;
}

// Jazzy and later: a process that never calls it never reaches the NULL forward on Humble.
rcl_ret_t rcl_timer_call_with_info(rcl_timer_t * timer, struct rcl_timer_call_info_s * call_info)
{
  FORWARD(timer_call_with_info_fn, "rcl_timer_call_with_info");
  rcl_ret_t ret = real(timer, call_info);
  if (ret == RCL_RET_OK && !tls_in_timer_hook) {
    after_timer_call(timer);
  }
  return ret;
}

rcl_ret_t rcl_timer_init(
  rcl_timer_t * timer, rcl_clock_t * clock, rcl_context_t * context, int64_t period,
  const rcl_timer_callback_t callback, rcl_allocator_t allocator)
{
  FORWARD(timer_init_fn, "rcl_timer_init");
  bool swapped = false;
  if (asd_replay_armed()) {
    clock = asd_replay_timer_clock(clock, &swapped);
  }
  tls_in_timer_hook = true;
  rcl_ret_t ret = real(timer, clock, context, period, callback, allocator);
  tls_in_timer_hook = false;
  if (ret == RCL_RET_OK) {
    after_timer_init(timer, clock, period, swapped);
  }
  return ret;
}

// Jazzy and later: a process that never calls it never reaches the NULL forward on Humble.
rcl_ret_t rcl_timer_init2(
  rcl_timer_t * timer, rcl_clock_t * clock, rcl_context_t * context, int64_t period,
  const rcl_timer_callback_t callback, rcl_allocator_t allocator, bool autostart)
{
  FORWARD(timer_init2_fn, "rcl_timer_init2");
  bool swapped = false;
  if (!tls_in_timer_hook && asd_replay_armed()) {
    clock = asd_replay_timer_clock(clock, &swapped);
  }
  rcl_ret_t ret = real(timer, clock, context, period, callback, allocator, autostart);
  if (ret == RCL_RET_OK && !tls_in_timer_hook) {
    after_timer_init(timer, clock, period, swapped);
  }
  return ret;
}

typedef rcl_ret_t (*timer_fn)(rcl_timer_t *);

rcl_ret_t rcl_timer_cancel(rcl_timer_t * timer)
{
  FORWARD(timer_fn, "rcl_timer_cancel");
  rcl_ret_t ret = real(timer);
  if (ret == RCL_RET_OK && asd_replay_armed()) {
    asd_replay_timer_changed(timer);
  }
  return ret;
}

rcl_ret_t rcl_timer_reset(rcl_timer_t * timer)
{
  FORWARD(timer_fn, "rcl_timer_reset");
  rcl_ret_t ret = real(timer);
  if (ret == RCL_RET_OK && asd_replay_armed()) {
    asd_replay_timer_changed(timer);
  }
  return ret;
}

// ---- clock hooks ----------------------------------------------------------------------

typedef rcl_ret_t (*set_ros_time_override_fn)(rcl_clock_t *, rcl_time_point_value_t);
typedef rcl_ret_t (*clock_fn)(rcl_clock_t *);
typedef rcl_ret_t (*clock_init_fn)(rcl_clock_type_t, rcl_clock_t *, rcl_allocator_t *);
typedef rcl_ret_t (*add_jump_callback_fn)(rcl_clock_t *, rcl_jump_threshold_t, rcl_jump_callback_t, void *);
typedef rcl_ret_t (*remove_jump_callback_fn)(rcl_clock_t *, rcl_jump_callback_t, void *);

// rclcpp's TimeSource sets the override on every /clock message while use_sim_time
// is on; the records map wall time to ROS time for the analysis. Under replay the
// driver is the only source of ROS time.
rcl_ret_t rcl_set_ros_time_override(rcl_clock_t * clock, rcl_time_point_value_t time_value)
{
  FORWARD(set_ros_time_override_fn, "rcl_set_ros_time_override");
  if (asd_replay_armed() && asd_replay_drops_time_override()) {
    return RCL_RET_OK;
  }
  rcl_ret_t ret = real(clock, time_value);
  if (ret == RCL_RET_OK && tracing()) {
    observe_clock(clock, time_value);
  }
  return ret;
}

// Under replay every ROS clock reads the driver's time from its creation on, whatever
// use_sim_time says.
rcl_ret_t rcl_clock_init(rcl_clock_type_t clock_type, rcl_clock_t * clock, rcl_allocator_t * allocator)
{
  FORWARD(clock_init_fn, "rcl_clock_init");
  rcl_ret_t ret = real(clock_type, clock, allocator);
  if (ret == RCL_RET_OK && clock_type == RCL_ROS_TIME && asd_replay_armed()) {
    ret = rcl_enable_ros_time_override(clock);
  }
  return ret;
}

rcl_ret_t rcl_enable_ros_time_override(rcl_clock_t * clock)
{
  FORWARD(clock_fn, "rcl_enable_ros_time_override");
  if (!asd_replay_armed()) {
    return real(clock);
  }
  asd_replay_clock_lock();
  rcl_ret_t ret = real(clock);
  if (ret == RCL_RET_OK) {
    asd_replay_clock_enabled(clock);
  }
  asd_replay_clock_unlock();
  return ret;
}

rcl_ret_t rcl_disable_ros_time_override(rcl_clock_t * clock)
{
  FORWARD(clock_fn, "rcl_disable_ros_time_override");
  if (asd_replay_armed()) {
    return RCL_RET_OK;
  }
  return real(clock);
}

rcl_ret_t rcl_clock_fini(rcl_clock_t * clock)
{
  FORWARD(clock_fn, "rcl_clock_fini");
  if (!asd_replay_armed()) {
    return real(clock);
  }
  asd_replay_clock_lock();
  asd_replay_clock_gone(clock);
  rcl_ret_t ret = real(clock);
  asd_replay_clock_unlock();
  return ret;
}

rcl_ret_t rcl_ros_clock_fini(rcl_clock_t * clock)
{
  FORWARD(clock_fn, "rcl_ros_clock_fini");
  if (!asd_replay_armed()) {
    return real(clock);
  }
  asd_replay_clock_lock();
  asd_replay_clock_gone(clock);
  rcl_ret_t ret = real(clock);
  asd_replay_clock_unlock();
  return ret;
}

rcl_ret_t rcl_clock_add_jump_callback(
  rcl_clock_t * clock, rcl_jump_threshold_t threshold, rcl_jump_callback_t callback, void * user_data)
{
  FORWARD(add_jump_callback_fn, "rcl_clock_add_jump_callback");
  if (!asd_replay_armed()) {
    return real(clock, threshold, callback, user_data);
  }
  asd_replay_clock_lock();
  rcl_ret_t ret = real(clock, threshold, callback, user_data);
  asd_replay_clock_unlock();
  return ret;
}

rcl_ret_t rcl_clock_remove_jump_callback(rcl_clock_t * clock, rcl_jump_callback_t callback, void * user_data)
{
  FORWARD(remove_jump_callback_fn, "rcl_clock_remove_jump_callback");
  if (!asd_replay_armed()) {
    return real(clock, callback, user_data);
  }
  asd_replay_clock_lock();
  rcl_ret_t ret = real(clock, callback, user_data);
  asd_replay_clock_unlock();
  return ret;
}

// ---- node hook -------------------------------------------------------------------------

typedef rcl_ret_t (*node_init_fn)(
  rcl_node_t *, const char *, const char *, rcl_context_t *, const rcl_node_options_t *);

rcl_ret_t rcl_node_init(
  rcl_node_t * node, const char * name, const char * namespace_, rcl_context_t * context,
  const rcl_node_options_t * options)
{
  FORWARD(node_init_fn, "rcl_node_init");
  rcl_ret_t ret = real(node, name, namespace_, context, options);
  if (ret == RCL_RET_OK && tracing()) {
    note_node(node, rcl_node_get_fully_qualified_name(node));
  }
  if (ret == RCL_RET_OK && asd_replay_armed()) {
    asd_replay_node(node);
  }
  return ret;
}

// ---- rclcpp hook -----------------------------------------------------------------------

// rclcpp functions hooked by their mangled names.
#define RCLCPP_INTRA_PROCESS _ZNK6rclcpp11NodeOptions23use_intra_process_commsEv
#define RCLCPP_EXECUTE _ZN6rclcpp8Executor22execute_any_executableERNS_13AnyExecutableE
#define SYMBOL_TEXT_(symbol) #symbol
#define SYMBOL_TEXT(symbol) SYMBOL_TEXT_(symbol)
// Library whose presence makes the process one of rclcpp.
#define RCLCPP_LIBRARY "librclcpp.so"

static const struct
{
  const char * name;
  const char * symbol;
} RCLCPP_HOOKS[] = {
  {"intra_process", SYMBOL_TEXT(RCLCPP_INTRA_PROCESS)},
  {"execute", SYMBOL_TEXT(RCLCPP_EXECUTE)},
};

static int is_rclcpp(struct dl_phdr_info * info, size_t size, void * found)
{
  (void)size;
  if (info->dlpi_name != NULL && strstr(info->dlpi_name, RCLCPP_LIBRARY) != NULL) {
    *(bool *)found = true;
    return 1;
  }
  return 0;
}

static int find_rclcpp(struct dl_phdr_info * info, size_t size, void * path)
{
  (void)size;
  if (info->dlpi_name != NULL && strstr(info->dlpi_name, RCLCPP_LIBRARY) != NULL) {
    *(const char **)path = info->dlpi_name;
    return 1;
  }
  return 0;
}

// Real definition of an rclcpp hook: the next one in the global scope, else the one of the loaded
// rclcpp library, which RTLD_NEXT does not reach when the library is loaded RTLD_LOCAL.
static void * rclcpp_real(const char * symbol)
{
  void * real = dlsym(RTLD_NEXT, symbol);
  if (real != NULL) {
    return real;
  }
  const char * path = NULL;
  dl_iterate_phdr(find_rclcpp, &path);
  if (path == NULL) {
    return NULL;
  }
  void * library = dlopen(path, RTLD_LAZY | RTLD_NOLOAD);
  if (library == NULL) {
    return NULL;
  }
  real = dlsym(library, symbol);
  // The loaded library keeps its own reference; this one only came from RTLD_NOLOAD.
  dlclose(library);
  return real;
}

// A hook without its real definition cannot keep the process's behavior, so the process stops.
static void * rclcpp_real_or_abort(const char * symbol)
{
  void * real = rclcpp_real(symbol);
  if (real == NULL) {
    fprintf(stderr, "[asd_tracer] no definition of %s beside the tracer; aborting\n", symbol);
    abort();
  }
  return real;
}

void asd_replay_hook_state(char * text, size_t size)
{
  bool rclcpp = false;
  dl_iterate_phdr(is_rclcpp, &rclcpp);
  if (!rclcpp) {
    snprintf(text, size, "-");
    return;
  }
  size_t used = 0;
  text[0] = '\0';
  for (size_t i = 0; i < sizeof(RCLCPP_HOOKS) / sizeof(RCLCPP_HOOKS[0]); ++i) {
    if (rclcpp_real(RCLCPP_HOOKS[i].symbol) == NULL && used < size) {
      used += (size_t)snprintf(text + used, size - used, "%s%s", used > 0 ? "," : "", RCLCPP_HOOKS[i].name);
    }
  }
  if (used == 0) {
    snprintf(text, size, "ok");
  }
}

typedef bool (*node_option_fn)(const void *);

// rclcpp::NodeOptions::use_intra_process_comms() const. An intra-process delivery makes no
// rcl call, so under replay every node is created without it.
bool RCLCPP_INTRA_PROCESS(const void * self)
{
  static node_option_fn real_slot = NULL;
  if (asd_replay_armed()) {
    return false;
  }
  node_option_fn real = __atomic_load_n(&real_slot, __ATOMIC_ACQUIRE);
  if (real == NULL) {
    real = (node_option_fn)rclcpp_real_or_abort(SYMBOL_TEXT(RCLCPP_INTRA_PROCESS));
    __atomic_store_n(&real_slot, real, __ATOMIC_RELEASE);
  }
  return real(self);
}

typedef void (*execute_fn)(void *, void *);

static void callback_exit(const bool * entered)
{
  if (*entered) {
    asd_replay_callback_exit();
  }
}

// rclcpp::Executor::execute_any_executable(rclcpp::AnyExecutable &): its return is the end of
// one callback, also when the callback throws.
void RCLCPP_EXECUTE(void * executor, void * any_executable)
{
  static execute_fn real_slot = NULL;
  execute_fn real = __atomic_load_n(&real_slot, __ATOMIC_ACQUIRE);
  if (real == NULL) {
    real = (execute_fn)rclcpp_real_or_abort(SYMBOL_TEXT(RCLCPP_EXECUTE));
    __atomic_store_n(&real_slot, real, __ATOMIC_RELEASE);
  }
  bool entered __attribute__((cleanup(callback_exit))) = asd_replay_armed();
  if (entered) {
    asd_replay_callback_enter();
  }
  real(executor, any_executable);
}

// ---- endpoint init hooks ---------------------------------------------------------------

typedef rcl_ret_t (*publisher_init_fn)(
  rcl_publisher_t *, const rcl_node_t *, const rosidl_message_type_support_t *, const char *,
  const rcl_publisher_options_t *);
typedef rcl_ret_t (*subscription_init_fn)(
  rcl_subscription_t *, const rcl_node_t *, const rosidl_message_type_support_t *, const char *,
  const rcl_subscription_options_t *);

// Gives a new endpoint's slot its message type; its layouts are looked up again.
static void note_type(int64_t slot, const rosidl_message_type_support_t * type_support)
{
  if (slot < 0 || g.slot_info == NULL) {
    return;
  }
  slot_info_t * info = &g.slot_info[slot];
  __atomic_store_n(&info->next_size_ns, 0, __ATOMIC_RELAXED);
  __atomic_store_n(&info->layout_state, LAYOUT_UNSET, __ATOMIC_RELAXED);
  __atomic_store_n(&info->stamp_state, LAYOUT_UNSET, __ATOMIC_RELAXED);
  __atomic_store_n(&info->last_entry, 0, __ATOMIC_RELAXED);
  __atomic_store_n(&info->type, type_support, __ATOMIC_RELEASE);
}

static const char * node_name(const rcl_node_t * node)
{
  return node != NULL ? rcl_node_get_fully_qualified_name(node) : NULL;
}

rcl_ret_t rcl_publisher_init(
  rcl_publisher_t * publisher, const rcl_node_t * node, const rosidl_message_type_support_t * type_support,
  const char * topic_name, const rcl_publisher_options_t * options)
{
  FORWARD(publisher_init_fn, "rcl_publisher_init");
  rcl_ret_t ret = real(publisher, node, type_support, topic_name, options);
  if (ret == RCL_RET_OK && tracing()) {
    rmw_gid_t gid;
    memset(&gid, 0, sizeof(gid));
    const rmw_gid_t * gid_ptr = NULL;
    rmw_publisher_t * rmw_pub = rcl_publisher_get_rmw_handle(publisher);
    if (rmw_pub != NULL && rmw_get_gid_for_publisher(rmw_pub, &gid) == RMW_RET_OK) {
      gid_ptr = &gid;
    }
    int64_t slot =
      register_endpoint(
        "pub", ASD_SLOT_PUB, publisher, node_name(node), rcl_publisher_get_topic_name(publisher), gid_ptr, NULL);
    note_type(slot, type_support);
  }
  if (ret == RCL_RET_OK && asd_replay_armed()) {
    asd_replay_endpoint(
      'p', publisher, node, rcl_publisher_get_topic_name(publisher), rcl_publisher_get_actual_qos(publisher));
  }
  return ret;
}

rcl_ret_t rcl_subscription_init(
  rcl_subscription_t * subscription, const rcl_node_t * node,
  const rosidl_message_type_support_t * type_support, const char * topic_name,
  const rcl_subscription_options_t * options)
{
  FORWARD(subscription_init_fn, "rcl_subscription_init");
  rcl_ret_t ret = real(subscription, node, type_support, topic_name, options);
  if (ret == RCL_RET_OK && tracing()) {
    int64_t slot = register_endpoint(
      "sub", ASD_SLOT_SUB, subscription, node_name(node), rcl_subscription_get_topic_name(subscription), NULL, NULL);
    note_type(slot, type_support);
  }
  if (ret == RCL_RET_OK && asd_replay_armed()) {
    asd_replay_endpoint(
      's', subscription, node, rcl_subscription_get_topic_name(subscription),
      rcl_subscription_get_actual_qos(subscription));
  }
  return ret;
}

// ---- endpoint fini hooks ---------------------------------------------------------------

typedef rcl_ret_t (*publisher_fini_fn)(rcl_publisher_t *, rcl_node_t *);
typedef rcl_ret_t (*subscription_fini_fn)(rcl_subscription_t *, rcl_node_t *);
typedef rcl_ret_t (*timer_fini_fn)(rcl_timer_t *);

// Frees the slot of a finalized endpoint for the next one. Opens nothing: a
// process whose first hook is a fini has no endpoint to release.
static void release_endpoint(const void * handle)
{
  if (__atomic_load_n(&g.state, __ATOMIC_ACQUIRE) == TRACER_ON) {
    const asd_stats_slot_t * released = asd_stats_unregister(&g.stats, handle);
    if (released != NULL && released == tls_trigger_slot) {
      tls_trigger_slot = NULL;
    }
  }
  if (asd_replay_armed()) {
    asd_replay_release(handle);
  }
}

rcl_ret_t rcl_publisher_fini(rcl_publisher_t * publisher, rcl_node_t * node)
{
  FORWARD(publisher_fini_fn, "rcl_publisher_fini");
  release_endpoint(publisher);
  return real(publisher, node);
}

rcl_ret_t rcl_subscription_fini(rcl_subscription_t * subscription, rcl_node_t * node)
{
  FORWARD(subscription_fini_fn, "rcl_subscription_fini");
  release_endpoint(subscription);
  return real(subscription, node);
}

rcl_ret_t rcl_timer_fini(rcl_timer_t * timer)
{
  FORWARD(timer_fini_fn, "rcl_timer_fini");
  release_endpoint(timer);
  return real(timer);
}

// ---- agnocast hooks ----------------------------------------------------------------------

// Calls the next definition of a tracepoint function; without one the tracepoint is only observed.
#define FORWARD_TRACE(fn_type, name, ...)                          \
  do {                                                             \
    static fn_type real_slot = NULL;                               \
    fn_type real = __atomic_load_n(&real_slot, __ATOMIC_ACQUIRE);  \
    if (real == NULL) {                                            \
      real = (fn_type)dlsym(RTLD_NEXT, name);                      \
      __atomic_store_n(&real_slot, real, __ATOMIC_RELEASE);        \
    }                                                              \
    if (real != NULL) {                                            \
      real(__VA_ARGS__);                                           \
    }                                                              \
  } while (0)

// Topics that carry the requests and responses of agnocast's services.
#define AGNOCAST_SERVICE_PREFIX "/AGNOCAST_SRV_"

typedef void (*agnocast_node_init_fn)(const void *, const char *, const char *);
typedef void (*agnocast_publisher_init_fn)(const void *, const void *, const char *, size_t);
typedef void (*agnocast_subscription_init_fn)(
  const void *, const void *, const void *, const void *, const char *, const char *, size_t, uint64_t);
typedef void (*agnocast_timer_init_fn)(
  const void *, const void *, const void *, const void *, const char *, int64_t);
typedef void (*agnocast_publish_fn)(const void *, int64_t);
typedef void (*agnocast_take_fn)(const void *, const void *, int64_t);
typedef void (*agnocast_create_callable_fn)(const void *, int64_t, uint64_t);
typedef void (*agnocast_create_timer_callable_fn)(const void *, const void *);
typedef void (*agnocast_callable_start_fn)(const void *);

// Gives the slot and the callback id of a gone agnocast object back once its address serves a new one.
static void replace_agnocast(const void * handle)
{
  uint64_t callback_id = asd_key_map_take(&g.callback_ids, (uint64_t)(uintptr_t)handle);
  if (callback_id != 0) {
    asd_key_map_take(&g.callbacks, callback_id);
  }
  const asd_stats_slot_t * released = asd_stats_unregister(&g.stats, handle);
  if (released != NULL && released == tls_trigger_slot) {
    tls_trigger_slot = NULL;
  }
}

// Registers an endpoint of a named node. An agnocast node subscribes to /clock before it is named, and
// its address is no rcl node; that endpoint and those of services stay out.
static bool register_agnocast(
  const char * kind, uint8_t slot_kind, const void * handle, const void * node, const char * topic)
{
  replace_agnocast(handle);
  const char * fqn = (const char *)(uintptr_t)asd_key_map_get(&g.node_names, (uint64_t)(uintptr_t)node);
  if (fqn == NULL || strncmp(topic, AGNOCAST_SERVICE_PREFIX, strlen(AGNOCAST_SERVICE_PREFIX)) == 0) {
    return false;
  }
  int64_t slot = register_endpoint(kind, slot_kind, handle, fqn, topic, NULL, ASD_TRANSPORT_AGNOCAST);
  note_type(slot, NULL);
  return true;
}

void ros_trace_agnocast_node_init(const void * node_handle, const char * node_name_arg, const char * namespace_arg)
{
  FORWARD_TRACE(
    agnocast_node_init_fn, "ros_trace_agnocast_node_init", node_handle, node_name_arg, namespace_arg);
  if (tracing()) {
    char fqn[1024];
    const char * separator = strcmp(namespace_arg, "/") == 0 ? "" : "/";
    snprintf(fqn, sizeof(fqn), "%s%s%s", namespace_arg, separator, node_name_arg);
    note_node(node_handle, fqn);
  }
}

void ros_trace_agnocast_publisher_init(
  const void * publisher_handle, const void * node_handle, const char * topic_name, const size_t queue_depth)
{
  FORWARD_TRACE(
    agnocast_publisher_init_fn, "ros_trace_agnocast_publisher_init", publisher_handle, node_handle, topic_name,
    queue_depth);
  if (tracing()) {
    register_agnocast("pub", ASD_SLOT_PUB, publisher_handle, node_handle, topic_name);
  }
}

// A polled subscription has no callback id.
void ros_trace_agnocast_subscription_init(
  const void * subscription_handle, const void * node_handle, const void * callback, const void * callback_group,
  const char * function_symbol, const char * topic_name, const size_t queue_depth,
  const uint64_t pid_callback_info_id)
{
  FORWARD_TRACE(
    agnocast_subscription_init_fn, "ros_trace_agnocast_subscription_init", subscription_handle, node_handle,
    callback, callback_group, function_symbol, topic_name, queue_depth, pid_callback_info_id);
  if (
    tracing() && register_agnocast("sub", ASD_SLOT_SUB, subscription_handle, node_handle, topic_name) &&
    pid_callback_info_id != 0)
  {
    uint64_t subscription = (uint64_t)(uintptr_t)subscription_handle;
    if (asd_key_map_put(&g.callbacks, pid_callback_info_id, subscription)) {
      asd_key_map_put(&g.callback_ids, subscription, pid_callback_info_id);
    }
  }
}

void ros_trace_agnocast_timer_init(
  const void * timer_handle, const void * node_handle, const void * callback, const void * callback_group,
  const char * function_symbol, int64_t period)
{
  FORWARD_TRACE(
    agnocast_timer_init_fn, "ros_trace_agnocast_timer_init", timer_handle, node_handle, callback, callback_group,
    function_symbol, period);
  if (tracing()) {
    replace_agnocast(timer_handle);
    register_timer(timer_handle, period);
  }
}

void ros_trace_agnocast_publish(const void * publisher_handle, const int64_t entry_id)
{
  FORWARD_TRACE(agnocast_publish_fn, "ros_trace_agnocast_publish", publisher_handle, entry_id);
  if (tracing()) {
    observe_agnocast_publish(publisher_handle, entry_id);
  }
}

// `message` is NULL when nothing was there to take.
void ros_trace_agnocast_take(const void * subscription_handle, const void * message, const int64_t entry_id)
{
  FORWARD_TRACE(agnocast_take_fn, "ros_trace_agnocast_take", subscription_handle, message, entry_id);
  if (message != NULL && tracing()) {
    observe_agnocast_take(subscription_handle, entry_id);
  }
}

void ros_trace_agnocast_create_callable(
  const void * callable, const int64_t entry_id, const uint64_t pid_callback_info_id)
{
  FORWARD_TRACE(
    agnocast_create_callable_fn, "ros_trace_agnocast_create_callable", callable, entry_id, pid_callback_info_id);
  if (tracing()) {
    tls_take_callable = callable;
    uint64_t subscription = asd_key_map_get(&g.callbacks, pid_callback_info_id);
    if (subscription != 0) {
      observe_agnocast_take((const void *)(uintptr_t)subscription, entry_id);
    }
  }
}

void ros_trace_agnocast_create_timer_callable(const void * callable, const void * timer_handle)
{
  FORWARD_TRACE(
    agnocast_create_timer_callable_fn, "ros_trace_agnocast_create_timer_callable", callable, timer_handle);
  if (tracing()) {
    asd_key_map_put(&g.timer_calls, (uint64_t)(uintptr_t)callable, (uint64_t)(uintptr_t)timer_handle);
  }
}

void ros_trace_agnocast_callable_start(const void * callable)
{
  FORWARD_TRACE(agnocast_callable_start_fn, "ros_trace_agnocast_callable_start", callable);
  if (callable == tls_take_callable) {
    // The address is free for another callable once this one ran.
    tls_take_callable = NULL;
    return;
  }
  if (!tracing()) {
    return;
  }
  uint64_t timer = asd_key_map_take(&g.timer_calls, (uint64_t)(uintptr_t)callable);
  if (timer != 0) {
    observe_timer((const void *)(uintptr_t)timer);
  }
}
