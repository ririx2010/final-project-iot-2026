/*
 * ============================================================================
 *  Final Project Track 3 — Smart Grid Appliance Disaggregation
 *  Edge firmware: ESP32 + ACS712 + on-device 1D-CNN TinyML inference
 *  RIYADI — H2A025002 — MTE25113 IoT Pertemuan 12
 * ----------------------------------------------------------------------------
 *  The appliance classifier runs ENTIRELY on the device via TensorFlow Lite
 *  for Microcontrollers (TFLM MicroInterpreter over an INT8-quantized 1D-CNN:
 *  conv1d -> maxpool -> dense -> sigmoid). Only the inference result +
 *  confidence is published, so raw current waveforms never leave the edge
 *  (privacy + bandwidth, W9).
 *
 *  FreeRTOS layout (W11/W12):
 *    TaskSensor    — ACS712 @ 100 Hz; on a turn-on edge, captures a 1-s window.
 *    TaskInference — runs the 1D-CNN on each captured startup-transient window.
 *    TaskNetwork   — keeps WiFi/mTLS MQTT alive, handles the Device Twin.
 *
 *  Detection is by STARTUP CURRENT (inrush): the model classifies the turn-on
 *  transient of a Microwave vs a Heater (per the project brief), not the
 *  steady-state waveform. A built-in self-test (run once at boot) synthesises a
 *  Microwave and a Heater startup-transient window and prints the on-device
 *  predictions, so the demo proves the classifier works without a live signal.
 * ============================================================================
 */

#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <math.h>
#include <time.h>
#include <sys/time.h>
#include <MicroTFLite.h>
#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include "model_tflite.h"     // g_model_tflite[] + g_model_tflite_len (flash C-array)
#include "certs.h"            // mTLS PKI (auto-generated, test-only)

// ---------------------------------------------------------------------------
//  Network / broker config  (flip WIFI_ENABLED to 0 to run the self-test only)
// ---------------------------------------------------------------------------
#define WIFI_ENABLED     1
#define MQTT_PORT        18883            // host-mapped mTLS port (mosquitto :8883)
// Full mutual TLS: device verifies broker CA + hostname; broker verifies our
// client cert (require_certificate true). The broker's server cert SAN includes
// DNS:10.0.7.112 -- needed because mbedTLS matches the connect-hostname string
// "10.0.7.112" as a DNS name, NOT against the IP SAN, so the IP-only SAN caused
// -9984 X509_CERT_VERIFY_FAILED. Flip to 1 ONLY to skip server-verify (NB: the
// framework then also drops the client cert -> no mTLS, broker rejects).
#define MQTT_TLS_INSECURE 0

// Broker address = the machine running the docker stack, as seen from the
// device's network. 10.0.7.112 = this dev machine's primary LAN IP (default
// route). Override if the ESP32 sits on a different network (phone hotspot /
// home WiFi) — it must be reachable from the device. "localhost" only works
// for a native/hosted (non-ESP32) run.
// WiFi credentials. Default = the Wokwi simulator's virtual AP ("Wokwi-GUEST"),
// the ONLY network the VS Code Wokwi sim exposes. Any other SSID there makes the
// simulated ESP32 never join WiFi -> EHOSTUNREACH to the broker. For the PHYSICAL
// board (real WiFi), override both via build flags in the [env:esp32dev_hw] env
// (platformio.ini):  -DWIFI_SSID=\"...\"  -DWIFI_PASS=\"...\"
#ifndef WIFI_SSID
  #define WIFI_SSID "Wokwi-GUEST"
#endif
#ifndef WIFI_PASS
  #define WIFI_PASS ""
#endif
#ifndef MQTT_BROKER_HOST
  #define MQTT_BROKER_HOST "10.0.7.112"
#endif
#ifndef DEVICE_ID_STR
  #define DEVICE_ID_STR "H2A025002_Home"
#endif

const char* SSID         = WIFI_SSID;
const char* PASS         = WIFI_PASS;
const char* g_mqtt_host  = MQTT_BROKER_HOST;
const char* g_device_id  = DEVICE_ID_STR;
const char* TOPIC_PRED   = "factory/smartgrid/prediction";

// Built in setup() from g_device_id (each demo env uses its own device id).
static char TOPIC_TWIN_DELTA[72];
static char TOPIC_TWIN_UPDATE[72];
static char TOPIC_ALERT[56];

// Device Twin (W13): confidence level above which a "Heater" state is reported.
float g_conf_threshold = 0.5f;

