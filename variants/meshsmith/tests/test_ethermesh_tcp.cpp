#include <cassert>
#include <iostream>
#include "EtherMeshTCP.h"

static uint8_t received[MAX_FRAME_SIZE];
static std::shared_ptr<MockConnection> connect(EtherMeshTCP& tcp) {
  auto state = std::make_shared<MockConnection>();
  NetworkServer::pending = state;
  tcp.checkRecvFrame(received);
  assert(tcp.isConnected());
  return state;
}

int main() {
  EtherMeshTCP tcp;
  tcp.begin(5000);
  assert(!tcp.isEnabled());
  tcp.enable();
  auto state = connect(tcp);

  // Headers and payload can arrive in separate packets.
  state->input = {'<', 3};
  assert(tcp.checkRecvFrame(received) == 0);
  state->input = {0, 10};
  assert(tcp.checkRecvFrame(received) == 0);
  state->input = {11, 12, '<', 1, 0, 13};
  assert(tcp.checkRecvFrame(received) == 3);
  assert(received[0] == 10 && received[2] == 12);
  assert(tcp.checkRecvFrame(received) == 1 && received[0] == 13);

  // Retry partial writes without duplicating or dropping bytes, and bound queue.
  state->writeLimit = 2;
  const uint8_t payload[] = {20, 21};
  for (int i = 0; i < 4; ++i) assert(tcp.writeFrame(payload, 2) == 2);
  assert(tcp.isWriteBusy() && tcp.writeFrame(payload, 2) == 0);
  for (int i = 0; i < 12; ++i) tcp.checkRecvFrame(received);
  assert(state->output.size() == 20);
  for (int i = 0; i < 4; ++i) {
    const std::vector<uint8_t> expected = {'>', 2, 0, 20, 21};
    assert(std::equal(expected.begin(), expected.end(), state->output.begin() + 5 * i));
  }

  // A replacement client must not receive the old client's pending response.
  assert(tcp.writeFrame(payload, 2) == 2);
  auto previous = state;
  state = connect(tcp);
  assert(!previous->connected && state->output.empty());

  // Reject invalid, zero-sized and oversized frames; never dispatch truncation.
  for (auto frame : {std::deque<uint8_t>{'?', 1, 0},
                     std::deque<uint8_t>{'<', 0, 0},
                     std::deque<uint8_t>{'<', 255, 255}}) {
    state->input = frame;
    assert(tcp.checkRecvFrame(received) == 0);
    assert(!tcp.isConnected());
    state = connect(tcp);
  }

  state->input = {'<', MAX_FRAME_SIZE, 0};
  for (unsigned i = 0; i < MAX_FRAME_SIZE; ++i) state->input.push_back(i);
  assert(tcp.checkRecvFrame(received) == MAX_FRAME_SIZE);
  assert(received[MAX_FRAME_SIZE - 1] == MAX_FRAME_SIZE - 1);

  // A stalled partial frame expires; a disabled interface cannot receive.
  state->input = {'<'};
  tcp.checkRecvFrame(received);
  mockMillis += 5001;
  assert(tcp.checkRecvFrame(received) == 0 && !tcp.isConnected());
  state = connect(tcp);
  tcp.disable();
  assert(!state->connected && !tcp.isConnected());
  assert(tcp.writeFrame(payload, 2) == 0);
  std::cout << "EtherMesh TCP framing, queue, reconnect and timeout tests passed\n";
}
