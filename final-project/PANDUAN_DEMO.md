# Panduan Menjalankan Demo — Track 3 Smart Grid AIoT

**RIYADI — H2A025002 — MTE25113 Pertemuan 12**

Dokumen ini adalah **runbook** untuk mengaktifkan demo end-to-end kapan saja: edge (ESP32/Wokwi) → mTLS MQTT → Kafka → stream processor → InfluxDB → dashboard NOC.

---

## Ringkasan arsitektur demo

```
[ESP32 HOME]  ─┐
[Wokwi]       ─┼─ mTLS :18883 ─► Mosquitto ─► Bridge ─► Kafka ─► Stream Processor ─► InfluxDB
[100 Sim]     ─┘   (plaintext :11883, fleet only)                              │
                                                                                ▼
                                                                    Dashboard :18000 (SSE live)
                                                                    Telegram (HOME+WOKWI saja)
```

| Komponen | Label dashboard | Device ID MQTT |
|----------|-----------------|----------------|
| ESP32 fisik | **HOME** | `H2A025002_Home` |
| Wokwi | **WOKWI** | `H2A025002_Wokwi` |
| Rumah virtual (fleet) | **001**–**100** | `H2A025002_Sim_001` … |

Mode edge saat ini: **DEMO_AUTOCYCLE** — signature arus sintetis (tanpa potensiometer / tanpa `scenario.yml`).

---

## Prasyarat

- Docker + Docker Compose
- PlatformIO (`pio`) untuk build/flash ESP32
- Python 3 + `paho-mqtt` (untuk fleet simulator)
- ESP32 dan PC host Docker **satu jaringan WiFi/LAN** (penting!)
- Port terbuka di host: `18883` (mTLS MQTT), `11883` (internal), `18000` (dashboard)

Cek IP PC (untuk `MQTT_BROKER_HOST` di firmware):

```bash
ip route get 1.1.1.1 | awk '{print $7; exit}'
```

---

## A. Setup pertama kali (sekali saja)

Dari folder `final-project/`:

```bash
cd cloud

# 1. Bangkitkan PKI demo mTLS
./gen_certs.sh
./gen_firmware_certs.sh    # menulis edge/src/certs.h

# 2. (Opsional) Telegram — set sebelum compose up
export TELEGRAM_BOT_TOKEN="..."   # dari @BotFather
export TELEGRAM_CHAT_ID="..."     # chat id Anda

# 3. Naikkan seluruh stack cloud
docker compose up -d --build

# 4. Tunggu InfluxDB siap
until curl -s http://localhost:18086/health > /dev/null; do sleep 2; done
echo "Cloud stack ready."
```

**Verifikasi cepat:**

```bash
docker ps --format 'table {{.Names}}\t{{.Status}}' | grep -E 'mosquitto|kafka|dashboard|stream'
curl -s http://localhost:18000/config | python3 -m json.tool
```

---

## B. Demo cepat (orchestrator)

Jalankan cloud + fleet 100 rumah + buka dashboard:

```bash
cd final-project
./run_project.sh
```

Script ini:
1. `docker compose up -d --build`
2. Menunggu InfluxDB
3. Membuka http://localhost:18000
4. Menjalankan fleet simulator di background

**Ctrl+C** menghentikan Docker dan fleet simulator.

---

## C. Langkah manual (disarankan untuk presentasi)

### C.1 Cloud stack

```bash
cd final-project/cloud
docker compose up -d --build
```

### C.2 Fleet 100 rumah virtual (skala armada)

```bash
cd final-project/scripts
bash start_fleet.sh
# Log: scripts/fleet_simulator.log
# Stop: kill $(cat scripts/fleet_simulator.pid)
```

### C.3 Demo ESP32 fisik (HOME)

1. Edit `edge/platformio.ini` → `[env:esp32dev_hw]`:
   - `WIFI_SSID` / `WIFI_PASS` — WiFi yang sama dengan PC Docker
   - `MQTT_BROKER_HOST` — IP LAN PC (bukan `localhost`)

   SSID dengan spasi:

   ```ini
   -DWIFI_SSID='"nama wifi anda"'
   -DWIFI_PASS='"password"'
   ```

2. Build + flash + monitor:

   ```bash
   cd final-project/edge
   pio run -e esp32dev_hw -t upload
   pio device monitor -b 115200
   ```

3. **Cek Serial Monitor** (urutan penting):

   ```
   [BOOT] Demo: ESP32 HW
   [BOOT] device=H2A025002_Home  broker=10.0.x.x:18883
   ON-DEVICE TINYML SELF-TEST ... 10/10
   [WiFi] connecting... ok, IP=...
   [MQTT] connected
   [EVENT] turn-on -> HEATER (P(Heater)=...)
   [DEMO] segment -> ...
   ```

4. Setelah Heater ON ~20 detik (kompresi demo = 2 jam nyata):

   ```bash
   docker logs cloud-stream-processor-1 -f
   # Harus muncul: ALERT -> iot_alerts: ... H2A025002_Home
   ```

   LED GPIO26 + buzzer GPIO27 berkedip ~5 detik saat alert cloud masuk.

### C.4 Demo Wokwi (WOKWI)

```bash
cd final-project/edge
pio run -e esp32dev_wokwi
```

VS Code → **Wokwi: Start Simulator** (tanpa `scenario.yml`).

Atau via CLI (butuh token di `edge/.env`):

```bash
cd edge
set -a; . ./.env; set +a
wokwi-cli . --timeout 120000
```

