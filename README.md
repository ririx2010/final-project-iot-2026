# Final Project IoT 2026 — Smart Grid Appliance Disaggregation

**RIYADI · NIM H2A025002 · MTE25113 Internet of Things · Universitas Jenderal Soedirman**

Track 3: *The Intelligent Edge-to-Cloud Continuum* — end-to-end AIoT dengan 1D-CNN TinyML di ESP32, pipeline MQTT→Kafka→InfluxDB, dan alert Telegram.

## Isi repositori

| Path | Isi |
|------|-----|
| [`final-project/`](final-project/) | Firmware ESP32, cloud Docker Compose, skrip fleet, panduan demo |
| [`final-project/training/`](final-project/training/) | Notebook Colab (`train_tinyml.ipynb`), `extract_weights.py`, model INT8 |
| [`docs/`](docs/) | Laporan IEEE (PDF) dan presentasi (PDF) |

## Quick start

```bash
cd final-project/cloud && docker compose up -d --build
cd ../scripts && bash start_fleet.sh
cd ../edge && pio run -e esp32dev_hw -t upload
# Dashboard: http://localhost:18000
```

Panduan lengkap: [`final-project/PANDUAN_DEMO.md`](final-project/PANDUAN_DEMO.md)

## Deliverables (Final Project)

- **A. Laporan arsitektur IEEE** → `docs/laporan/main.pdf`
- **B. Repositori kode** → folder `final-project/` (notebook, firmware C++, docker-compose)
- **Presentasi** → `docs/presentasi/presentation.pdf`

## Identitas

- Mahasiswa: RIYADI (H2A025002)
- Program: Magister Teknik Elektro, Unsoed
- Mata kuliah: MTE25113 Internet of Things, Pertemuan 12
