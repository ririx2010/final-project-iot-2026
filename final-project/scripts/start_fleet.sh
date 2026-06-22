#!/usr/bin/env bash
# Jalankan 100 rumah virtual di background (MQTT plaintext :11883).
# Physical HOME + Wokwi tetap terpisah; Telegram hanya untuk keduanya.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/scripts"
pip install -q paho-mqtt 2>/dev/null || true
export MQTT_BROKER="${MQTT_BROKER:-localhost}"
export MQTT_PORT="${MQTT_PORT:-11883}"
export NUM_HOMES="${NUM_HOMES:-100}"
export HOME_PREFIX="${HOME_PREFIX:-H2A025002_Sim}"
LOG="${ROOT}/scripts/fleet_simulator.log"
PIDFILE="${ROOT}/scripts/fleet_simulator.pid"
if [[ -f "$PIDFILE" ]] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "Fleet simulator sudah jalan (PID $(cat "$PIDFILE")). Log: $LOG"
  exit 0
fi
nohup python3 mass_home_simulator.py >>"$LOG" 2>&1 &
echo $! >"$PIDFILE"
echo "Fleet simulator started: ${NUM_HOMES} homes (${HOME_PREFIX}_NNN) PID $(cat "$PIDFILE")"
echo "Log: $LOG"
echo "Stop: kill \$(cat $PIDFILE)"
