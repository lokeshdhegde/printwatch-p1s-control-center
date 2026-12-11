#include <Adafruit_NeoPixel.h>
#include <ArduinoJson.h>
#ifdef ESP8266
#include <ESP8266WiFi.h>
#include <ESP8266WebServer.h>
using LampServer = ESP8266WebServer;
#elif defined(ESP32)
#include <WiFi.h>
#include <WebServer.h>
using LampServer = WebServer;
#else
#error Select an Arduino ESP32 or ESP8266 board.
#endif

#include "secrets.h"

static_assert(LAMP_PIXEL_COUNT >= 1 && LAMP_PIXEL_COUNT <= 120, "Choose 1 through 120 pixels.");
static_assert(sizeof(LAMP_TOKEN) >= 17 && sizeof(LAMP_TOKEN) <= 97, "Use a 16 to 96 character token.");
static const char* const TokenHeader = "X-Printwatch-Lamp-Token";
static const uint32_t WatchdogMs = 12000;
static const uint32_t MaximumOfflineRGB = 153;
static const uint32_t DrawIntervalMs = 16;

LampServer server(80);
Adafruit_NeoPixel strip(LAMP_PIXEL_COUNT, LAMP_LED_PIN, LAMP_PIXEL_TYPE);
uint32_t lastFrame = 0;
uint32_t lastDraw = 0;
uint32_t lastReconnect = 0;
uint32_t idleColor = 0;
bool paired = false;
enum class Fallback { Off, Solid, Beacon };
Fallback fallback = Fallback::Off;
uint32_t fromPixels[LAMP_PIXEL_COUNT];
uint32_t toPixels[LAMP_PIXEL_COUNT];
uint32_t fadeStarted = 0;
uint16_t fadeDuration = 0;
int8_t sweepDirection = 0;
size_t firstChanged = 0;
size_t lastChanged = 0;

static uint32_t mixColor(uint32_t from, uint32_t to, float weight) {
  uint32_t color = 0;
  for (int shift = 16; shift >= 0; shift -= 8) {
    const int low = (from >> shift) & 255;
    const int high = (to >> shift) & 255;
    color |= uint32_t(low + (high - low) * weight + .5f) << shift;
  }
  return color;
}

static void drawTransition(uint32_t now) {
  const uint32_t elapsed = now - fadeStarted;
  const bool done = elapsed >= fadeDuration;
  const float time = done ? 1.0f : float(elapsed) / fadeDuration;
  const float eased = time * time * (3.0f - 2.0f * time);
  const float distance = lastChanged - firstChanged;
  const float softness = distance > 32 ? distance / 16 : 2;
  const float edge = eased * (distance + softness);
  for (size_t i = firstChanged; i <= lastChanged; i++) {
    float weight = time;
    if (sweepDirection) {
      const float offset = sweepDirection > 0 ? i - firstChanged : lastChanged - i;
      weight = (edge - offset) / softness;
      weight = weight <= 0 ? 0 : weight >= 1 ? 1 : weight;
    }
    strip.setPixelColor(i, done ? toPixels[i] : mixColor(fromPixels[i], toPixels[i], weight));
  }
  strip.show();
  lastDraw = now;
  if (done) fadeDuration = 0;
}

static void applyFrame(const uint32_t* pixels, uint16_t duration, int8_t direction, uint32_t now) {
  if (duration && fadeDuration && memcmp(toPixels, pixels, sizeof(toPixels)) == 0) return;
  if (!paired || now - lastFrame > WatchdogMs) duration = 0;
  fadeDuration = 0;
  if (!duration) {
    for (size_t i = 0; i < LAMP_PIXEL_COUNT; i++) strip.setPixelColor(i, pixels[i]);
    strip.show();
    lastDraw = now;
    return;
  }

  firstChanged = LAMP_PIXEL_COUNT;
  for (size_t i = 0; i < LAMP_PIXEL_COUNT; i++) {
    fromPixels[i] = strip.getPixelColor(i);
    toPixels[i] = pixels[i];
    if (fromPixels[i] != toPixels[i]) {
      if (firstChanged == LAMP_PIXEL_COUNT) firstChanged = i;
      lastChanged = i;
    }
  }
  if (firstChanged == LAMP_PIXEL_COUNT) return;
  fadeStarted = now;
  fadeDuration = duration;
  sweepDirection = direction;
}

static bool authorized() {
  String candidate = server.header(TokenHeader);
  const size_t length = sizeof(LAMP_TOKEN) - 1;
  if (candidate.length() != length) return false;
  uint8_t difference = 0;
  for (size_t i = 0; i < length; i++) difference |= candidate[i] ^ LAMP_TOKEN[i];
  return difference == 0;
}

