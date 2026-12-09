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

// The stamp probe on C++ and C message structs and on their rmw_serialize output.

#include <cstdio>
#include <cstdlib>

#include <geometry_msgs/msg/pose_stamped.h>
#include <geometry_msgs/msg/pose_with_covariance_stamped.hpp>
#include <rcutils/allocator.h>
#include <rmw/rmw.h>
#include <rmw/serialized_message.h>
#include <rosidl_typesupport_cpp/message_type_support.hpp>
#include <sensor_msgs/msg/point_cloud2.h>
#include <std_msgs/msg/header.hpp>
#include <std_msgs/msg/string.hpp>

#include "stamp_probe.h"

namespace
{

int failures = 0;

constexpr int64_t kStamp = 1764806400LL * 1000000000LL + 123456789LL;

void expect(const char * name, int64_t got, int64_t want)
{
  if (got != want) {
    std::fprintf(stderr, "FAIL %s: %lld, expected %lld\n", name, (long long)got, (long long)want);
    ++failures;
  }
}

// Probes `message` in place and serialized; `want_cdr` is the stamp a serialized one gives.
void check(
  const char * name, const void * message, const rosidl_message_type_support_t * type, int64_t want,
  int64_t want_cdr)
{
  const asd_stamp_layout_t layout = asd_stamp_layout(asd_size_layout(type));
  expect(name, asd_stamp_of(layout, message), want);
  rcutils_allocator_t allocator = rcutils_get_default_allocator();
  rmw_serialized_message_t out = rmw_get_zero_initialized_serialized_message();
  if (rmw_serialized_message_init(&out, 0, &allocator) != RMW_RET_OK || rmw_serialize(message, type, &out) != RMW_RET_OK) {
    std::fprintf(stderr, "FAIL %s: rmw_serialize\n", name);
    ++failures;
    return;
  }
  expect(name, asd_stamp_of_cdr(layout, out.buffer, out.buffer_length), want_cdr);
  rmw_serialized_message_fini(&out);
}

template<typename M>
void check_cpp(const char * name, const M & message, int64_t want, int64_t want_cdr)
{
  check(name, &message, rosidl_typesupport_cpp::get_message_type_support_handle<M>(), want, want_cdr);
}

}  // namespace

int main()
{
  geometry_msgs::msg::PoseWithCovarianceStamped pose;
  pose.header.stamp.sec = static_cast<int32_t>(kStamp / 1000000000LL);
  pose.header.stamp.nanosec = static_cast<uint32_t>(kStamp % 1000000000LL);
  pose.header.frame_id = "map";
  check_cpp("cpp header.stamp", pose, kStamp, kStamp);

  std_msgs::msg::Header header = pose.header;
  check_cpp("cpp top-level stamp", header, kStamp, kStamp);

  std_msgs::msg::String text;
  text.data = "no stamp";
  check_cpp("cpp without stamp", text, 0, 0);

  geometry_msgs::msg::PoseWithCovarianceStamped unset;
  check_cpp("cpp unset stamp", unset, 0, 0);

  sensor_msgs__msg__PointCloud2 cloud;
  sensor_msgs__msg__PointCloud2__init(&cloud);
  cloud.header.stamp.sec = static_cast<int32_t>(kStamp / 1000000000LL);
  cloud.header.stamp.nanosec = static_cast<uint32_t>(kStamp % 1000000000LL);
  check("c header.stamp", &cloud, ROSIDL_GET_MSG_TYPE_SUPPORT(sensor_msgs, msg, PointCloud2), kStamp, kStamp);
  sensor_msgs__msg__PointCloud2__fini(&cloud);

  geometry_msgs__msg__PoseStamped stamped;
  geometry_msgs__msg__PoseStamped__init(&stamped);
  stamped.header.stamp.sec = static_cast<int32_t>(kStamp / 1000000000LL);
  stamped.header.stamp.nanosec = static_cast<uint32_t>(kStamp % 1000000000LL);
  check("c PoseStamped", &stamped, ROSIDL_GET_MSG_TYPE_SUPPORT(geometry_msgs, msg, PoseStamped), kStamp, kStamp);
  geometry_msgs__msg__PoseStamped__fini(&stamped);

  if (failures != 0) {
    std::fprintf(stderr, "%d mismatches\n", failures);
    return EXIT_FAILURE;
  }
  std::printf("stamp probe reads in place and serialized (%s)\n", rmw_get_implementation_identifier());
  return EXIT_SUCCESS;
}
