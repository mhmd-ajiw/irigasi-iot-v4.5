/*
  Penyiraman Tanaman Otomatis 3 Zona
  Board : ESP32 DevKit V1
  Library (Library Manager): PubSubClient (Nick O'Leary), ArduinoJson 7.x (Benoit Blanchon)

  Peran ESP32: membaca sensor kelembapan tanah, mengirim data (MQTT), menjalankan perintah pompa.
  Keputusan "kapan menyiram" ada di backend. ESP32 hanya menjaga KESELAMATAN:
    - durasi pompa maksimum 10 detik per perintah
    - hanya 1 pompa menyala dalam satu waktu
    - pompa tetap berhenti tepat waktu walau WiFi/MQTT terputus
*/
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>

// ================= 1. PENGATURAN (WAJIB DIEDIT) =================
const char* WIFI_SSID = "Server-botanica";      // WiFi 2.4 GHz
const char* WIFI_PASS = "Server2026";
const char* MQTT_HOST = "10.233.116.251";      // IP laptop (cek: ip -br a)
const uint16_t MQTT_PORT = 1883;
const char* MQTT_USER = "iot";
const char* MQTT_PASS = "Jarkom";

// ================= 2. PIN (semua aman dipakai bersama WiFi) =================
const uint8_t SOIL_PIN[3] = {32, 34, 35};    // ADC1 -> aman saat WiFi aktif
const uint8_t PUMP_PIN[3] = {25, 26, 27};    // ke IN1, IN2, IN3 modul relay
const uint8_t RELAY_ON  = LOW;               // modul relay umumnya aktif-LOW
const uint8_t RELAY_OFF = HIGH;              // jika relay terbalik, tukar kedua nilai ini

// ================= 3. BATAS KESELAMATAN =================
const uint32_t MAX_PUMP_MS  = 10000;         // batas keras per perintah
const uint32_t TELEMETRY_MS = 5000;          // kirim data tiap 5 detik

// ================= 4. TOPIK MQTT =================
const char* T_TELE   = "irigasi/telemetri";
const char* T_CMD    = "irigasi/perintah";
const char* T_EVENT  = "irigasi/event";
const char* T_ONLINE = "irigasi/online";

WiFiClient net;
PubSubClient mqtt(net);

bool pumpOn[3] = {false, false, false};
uint32_t pumpEndAt[3] = {0, 0, 0};
uint32_t lastTele = 0, lastReconnect = 0;

// ---------- utilitas ----------
bool anyPumpOn() {
  for (int i = 0; i < 3; i++) if (pumpOn[i]) return true;
  return false;
}

void publishEvent(const char* type, int zone, const char* reason) {
  if (!mqtt.connected()) return;
  JsonDocument doc;
  doc["type"] = type;
  doc["zone"] = zone;
  doc["reason"] = reason;
  char buf[160];
  serializeJson(doc, buf, sizeof(buf));
  mqtt.publish(T_EVENT, buf);
}

void pumpStop(int i, const char* reason) {
  if (!pumpOn[i]) return;
  digitalWrite(PUMP_PIN[i], RELAY_OFF);
  pumpOn[i] = false;
  pumpEndAt[i] = 0;
  publishEvent("pump_stop", i + 1, reason);
}

// ---------- sensor ----------
int readSoilRaw(uint8_t pin) {
  uint32_t sum = 0;
  for (int i = 0; i < 16; i++) {
    sum += analogRead(pin);
    delay(1);
  }
  return (int)(sum / 16);
}

// ---------- perintah dari backend ----------
void handleCommand(const char* payload) {
  JsonDocument doc;
  if (deserializeJson(doc, payload)) { publishEvent("reject", 0, "json_salah"); return; }
  int zone = doc["zone"] | 0;
  int sec  = doc["sec"] | -1;
  if (zone < 1 || zone > 3 || sec < 0) { publishEvent("reject", zone, "parameter_salah"); return; }
  int i = zone - 1;

  if (sec == 0) { pumpStop(i, "stop_manual"); return; }
  if (sec > (int)(MAX_PUMP_MS / 1000)) sec = MAX_PUMP_MS / 1000;

  if (anyPumpOn()) { publishEvent("reject", zone, "pompa_lain_aktif"); return; }

  digitalWrite(PUMP_PIN[i], RELAY_ON);
  pumpOn[i] = true;
  pumpEndAt[i] = millis() + (uint32_t)sec * 1000UL;
  publishEvent("pump_start", zone, "ok");
}

void onMessage(char* topic, byte* payload, unsigned int len) {
  char buf[512];
  if (len >= sizeof(buf)) return;
  memcpy(buf, payload, len);
  buf[len] = 0;
  if (strcmp(topic, T_CMD) == 0) handleCommand(buf);
}

// ---------- jaringan ----------
void connectMqtt() {
  if (mqtt.connected() || WiFi.status() != WL_CONNECTED) return;
  if (anyPumpOn()) return;                     // jangan blokir saat pompa menyala
  if (millis() - lastReconnect < 5000) return;
  lastReconnect = millis();
  char id[24];
  snprintf(id, sizeof(id), "esp32-%04X", (uint16_t)(ESP.getEfuseMac() >> 32));
  if (mqtt.connect(id, MQTT_USER, MQTT_PASS, T_ONLINE, 0, true, "0")) {
    mqtt.publish(T_ONLINE, "1", true);
    mqtt.subscribe(T_CMD);
    Serial.println("MQTT tersambung");
  } else {
    Serial.printf("MQTT gagal, rc=%d\n", mqtt.state());
  }
}

void publishTelemetry() {
  JsonDocument doc;
  JsonArray soil = doc["soil"].to<JsonArray>();
  for (int i = 0; i < 3; i++) soil.add(readSoilRaw(SOIL_PIN[i]));
  JsonArray p = doc["pump"].to<JsonArray>();
  for (int i = 0; i < 3; i++) p.add(pumpOn[i] ? 1 : 0);
  doc["rssi"] = WiFi.RSSI();
  doc["up"] = (uint32_t)(millis() / 1000);
  char buf[256];
  serializeJson(doc, buf, sizeof(buf));
  mqtt.publish(T_TELE, buf);

  Serial.printf("soil=%d,%d,%d\n", (int)soil[0], (int)soil[1], (int)soil[2]);
}

// ---------- setup & loop ----------
void setup() {
  Serial.begin(115200);
  for (int i = 0; i < 3; i++) {                // set OFF dulu baru jadikan output (hindari kedip relay)
    digitalWrite(PUMP_PIN[i], RELAY_OFF);
    pinMode(PUMP_PIN[i], OUTPUT);
    digitalWrite(PUMP_PIN[i], RELAY_OFF);
  }
  analogReadResolution(12);
  analogSetAttenuation(ADC_11db);              // rentang 0-3.3 V

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(512);
  mqtt.setSocketTimeout(2);
  mqtt.setCallback(onMessage);
}

void loop() {
  // 1) timer pompa SELALU berjalan, tidak bergantung jaringan
  uint32_t now = millis();
  for (int i = 0; i < 3; i++) {
    if (pumpOn[i] && (int32_t)(now - pumpEndAt[i]) >= 0) pumpStop(i, "selesai");
  }

  // 2) jaringan
  connectMqtt();
  if (mqtt.connected()) mqtt.loop();

  // 3) telemetri
  if (mqtt.connected() && now - lastTele >= TELEMETRY_MS) {
    lastTele = now;
    publishTelemetry();
  }
  delay(5);
}