static bool colorValue(const char* text, uint32_t& color) {
  if (!text || strlen(text) != 6) return false;
  color = 0;
  for (int i = 0; i < 6; i++) {
    const char c = text[i];
    if (c >= '0' && c <= '9') color = (color << 4) | (c - '0');
    else if (c >= 'A' && c <= 'F') color = (color << 4) | (c - 'A' + 10);
    else if (c >= 'a' && c <= 'f') color = (color << 4) | (c - 'a' + 10);
    else return false;
  }
  return true;
}

static void respond(int status, const char* json) {
  server.sendHeader("Cache-Control", "no-store");
  server.send(status, "application/json", json);
}

static void info() {
  if (!authorized()) {
    respond(401, "{\"error\":\"unauthorized\"}");
    return;
  }
  char result[84];
  snprintf(result, sizeof(result), "{\"protocol\":\"printwatch-lamp/1\",\"pixels\":%d,\"smooth_frames\":true}", LAMP_PIXEL_COUNT);
  respond(200, result);
}

static void frame() {
  if (!authorized()) {
    respond(401, "{\"error\":\"unauthorized\"}");
    return;
  }
  const String body = server.arg("plain");
  JsonDocument payload;
  const char* invalid = "{\"error\":\"invalid frame\"}";
  if (body.length() > 3600 || deserializeJson(payload, body, DeserializationOption::NestingLimit(4))) {
    respond(400, invalid);
    return;
  }
  const auto colors = payload["pixels"].as<JsonArrayConst>();
  uint32_t received[LAMP_PIXEL_COUNT];
  uint32_t offline;
  if (colors.size() != LAMP_PIXEL_COUNT || !colorValue(payload["idle_color"].as<const char*>(), offline)) {
    respond(400, invalid);
    return;
  }
  for (size_t i = 0; i < LAMP_PIXEL_COUNT; i++) {
    if (!colorValue(colors[i].as<const char*>(), received[i])) {
      respond(400, invalid);
      return;
    }
  }
  const char* mode = payload["watchdog"].as<const char*>();
  Fallback next;
  if (mode && strcmp(mode, "beacon") == 0) next = Fallback::Beacon;
  else if (mode && strcmp(mode, "solid") == 0) next = Fallback::Solid;
  else if (mode && strcmp(mode, "off") == 0) next = Fallback::Off;
  else {
    respond(400, invalid);
    return;
  }
  const auto fadeField = payload["fade_ms"];
  const auto sweepField = payload["sweep"];
  const int fade = fadeField | 0;
  const int sweep = sweepField | 0;
  if ((!fadeField.isNull() && !fadeField.is<int>()) || fade < 0 || fade > 1000 ||
      (!sweepField.isNull() && !sweepField.is<int>()) || sweep < -1 || sweep > 1) {
    respond(400, invalid);
    return;
  }
  fallback = next;
  const auto capped = [](uint32_t channel) {
    return uint8_t(channel > MaximumOfflineRGB ? MaximumOfflineRGB : channel);
  };
  idleColor = strip.Color(capped((offline >> 16) & 255), capped((offline >> 8) & 255), capped(offline & 255));
  const uint32_t now = millis();
  applyFrame(received, fade, sweep, now);
  lastFrame = now;
  paired = true;
  respond(200, "{\"success\":true}");
}

void setup() {
  Serial.begin(115200);
  strip.begin();
  strip.clear();
  strip.show();
  WiFi.mode(WIFI_STA);
  WiFi.persistent(false);
  WiFi.setAutoReconnect(true);
  WiFi.begin(LAMP_WIFI_SSID, LAMP_WIFI_PASSWORD);
  const char* headers[] = {TokenHeader};
  server.collectHeaders(headers, 1);
  server.on("/v1/info", HTTP_GET, info);
  server.on("/v1/frame", HTTP_POST, frame);
  server.begin();
}

void loop() {
  uint32_t now = millis();
  if (WiFi.status() == WL_CONNECTED) {
    static bool printedIP = false;
    if (!printedIP) {
      Serial.println(WiFi.localIP());
      printedIP = true;
    }
    server.handleClient();
    now = millis(); // A request in handleClient() can advance lastFrame.
  } else if (now - lastReconnect >= 10000) {
    lastReconnect = now;
    WiFi.reconnect();
  }

  if (paired && now - lastFrame > WatchdogMs && now - lastDraw >= 70) {
    fadeDuration = 0;
    lastDraw = now;
    const uint32_t phase = (now - lastFrame - WatchdogMs) % 5200;
    const bool beaconOn = phase < 420 || (phase >= 800 && phase < 1220);
    const bool show = fallback == Fallback::Solid || (fallback == Fallback::Beacon && beaconOn);
    strip.fill(show ? idleColor : 0);
    strip.show();
  } else if (fadeDuration && now - lastDraw >= DrawIntervalMs) {
    drawTransition(now);
  }
  delay(2);
}
