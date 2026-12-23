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

#include "key_map.h"

#include <stddef.h>

#define PROBE 32u
// Key of an entry whose value is being written. No address or callback id has this value.
#define RESERVED UINT64_MAX

static uint32_t entry_index(uint64_t key, uint32_t step)
{
  return ((uint32_t)((key * 0x9E3779B97F4A7C15ull) >> 40) + step) & (ASD_KEY_MAP_SIZE - 1);
}

static asd_key_entry_t * find(const asd_key_map_t * map, uint64_t key)
{
  if (key == 0) {
    return NULL;
  }
  for (uint32_t step = 0; step < PROBE; ++step) {
    const asd_key_entry_t * entry = &map->entries[entry_index(key, step)];
    if (__atomic_load_n(&entry->key, __ATOMIC_ACQUIRE) == key) {
      return (asd_key_entry_t *)entry;
    }
  }
  return NULL;
}

bool asd_key_map_put(asd_key_map_t * map, uint64_t key, uint64_t value)
{
  if (key == 0) {
    return false;
  }
  asd_key_entry_t * held = find(map, key);
  if (held != NULL) {
    __atomic_store_n(&held->value, value, __ATOMIC_RELEASE);
    return true;
  }
  for (uint32_t step = 0; step < PROBE; ++step) {
    asd_key_entry_t * entry = &map->entries[entry_index(key, step)];
    uint64_t empty = 0;
    if (__atomic_compare_exchange_n(
          &entry->key, &empty, RESERVED, false, __ATOMIC_ACQUIRE, __ATOMIC_RELAXED))
    {
      __atomic_store_n(&entry->value, value, __ATOMIC_RELAXED);
      __atomic_store_n(&entry->key, key, __ATOMIC_RELEASE);
      return true;
    }
  }
  return false;
}

uint64_t asd_key_map_get(const asd_key_map_t * map, uint64_t key)
{
  const asd_key_entry_t * entry = find(map, key);
  return entry == NULL ? 0 : __atomic_load_n(&entry->value, __ATOMIC_ACQUIRE);
}

uint64_t asd_key_map_take(asd_key_map_t * map, uint64_t key)
{
  asd_key_entry_t * entry = find(map, key);
  if (entry == NULL) {
    return 0;
  }
  uint64_t value = __atomic_load_n(&entry->value, __ATOMIC_ACQUIRE);
  __atomic_store_n(&entry->key, 0, __ATOMIC_RELEASE);
  return value;
}
