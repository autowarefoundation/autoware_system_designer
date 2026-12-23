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

// Stands for agnocastlib behind the tracer: each tracepoint function counts the calls that reach it.

#include <stddef.h>
#include <stdint.h>

int fake_agnocast_calls = 0;

void ros_trace_agnocast_node_init(const void * node, const char * name, const char * ns)
{
  (void)node, (void)name, (void)ns;
  ++fake_agnocast_calls;
}

void ros_trace_agnocast_publisher_init(const void * publisher, const void * node, const char * topic, size_t depth)
{
  (void)publisher, (void)node, (void)topic, (void)depth;
  ++fake_agnocast_calls;
}

void ros_trace_agnocast_subscription_init(
  const void * subscription, const void * node, const void * callback, const void * group, const char * symbol,
  const char * topic, size_t depth, uint64_t id)
{
  (void)subscription, (void)node, (void)callback, (void)group, (void)symbol, (void)topic, (void)depth, (void)id;
  ++fake_agnocast_calls;
}

void ros_trace_agnocast_timer_init(
  const void * timer, const void * node, const void * callback, const void * group, const char * symbol,
  int64_t period)
{
  (void)timer, (void)node, (void)callback, (void)group, (void)symbol, (void)period;
  ++fake_agnocast_calls;
}

void ros_trace_agnocast_publish(const void * publisher, int64_t entry_id)
{
  (void)publisher, (void)entry_id;
  ++fake_agnocast_calls;
}

void ros_trace_agnocast_take(const void * subscription, const void * message, int64_t entry_id)
{
  (void)subscription, (void)message, (void)entry_id;
  ++fake_agnocast_calls;
}

void ros_trace_agnocast_create_callable(const void * callable, int64_t entry_id, uint64_t id)
{
  (void)callable, (void)entry_id, (void)id;
  ++fake_agnocast_calls;
}

void ros_trace_agnocast_create_timer_callable(const void * callable, const void * timer)
{
  (void)callable, (void)timer;
  ++fake_agnocast_calls;
}

void ros_trace_agnocast_callable_start(const void * callable)
{
  (void)callable;
  ++fake_agnocast_calls;
}
