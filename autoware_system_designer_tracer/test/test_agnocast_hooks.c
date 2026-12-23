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

// The agnocast hooks leave counters, records and name-table lines like the rcl ones, and forward
// every call: a publish links to the take or timer that led to it, a message taken again counts
// once, and endpoints of unnamed nodes and services stay out.

#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "autoware_system_designer_tracer/trace_format.h"

#define CHECK(cond)                                                              \
  do {                                                                           \
    if (!(cond)) {                                                               \
      fprintf(stderr, "%s:%d: check failed: %s\n", __FILE__, __LINE__, #cond);   \
      return 1;                                                                  \
    }                                                                            \
  } while (0)

extern int fake_agnocast_calls;
void ros_trace_agnocast_node_init(const void *, const char *, const char *);
void ros_trace_agnocast_publisher_init(const void *, const void *, const char *, size_t);
void ros_trace_agnocast_subscription_init(
  const void *, const void *, const void *, const void *, const char *, const char *, size_t, uint64_t);
void ros_trace_agnocast_timer_init(
  const void *, const void *, const void *, const void *, const char *, int64_t);
void ros_trace_agnocast_publish(const void *, int64_t);
void ros_trace_agnocast_take(const void *, const void *, int64_t);
void ros_trace_agnocast_create_callable(const void *, int64_t, uint64_t);
void ros_trace_agnocast_create_timer_callable(const void *, const void *);
void ros_trace_agnocast_callable_start(const void *);

enum { PUB, SUB, POLLED, TIMER, SLOTS };

static char node, unnamed, pub, sub, polled, timer, service, early, take_call, timer_call, message;

static void * run_timer(void * unused)
{
  (void)unused;
  ros_trace_agnocast_callable_start(&timer_call);
  ros_trace_agnocast_publish(&pub, 8);
  return NULL;
}

static unsigned char * read_file(const char * dir, const char * suffix, size_t * size)
{
  char path[256];
  snprintf(path, sizeof(path), "%s/%d.%s", dir, getpid(), suffix);
  FILE * f = fopen(path, "rb");
  if (f == NULL) {
    return NULL;
  }
  const size_t limit = 1u << 20;
  unsigned char * bytes = calloc(1, limit);
  *size = fread(bytes, 1, limit - 1, f);
  fclose(f);
  return bytes;
}

int main(void)
{
  char dir[] = "/tmp/asd_agnocast_hooks_XXXXXX";
  CHECK(mkdtemp(dir) != NULL);
  setenv(ASD_TRACE_DIR_ENV, dir, 1);

  ros_trace_agnocast_subscription_init(&early, &unnamed, NULL, NULL, "", "/clock", 1, 5);
  ros_trace_agnocast_node_init(&node, "node", "/ns");
  ros_trace_agnocast_publisher_init(&pub, &node, "/out", 1);
  ros_trace_agnocast_subscription_init(&sub, &node, NULL, NULL, "", "/in", 1, 6);
  ros_trace_agnocast_subscription_init(&polled, &node, NULL, NULL, "", "/polled", 1, 0);
  ros_trace_agnocast_timer_init(&timer, &node, NULL, NULL, "", 1000);
  ros_trace_agnocast_publisher_init(&service, &node, "/AGNOCAST_SRV_RESPONSE/x", 1);

  ros_trace_agnocast_create_callable(&take_call, 0, 5);
  ros_trace_agnocast_publish(&service, 0);
  ros_trace_agnocast_create_callable(&take_call, 3, 6);
  ros_trace_agnocast_callable_start(&take_call);
  ros_trace_agnocast_take(&polled, NULL, -1);
  ros_trace_agnocast_publish(&pub, 7);
  ros_trace_agnocast_take(&polled, &message, 0);
  ros_trace_agnocast_take(&polled, &message, 0);
  ros_trace_agnocast_create_timer_callable(&timer_call, &timer);
  pthread_t thread;
  CHECK(pthread_create(&thread, NULL, run_timer, NULL) == 0);
  pthread_join(thread, NULL);
  // A timer's callable at the address of a subscription's that already ran.
  ros_trace_agnocast_create_timer_callable(&take_call, &timer);
  ros_trace_agnocast_callable_start(&take_call);
  CHECK(fake_agnocast_calls == 20);

  size_t size = 0;
  unsigned char * bytes = read_file(dir, "stats", &size);
  CHECK(bytes != NULL && size >= ASD_STATS_HEADER_SIZE + SLOTS * ASD_STATS_SLOT_SIZE);
  CHECK(((const asd_stats_header_t *)bytes)->claimed == SLOTS);
  const asd_stats_slot_t * slots = (const asd_stats_slot_t *)(bytes + ASD_STATS_HEADER_SIZE);
  CHECK(slots[PUB].count == 2 && slots[PUB].lat_count == 2);
  CHECK(slots[SUB].count == 1 && slots[SUB].lat_count == 0 && slots[SUB].next_slot == 1 + PUB);
  CHECK(slots[POLLED].count == 1 && slots[POLLED].next_slot == 0);
  CHECK(slots[TIMER].count == 2 && slots[TIMER].next_slot == 1 + PUB);
  free(bytes);

  bytes = read_file(dir, "trace", &size);
  CHECK(bytes != NULL);
  CHECK(((const asd_trace_header_t *)bytes)->count == 6);
  const asd_trace_record_t * records = (const asd_trace_record_t *)(bytes + ASD_TRACE_HEADER_SIZE);
  const uint8_t kinds[] = {ASD_REC_TAKE, ASD_REC_PUBLISH, ASD_REC_TAKE, ASD_REC_TIMER, ASD_REC_PUBLISH, ASD_REC_TIMER};
  const uint64_t entries[] = {3, 7, 0, 0, 8, 0};
  for (int i = 0; i < 6; ++i) {
    CHECK(records[i].kind == kinds[i] && records[i].seq == entries[i]);
    CHECK(records[i].flags == (kinds[i] == ASD_REC_TIMER ? 0 : ASD_FLAG_AGNOCAST));
  }
  CHECK(records[3].tid == records[4].tid && records[3].tid != records[0].tid);
  free(bytes);

  bytes = read_file(dir, "names", &size);
  CHECK(bytes != NULL);
  CHECK(strstr((char *)bytes, "\t/ns/node\t/out\t\t0\t0\t0\t0\t0\t" ASD_TRANSPORT_AGNOCAST "\n") != NULL);
  CHECK(strstr((char *)bytes, "/clock") == NULL && strstr((char *)bytes, "AGNOCAST_SRV") == NULL);
  free(bytes);

  // An address that serves a new endpoint keeps no slot of the old one.
  ros_trace_agnocast_publisher_init(&pub, &node, "/other", 1);
  // Nor does its callback id name the subscription that took its address.
  ros_trace_agnocast_subscription_init(&sub, &node, NULL, NULL, "", "/in", 1, 9);
  ros_trace_agnocast_create_callable(&take_call, 4, 6);
  ros_trace_agnocast_callable_start(&take_call);
  bytes = read_file(dir, "stats", &size);
  CHECK(bytes != NULL && ((const asd_stats_header_t *)bytes)->claimed == SLOTS);
  CHECK(((const asd_stats_slot_t *)(bytes + ASD_STATS_HEADER_SIZE))[SUB].count == 1);
  free(bytes);

  char command[128];
  snprintf(command, sizeof(command), "rm -rf %s", dir);
  CHECK(system(command) == 0);
  printf("ok\n");
  return 0;
}