// ---------------------------------------------------------------------------
//  TinyML inference engine — TensorFlow Lite Micro (via the MicroTFLite wrapper).
//  The INT8-quantized 1D-CNN runs on-device through the TFLM MicroInterpreter
//  (AllOpsResolver). Input floats are quantized to int8 and the sigmoid output
//  is dequantized back to float by the wrapper, using the scale/zero-point baked
//  into the model's FlatBuffer metadata — so NO hand-coded weights live here.
// ---------------------------------------------------------------------------
// Geometry retained for boot diagnostics (the model FlatBuffer owns the kernels).
#define WINDOW_SIZE   100        // 1.0 s @ 100 Hz ACS712 sampling
#define CONV_KS         3
#define CONV_FILTERS   16
#define FLAT_SIZE     784

// TFLM tensor arena: scratch RAM the interpreter uses for every intermediate
// activation. 16 KiB is generous headroom for a conv3x16 -> pool2 -> dense16
// -> dense1 net; AllocateTensors() fails with kTfLiteAllocFailure if it is too
// small, so the size is self-checking.
static constexpr size_t TFLM_ARENA_BYTES = 16 * 1024;
static byte g_tflm_arena[TFLM_ARENA_BYTES];

// Full pipeline. x: float[WINDOW_SIZE]. Returns P(class=Heater) via TFLM.
float infer_heater_prob(const float* x) {
    for (int t = 0; t < WINDOW_SIZE; t++)
        ModelSetInput(x[t], t);
    ModelRunInference();
    return ModelGetOutput(0);     // dequantized sigmoid output (float P(Heater))
}

// ---------------------------------------------------------------------------
//  Synthetic signature generators (mirror training/extract_weights.py so the
//  boot self-test exercises the model on its true data distribution).
// ---------------------------------------------------------------------------
static float rnd01(void)  { return random(0, 100000) / 100000.0f; }
static float rndpm(void)  { return rnd01() * 2.0f - 1.0f; }
// ~N(0,1) via Irwin–Hall (sum of 6 uniforms), good enough for heater noise.
static float rndn(void)   { return (rnd01()+rnd01()+rnd01()+rnd01()+rnd01()+rnd01() - 3.0f) * 1.4142f; }

// STARTUP-CURRENT (inrush) signature synthesizers — mirror the STARTUP
// generators in training/extract_weights.py so the boot self-test exercises the
// model on its true (transient) data distribution. tt = t/(WINDOW_SIZE-1) in
// [0,1] = the 1 s window starting at switch-on (t=0 = turn-on).
static float sample_microwave(int t) {
    float tt = (float)t / (WINDOW_SIZE - 1);
    float mains = sinf(2.0f * PI * 50.0f * tt);
    float harm  = 0.5f * sinf(2.0f * PI * 200.0f * tt) * rnd01();
    // Large decaying ADDITIVE cap-charging surge + 200 Hz ripple (SMPS inrush).
    float surge = 2.10f * expf(-tt / 0.26f) * (1.0f + 0.3f * sinf(2.0f * PI * 200.0f * tt));
    return mains + harm + surge + 0.05f * rndn();
}
static float sample_heater(int t) {
    float tt = (float)t / (WINDOW_SIZE - 1);
    // Pure 50 Hz with a modest cold-element amplitude decay (R_cold < R_hot);
    // no inrush spike (resistive) -> starts at the mains zero-crossing.
    float amp = 1.50f + (1.80f - 1.50f) * expf(-tt / 0.40f);
    return amp * sinf(2.0f * PI * 50.0f * tt) + 0.05f * rndn();
}
// Idle / off: ~0 A baseline (quiescent) + tiny sensor noise.
static float sample_idle(int t) {
    (void)t;
    return 0.02f * rndpm();
}

static void gen_microwave(float* w) {
    for (int t = 0; t < WINDOW_SIZE; t++) w[t] = sample_microwave(t);
}
static void gen_heater(float* w) {
    for (int t = 0; t < WINDOW_SIZE; t++) w[t] = sample_heater(t);
}

// ---------------------------------------------------------------------------
//  Startup-current (inrush) EVENT-DETECTION thresholds. The firmware watches the
//  ACS712 current; when it rises from the idle baseline (appliance turn-on) it
//  captures the next 1 s window — the startup transient the 1D-CNN classifies.
// ---------------------------------------------------------------------------
#define TURN_ON_THRESHOLD_A  0.30f   // |I| rising above this = a turn-on edge
#define IDLE_AMP             0.15f   // |I| below this = appliance off (idle)
#define REFRACTORY_MS        1500    // post-capture hold-off before re-arming

