"""Telegram API helpers + alert message formatting (power & cost in Rp)."""
import json
import os
import urllib.error
import urllib.request

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# Power model — mirrors dashboard (W).
W_HEATER = int(os.getenv("W_HEATER", "1500"))
W_MICROWAVE = int(os.getenv("W_MICROWAVE", "1100"))
W_IDLE = int(os.getenv("W_IDLE", "50"))
TARIFF_RPKWH = float(os.getenv("TARIFF_RPKWH", "1444"))
SPEC_WINDOW_S = int(os.getenv("SPEC_WINDOW_S", "7200"))
ALERT_WINDOW_S = int(os.getenv("ALERT_WINDOW_S", "20"))


def fmt_id(n):
    """Indonesian-style thousands separator."""
    return f"{n:,.0f}".replace(",", ".")


def device_label(device_id):
    if device_id.endswith("_Home"):
        return "HOME"
    if device_id.endswith("_Wokwi"):
        return "WOKWI"
    return device_id


def spec_hours():
    return SPEC_WINDOW_S / 3600.0


def energy_cost(watts, duration_s=None):
    """Return (energy_kwh, cost_rp) for given watts over duration (default: spec window)."""
    dur = duration_s if duration_s is not None else SPEC_WINDOW_S
    hours = dur / 3600.0
    kwh = (watts / 1000.0) * hours
    cost = kwh * TARIFF_RPKWH
    return kwh, cost


def format_heater_alert(device_id):
    label = device_label(device_id)
    hours = spec_hours()
    kwh, cost = energy_cost(W_HEATER)
    hours_txt = f"{hours:.1f}".replace(".", ",") if hours != int(hours) else str(int(hours))
    return (
        f"⚠️ Smart Grid Alert — {label}\n\n"
        f"🔥 Water Heater masih ON (> {hours_txt} jam)\n"
        f"⚡ Daya: {fmt_id(W_HEATER)} W ({W_HEATER / 1000:.1f} kW)\n"
        f"📊 Estimasi energi: ~{kwh:.1f} kWh\n"
        f"💰 Estimasi biaya: ~Rp {fmt_id(cost)}\n"
        f"   (tarif R1 @ Rp {fmt_id(TARIFF_RPKWH)}/kWh)\n\n"
        f"⏱ Demo: alert setelah {ALERT_WINDOW_S}s (≈ {hours_txt} jam nyata).\n"
        f"Silakan periksa peralatan Anda."
    )


def format_status_message(notif_enabled):
    kwh_h, cost_h = energy_cost(W_HEATER)
    kwh_m, cost_m = energy_cost(W_MICROWAVE)
    state = "🔔 AKTIF" if notif_enabled else "🔕 NONAKTIF"
    return (
        f"📊 Smart Grid — Status Notifikasi\n\n"
        f"Notifikasi alert: {state}\n\n"
        f"Model daya (per jam penuh):\n"
        f"• Heater: {fmt_id(W_HEATER)} W → ~{kwh_h:.1f} kWh (~Rp {fmt_id(cost_h)})\n"
        f"• Microwave: {fmt_id(W_MICROWAVE)} W → ~{kwh_m:.1f} kWh (~Rp {fmt_id(cost_m)})\n"
        f"• Idle: {fmt_id(W_IDLE)} W\n\n"
        f"Tarif: Rp {fmt_id(TARIFF_RPKWH)}/kWh (R1)\n"
        f"Gunakan /notif on|off atau tombol di bawah."
    )


def main_keyboard():
    """Inline buttons attached to a message."""
    return {
        "inline_keyboard": [
            [
                {"text": "🔔 Notif ON", "callback_data": "notif_on"},
                {"text": "🔕 Notif OFF", "callback_data": "notif_off"},
            ],
            [{"text": "📊 Status", "callback_data": "status"}],
        ]
    }


def reply_keyboard():
    """Persistent menu bar at the bottom of the chat."""
    return {
        "keyboard": [
            [{"text": "🔔 Notif ON"}, {"text": "🔕 Notif OFF"}],
            [{"text": "📊 Status"}, {"text": "ℹ️ Bantuan"}],
        ],
        "resize_keyboard": True,
        "is_persistent": True,
    }


def telegram_api(method, payload, timeout=30):
    if not TELEGRAM_BOT_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN not set")
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/{method}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def register_bot_commands():
    return telegram_api(
        "setMyCommands",
        {
            "commands": [
                {"command": "start", "description": "Menu utama"},
                {"command": "status", "description": "Daya & estimasi biaya"},
                {"command": "notif", "description": "on/off notifikasi"},
                {"command": "help", "description": "Bantuan"},
            ]
        },
    )


def send_message(chat_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "text": text}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return telegram_api("sendMessage", payload, timeout=15)


def answer_callback(callback_query_id, text=None):
    payload = {"callback_query_id": callback_query_id}
    if text:
        payload["text"] = text
        payload["show_alert"] = False
    return telegram_api("answerCallbackQuery", payload)
