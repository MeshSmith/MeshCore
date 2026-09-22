#pragma once

#include <helpers/BaseSerialInterface.h>
#include <NetworkClient.h>
#include <NetworkServer.h>

// One companion client, using MeshCore's < / > and little-endian length framing.
// Buffers belong to a connection and are discarded when it ends.
class EtherMeshTCP : public BaseSerialInterface {
  NetworkServer server;
  NetworkClient client;
  bool enabled = false;
  bool connected = false;
  uint8_t header[3] = {};
  size_t header_len = 0;
  uint16_t rx_len = 0;
  uint16_t expected = 0;
  uint8_t rx[MAX_FRAME_SIZE];
  uint8_t tx[4][MAX_FRAME_SIZE + 3];
  size_t tx_len[4] = {};
  size_t tx_count = 0;
  size_t tx_offset = 0;
  unsigned long last_rx = 0;

  void reset() {
    header_len = rx_len = expected = tx_count = tx_offset = 0;
  }

  void disconnect() {
    client.stop();
    connected = false;
    reset();
  }

public:
  void begin(uint16_t port) { server.begin(port); }
  void enable() override { if (!enabled) { reset(); enabled = true; } }
  void disable() override { enabled = false; disconnect(); }
  bool isEnabled() const override { return enabled; }
  bool isConnected() const override { return enabled && connected; }
  bool isWriteBusy() const override { return tx_count == 4; }

  size_t writeFrame(const uint8_t src[], size_t len) override {
    if (!isConnected() || !len || len > MAX_FRAME_SIZE || tx_count == 4) return 0;
    uint8_t* frame = tx[tx_count];
    frame[0] = '>';
    frame[1] = len & 0xff;
    frame[2] = len >> 8;
    memcpy(frame + 3, src, len);
    tx_len[tx_count++] = len + 3;
    return len;
  }

  size_t checkRecvFrame(uint8_t dest[]) override {
    if (!enabled) return 0;
    auto incoming = server.accept();
    if (incoming) {
      disconnect();
      client = incoming;
      client.setTimeout(0);
      connected = true;
    }
    if (!client.connected()) { disconnect(); return 0; }
    if (tx_count) {
      tx_offset += client.write(tx[0] + tx_offset, tx_len[0] - tx_offset);
      if (tx_offset == tx_len[0]) {
        --tx_count;
        for (size_t i = 0; i < tx_count; ++i) {
          memcpy(tx[i], tx[i + 1], tx_len[i + 1]);
          tx_len[i] = tx_len[i + 1];
        }
        tx_offset = 0;
      }
    }
    if (header_len && millis() - last_rx > 5000) { disconnect(); return 0; }
    // Bound work per pass, including a stream of invalid headers.
    for (size_t budget = 0; budget < MAX_FRAME_SIZE + 3 && client.available(); ++budget) {
      int value = client.read();
      if (value < 0) break;
      last_rx = millis();
      if (header_len < 3) {
        if (header_len == 0 && value != '<') { disconnect(); return 0; }
        header[header_len++] = value;
        if (header_len == 3) {
          expected = header[1] | (uint16_t(header[2]) << 8);
          if (expected == 0 || expected > MAX_FRAME_SIZE) { disconnect(); return 0; }
        }
      } else {
        rx[rx_len++] = value;
        if (rx_len == expected) {
          const size_t length = rx_len;
          memcpy(dest, rx, length);
          header_len = rx_len = expected = 0;
          return length;
        }
      }
    }
    return 0;
  }
};
