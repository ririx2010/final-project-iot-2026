# Edge Firmware — Catatan Demo

Panduan lengkap aktivasi demo (cloud + fleet + dashboard): **[`../PANDUAN_DEMO.md`](../PANDUAN_DEMO.md)**

## Build environment

| Env | Perangkat | Device ID | Perintah |
|-----|-----------|-----------|----------|
| `esp32dev_wokwi` | Wokwi | `H2A025002_Wokwi` | `pio run -e esp32dev_wokwi` |
| `esp32dev_hw` | ESP32 fisik | `H2A025002_Home` | `pio run -e esp32dev_hw -t upload` |
| `esp32dev_sensor` | ESP32 + pot/ACS712 | `H2A025002_Home` | `pio run -e esp32dev_sensor -t upload` |

Mode default (`wokwi` + `hw`): **DEMO_AUTOCYCLE** — tanpa sensor eksternal, tanpa `scenario.yml`.

## Konfigurasi WiFi / broker (`esp32dev_hw`)

Edit `[env:esp32dev_hw]` di `platformio.ini`:

```ini
-DMQTT_BROKER_HOST=\"10.0.7.112\"          ; IP LAN PC (bukan localhost)
-DWIFI_SSID='"smartgrid-wifi"'
-DWIFI_PASS='"12345678"'
```

SSID dengan spasi: petik tunggal luar, ganda dalam — lihat contoh di `platformio.ini`.

## Wokwi

```bash
pio run -e esp32dev_wokwi
# VS Code → Wokwi: Start Simulator
```

Token CLI: simpan di `edge/.env` (`WOKWI_CLI_TOKEN=...`).

## Telegram

Hanya `H2A025002_Home` dan `H2A025002_Wokwi` — lihat bagian D di `PANDUAN_DEMO.md`.
