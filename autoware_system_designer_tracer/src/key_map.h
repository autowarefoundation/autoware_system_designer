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

// Fixed map from nonzero keys to nonzero values, without locks or allocation. A key lives
// within PROBE entries of its hash, and every operation looks at all of them.

#ifndef KEY_MAP_H_
#define KEY_MAP_H_

#include <stdbool.h>
#include <stdint.h>

#define ASD_KEY_MAP_SIZE 4096u

typedef struct asd_key_entry {
  uint64_t key;
  uint64_t value;
} asd_key_entry_t;

typedef struct asd_key_map {
  asd_key_entry_t entries[ASD_KEY_MAP_SIZE];
} asd_key_map_t;

// Sets the value of `key`; one thread at a time per key. False when its entries are all taken.
bool asd_key_map_put(asd_key_map_t * map, uint64_t key, uint64_t value);

// Value of `key`; 0 when it has none.
uint64_t asd_key_map_get(const asd_key_map_t * map, uint64_t key);

// Removes `key` and returns its value; 0 when it has none.
uint64_t asd_key_map_take(asd_key_map_t * map, uint64_t key);

#endif  // KEY_MAP_H_