// ---------------------------------------------------------------------------
//  Customer alarm state. The cloud publishes HEATER_LEFT_ON to our per-device
//  alert topic; the callback arms g_alarm_until (millis). A small task drives
//  the LED + buzzer while armed (blinking/beeping), then silences them.
// ---------------------------------------------------------------------------
static volatile uint32_t g_alarm_until_ms = 0;

// (Manual appliance-selector pushbuttons were removed: the firmware now DETECTS
//  appliances from their startup-current transient — true NILM, the system is
//  not told which appliance is on. See TaskSensor + the thresholds above.)

// ---------------------------------------------------------------------------
//  ACS712 acquisition
//  ADC on GPIO34 (input-only). Sensitivity 0.185 V/A for the 5 A module.
//  We sample continuously at 100 Hz (10 ms) and, on a turn-on edge, capture a
//  1-s window — the startup transient the model was trained on.
// ---------------------------------------------------------------------------
#define ADC_PIN        34
#define ACS_MV_PER_A   185.0f   // 5 A module = 185 mV/A (20 A: 100, 30 A: 66)
#define SAMPLE_DT_MS   10       // 100 Hz -> 1 s window
static const uint16_t ADC_VREF_MV = 3300;
static const float    ADC_QUANTA  = 4096.0f;

// ---------------------------------------------------------------------------
//  ALERT actuator pins + status LCD (I2C). SW_*_PIN are defined above with the
//  appliance selector. The LED + buzzer are driven by TaskAlert; the LCD shows
//  the selected appliance (line 1) and the live inference (line 2).
// ---------------------------------------------------------------------------
#define ALERT_LED_PIN   26      // red LED  -> customer alarm indicator
#define ALERT_BUZZ_PIN  27      // buzzer   -> customer alarm sounder
#define ALERT_ACTIVATE_MS 5000  // how long the local alarm stays on per alert

// 16x2 LCD over I2C (SDA=GPIO21, SCL=GPIO22) — at-a-glance status display.
#define LCD_SDA_PIN 21
#define LCD_SCL_PIN 22
LiquidCrystal_I2C lcd(0x27, 16, 2);

// ---------------------------------------------------------------------------
//  DEMO_AUTOCYCLE — synthetic current (no ACS712 / pot / Wokwi scenario).
//  Mirrors tools/gen_scenario.py segment timing so the cloud HEATER_LEFT_ON
//  alert fires after ~25 s simulated ON (> ALERT_WINDOW_S=20 s).
// ---------------------------------------------------------------------------
#ifdef DEMO_AUTOCYCLE
struct DemoSeg { uint32_t ticks; uint8_t kind; };  // 0=idle 1=heater 2=microwave
static const DemoSeg DEMO_SCRIPT[] = {
    { 150,  0 },   // 1.5 s idle
    { 2500, 1 },   // 25 s heater (long enough for cloud alert)
    { 100,  0 },   // 1 s idle
    { 200,  2 },   // 2 s microwave
};
static const size_t DEMO_SCRIPT_LEN = sizeof(DEMO_SCRIPT) / sizeof(DEMO_SCRIPT[0]);
static uint8_t  g_demo_seg  = 0;
static uint32_t g_demo_tick = 0;

static const char* demo_seg_name(uint8_t kind) {
    switch (kind) {
        case 1:  return "HEATER";
        case 2:  return "MICROWAVE";
        default: return "IDLE";
    }
}

static float demo_wave_sample(uint8_t kind, uint32_t k) {
    if (kind == 0) return sample_idle(0);
    int ti = (int)(k % WINDOW_SIZE);
    return (kind == 1) ? sample_heater(ti) : sample_microwave(ti);
}

static float demo_autocycle_amps(void) {
    const DemoSeg& seg = DEMO_SCRIPT[g_demo_seg];
    float I = demo_wave_sample(seg.kind, g_demo_tick);
    g_demo_tick++;
    if (g_demo_tick >= seg.ticks) {
        g_demo_tick = 0;
        g_demo_seg = (uint8_t)((g_demo_seg + 1) % DEMO_SCRIPT_LEN);
        Serial.printf("[DEMO] segment -> %s (%lu ticks)\n",
                      demo_seg_name(DEMO_SCRIPT[g_demo_seg].kind),
                      (unsigned long)DEMO_SCRIPT[g_demo_seg].ticks);
    }
    return I;
}
#endif  // DEMO_AUTOCYCLE

