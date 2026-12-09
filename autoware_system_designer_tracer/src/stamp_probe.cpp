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

#include "stamp_probe.h"

#include <cstring>

#include <rosidl_typesupport_introspection_c/field_types.h>
#include <rosidl_typesupport_introspection_c/message_introspection.h>
#include <rosidl_typesupport_introspection_cpp/message_introspection.hpp>

namespace
{

constexpr int64_t kNsPerS = 1000000000;
// Plain CDR: the body starts after the 4-byte encapsulation header.
constexpr int64_t kCdrBody = 4;

struct CTypes
{
  using Members = rosidl_typesupport_introspection_c__MessageMembers;
  using Member = rosidl_typesupport_introspection_c__MessageMember;
};

struct CppTypes
{
  using Members = rosidl_typesupport_introspection_cpp::MessageMembers;
  using Member = rosidl_typesupport_introspection_cpp::MessageMember;
};

template<typename T>
const typename T::Members * nested(const typename T::Member & member)
{
  if (member.type_id_ != rosidl_typesupport_introspection_c__ROS_TYPE_MESSAGE || member.is_array_ ||
      member.members_ == nullptr)
  {
    return nullptr;
  }
  return static_cast<const typename T::Members *>(member.members_->data);
}

template<typename T>
const typename T::Member * find(const typename T::Members * members, const char * name, uint32_t * index)
{
  for (uint32_t i = 0; i < members->member_count_; ++i) {
    if (std::strcmp(members->members_[i].name_, name) == 0) {
      *index = i;
      return &members->members_[i];
    }
  }
  return nullptr;
}

// A builtin_interfaces/Time field: offsets of its `sec` and `nanosec` within it, which lead its CDR.
template<typename T>
bool time_fields(const typename T::Member & member, int64_t * sec, int64_t * nanosec)
{
  const auto * time = nested<T>(member);
  if (time == nullptr || std::strcmp(time->message_name_, "Time") != 0 ||
      std::strstr(time->message_namespace_, "builtin_interfaces") == nullptr)
  {
    return false;
  }
  uint32_t sec_index = 0;
  uint32_t nanosec_index = 0;
  const auto * s = find<T>(time, "sec", &sec_index);
  const auto * n = find<T>(time, "nanosec", &nanosec_index);
  if (s == nullptr || n == nullptr || sec_index != 0 || nanosec_index != 1) {
    return false;
  }
  *sec = s->offset_;
  *nanosec = n->offset_;
  return true;
}

template<typename T>
asd_stamp_layout_t layout_of(const typename T::Members * members)
{
  asd_stamp_layout_t layout{-1, -1, -1};
  int64_t sec = 0;
  int64_t nanosec = 0;
  uint32_t index = 0;
  const auto * header = find<T>(members, "header", &index);
  const auto * header_members = header != nullptr ? nested<T>(*header) : nullptr;
  if (header_members != nullptr) {
    uint32_t stamp_index = 0;
    const auto * stamp = find<T>(header_members, "stamp", &stamp_index);
    if (stamp != nullptr && time_fields<T>(*stamp, &sec, &nanosec)) {
      const int64_t base = static_cast<int64_t>(header->offset_ + stamp->offset_);
      layout.sec = base + sec;
      layout.nanosec = base + nanosec;
      layout.cdr = index == 0 && stamp_index == 0 ? kCdrBody : -1;
      return layout;
    }
  }
  const auto * stamp = find<T>(members, "stamp", &index);
  if (stamp != nullptr && time_fields<T>(*stamp, &sec, &nanosec)) {
    layout.sec = static_cast<int64_t>(stamp->offset_) + sec;
    layout.nanosec = static_cast<int64_t>(stamp->offset_) + nanosec;
    layout.cdr = index == 0 ? kCdrBody : -1;
  }
  return layout;
}

inline int64_t stamp_ns(int32_t sec, uint32_t nanosec)
{
  return sec == 0 && nanosec == 0 ? 0 : static_cast<int64_t>(sec) * kNsPerS + nanosec;
}

}  // namespace

extern "C" asd_stamp_layout_t asd_stamp_layout(asd_size_layout_t layout)
{
  if (layout.members == nullptr) {
    return asd_stamp_layout_t{-1, -1, -1};
  }
  return layout.cpp ? layout_of<CppTypes>(static_cast<const CppTypes::Members *>(layout.members)) :
         layout_of<CTypes>(static_cast<const CTypes::Members *>(layout.members));
}

extern "C" int64_t asd_stamp_of(asd_stamp_layout_t layout, const void * ros_message)
{
  if (layout.sec < 0 || ros_message == nullptr) {
    return 0;
  }
  const auto * base = static_cast<const uint8_t *>(ros_message);
  int32_t sec = 0;
  uint32_t nanosec = 0;
  std::memcpy(&sec, base + layout.sec, sizeof(sec));
  std::memcpy(&nanosec, base + layout.nanosec, sizeof(nanosec));
  return stamp_ns(sec, nanosec);
}

// Little-endian encapsulations only: the second byte of the header is odd for every *_LE kind.
extern "C" int64_t asd_stamp_of_cdr(asd_stamp_layout_t layout, const uint8_t * buffer, size_t length)
{
  if (layout.cdr < 0 || buffer == nullptr || length < static_cast<size_t>(layout.cdr) + 8 || buffer[0] != 0 ||
      (buffer[1] & 1) == 0)
  {
    return 0;
  }
  int32_t sec = 0;
  uint32_t nanosec = 0;
  std::memcpy(&sec, buffer + layout.cdr, sizeof(sec));
  std::memcpy(&nanosec, buffer + layout.cdr + 4, sizeof(nanosec));
  return stamp_ns(sec, nanosec);
}
