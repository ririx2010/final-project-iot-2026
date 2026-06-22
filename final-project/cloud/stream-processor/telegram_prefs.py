"""Shared Telegram notification preferences (stream-processor + bot)."""
import json
import os
import threading

PREFS_PATH = os.getenv("TELEGRAM_PREFS_PATH", "/data/telegram_prefs.json")
_lock = threading.Lock()


def _default_prefs():
    return {"notif_enabled": True}


def load_prefs():
    with _lock:
        try:
            with open(PREFS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return _default_prefs()
            return {**_default_prefs(), **data}
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return _default_prefs()


def save_prefs(prefs):
    with _lock:
        os.makedirs(os.path.dirname(PREFS_PATH) or ".", exist_ok=True)
        with open(PREFS_PATH, "w", encoding="utf-8") as f:
            json.dump(prefs, f, indent=2)
            f.write("\n")


def is_notif_enabled():
    return bool(load_prefs().get("notif_enabled", True))


def set_notif_enabled(enabled):
    prefs = load_prefs()
    prefs["notif_enabled"] = bool(enabled)
    save_prefs(prefs)
    return prefs
