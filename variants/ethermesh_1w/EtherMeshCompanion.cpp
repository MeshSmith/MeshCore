#ifdef ETHERMESH_COMPANION
#include "EtherMeshTCP.h"

// Compile the release's unmodified companion entry point, then attach this
// board's transport. Keep the adapter here instead of patching shared examples.
#define setup meshcoreCompanionSetup
#include "../../examples/companion_radio/main.cpp"
#undef setup

static EtherMeshTCP ethermesh_tcp;

void setup() {
  meshcoreCompanionSetup();
  if (!board.startEthernet(the_mesh.getNodePrefs()->node_name)) {
    Serial.println("EtherMesh: Ethernet start failed");
    return;
  }
  ethermesh_tcp.begin(5000);
#if __has_include(<helpers/MultiSerialInterface.h>)
  if (!interface_manager.addInterface(InterfaceType::Ethernet, &ethermesh_tcp)) {
    Serial.println("EtherMesh: no free companion interface");
    return;
  }
  ethermesh_tcp.enable();
#else
  // MeshCore 1.15/1.16 have a single transport slot.
  the_mesh.startInterface(ethermesh_tcp);
#endif
}
#endif
