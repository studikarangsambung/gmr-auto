"""One-shot runner for GitHub Actions (or cron): build report, publish static site, optionally send Telegram.

    python run_once.py            # refresh docs/ only
    python run_once.py --send     # refresh docs/ AND send to Telegram
    python run_once.py --dry      # print the Telegram messages, send nothing
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from dotenv import load_dotenv
from jinja2 import Environment, FileSystemLoader

load_dotenv()

from gmr.report import build_report, render_telegram  # noqa: E402
from gmr.telegram import send_messages  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(ROOT, "docs")


def publish_static(report: dict) -> None:
    os.makedirs(DOCS, exist_ok=True)
    with open(os.path.join(DOCS, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False)
    env = Environment(loader=FileSystemLoader(os.path.join(ROOT, "templates")), autoescape=True)
    html = env.get_template("index.html").render(refresh=300, api="report.json", static=True)
    with open(os.path.join(DOCS, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)
    open(os.path.join(DOCS, ".nojekyll"), "w").close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", action="store_true", help="kirim ke Telegram")
    ap.add_argument("--dry", action="store_true", help="cetak pesan, tidak mengirim")
    a = ap.parse_args()

    report = build_report()
    publish_static(report)
    print(f"[ok] docs/ diperbarui | RORO {report['roro']['score']:+d} {report['roro']['regime']}")

    msgs = render_telegram(report)
    if a.dry:
        print("\n\n----- PESAN -----\n".join(msgs))
    if a.send:
        res = send_messages(msgs)
        print("[telegram]", res)
        return 0 if res.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
