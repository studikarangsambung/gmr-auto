"""Telegram Bot API sender (https://core.telegram.org/bots/api#sendmessage)."""
from __future__ import annotations

import os

import requests


def is_configured() -> bool:
    return bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"))


def send_messages(messages: list[str]) -> dict:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat_id):
        return {"ok": False, "error": "TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID belum diisi di .env"}
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    sent = 0
    for m in messages:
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
        if r.status_code != 200 or not r.json().get("ok"):
            return {"ok": False, "sent": sent, "error": r.text[:300]}
        sent += 1
    return {"ok": True, "sent": sent}
