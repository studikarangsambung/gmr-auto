"""Telegram Bot API sender with retry handling."""
from __future__ import annotations

import os
import time

import requests


def is_configured() -> bool:
    return bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"))


def send_messages(messages: list[str]) -> dict:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat_id):
        return {"ok": False, "error": "TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID belum diisi"}

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    sent = 0
    for m in messages:
        last_err = None
        for attempt in range(3):
            try:
                r = requests.post(
                    url,
                    json={
                        "chat_id": chat_id,
                        "text": m,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True,
                    },
                    timeout=20,
                )
                if r.status_code == 200 and r.json().get("ok"):
                    last_err = None
                    break
                if r.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                last_err = r.text[:300]
                break
            except Exception as exc:
                last_err = str(exc)[:200]
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))
        if last_err:
            return {"ok": False, "sent": sent, "error": last_err}
        sent += 1
        time.sleep(0.3)
    return {"ok": True, "sent": sent}
