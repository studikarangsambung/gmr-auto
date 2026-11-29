"""GMR Auto: live market dashboard + scheduled Telegram reports.

Run:  python app.py      then open http://127.0.0.1:8000
"""
from __future__ import annotations

import json
import os
import threading
import time
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request

load_dotenv()

from gmr.report import build_report, render_telegram  # noqa: E402
from gmr.telegram import is_configured, send_messages  # noqa: E402

TZ = ZoneInfo(os.getenv("TIMEZONE", "Asia/Jakarta"))
SEND_TIMES = [t.strip() for t in os.getenv("SEND_TIMES", "07:00,19:30").split(",") if t.strip()]
SEND_DAYS = os.getenv("SEND_DAYS", "mon-sun")
CACHE_TTL = int(os.getenv("CACHE_TTL", "60"))
ADMIN_KEY = os.getenv("ADMIN_KEY", "")

app = Flask(__name__)
_cache = {"ts": 0.0, "data": None}
_lock = threading.Lock()
_last_send = {"at": None, "result": None}


def get_report(force: bool = False) -> dict:
    with _lock:
        if force or not _cache["data"] or time.time() - _cache["ts"] > CACHE_TTL:
            _cache["data"] = build_report()
            _cache["ts"] = time.time()
        return _cache["data"]


def send_report_job() -> dict:
    result = send_messages(render_telegram(get_report(force=True)))
    _last_send["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _last_send["result"] = result
    print(f"[send] {_last_send['at']} -> {result}", flush=True)
    return result


scheduler = BackgroundScheduler(timezone=TZ)
for t in SEND_TIMES:
    hh, mm = t.split(":")
    scheduler.add_job(
        send_report_job,
        CronTrigger(hour=int(hh), minute=int(mm), day_of_week=SEND_DAYS, timezone=TZ),
        id=f"send_{t}",
        misfire_grace_time=600,
        coalesce=True,
    )


@app.get("/")
def index():
    return render_template("index.html", refresh=CACHE_TTL, api="/api/report", static=False)


@app.get("/api/report")
def api_report():
    return jsonify(get_report(force=request.args.get("force") == "1"))


@app.get("/api/preview")
def api_preview():
    return jsonify({"messages": render_telegram(get_report())})


@app.get("/api/status")
def api_status():
    jobs = [{"id": j.id, "next_run": j.next_run_time.isoformat() if j.next_run_time else None} for j in scheduler.get_jobs()]
    return jsonify(
        {
            "telegram_configured": is_configured(),
            "schedule": {"times": SEND_TIMES, "days": SEND_DAYS, "timezone": str(TZ)},
            "jobs": jobs,
            "last_send": _last_send,
        }
    )


@app.post("/api/send")
def api_send():
    if ADMIN_KEY and request.headers.get("X-Admin-Key") != ADMIN_KEY:
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    result = send_report_job()
    return jsonify(result), (200 if result.get("ok") else 502)


if __name__ == "__main__":
    scheduler.start()
    print(f"Schedule: {SEND_TIMES} ({SEND_DAYS}) {TZ} | Telegram configured: {is_configured()}", flush=True)
    app.run(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8000")), debug=False)
