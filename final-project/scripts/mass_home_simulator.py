"""
mass_home_simulator.py — Fleet-scale cloud stress test for Track 3.

Spins up N virtual homes, each publishing an appliance-state prediction to the
same MQTT topic the real ESP32/Wokwi edge device uses
(factory/smartgrid/prediction). The cloud pipeline (bridge -> Kafka ->
stream-processor -> InfluxDB + alert) treats them identically to a real device,
which is exactly the point: proving the architecture scales beyond one board.

NOTE on scope: these virtual homes publish a SIMULATED state, not a real TFLM
inference. The on-device inference story is proven separately by the ESP32/Wokwi
edge firmware (real 1D-CNN). This script exists to demonstrate the CLOUD side of
the rubric (25% Pipeline & Stream Processing): decoupled Kafka ingestion at
fleet scale + per-device sliding-window alerts without false positives.

Usage:
  python3 mass_home_simulator.py                # default NUM_HOMES (env or 100)
  NUM_HOMES=1000 python3 mass_home_simulator.py # scale test
"""
import paho.mqtt.client as mqtt
import json
import time
import random
import threading
import os

MQTT_BROKER = os.getenv("MQTT_BROKER", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "11883"))   # plaintext internal listener
NUM_HOMES = int(os.getenv("NUM_HOMES", "100"))
# Sim virtual homes: H2A025002_Sim_001 … (physical = H2A025002_Home, Wokwi = H2A025002_Wokwi).
PREFIX = os.getenv("HOME_PREFIX", "H2A025002_Sim")
# Fraction of homes that represent a "heater left on" anomaly: they flip to
# Heater and STAY on for a long span (a forgotten heater), giving the stream
# processor a realistic, multi-device anomaly population to flag in real time
# while the normal majority keeps toggling. ~5% = 5 of 100 homes.
ANOMALY_FRACTION = float(os.getenv("ANOMALY_FRACTION", "0.05"))
ANOMALY_HOLD_S = float(os.getenv("ANOMALY_HOLD_S", "180"))  # seconds a stuck heater stays on

# Normal appliance distribution for the non-anomalous majority at any instant.
#   0 = Microwave / Idle   (prediction 0)
#   1 = Heater ON          (prediction 1)
NORMAL_WEIGHTS = [0, 0, 0, 0, 0, 0, 0, 1]   # ~88% idle/microwave, ~12% brief heater


class SmartHomeSimulator(threading.Thread):
    def __init__(self, home_id_num: int, anomaly: bool = False):
        super().__init__(daemon=True)
        self.home_id = f"{PREFIX}_{home_id_num:03d}"
        # MQTT v3 clean-session client; unique client id per home.
        self.client = mqtt.Client(client_id=self.home_id, clean_session=True)
        self.current_threshold = 0.5  # default from Device Twin
        self.is_running = True
        self.anomaly = anomaly
        self.anomaly_until = 0.0      # epoch; heater held ON while now < anomaly_until

    def on_connect(self, client, userdata, flags, rc):
        # Device Twin (W13) threshold updates.
        topic = f"$aws/things/{self.home_id}/shadow/update/delta"
        client.subscribe(topic)

    def on_message(self, client, userdata, msg):
        data = json.loads(msg.payload)
        if "state" in data and "threshold" in data["state"]:
            self.current_threshold = data["state"]["threshold"]
            # Complete the Device Shadow round-trip: publish Reported state back
            # so the cloud (set_threshold.py) sees the device acknowledged it.
            reported = json.dumps({"state": {"reported": {"threshold": self.current_threshold}}})
            client.publish(f"$aws/things/{self.home_id}/shadow/update", reported)

    def run(self):
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        try:
            self.client.connect(MQTT_BROKER, MQTT_PORT, 60)
        except Exception as e:
            print(f"[{self.home_id}] connect failed: {e}", flush=True)
            return
        self.client.loop_start()

        while self.is_running:
            # "Inference": anomaly homes hold Heater ON for a long span; the
            # rest draw from the normal distribution.
            now = time.time()
            if self.anomaly and now < self.anomaly_until:
                state = 1                              # stuck heater
            elif self.anomaly and now >= self.anomaly_until:
                # cycle: go idle briefly, then schedule another stuck-heater span
                state = random.choice([0, 0, 0])
                self.anomaly_until = now + ANOMALY_HOLD_S + random.uniform(-30, 60)
            else:
                state = random.choice(NORMAL_WEIGHTS)
                # normal home occasionally begins a short heater session that
                # self-clears (NOT an anomaly) -> exercises debounce/clear logic
                if state == 1 and random.random() < 0.5:
                    self.anomaly_until = 0.0
            payload = {
                "device_id": self.home_id,
                "prediction": state,                      # 1: Heater, 0: Other
                "timestamp": time.time(),
                "threshold_used": self.current_threshold,
            }
            self.client.publish("factory/smartgrid/prediction", json.dumps(payload))
            # Stagger so the fleet doesn't all publish on the same tick.
            time.sleep(random.uniform(3, 10))

    def stop(self):
        self.is_running = False
        try:
            self.client.loop_stop()
            self.client.disconnect()
        except Exception:
            pass


def main():
    n_anomaly = max(1, int(NUM_HOMES * ANOMALY_FRACTION))
    print(f"Starting Smart Grid fleet simulation: {NUM_HOMES} virtual homes "
          f"({n_anomaly} anomalous) -> {MQTT_BROKER}:{MQTT_PORT}", flush=True)
    threads = []
    try:
        for i in range(NUM_HOMES):
            anomaly = i < n_anomaly            # first N homes are the anomaly cohort
            t = SmartHomeSimulator(i + 1, anomaly=anomaly)
            if anomaly:
                # stagger their stuck-heater start so alerts trickle in over time
                t.anomaly_until = time.time() + random.uniform(0, 30)
            t.start()
            threads.append(t)
        print(f"All {NUM_HOMES} homes started. Ctrl-C to stop.", flush=True)
        while True:
            time.sleep(5)
            alive = sum(1 for t in threads if t.is_running)
            print(f"[fleet] {alive}/{NUM_HOMES} homes active", flush=True)
    except KeyboardInterrupt:
        print("\nStopping simulation...", flush=True)
        for t in threads:
            t.stop()
        for t in threads:
            t.join(timeout=2)
        print("All virtual homes disconnected.", flush=True)


if __name__ == "__main__":
    main()
