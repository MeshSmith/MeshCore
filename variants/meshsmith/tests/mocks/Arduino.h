#pragma once
#include <cstdint>
#include <cstddef>
#include <cstring>
inline unsigned long mockMillis = 0;
inline unsigned long millis() { return mockMillis; }