float read_current_amps(void) {
#ifdef DEMO_AUTOCYCLE
    return demo_autocycle_amps();
#else
    int raw = analogRead(ADC_PIN);            // 0..4095
    float v = (raw / ADC_QUANTA) * ADC_VREF_MV;     // mV at pin
    // Module centres at Vcc/2 (=> ~1.65 V); subtract offset, scale by sensitivity.
    return (v - ADC_VREF_MV / 2.0f) / ACS_MV_PER_A;
#endif
}

// ---------------------------------------------------------------------------
//  Networking (W6/W7): Mutual TLS over port 8883.
//  The device presents its X.509 client cert; the CA validates the broker.
//  No passwords or shared secrets cross the link — identity = certificate.
// ---------------------------------------------------------------------------
WiFiClientSecure net;             // BearSSL/mbedTLS-backed secure transport
PubSubClient      mqtt(net);

// PubSubClient is NOT thread-safe: TaskInference (core 1) calls publish() while
// TaskNetwork (core 0) calls loop()/connect(). The race occasionally drops the
// keepalive PINGREQ, so the broker disconnects us (~1/90s) even though publishes
// are flowing. Guard ALL PubSubClient access with this recursive mutex.
// Recursive is required because mqtt_callback() is invoked *inside* loop() and
// itself calls publish() — a plain binary semaphore would self-deadlock there.
static SemaphoreHandle_t g_mqtt_mtx = nullptr;

void mqtt_callback(char* topic, byte* payload, unsigned int len) {
    StaticJsonDocument<256> doc;
    // Cloud -> customer alarm: arm the local LED + buzzer for a few seconds.
    if (strstr(topic, "/alert/") != nullptr) {
        g_alarm_until_ms = millis() + ALERT_ACTIVATE_MS;
        Serial.printf("[ALERT] cloud HEATER_LEFT_ON -> LED+buzzer ON %d ms\n",
                      ALERT_ACTIVATE_MS);
        return;
    }
    if (deserializeJson(doc, payload, len)) return;
    // Device Twin delta: adjust the reporting confidence threshold.
    if (doc.containsKey("state") && doc["state"].containsKey("threshold")) {
        g_conf_threshold = doc["state"]["threshold"];
        Serial.printf("[TWIN] confidence threshold <- %.3f\n", g_conf_threshold);
        // Report back (accepted state).
        char rep[96];
        snprintf(rep, sizeof(rep),
                 "{\"state\":{\"reported\":{\"threshold\":%.3f}}}",
                 g_conf_threshold);
        // Recursive acquire: loop() on TaskNetwork already holds g_mqtt_mtx
        // when it dispatches this callback.
        xSemaphoreTakeRecursive(g_mqtt_mtx, portMAX_DELAY);
        mqtt.publish(TOPIC_TWIN_UPDATE, rep);
        xSemaphoreGiveRecursive(g_mqtt_mtx);
    }
}

// Drives the customer-facing alarm: blinking LED + pulsing buzzer while armed,
// then both off. Runs on its own task so a long beep never blocks networking.
void TaskAlert(void* arg) {
    (void)arg;
    bool on = false;
    for (;;) {
        bool armed = (int32_t)(g_alarm_until_ms - millis()) > 0;
        if (armed) {
            on = !on;                         // blink / beep at ~5 Hz
            digitalWrite(ALERT_LED_PIN,  on ? HIGH : LOW);
            digitalWrite(ALERT_BUZZ_PIN, on ? HIGH : LOW);
            vTaskDelay(pdMS_TO_TICKS(100));
        } else {
            if (on) { digitalWrite(ALERT_LED_PIN, LOW); digitalWrite(ALERT_BUZZ_PIN, LOW); on = false; }
            vTaskDelay(pdMS_TO_TICKS(100));
        }
    }
}

// LCD helpers for the event-based demo:
//   line 1 = monitoring status / last detected appliance (from inference)
//   line 2 = the last on-device inference P(Heater)
void lcd_show_monitoring(void) {
    lcd.setCursor(0, 0);
    lcd.print("Monitoring...   ");
}
void lcd_show_detected(int cls, float p) {
    lcd.setCursor(0, 0);
    lcd.print(cls ? "HEATER det.     " : "MICROWAVE det.  ");
    lcd.setCursor(0, 1);
    char line[17];
    snprintf(line, sizeof(line), "P=%1.2f START evt", p);
    lcd.print(line);
}

