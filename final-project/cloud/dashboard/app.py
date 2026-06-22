"""
Dashboard API (FastAPI) for the Smart Grid AIoT NOC.

Two live data sources:
  - /events  : SSE stream of the latest appliance_state per device (from InfluxDB).
  - /alerts  : JSON of recent HEATER_LEFT_ON anomaly alerts (tailed from the
               Kafka `iot_alerts` topic by a background consumer).

Designed to back a utility-company Network Operations Center view: aggregate
demand, appliance disaggregation (NILM), and a live anomaly feed.
"""
import json
import os
import threading
import time
from collections import deque

from confluent_kafka import Consumer
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from influxdb_client import InfluxDBClient
import asyncio

app = FastAPI()

INFLUXDB_URL = os.getenv("INFLUXDB_URL", "http://localhost:8086")
INFLUXDB_TOKEN = os.getenv("INFLUXDB_TOKEN", "password123")
INFLUXDB_ORG = os.getenv("INFLUXDB_ORG", "unsoed")
INFLUXDB_BUCKET = os.getenv("INFLUXDB_BUCKET", "smartgrid")
KAFKA_BROKER = os.getenv("KAFKA_BROKER", "kafka:9092")
# Demo time compression (echoed to the UI). Real spec = 2 hours; compressed so
# a live demo can watch the alert fire (default 1 h == 10 s => 2 h == 20 s).
SPEC_WINDOW_S = int(os.getenv("SPEC_WINDOW_S", "7200"))
ALERT_WINDOW_S = int(os.getenv("ALERT_WINDOW_S", "20"))

client = InfluxDBClient(url=INFLUXDB_URL, token=INFLUXDB_TOKEN, org=INFLUXDB_ORG)
query_api = client.query_api()

app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

# ---------------------------------------------------------------------------
#  Recent anomaly alerts — a rolling window kept by a background Kafka consumer.
# ---------------------------------------------------------------------------
ALERT_BUFFER: deque = deque(maxlen=60)
ALERT_COUNT_TOTAL = {"n": 0}


def _alert_consumer():
    c = Consumer({
        "bootstrap.servers": KAFKA_BROKER,
        "group.id": "dashboard-alerts",
        "auto.offset.reset": "latest",
        "enable.auto.commit": True,
    })
    c.subscribe(["iot_alerts"])
    while True:
        msg = c.poll(1.0)
        if msg is None:
            continue
        if msg.error():
            continue
        try:
            alert = json.loads(msg.value().decode("utf-8"))
            alert.setdefault("received_at", time.time())
            ALERT_BUFFER.append(alert)
            ALERT_COUNT_TOTAL["n"] += 1
        except Exception as e:
            print(f"[dashboard] bad alert msg: {e}", flush=True)


@app.on_event("startup")
def _start_alert_consumer():
    t = threading.Thread(target=_alert_consumer, daemon=True)
    t.start()
    print("[dashboard] alert consumer started on iot_alerts", flush=True)


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/alerts")
async def alerts():
    """Most-recent-first anomaly alerts + running total since dashboard start."""
    recent = list(reversed(ALERT_BUFFER))
    return {"total": ALERT_COUNT_TOTAL["n"], "recent": recent}


@app.get("/config")
async def config():
    """Demo time-compression mapping, surfaced as a prominent UI badge."""
    ratio = SPEC_WINDOW_S / ALERT_WINDOW_S if ALERT_WINDOW_S else 0
    return {
        "spec_window_s": SPEC_WINDOW_S,      # real-world threshold (2 h)
        "alert_window_s": ALERT_WINDOW_S,    # simulated threshold (compressed)
        "ratio": round(ratio, 1),            # compression factor
        "spec_hours": SPEC_WINDOW_S / 3600,
        "secs_per_hour": round(ALERT_WINDOW_S / (SPEC_WINDOW_S / 3600), 2)
                         if SPEC_WINDOW_S else 0,
    }


@app.get("/events")
async def events(request: Request):
    """SSE: latest appliance state per device, every 2s."""
    async def event_generator():
        yield "data: []\n\n"
        while True:
            if await request.is_disconnected():
                break
            yield ": keep-alive\n\n"
            # Last value per (device, field) — merge in Python so we keep _time
            # from the state record (pivot would drop the timestamp).
            query = (
                f'from(bucket: "{INFLUXDB_BUCKET}") '
                f'|> range(start: -10m) '
                f'|> filter(fn: (r) => r._measurement == "appliance_state") '
                f'|> group(columns: ["device_id", "_field"]) '
                f'|> last()'
            )
            try:
                tables = query_api.query(query, org=INFLUXDB_ORG)
                by_dev = {}
                for table in tables:
                    for record in table.records:
                        v = record.values
                        dev = v.get("device_id")
                        field = v.get("_field")
                        if dev is None or field is None:
                            continue
                        d = by_dev.setdefault(dev, {})
                        try:
                            val = record.get_value()
                        except Exception:
                            continue
                        if field == "state":
                            d["state"] = int(val)
                            t = record.get_time()
                            d["time"] = t.strftime("%H:%M:%S") if t else ""
                        elif field == "appliance":
                            d["appliance"] = int(val)
                data = []
                for dev, d in by_dev.items():
                    if "state" in d:
                        d["device_id"] = dev
                        data.append(d)
                yield f"data: {json.dumps(data)}\n\n"
            except Exception as e:
                print(f"Error fetching from InfluxDB: {e}", flush=True)
                yield f"data: []\n\n"
            await asyncio.sleep(2)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive",
                 "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
