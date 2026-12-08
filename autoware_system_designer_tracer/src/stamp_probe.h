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

// Stamp of a ROS message, `header.stamp` or a top-level `stamp` of type
// builtin_interfaces/Time, read in place: its offsets come once from the type's
// introspection, then a read is two loads from the message the process already
// holds, nothing subscribed or copied. A serialized message is read only where
// the stamp is the first field of the CDR body.

#ifndef AUTOWARE_SYSTEM_DESIGNER_TRACER__STAMP_PROBE_H_
#define AUTOWARE_SYSTEM_DESIGNER_TRACER__STAMP_PROBE_H_

#include <stddef.h>
#include <stdint.h>

#include "size_probe.h"

#ifdef __cplusplus
extern "C" {
#endif

// Offsets of the stamp's `sec` and `nanosec`; -1 where the type has no stamp or a
// serialized message has it past its first field.
typedef struct asd_stamp_layout {
  int64_t sec;
  int64_t nanosec;
  int64_t cdr;  // offset of `sec` in a serialized message, encapsulation header included
} asd_stamp_layout_t;

asd_stamp_layout_t asd_stamp_layout(asd_size_layout_t layout);

// The stamp in ns; 0 where the layout has none or the stamp is unset.
int64_t asd_stamp_of(asd_stamp_layout_t layout, const void * ros_message);
int64_t asd_stamp_of_cdr(asd_stamp_layout_t layout, const uint8_t * buffer, size_t length);

#ifdef __cplusplus
}
#endif

#endif  // AUTOWARE_SYSTEM_DESIGNER_TRACER__STAMP_PROBE_H_