// Firmware build-time -> epoch. Used TWO ways to defeat the "ESP32 has no RTC,
// so time()==1970, so mbedTLS rejects the broker cert as not-yet-valid ->
// bad_certificate" failure:
//   * mqtt_connect() calls net.setX509Time(build) to PIN the TLS validity check
//     directly — this is authoritative and ignores the (still-1970) wall clock.
//   * wifi_connect()  calls settimeofday(build) as belt-and-suspenders so the
//     Serial print can report a sane value and NTP can refine it later.
static time_t fw_build_epoch(void) {
    static const char* M[] = {"Jan","Feb","Mar","Apr","May","Jun",
                              "Jul","Aug","Sep","Oct","Nov","Dec"};
    char mon[4] = {0}; int dd, yy, hh, mm, ss;
    sscanf(__DATE__, "%3s %d %d", mon, &dd, &yy);
    sscanf(__TIME__, "%d:%d:%d", &hh, &mm, &ss);
    int mi = 0; for (int i = 0; i < 12; i++) if (!strcmp(M[i], mon)) { mi = i; break; }
    struct tm tmb = {};
    tmb.tm_year = yy - 1900; tmb.tm_mon = mi; tmb.tm_mday = dd;
    tmb.tm_hour = hh; tmb.tm_min = mm; tmb.tm_sec = ss;
    return mktime(&tmb);
}

void wifi_connect(void) {
#if WIFI_ENABLED
    WiFi.begin(SSID, PASS);
    Serial.print("[WiFi] connecting");
    uint32_t t0 = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - t0 < 20000) {
        Serial.print("."); delay(400);
    }
    Serial.println(WiFi.status() == WL_CONNECTED
                   ? " ok, IP=" + WiFi.localIP().toString() : " FAILED");
    if (WiFi.status() != WL_CONNECTED) return;

    // Seed the wall clock from the build timestamp. ESP32 (mbedTLS) checks the
    // server cert validity window against the SYSTEM clock, and the chip has no
    // RTC, so out of the box time()==0 (1970) -> every cert is "not yet valid"
    // -> bad_certificate. configTime() initialises the time subsystem (and may
    // itself zero the clock), so call it FIRST; then settimeofday() LAST pins
    // the clock to the build epoch (inside the server cert's Jun-2026..Sep-2028
    // window). mqtt_connect() has a setInsecure() fallback if time() stays 0.
    time_t build = fw_build_epoch();
    configTime(0, 0, "pool.ntp.org", "time.nist.gov");   // init subsystem (+NTP refine)
    timeval tv = { build, 0 };
    settimeofday(&tv, nullptr);                           // authoritative: pin to build time
    time_t now = time(nullptr);
    Serial.printf("[WiFi] clock epoch=%lu (build=%lu, %s)\n", (unsigned long)now,
                  (unsigned long)build,
                  now < 1700000000 ? "UNSET" : "ok");
#endif
}

void mqtt_connect(void) {
#if WIFI_ENABLED
    // Load X.509 material into the secure transport BEFORE connecting.
    // setCACert     -> trust anchor that validates the broker (server auth)
    // setCertificate -> the device's client cert (presented to the broker)
    // setPrivateKey  -> private key proving ownership of that client cert
    // Device ALWAYS presents its client cert -> broker authenticates us
    // (require_certificate true). NB: WiFiClientSecure::setInsecure() NULLs
    // _cert/_private_key internally, so in insecure mode it MUST be called FIRST
    // and the client cert/key set AFTER, else the broker sees "peer did not
    // return a certificate". Server-cert verify is gated on MQTT_TLS_INSECURE.
#if MQTT_TLS_INSECURE
    net.setInsecure();   // clears _cert/_key first (framework quirk)
    Serial.println(F("[MQTT] TLS: setInsecure() (device skips broker-verify; broker still auths device)"));
    net.setCertificate(MQTT_DEV_CERT);   // set AFTER setInsecure so it survives
    net.setPrivateKey(MQTT_DEV_KEY);
#else
    net.setCACert(MQTT_CA_CERT);
    net.setCertificate(MQTT_DEV_CERT);
    net.setPrivateKey(MQTT_DEV_KEY);
#endif
    // Pin mbedTLS cert validity check to firmware build epoch. Even if wall clock
    // is still wrong here, setX509Time() is authoritative for the TLS handshake.
#if !MQTT_TLS_INSECURE
    time_t build = fw_build_epoch();
    net.setX509Time(build);
    Serial.printf("[MQTT] setX509Time(%lu) for mbedTLS NotBefore/NotAfter\n",
                  (unsigned long)build);
#endif
    mqtt.setServer(g_mqtt_host, MQTT_PORT);
    mqtt.setCallback(mqtt_callback);
    mqtt.setBufferSize(512);        // JSON payloads + TLS handshake headroom
    mqtt.setSocketTimeout(10);
#endif
}

