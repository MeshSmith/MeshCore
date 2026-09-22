#pragma once
#include <Arduino.h>
#include <deque>
#include <vector>
#include <memory>
#include <algorithm>
struct MockConnection {
  bool connected = true;
  std::deque<uint8_t> input;
  std::vector<uint8_t> output;
  size_t writeLimit = 1000;
};
class NetworkClient {
public:
  std::shared_ptr<MockConnection> state;
  NetworkClient() = default;
  explicit NetworkClient(std::shared_ptr<MockConnection> s) : state(s) {}
  explicit operator bool() const { return state && state->connected; }
  bool connected() const { return bool(*this); }
  void stop() { if (state) state->connected = false; }
  void setTimeout(unsigned long) {}
  size_t available() const { return state ? state->input.size() : 0; }
  int read() {
    if (!available()) return -1;
    int v = state->input.front(); state->input.pop_front(); return v;
  }
  size_t write(const uint8_t* data, size_t size) {
    if (!connected()) return 0;
    size = std::min(size, state->writeLimit);
    state->output.insert(state->output.end(), data, data + size);
    return size;
  }
};
