#pragma once

#include <Arduino.h>
#include <helpers/ESP32Board.h>

class XiaoC6Board : public ESP32Board {
  uint16_t _cached_batt_millivolts = 0;
  float _cached_batt_charge_rate_pct_per_hour = NAN;
  bool _fuel_gauge_detected = false;

public:
#ifdef MESHSMITH_PHOTON_OTA
  bool startOTAUpdate(const char* id, char reply[]) override;
#endif

  void begin() {
    ESP32Board::begin();

    // Explicitly select the BLE/Wi-Fi antenna on every boot.
    pinMode(3, OUTPUT);
    digitalWrite(3, LOW); // Activate RF switch control

    delay(100);

    pinMode(14, OUTPUT);
#ifdef USE_XIAO_ESP32C6_EXTERNAL_ANTENNA
    digitalWrite(14, HIGH); // Use external antenna
#else
    digitalWrite(14, LOW); // Use onboard antenna
#endif
  }

  void setFuelGaugeReading(uint16_t millivolts, float charge_rate_pct_per_hour, bool detected) {
    _cached_batt_millivolts = millivolts;
    _cached_batt_charge_rate_pct_per_hour = charge_rate_pct_per_hour;
    _fuel_gauge_detected = detected;
  }

  bool hasFuelGauge() const {
    return _fuel_gauge_detected;
  }

  uint16_t getBattMilliVolts() override {
    return _cached_batt_millivolts;
  }

  float getBattChargeRatePctPerHour() {
    return _cached_batt_charge_rate_pct_per_hour;
  }

  const char* getManufacturerName() const override {
    return "MeshSmith Photon C6";
  }
};
