"""
set_threshold.py — Cloud Backend for the AWS IoT Device Shadow (Week 13 lab).

This is the "Cloud Backend" half of the Week 13 State-Synchronization task.
It pushes a *Desired* confidence threshold to a device; the edge device
(firmware or mass_home_simulator.py) subscribes to the delta topic, applies the
new threshold, and publishes the *Reported* state back. We subscribe to the
update topic to print that round-trip confirmation.

Note: a plain Mosquitto broker does not run the AWS IoT Device Shadow *service*
(that service synthesises the delta/documents topics). On a plain broker we
emulate the delta channel by publishing the desired state directly to the
.../update/delta topic the edge already subscribes to, and listen on .../update
for the edge's reported reply. On real AWS IoT the same payload to .../update
would be turned into a delta by the service automatically.

Usage:
  python3 set_threshold.py 0.8                 # set device H2A025002_Home
  python3 set_threshold.py 0.65 H2A025002_Home_002
  DEVICE=H2A025002_Home python3 set_threshold.py 0.8

Connects to the plaintext internal listener (host 11883) so no client cert is
needed — same broker the edge publishes to on :8883.
"""
import json
import os
import sys
import time

import paho.mqtt.client as mqtt

MQTT_BROKER = os.getenv("MQTT_BROKER", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "11883"))
DEVICE_ID = os.getenv("DEVICE", "H2A025002_Home")


def main():
    if len(sys.argv) < 2:
        print("Usage: set_threshold.py <threshold> [device_id]")
        sys.exit(1)
    try:
        threshold = float(sys.argv[1])
    except ValueError:
        print("threshold must be a float in [0,1]"); sys.exit(1)
    device_id = sys.argv[2] if len(sys.argv) > 2 else DEVICE_ID

    delta = f"$aws/things/{device_id}/shadow/update/delta"  # edge subscribes here
    upd = f"$aws/things/{device_id}/shadow/update"          # edge reports here
    # Payload shape the firmware/simulator callback expects: state.threshold.
    desired = json.dumps({"state": {"threshold": threshold}})

    seen_reported = {"ok": False}

    def on_connect(client, _ud, _flags, rc):
        client.subscribe(upd)
        print(f"[cloud] subscribed to {upd}", flush=True)

    def on_message(_c, _ud, msg):
        try:
            doc = json.loads(msg.payload)
        except Exception:
            return
        rep = doc.get("state", {}).get("reported", {})
        if "threshold" in rep:
            print(f"[cloud] REPORTED <- threshold={rep['threshold']}", flush=True)
            seen_reported["ok"] = True

    cli = mqtt.Client(client_id=f"shadow-backend-{os.getpid()}")
    cli.on_connect = on_connect
    cli.on_message = on_message
    cli.connect(MQTT_BROKER, MQTT_PORT, 60)
    cli.loop_start()
    time.sleep(0.3)  # let the subscribe land

    print(f"[cloud] DESIRED -> threshold={threshold} for {device_id}", flush=True)
    cli.publish(delta, desired)
    for _ in range(20):
        if seen_reported["ok"]:
            break
        time.sleep(0.5)
    cli.loop_stop()
    cli.disconnect()

    if seen_reported["ok"]:
        print("[cloud] shadow round-trip complete (Desired -> Delta -> Reported).",
              flush=True)
    else:
        print("[cloud] no Reported state seen in 10s (is the edge device online?).",
              flush=True)


if __name__ == "__main__":
    main()

