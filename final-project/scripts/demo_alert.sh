#!/bin/bash
# ============================================================================
#  demo_alert.sh — Stabilkan demo alert HEATER_LEFT_ON agar pasti muncul live.
#  RIYADI — H2A025002 — Final Project IoT
# ----------------------------------------------------------------------------
#  Masalah: ALERT_WINDOW_S default=120s. Pada live demo, 2 menit terlalu lama
#  dan rentan "diam" bila ESP32 sesekali mengirim Microwave (prediction=0),
#  yang mereset timer per-perangkat.
#
#  Solusi: turunkan ambang ke 20s untuk demo (recreate stream-processor dgn env),
#  lalu tail log sampai alert HEATER_LEFT_ON muncul. Recreate SANGAT surgical
#  (hanya 1 service) — JANGAN pakai `docker compose down` (akan matikan
#  WordPress stack di compose project `unsoed-wp`).
#
#  Pakai: ./demo_alert.sh           # turunkan ambang & tunggu alert
#         ./demo_alert.sh restore   # kembalikan ke 120s
# ============================================================================
set -euo pipefail

DEMO_WINDOW="${DEMO_WINDOW_S:-20}"
CONTAINER="cloud-stream-processor-1"
COMPOSE_DIR="$(cd "$(dirname "$0")/../cloud" && pwd)"

restart_sp() {
  local window="$1"
  echo ">> Restart stream-processor dengan ALERT_WINDOW_S=${window}s ..."
  cd "$COMPOSE_DIR"
  ALERT_WINDOW_S="$window" docker compose -p cloud up -d --no-deps \
    --force-recreate \
    stream-processor
  echo ">> Selesai. Tunggu ~30s lalu cek:"
  echo "   docker logs $CONTAINER -f --since 30s | grep ALERT"
}

case "${1:-demo}" in
  demo)
    restart_sp "$DEMO_WINDOW"
    echo
    echo ">> Menunggu alert HEATER_LEFT_ON (timeout 90s) ..."
    timeout 90 docker logs "$CONTAINER" -f --since 0s 2>&1 \
      | grep --line-buffered -m1 "ALERT" && echo ">> [OK] Alert terpicu!" \
      || echo ">> [TIMEOUT] Tidak ada alert 90s. Pastikan ESP32 publish Heater(prediction=1)."
    ;;
  restore)
    restart_sp 120
    ;;
  *)
    echo "Pakai: $0 [demo|restore]"; exit 1
    ;;
esac
