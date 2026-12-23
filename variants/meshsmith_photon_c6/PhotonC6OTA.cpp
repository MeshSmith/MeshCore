#include "XiaoC6Board.h"

#ifdef MESHSMITH_PHOTON_OTA
#include <WiFi.h>
#include <ESPAsyncWebServer.h>
#include <Update.h>
#include <SPIFFS.h>
#include <esp_timer.h>
#include "../../arch/esp32/AsyncElegantOTA/src/elegantWebpage.h"

namespace {
AsyncWebServer server(80);
esp_timer_handle_t reboot_timer = nullptr;
AsyncWebServerRequest* upload = nullptr;
bool running = false;
bool reboot_pending = false;
String ota_id;

void failUpload(AsyncWebServerRequest* request, const char* message) {
  request->setAttribute("otaError", message);
  if (upload == request) {
    Update.abort();
    upload = nullptr;
  }
}
}

bool XiaoC6Board::startOTAUpdate(const char* id, char reply[]) {
  if (!running) {
    esp_timer_create_args_t timer_args = {};
    timer_args.callback = [](void*) { ESP.restart(); };
    timer_args.name = "photon_ota";
    if (!reboot_timer && esp_timer_create(&timer_args, &reboot_timer) != ESP_OK) {
      strcpy(reply, "Error: OTA reboot timer unavailable");
      return false;
    }
    if (!WiFi.softAP("MeshCore-OTA", nullptr)) {
      strcpy(reply, "Error: Wi-Fi OTA start failed");
      return false;
    }
    ota_id = String(id) + " (" + getManufacturerName() + ")";
    server.on("/", HTTP_GET, [](AsyncWebServerRequest* request) {
      request->send(200, "text/html", "<h2>Photon C6 OTA</h2><a href='/update'>Upload firmware</a>");
    });
    server.on("/log", HTTP_GET, [](AsyncWebServerRequest* request) {
      request->send(SPIFFS, "/packet_log", "text/plain");
    });
    server.on("/update/identity", HTTP_GET, [](AsyncWebServerRequest* request) {
      String escaped = ota_id;
      escaped.replace("\\", "\\\\");
      escaped.replace("\"", "\\\"");
      request->send(200, "application/json", "{\"id\":\"" + escaped + "\",\"hardware\":\"ESP32\"}");
    });
    server.on("/update", HTTP_GET, [](AsyncWebServerRequest* request) {
      auto* response = request->beginResponse_P(200, "text/html", ELEGANT_HTML, ELEGANT_HTML_SIZE);
      response->addHeader("Content-Encoding", "gzip");
      request->send(response);
    });
    server.on("/update", HTTP_POST, [](AsyncWebServerRequest* request) {
      const String& error = request->getAttribute("otaError");
      if (error.length() || !request->getAttribute("otaComplete", false)) {
        request->send(400, "text/plain", error.length() ? error : "Incomplete OTA upload");
        return;
      }
      // Return to AsyncTCP so it can send the acknowledgement before rebooting.
      // AsyncElegantOTA's blocking restart inside this callback loses the response.
      if (esp_timer_start_once(reboot_timer, 2000000) != ESP_OK) {
        request->send(500, "text/plain", "Firmware saved; reboot timer failed");
        return;
      }
      reboot_pending = true;
      auto* response = request->beginResponse(200, "text/plain", "OK");
      response->addHeader("Connection", "close");
      response->addHeader("Access-Control-Allow-Origin", "*");
      request->send(response);
    }, [](AsyncWebServerRequest* request, String filename, size_t index, uint8_t* data, size_t len, bool final) {
      if (request->getAttribute("otaError").length()) return;
      if (!index) {
        if (upload || reboot_pending || request->getAttribute("otaComplete", false)) {
          failUpload(request, "OTA upload already active");
          return;
        }
        if (!request->hasParam("MD5", true)) {
          failUpload(request, "MD5 parameter missing");
          return;
        }
        if (!Update.begin(UPDATE_SIZE_UNKNOWN, filename == "filesystem" ? U_SPIFFS : U_FLASH)) {
          failUpload(request, "OTA could not begin");
          return;
        }
        upload = request;
        // Arduino-ESP32 3.3.8 clears the expected digest in Update.begin().
        if (!Update.setMD5(request->getParam("MD5", true)->value().c_str())) {
          failUpload(request, "MD5 parameter invalid");
          return;
        }
        request->onDisconnect([request]() {
          if (upload == request) {
            Update.abort();
            upload = nullptr;
          }
        });
      }
      if (upload != request) return;
      if (len && Update.write(data, len) != len) {
        failUpload(request, "OTA write failed");
        return;
      }
      if (final) {
        if (!Update.end(true)) {
          failUpload(request, "Could not end OTA");
          return;
        }
        request->setAttribute("otaComplete", true);
        upload = nullptr;
      }
    });
    server.begin();
    running = true;
  }
  inhibit_sleep = true;
  sprintf(reply, "Started: http://%s/update", WiFi.softAPIP().toString().c_str());
  return true;
}
#endif
