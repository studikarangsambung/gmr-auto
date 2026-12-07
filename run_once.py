"""One-shot runner for GitHub Actions and local execution.

Usage:
    python run_once.py          # build report & publish docs/ (web dashboard + JSON + MD)
    python run_once.py --dry    # build & print rendered Telegram messages without sending
    python run_once.py --send   # build, publish docs/, and send to Telegram
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from dotenv import load_dotenv
from jinja2 import Environment, FileSystemLoader

load_dotenv()

from gmr.report import build_report, render_markdown, render_telegram  # noqa: E402
from gmr.telegram import send_messages  # noqa: E402
from gmr.validation import update_validation_log  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(ROOT, "docs")


def publish_static(report: dict) -> None:
    os.makedirs(DOCS, exist_ok=True)
    val = report.setdefault("validation", {})
    val["live_log"] = update_validation_log(os.path.join(DOCS, "validation_log.json"), report)
    with open(os.path.join(DOCS, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False)

    news_payload = {
        "generated_at": report["generated_at"],
        "generated_wib": report["generated_wib"],
        "events": report.get("events", []),
        "news": report.get("news", []),
        "sources_meta": report.get("sources_meta", []),
    }
    with open(os.path.join(DOCS, "news.json"), "w", encoding="utf-8") as f:
        json.dump(news_payload, f, ensure_ascii=False)

    with open(os.path.join(DOCS, "GMR_latest.md"), "w", encoding="utf-8") as f:
        f.write(render_markdown(report))

    env = Environment(loader=FileSystemLoader(os.path.join(ROOT, "templates")), autoescape=True)
    html_out = env.get_template("index.html").render(refresh=60)
    with open(os.path.join(DOCS, "index.html"), "w", encoding="utf-8") as f:
        f.write(html_out)

    open(os.path.join(DOCS, ".nojekyll"), "w").close()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    ap = argparse.ArgumentParser(description="GMR-AUTO Live Report & Telegram Sender")
    ap.add_argument("--send", action="store_true", help="Kirim laporan ke Telegram")
    ap.add_argument("--dry", action="store_true", help="Cetak pesan Telegram tanpa mengirim")
    args = ap.parse_args()

    report = build_report()
    publish_static(report)
    print(
        f"[ok] docs/ diperbarui | RORO {report['roro']['score']:+d} {report['roro']['regime']} "
        f"| news={len(report['news'])} | events={len(report['events'])}"
    )

    msgs = render_telegram(report)
    if args.dry:
        print("\n\n" + ("=" * 40) + "\n\n".join(msgs))
    if args.send:
        res = send_messages(msgs)
        print("[telegram]", res)
        return 0 if res.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