**Cek Serial:** `[BOOT] Demo: WOKWI`, `[MQTT] connected`, `[EVENT] turn-on`.

> Wokwi lokal (VS Code) bisa reach IP LAN PC. Wokwi web (browser) **tidak** — perlu ngrok atau pakai ESP32 fisik.

### C.5 Dashboard NOC

Buka: **http://localhost:18000**

| KPI / panel | Yang diharapkan |
|-------------|-----------------|
| Meter terpantau | ~102 (HOME + WOKWI + 100 sim) |
| Peta armada | kotak **HOME**, **WOKWI**, lalu **001**–**100** |
| Kurva beban | naik saat heater aktif (auto-scale) |
| Feed anomali | label HOME / WOKWI / 001, bukan `?` |
| LIVE (hijau) | SSE `/events` terhubung |

> Dashboard publik (`smart-grid.jupitersky.space`) hanya live jika ESP32 publish ke **broker yang sama** dengan deployment server itu. Untuk demo lokal, pakai **localhost:18000**.

---

## D. Telegram (opsional)

Hanya **HOME** dan **WOKWI** yang menerima notifikasi Telegram + MQTT alert ke perangkat. Fleet sim **tidak**.

```bash
export TELEGRAM_BOT_TOKEN="..."
export TELEGRAM_CHAT_ID="..."
cd cloud && docker compose up -d --build stream-processor
```

Kirim `/start` ke bot setelah container jalan.

---

## E. Urutan demo presentasi (10 menit)

1. **Slide** — arsitektur edge-to-cloud, model biner + event-detector IDLE
2. **Dashboard** — buka `:18000`, tunjukkan ~102 meter
3. **ESP32 Serial** — self-test 10/10, `[EVENT] turn-on`
4. **Tunggu ~20 detik** — alert `HEATER_LEFT_ON` di log stream processor
5. **Dashboard** — feed anomali HOME menyala, kurva beban naik
6. **ESP32** — LED + buzzer alarm pelanggan
7. **(Opsional)** Telegram alert HOME/WOKWI

---

## F. Troubleshooting

### `Host is unreachable` / `[MQTT] FAIL state=-2`

ESP32 dan PC Docker **beda subnet** (mis. hotspot Windows vs LAN kabel).

- Sambungkan ESP32 ke **WiFi yang sama** dengan PC Docker
- Uji dari HP di WiFi itu: `ping <IP_PC>`
- Pastikan `MQTT_BROKER_HOST` = IP PC yang bisa di-ping

### Data tidak muncul di dashboard cloud (jupitersky)

ESP32 publish ke broker **lokal**; dashboard cloud baca **InfluxDB terpisah**. Pakai `localhost:18000` atau arahkan ESP32 ke broker di server cloud.

### Label `?` di peta

Pastikan device ID tepat: `H2A025002_Home`, `H2A025002_Wokwi`, `H2A025002_Sim_NNN`. Rebuild dashboard jika perlu.

### Kurva beban datar

Normal jika sumbu Y terlalu besar; rebuild dashboard (`docker compose up -d --build dashboard`) — sudah auto-scale.

### Kafka / stream processor error

```bash
cd cloud && docker compose restart kafka zookeeper stream-processor mqtt-kafka-bridge
sleep 15 && docker logs cloud-stream-processor-1 --tail 20
```

### Regenerasi sertifikat (ganti IP broker)

```bash
cd cloud
# edit mosquitto/certs/server_ext.cnf — tambah IP di [alt_names]
./gen_certs.sh && ./gen_firmware_certs.sh
cd ../edge && pio run -e esp32dev_hw -t upload
docker compose restart mosquitto
```

---

## G. Menghentikan demo

```bash
# Fleet simulator
kill $(cat final-project/scripts/fleet_simulator.pid) 2>/dev/null
rm -f final-project/scripts/fleet_simulator.pid

# Cloud stack
cd final-project/cloud
docker compose down
```

---

## H. Referensi perintah singkat

```bash
# === SETUP AWAL ===
cd final-project/cloud && ./gen_certs.sh && ./gen_firmware_certs.sh && docker compose up -d --build

# === DEMO PENUH ===
cd final-project && ./run_project.sh

# === ESP32 FISIK ===
cd final-project/edge && pio run -e esp32dev_hw -t upload && pio device monitor

# === WOKWI ===
cd final-project/edge && pio run -e esp32dev_wokwi   # lalu Start Simulator

# === FLEET 100 RUMAH ===
cd final-project/scripts && bash start_fleet.sh

# === MONITOR ===
docker logs cloud-stream-processor-1 -f
docker logs cloud-mqtt-kafka-bridge-1 --tail 20
open http://localhost:18000

# === STOP ===
kill $(cat final-project/scripts/fleet_simulator.pid) 2>/dev/null; cd final-project/cloud && docker compose down
```

---

## File terkait

| File | Isi |
|------|-----|
| `edge/platformio.ini` | Env build Wokwi vs ESP32 fisik |
| `edge/DEMO.md` | Catatan singkat edge + Telegram |
| `run_project.sh` | Orchestrator demo otomatis |
| `scripts/start_fleet.sh` | Fleet 100 rumah background |
| `cloud/docker-compose.yml` | Stack cloud |
| `cloud/gen_certs.sh` | PKI mTLS demo |

---

*Terakhir diperbarui: sesuai konfigurasi DEMO_AUTOCYCLE, label HOME/WOKWI/Sim, Telegram hanya edge devices.*