// Publish the appliance STATE so the cloud can track how LONG a Heater has been
// on (the HEATER_LEFT_ON > 2 h clause). Reported every 1-s window:
//   prediction = 1 while a Heater is on (keeps the cloud's per-device timer
//                accumulating), 0 otherwise (Microwave / idle -> resets it);
//   appliance  = 0 idle / 1 microwave / 2 heater (for the dashboard);
//   event      = "START" on the turn-on edge (the classified transient),
//                "STATE" on every subsequent window.
// The startup-current classifier sets the class ONCE at the turn-on edge; while
// on, the held class is re-reported so the cloud can measure the duration.
void publish_state(int prediction, int appliance, float conf, bool is_start) {
#if WIFI_ENABLED
    // Short timeout: if TaskNetwork is mid-reconnect (the handshake holds the
    // mutex for seconds) just drop this sample rather than stall inference.
    if (xSemaphoreTakeRecursive(g_mqtt_mtx, pdMS_TO_TICKS(100)) != pdTRUE) return;
    if (!mqtt.connected()) { xSemaphoreGiveRecursive(g_mqtt_mtx); return; }
    StaticJsonDocument<224> doc;
    doc["device_id"]   = g_device_id;
    doc["prediction"]  = prediction;          // 0/1 heater flag -> cloud duration logic
    doc["appliance"]   = appliance;           // 0 idle, 1 microwave, 2 heater
    doc["event"]       = is_start ? "START" : "STATE";
    doc["confidence"]  = (uint8_t)(conf * 100);
    doc["threshold"]   = (uint8_t)(g_conf_threshold * 100);
    char msg[192];
    serializeJson(doc, msg);
    mqtt.publish(TOPIC_PRED, msg);
    xSemaphoreGiveRecursive(g_mqtt_mtx);
#endif
}

// ---------------------------------------------------------------------------
//  FreeRTOS tasks
// ---------------------------------------------------------------------------
static QueueHandle_t  g_winQ;     // carries a completed WINDOW_SIZE window

// Producer: sample the ACS712 current at 100 Hz and push a completed 1-s window
// downstream every WINDOW_SIZE samples. TaskInference detects the turn-on edge
// in the stream (to classify the startup transient) and reports state every
// window so the cloud can measure how long a Heater stays on.
void TaskSensor(void* arg) {
    (void)arg;
    float buf[WINDOW_SIZE];
    for (;;) {
        for (int t = 0; t < WINDOW_SIZE; t++) {
            buf[t] = read_current_amps();
            vTaskDelay(pdMS_TO_TICKS(SAMPLE_DT_MS));
        }
        xQueueOverwrite(g_winQ, buf);     // latest 1-s window -> TaskInference
    }
}

// Consumer: per 1-s window, detect the turn-on edge (idle -> on) and classify
// the startup transient ONCE; then report state every window so the cloud can
// accumulate Heater-on duration for the HEATER_LEFT_ON (> 2 h) alert.
void TaskInference(void* arg) {
    (void)arg;
    float win[WINDOW_SIZE];
    bool prev_on = false;
    int  held_class = 0;            // last turn-on class (0 microwave, 1 heater)
    float last_conf = 0.0f;
    for (;;) {
        if (xQueueReceive(g_winQ, win, portMAX_DELAY) == pdTRUE) {
            // Window state: "on" if the peak current exceeds the turn-on level.
            float peak = 0.0f;
            for (int t = 0; t < WINDOW_SIZE; t++) {
                float a = fabsf(win[t]); if (a > peak) peak = a;
            }
            bool on   = (peak > TURN_ON_THRESHOLD_A);
            bool edge = (on && !prev_on);              // turn-on edge
            if (edge) {
                // Classify the startup transient -> set the held class.
                float p = infer_heater_prob(win);
                held_class = (p >= g_conf_threshold) ? 1 : 0;
                last_conf  = p;
                Serial.printf("[EVENT] turn-on -> %s (P(Heater)=%.3f)\n",
                              held_class ? "HEATER" : "MICROWAVE", p);
                lcd_show_detected(held_class, p);
            } else if (!on) {
                lcd_show_monitoring();                 // idle
            }
            prev_on = on;
            // Continuous state report (every window): prediction = heater flag
            // for the cloud's duration logic; appliance = which device for the UI.
            int appliance  = on ? (held_class ? 2 : 1) : 0;   // 0 idle,1 microwave,2 heater
            int prediction = (appliance == 2) ? 1 : 0;         // 1 only while Heater on
            publish_state(prediction, appliance, last_conf, edge);
        }
    }
}

