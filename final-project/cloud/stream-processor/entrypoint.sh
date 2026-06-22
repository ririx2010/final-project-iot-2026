#!/bin/sh
set -e
# Run Telegram command bot in background (no-op if token unset).
python -u telegram_bot.py &
exec python -u stream_processor.py
