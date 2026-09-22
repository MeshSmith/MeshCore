#pragma once

#include <helpers/ESP32Board.h>

class EtherMeshBoard : public ESP32Board {
public:
  bool startEthernet(const char* hostname);
  bool startOTAUpdate(const char* id, char reply[]) override;
  const char* getManufacturerName() const override {
    return "EtherMesh-1W";
  }
};