// Keep the broker alive (PubSubClient::loop must run frequently).
void TaskNetwork(void* arg) {
    (void)arg;
    for (;;) {
#if WIFI_ENABLED
        xSemaphoreTakeRecursive(g_mqtt_mtx, portMAX_DELAY);
        if (!mqtt.connected()) {
            Serial.println("[MQTT] reconnecting...");
#if !MQTT_TLS_INSECURE
            net.setX509Time(fw_build_epoch());   // re-pin before each handshake
#endif
            if (mqtt.connect(g_device_id)) {
                mqtt.subscribe(TOPIC_TWIN_DELTA);
                mqtt.subscribe(TOPIC_ALERT);   // cloud -> customer alarm
                Serial.println("[MQTT] connected");
            } else {
                Serial.printf("[MQTT] FAIL state=%d\n", mqtt.state());
                xSemaphoreGiveRecursive(g_mqtt_mtx);
                vTaskDelay(pdMS_TO_TICKS(3000));   // backoff: don't re-hammer RSA each tick
                continue;
            }
        } else {
            mqtt.loop();
        }
        xSemaphoreGiveRecursive(g_mqtt_mtx);
#endif
        vTaskDelay(pdMS_TO_TICKS(20));
    }
}

// ---------------------------------------------------------------------------
//  One-shot on-device self-test: proves the 1D-CNN classifies correctly here.
// ---------------------------------------------------------------------------
void run_self_test(void) {
    Serial.println("\n========================================");
    Serial.println(" ON-DEVICE TINYML SELF-TEST (1D-CNN)");
    Serial.println("========================================");
    const int R = 5; int ok = 0, total = 0;
    float w[WINDOW_SIZE];
    for (int r = 0; r < R; r++) {
        gen_microwave(w);
        float p = infer_heater_prob(w);
        bool pass = (p < g_conf_threshold);   // microwave => low P(Heater)
        ok += pass; total++;
        Serial.printf("  Microwave [#%d] P(Heater)=%.3f -> %s %s\n",
                      r + 1, p, pass ? "MICROWAVE" : "HEATER", pass ? "OK" : "WRONG");
    }
    for (int r = 0; r < R; r++) {
        gen_heater(w);
        float p = infer_heater_prob(w);
        bool pass = (p >= g_conf_threshold);  // heater => high P(Heater)
        ok += pass; total++;
        Serial.printf("  Heater    [#%d] P(Heater)=%.3f -> %s %s\n",
                      r + 1, p, pass ? "HEATER" : "MICROWAVE", pass ? "OK" : "WRONG");
    }
    Serial.println("----------------------------------------");
    Serial.printf(" RESULT: %d/%d correct (%.0f%%)\n",
                  ok, total, 100.0f * ok / total);
    Serial.println("========================================\n");
}

