from confluent_kafka import Consumer, Producer
from influxdb_client import InfluxDBClient, Point, WritePrecision
from influxdb_client.client.write_api import SYNCHRONOUS
import json
import os
import time

from telegram_notify import (
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    format_heater_alert,
    main_keyboard,
    send_message,
)
from telegram_prefs import is_notif_enabled

KAFKA_BROKER = os.getenv("KAFKA_BROKER", "localhost:9092")
INFLUXDB_URL = os.getenv("INFLUXDB_URL", "http://localhost:8086")
INFLUXDB_TOKEN = os.getenv("INFLUXDB_TOKEN", "password123")
INFLUXDB_ORG = os.getenv("INFLUXDB_ORG", "unsoed")
INFLUXDB_BUCKET = os.getenv("INFLUXDB_BUCKET", "smartgrid")

# Mosquitto (plaintext internal listener) so we can push the alert BACK down to
# the homeowner's device — closing the edge -> cloud -> edge loop ("alert the
# user", Track 3). Each alert goes to a per-device topic the firmware subscribes
# to, which lights its LED + buzzer.
MQTT_HOST = os.getenv("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))

# Customer notification via Telegram (optional). If TELEGRAM_BOT_TOKEN is unset
# the notifier is a no-op — set the token + chat id to enable. Toggle on/off
# from the Telegram bot (/notif on|off); prefs stored in TELEGRAM_PREFS_PATH.
# Telegram + MQTT edge alert hanya untuk perangkat demo nyata (bukan rumah virtual).
EDGE_NOTIFY_IDS = frozenset(
    x.strip()
    for x in os.getenv(
        "EDGE_NOTIFY_IDS",
        "H2A025002_Home,H2A025002_Wokwi",
    ).split(",")
    if x.strip()
)

# Demo time compression. Real spec = 2 hours (7200 s). We compress so a live
# demo can watch the alert fire: 1 real hour == 10 sim seconds => 2 h == 20 s.
# The dashboard reads SPEC_WINDOW_S + ALERT_WINDOW_S to render the mapping.
SPEC_WINDOW_S = int(os.getenv("SPEC_WINDOW_S", "7200"))
ALERT_WINDOW_S = int(os.getenv("ALERT_WINDOW_S", "20"))

# Per-device heater-on timestamp. Cleared when the device flips to Microwave,
# and reset (debounced) right after an alert fires so we don't spam one alert
# per downstream message while the Heater stays ON.
heater_start_time = {}

client = InfluxDBClient(url=INFLUXDB_URL, token=INFLUXDB_TOKEN, org=INFLUXDB_ORG)
write_api = client.write_api(write_options=SYNCHRONOUS)

c = Consumer({
    'bootstrap.servers': KAFKA_BROKER,
    'group.id': 'stream-processor-group',
    'auto.offset.reset': 'earliest'
})
c.subscribe(['iot_predictions'])

# Sink for anomaly alerts — downstream consumers (notifier, dashboard) read this.
alerts = Producer({'bootstrap.servers': KAFKA_BROKER})

# MQTT client to push the alert down to the homeowner's device (LED + buzzer).
# Imported lazily so the Kafka/Influx path still works if paho is absent.
try:
    import paho.mqtt.client as mqtt
    mq = mqtt.Client(client_id="stream-processor-notifier")
    mq.connect(MQTT_HOST, MQTT_PORT, 60)
    mq.loop_start()
    print(f"Notifier MQTT connected to {MQTT_HOST}:{MQTT_PORT}", flush=True)
except Exception as _e:
    mq = None
    print(f"Notifier MQTT disabled: {_e}", flush=True)


def notify_customer(device_id, alert):
    """Edge LED/buzzer (MQTT) + Telegram — only for real demo devices, not fleet sim."""
    if device_id not in EDGE_NOTIFY_IDS:
        return
    # 1) Edge actuator: per-device alert topic the firmware subscribes to.
    if mq is not None:
        topic = f"factory/smartgrid/alert/{device_id}"
        try:
            mq.publish(topic, json.dumps(alert))
        except Exception as e:
            print(f"  [notify] MQTT publish failed: {e}", flush=True)
    # 2) Telegram push (if configured and user has not disabled notifications).
    if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
        if not is_notif_enabled():
            print("  [notify] Telegram skipped (notif disabled via bot)", flush=True)
        else:
            try:
                send_message(
                    TELEGRAM_CHAT_ID,
                    format_heater_alert(device_id),
                    main_keyboard(),
                )
            except Exception as e:
                print(f"  [notify] Telegram failed: {e}", flush=True)


print("Stream Processor Started...")

try:
    while True:
        msg = c.poll(1.0)
        if msg is None: continue
        if msg.error(): continue

        # Skip malformed records instead of letting one bad message kill the
        # whole consumer (e.g. a stray console-producer string in the topic).
        try:
            data = json.loads(msg.value().decode('utf-8'))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            print(f"WARN: skipping non-JSON message (offset {msg.offset()}): {e}", flush=True)
            continue

        device_id = data.get("device_id")
        prediction = data.get("prediction") # 0: Microwave, 1: Heater

        # Store every sample in InfluxDB (time-series of appliance state).
        # Also persist the explicit appliance mode (0 idle / 1 microwave /
        # 2 heater) when the edge device sends it, so the dashboard can show
        # microwave vs idle distinctly beyond the binary prediction.
        point = Point("appliance_state") \
            .tag("device_id", device_id) \
            .field("state", prediction) \
            .time(time.time_ns(), WritePrecision.NS)
        appliance = data.get("appliance")
        if appliance is not None:
            point = point.field("appliance", int(appliance))
        write_api.write(bucket=INFLUXDB_BUCKET, org=INFLUXDB_ORG, record=point)

        # Anomaly: Heater has been ON longer than ALERT_WINDOW_S.
        if prediction == 1:
            if device_id not in heater_start_time:
                heater_start_time[device_id] = time.time()
            elif time.time() - heater_start_time[device_id] > ALERT_WINDOW_S:
                alert = {
                    "device_id": device_id,
                    "event": "HEATER_LEFT_ON",
                    "duration_s": ALERT_WINDOW_S,
                    "ts": int(time.time()),
                }
                alerts.produce('iot_alerts', value=json.dumps(alert))
                alerts.flush()
                print(f"ALERT -> iot_alerts: {alert}")
                # Fan-out to the homeowner: device LED/buzzer + Telegram push.
                notify_customer(device_id, alert)
                # RESET after alert: restart the window so the next alert only
                # fires if the Heater stays ON another full ALERT_WINDOW_S.
                heater_start_time[device_id] = time.time()
        else:
            # Heater turned off ( Microwave ) -> clear the timer.
            heater_start_time.pop(device_id, None)

except KeyboardInterrupt:
    pass
finally:
    c.close()
    alerts.flush()
