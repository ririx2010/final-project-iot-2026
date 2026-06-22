#!/usr/bin/env python3
"""Telegram bot: toggle notifications + status via commands & keyboard menu."""
import os
import time
import urllib.error

from telegram_notify import (
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    answer_callback,
    format_status_message,
    main_keyboard,
    register_bot_commands,
    reply_keyboard,
    send_message,
    telegram_api,
)
from telegram_prefs import is_notif_enabled, set_notif_enabled

POLL_TIMEOUT = int(os.getenv("TELEGRAM_POLL_TIMEOUT", "30"))
ALLOWED_CHAT = str(TELEGRAM_CHAT_ID).strip() if TELEGRAM_CHAT_ID else ""

MENU_HELP = (
    "🏠 Smart Grid Bot\n\n"
    "Gunakan tombol menu di bawah chat atau perintah:\n"
    "/notif on — hidupkan alert Telegram\n"
    "/notif off — matikan alert Telegram\n"
    "/status — ringkasan daya & biaya\n\n"
    "Alert heater tetap ke ESP32 (LED/buzzer) via MQTT."
)


def allowed(chat_id):
    if not ALLOWED_CHAT:
        return False
    return str(chat_id) == ALLOWED_CHAT


def send_menu(chat_id, text):
    send_message(chat_id, text, reply_keyboard())


def set_notif(chat_id, enabled):
    set_notif_enabled(enabled)
    if enabled:
        send_menu(chat_id, "✅ Notifikasi Telegram dihidupkan.")
    else:
        send_menu(
            chat_id,
            "🔕 Notifikasi Telegram dimatikan.\n(Alert MQTT ke perangkat edge tetap aktif.)",
        )


def handle_text(chat_id, text):
    t = text.strip()
    if t in ("🔔 Notif ON", "Notif ON", "notif on"):
        set_notif(chat_id, True)
        return
    if t in ("🔕 Notif OFF", "Notif OFF", "notif off"):
        set_notif(chat_id, False)
        return
    if t in ("📊 Status", "Status"):
        send_message(chat_id, format_status_message(is_notif_enabled()), main_keyboard())
        return
    if t in ("ℹ️ Bantuan", "Bantuan"):
        send_menu(chat_id, MENU_HELP)
        return


def handle_command(chat_id, text):
    parts = text.strip().split()
    cmd = parts[0].lower().split("@")[0]

    if cmd in ("/start", "/help"):
        send_menu(chat_id, MENU_HELP)
        return

    if cmd == "/status":
        send_message(chat_id, format_status_message(is_notif_enabled()), main_keyboard())
        return

    if cmd == "/notif" and len(parts) >= 2:
        arg = parts[1].lower()
        if arg in ("on", "1", "true", "ya"):
            set_notif(chat_id, True)
            return
        if arg in ("off", "0", "false", "tidak"):
            set_notif(chat_id, False)
            return

    send_menu(chat_id, "Perintah tidak dikenal. Gunakan tombol menu atau /help.")


def handle_callback(query):
    chat_id = query["message"]["chat"]["id"]
    if not allowed(chat_id):
        answer_callback(query["id"], "Unauthorized")
        return

    data = query.get("data", "")
    if data == "notif_on":
        set_notif_enabled(True)
        answer_callback(query["id"], "Notif ON")
        send_menu(chat_id, "✅ Notifikasi Telegram dihidupkan.")
    elif data == "notif_off":
        set_notif_enabled(False)
        answer_callback(query["id"], "Notif OFF")
        send_menu(
            chat_id,
            "🔕 Notifikasi Telegram dimatikan.\n(Alert MQTT ke edge tetap aktif.)",
        )
    elif data == "status":
        answer_callback(query["id"])
        send_message(chat_id, format_status_message(is_notif_enabled()), main_keyboard())
    else:
        answer_callback(query["id"], "?")


def process_update(update):
    if "callback_query" in update:
        q = update["callback_query"]
        if allowed(q["message"]["chat"]["id"]):
            handle_callback(q)
        else:
            answer_callback(q["id"], "Unauthorized")
        return

    msg = update.get("message") or update.get("edited_message")
    if not msg or "text" not in msg:
        return
    chat_id = msg["chat"]["id"]
    if not allowed(chat_id):
        return
    text = msg["text"]
    if text.startswith("/"):
        handle_command(chat_id, text)
    else:
        handle_text(chat_id, text)


def poll_loop():
    offset = 0
    print("Telegram bot polling started.", flush=True)
    while True:
        try:
            resp = telegram_api(
                "getUpdates",
                {"offset": offset, "timeout": POLL_TIMEOUT},
                timeout=POLL_TIMEOUT + 15,
            )
            for upd in resp.get("result", []):
                offset = upd["update_id"] + 1
                try:
                    process_update(upd)
                except Exception as e:
                    print(f"  [telegram-bot] update error: {e}", flush=True)
        except urllib.error.URLError as e:
            print(f"  [telegram-bot] network error: {e}", flush=True)
            time.sleep(3)
        except Exception as e:
            print(f"  [telegram-bot] poll error: {e}", flush=True)
            time.sleep(3)


def main():
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram bot disabled (set TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID).", flush=True)
        while True:
            time.sleep(3600)
        return
    try:
        register_bot_commands()
        send_menu(
            TELEGRAM_CHAT_ID,
            "🤖 Smart Grid Bot aktif.\nKetik /start atau gunakan tombol menu di bawah.",
        )
        print("Telegram bot menu registered.", flush=True)
    except Exception as e:
        print(f"  [telegram-bot] startup failed: {e}", flush=True)
    poll_loop()


if __name__ == "__main__":
    main()
