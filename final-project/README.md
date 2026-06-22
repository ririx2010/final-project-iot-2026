# Final Project IoT — Smart Grid Appliance Disaggregation
**RIYADI — NIM H2A025002 — MTE25113 (Pertemuan 12) — Track 3**

Repositori kode untuk laporan final project "The Intelligent Edge-to-Cloud Continuum".

## Struktur
```
final-project/
├── training/                  # (A) Pelatihan model — Colab + ekstraksi bobot
│   ├── train_tinyml.ipynb        # Notebook: training 1D-CNN + INT8 quantization
│   ├── extract_weights.py        # Ekstrak bobot → model_tflite.h
│   └── results/                  # model_quantized.tflite, akurasi, signature plot
├── edge/                      # (B) Firmware ESP32 (PlatformIO + Wokwi)
│   ├── src/main.cpp              # 3-task FreeRTOS, TFLM inferensi, mTLS MQTT
│   ├── src/model_tflite.h        # Model INT8 sebagai C-array (flash)
│   ├── src/certs.h               # Sertifikat uji mTLS (TEST-ONLY, lihat catatan)
│   ├── platformio.ini            # Konfigurasi build (MicroTFLite, PubSubClient)
│   ├── scenario.yml              # Skenario Wokwi (pot=ACS712, IDLE→HEATER→MICROWAVE)
│   └── tools/gen_scenario.py     # Generator skenario reproducible
├── cloud/                     # (C) Pipeline cloud (Docker Compose)
│   ├── docker-compose.yml        # 7 service: mosquitto/bridge/kafka/zk/SP/influx/dash
│   ├── gen_certs.sh              # Bangkitkan CA + sertifikat broker (TEST-ONLY)
│   ├── gen_firmware_certs.sh     # Bangkitkan sertifikat device → certs.h
│   ├── mosquitto/conf/           # require_certificate=true, use_identity_as_username
│   ├── bridge/                   # MQTT→Kafka bridge (Python)
│   ├── stream-processor/         # Sliding-window anomaly detection → InfluxDB + alert
│   └── dashboard/                # Web UI Flask :18000 baca InfluxDB
├── scripts/mass_home_simulator.py  # 100-rumah fleet simulator
├── scripts/start_fleet.sh          # Jalankan fleet di background
├── run_project.sh                  # Orchestrator demo otomatis
└── PANDUAN_DEMO.md                 # ★ Runbook lengkap aktivasi demo
```

## Cara menjalankan demo

**Panduan lengkap:** [`PANDUAN_DEMO.md`](PANDUAN_DEMO.md) — setup cloud, ESP32 fisik, Wokwi, fleet 100 rumah, dashboard, troubleshooting.

**Cepat:**

```bash
cd final-project/cloud && docker compose up -d --build
cd ../scripts && bash start_fleet.sh
cd ../edge && pio run -e esp32dev_hw -t upload && pio device monitor
# Dashboard: http://localhost:18000
```

Detail edge (build flag, WiFi): [`edge/DEMO.md`](edge/DEMO.md).

## Catatan keamanan (rubric: "no raw keys in plaintext")
ESP32 (tanpa Secure Element) **harus** menyimpan kunci privat di flash. File `src/certs.h`
memuat sertifikat CA + device + private key uji. Hal-hal penting:

- **TEST-ONLY**: header secara eksplisit menandai PKI ini self-signed, dipercaya hanya
  oleh broker demo ini. Bukan kunci produksi.
- **Auto-generated** oleh `cloud/gen_firmware_certs.sh` — bukan ditulis manual.
- **Tidak ada password/shared-secret** yang melintasi jalur; otentikasi murni via
  sertifikat X.509 (`require_certificate=true`, `use_identity_as_username=true`).
- **Mitigasi produksi** (di luar lingkup prototipe): aktifkan **Secure Boot V2** +
  **Flash Encryption** agar firmware & kunci tidak dapat dibaca via JTAG.

## Yang TIDAK disertakan di repositori ini
- `.pio/build/` (artifact build)
- `cloud/mosquitto/certs/*.key` (kunci privat broker — regenerate via `gen_certs.sh`)
- `__pycache__/`

---
Disusun untuk MTE25113 Internet of Things, Magister Teknik Elektro, Unsoed.
