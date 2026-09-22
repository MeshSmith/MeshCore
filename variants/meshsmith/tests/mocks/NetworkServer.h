#pragma once
#include "NetworkClient.h"
class NetworkServer {
public:
  static inline std::shared_ptr<MockConnection> pending;
  void begin(uint16_t) {}
  NetworkClient accept() {
    NetworkClient result(pending);
    pending.reset();
    return result;
  }
};