// ---------------------------------------------------------------------------
//  Arduino setup / loop
// ---------------------------------------------------------------------------
void setup(void) {
    Serial.begin(115200);
    delay(400);
    analogReadResolution(12);

    // Customer alarm actuator pins (LED + buzzer). The "sensor" is the ACS712 on
    // GPIO34 (input-only ADC1 — no pinMode needed); appliance detection is
    // automatic via startup-current events (see TaskSensor) — no selector pins.
    pinMode(ALERT_LED_PIN, OUTPUT);
    pinMode(ALERT_BUZZ_PIN, OUTPUT);
    digitalWrite(ALERT_LED_PIN, LOW);
    digitalWrite(ALERT_BUZZ_PIN, LOW);

    // Status LCD (I2C). Shows the selected appliance + the live inference,
    // so the demo is readable without watching the serial monitor.
    Wire.begin(LCD_SDA_PIN, LCD_SCL_PIN);
    lcd.init();
    lcd.backlight();
    lcd.setCursor(0, 0); lcd.print("Smart Grid AIoT");
    lcd.setCursor(0, 1); lcd.print("Track3 H2A025002");

    // The mbedTLS handshake (RSA-2048) is CPU-bound and runs inside TaskNetwork,
    // which is pinned to core 0. Over Wokwi's emulated link the full mTLS
    // handshake takes several seconds; while it runs it starves IDLE0 (also on
    // core 0), whose Task Watchdog then aborts the chip mid-handshake. Disable
    // the IDLE-watchdog on both cores so the slow handshake can run to
    // completion. (On real hardware the link is faster and this is a no-op.)
    disableCore0WDT();
    disableCore1WDT();

    // Serializes all PubSubClient access across core-0 (TaskNetwork) and
    // core-1 (TaskInference). Must be created before the tasks start.
    g_mqtt_mtx = xSemaphoreCreateRecursiveMutex();

    snprintf(TOPIC_TWIN_DELTA, sizeof(TOPIC_TWIN_DELTA),
             "$aws/things/%s/shadow/update/delta", g_device_id);
    snprintf(TOPIC_TWIN_UPDATE, sizeof(TOPIC_TWIN_UPDATE),
             "$aws/things/%s/shadow/update", g_device_id);
    snprintf(TOPIC_ALERT, sizeof(TOPIC_ALERT),
             "factory/smartgrid/alert/%s", g_device_id);

    Serial.println("\n[BOOT] Smart Grid AIoT — Track 3 (H2A025002)");
#if defined(DEMO_TARGET_WOKWI)
    Serial.println("[BOOT] Demo: WOKWI — synthetic autocycle (no scenario / no sensor)");
#elif defined(DEMO_TARGET_HW)
    Serial.println("[BOOT] Demo: ESP32 HW — synthetic autocycle (no external sensor)");
#elif defined(DEMO_AUTOCYCLE)
    Serial.println("[BOOT] Demo: synthetic autocycle (DEMO_AUTOCYCLE)");
#else
    Serial.println("[BOOT] Sensor: ACS712 / pot on GPIO34");
#endif
    Serial.printf("[BOOT] device=%s  broker=%s:%d\n", g_device_id, g_mqtt_host, MQTT_PORT);
    Serial.printf("[BOOT] fw build %s %s (secure mTLS + v8 mutex)\n", __DATE__, __TIME__);
    Serial.printf("[BOOT] Model geometry: %d samples -> conv%d x %d -> pool2"
                  " -> %d -> dense16 -> dense1 (INT8)\n",
                  WINDOW_SIZE, CONV_KS, CONV_FILTERS, FLAT_SIZE);

    // 0) Bring up the TFLM inference engine: GetModel() + MicroInterpreter +
    //    AllocateTensors() over the INT8 FlatBuffer. Halts if the arena is too
    //    small (kTfLiteAllocFailure) — there is no safe fallback inference path.
    if (!ModelInit(g_model_tflite, g_tflm_arena, TFLM_ARENA_BYTES)) {
        Serial.println("[BOOT][FATAL] TFLM ModelInit failed (arena too small / bad model).");
        while (true) { delay(1000); }
    }
    Serial.printf("[BOOT] TFLM MicroInterpreter ready (arena %zu B).\n", TFLM_ARENA_BYTES);
    ModelPrintTensorQuantizationParams();   // logs input/output scale + zero-point

    // 1) Prove the classifier works on this exact MCU first.
    run_self_test();

    // 2) Bring up the network stack.
    wifi_connect();
    mqtt_connect();

    // 3) Spin up the concurrent sensing / inference / networking tasks.
    g_winQ = xQueueCreate(1, sizeof(float[WINDOW_SIZE]));
    xTaskCreatePinnedToCore(TaskSensor,    "sensor",   4096, NULL, 3, NULL, 1);
    xTaskCreatePinnedToCore(TaskInference, "infer",    8192, NULL, 2, NULL, 1);
    // TaskNetwork runs the mTLS handshake (RSA-2048 + full cert-chain parse)
    // inside WiFiClientSecure/mbedTLS, which needs ~10-12 KB of stack. At 4 KB
    // it overflows the moment the broker is actually reachable (handshake runs
    // to completion) -> "*** stack overflow in task network" + TG1WDT reset,
    // and a corrupted SSL state surfaces earlier as "Connection reset by peer"
    // (errno 104). 16 KB is a safe margin.
    xTaskCreatePinnedToCore(TaskNetwork,   "network",  16384, NULL, 1, NULL, 0);
    xTaskCreatePinnedToCore(TaskAlert,     "alert",    2048, NULL, 2, NULL, 0);
}

void loop(void) {
    vTaskDelete(NULL);   // all work happens in the FreeRTOS tasks
}
