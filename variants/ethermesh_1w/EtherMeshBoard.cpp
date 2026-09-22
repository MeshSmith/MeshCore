#include "EtherMeshBoard.h"
#include <ETH.h>

bool EtherMeshBoard::startEthernet(const char* hostname) {
  static bool started = false;
  if (started) return true;
  setInhibitSleep(true);
  pinMode(ETH_PHY_RESET, OUTPUT);
  digitalWrite(ETH_PHY_RESET, LOW);
  delay(50);
  digitalWrite(ETH_PHY_RESET, HIGH);
  delay(50);
  started = ETH.begin(ETH_PHY_TYPE, ETH_PHY_ADDR, ETH_PHY_MDC,
                      ETH_PHY_MDIO, ETH_PHY_POWER, ETH_CLK_MODE);
  if (started) {
    char safe[33];
    size_t n = 0;
    for (; hostname && *hostname && n < sizeof(safe) - 1; ++hostname) {
      char c = *hostname;
      if (c >= 'A' && c <= 'Z') c += 'a' - 'A';
      if ((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9')) safe[n++] = c;
      else if (n && safe[n - 1] != '-') safe[n++] = '-';
    }
    while (n && safe[n - 1] == '-') --n;
    safe[n] = 0;
    ETH.setHostname(n ? safe : "ethermesh");
  }
  return started;
}

#ifdef ADMIN_PASSWORD
#include <ESPAsyncWebServer.h>
#include <AsyncElegantOTA.h>
#include <SPIFFS.h>

bool EtherMeshBoard::startOTAUpdate(const char* id, char reply[]) {
  if (!startEthernet(id)) {
    strcpy(reply, "Error: Ethernet start failed");
    return false;
  }
  const unsigned long start = millis();
  while (ETH.localIP() == IPAddress() && millis() - start < 10000) delay(100);
  if (ETH.localIP() == IPAddress()) {
    strcpy(reply, "Error: Ethernet has no DHCP address");
    return false;
  }
  static AsyncWebServer server(80);
  static bool running = false;
  if (!running) {
    server.on("/", HTTP_GET, [](AsyncWebServerRequest* request) {
      request->send(200, "text/html", "<h2>EtherMesh OTA</h2><a href='/update'>Upload firmware</a>");
    });
    server.on("/log", HTTP_GET, [](AsyncWebServerRequest* request) {
      request->send(SPIFFS, "/packet_log", "text/plain");
    });
    AsyncElegantOTA.setID(id);
    AsyncElegantOTA.begin(&server);
    server.begin();
    running = true;
  }
  sprintf(reply, "Started: http://%s/update", ETH.localIP().toString().c_str());
  return true;
}
#else
bool EtherMeshBoard::startOTAUpdate(const char*, char[]) { return false; }
#endif
