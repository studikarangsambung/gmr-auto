"""Build the report dict and render it as Telegram-HTML messages."""
from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
from zoneinfo import ZoneInfo

from .broadcast import build_broadcast
from .data import fetch_all_quotes, fetch_calendar, fetch_fng, fetch_monthly_commodities, fetch_news
from .roro import compute_roro

TG_LIMIT = 4000  # Telegram hard limit is 4096 chars per message


def _tz() -> ZoneInfo:
    return ZoneInfo(os.getenv("TIMEZONE", "Asia/Jakarta"))


def _arrow(pct):
    if pct is None:
        return "▬"
    return "▲" if pct > 0.05 else "▼" if pct < -0.05 else "▬"


def _row(label: str, q: dict, fmt: str = "{:,.2f}", prefix: str = "", suffix: str = "") -> str:
    if not q.get("ok"):
        return f"{label:<10}: n/a"
    stale = " (data basi)" if q.get("stale") else ""
    pct = q.get("pct")
    p = f"{pct:+.2f}%" if pct is not None else "n/a"
    return f"{label:<10}: {prefix}{fmt.format(q['price'])}{suffix} ({p}) {_arrow(pct)}{stale}"


def _monthly_row(label: str, m: dict) -> str:
    """Coal/CPO come from IMF monthly data (via FRED): latest *month*, not a live quote."""
    if not m.get("ok"):
        return f"{label:<10}: n/a ({m.get('error', '')[:30]})"
    mon = dt.datetime.strptime(m["date"], "%Y-%m-%d").strftime("%b-%Y")
    return f"{label:<10}: ${m['price']:,.0f}/t ({m['pct']:+.1f}% m/m, rata-rata {mon}) {_arrow(m['pct'])}"


def build_report() -> dict:
    q = fetch_all_quotes()
    fng = fetch_fng()
    cal = sorted(fetch_calendar(_tz()) + load_calendar(), key=lambda x: x["ts"])
    report = {
        "generated_at": dt.datetime.now(_tz()).isoformat(timespec="seconds"),
        "quotes": q,
        "monthly": fetch_monthly_commodities(),
        "fng": fng,
        "roro": compute_roro(q, fng),
        "news": fetch_news(),
        "calendar": cal[:14],
    }
    report["broadcast"] = build_broadcast(report)
    return report


def load_calendar() -> list[dict]:
    """Optional manual events (e.g. Indonesian BI/BPS releases, which the free feed lacks):
    calendar.json -> [{"date":"2026-12-01","time":"11:00","event":"Rilis Inflasi BPS"}]."""
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "calendar.json")
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            events = json.load(f)
        now = dt.datetime.now(_tz())
        out = []
        for e in events:
            when = dt.datetime.fromisoformat(f"{e['date']}T{e.get('time', '00:00')}").replace(tzinfo=_tz())
            if when >= now:
                out.append({"when": when.strftime("%a %d %b %H:%M"), "ts": when.isoformat(timespec="minutes"),
                            "ccy": "IDR", "impact": "High", "event": e["event"], "forecast": "", "previous": ""})
        return out
    except Exception:
        return []


# ------------------------------------------------------------------ rendering
def wa_to_html(text: str) -> str:
    """WhatsApp markup (*bold*, `code`, _italic_) -> Telegram HTML."""
    t = html.escape(text, quote=False)
    t = re.sub(r"\*([^*\n]+)\*", r"<b>\1</b>", t)
    t = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", t)
    t = re.sub(r"(?<!\w)_([^_\n]+)_(?!\w)", r"<i>\1</i>", t)
    return t


def _chunk(text: str, limit: int, cost=len) -> list[str]:
    """Split on blank lines so each chunk stays under `limit` (measured by cost())."""
    chunks, cur = [], ""
    for block in text.split("\n\n"):
        cand = f"{cur}\n\n{block}" if cur else block
        if cur and cost(cand) > limit:
            chunks.append(cur)
            cur = block
        else:
            cur = cand
    if cur:
        chunks.append(cur)
    return chunks


def render_telegram(r: dict) -> list[str]:
    q, ro = r["quotes"], r["roro"]
    now = dt.datetime.fromisoformat(r["generated_at"]).strftime("%d %b %Y %H:%M WIB")
    e = html.escape

    # ---- message 1: RORO + price dashboard
    head = f"<b>🌐 GLOBAL MARKET REVIEW (LIVE)</b>\n<i>{now}</i>\n\n<b>🚦 Rezim RORO: {ro['emoji']} {ro['regime']} ({ro['score']:+d})</b>\n"
    comp = [f"{c['name']:<20}{c['score']:>5} ({c['contrib']:+.1f})  {c['detail']}" for c in ro["components"]]
    sec_roro = head + "<pre>" + e("\n".join(comp)) + "</pre>"

    y = q["us10y"]
    y_line = (f"{'US10Y':<10}: {y['price']:.3f}% ({(y.get('chg') or 0)*100:+.1f} bps) {_arrow(y.get('pct'))}"
              if y.get("ok") else f"{'US10Y':<10}: n/a")
    dash = [
        "Kurs & Risk", _row("DXY", q["dxy"]), _row("USD/IDR", q["usdidr"], "{:,.0f}"), _row("VIX", q["vix"]), y_line, "",
        "Komoditas", _row("Brent", q["brent"], prefix="$"), _row("WTI", q["wti"], prefix="$"),
        _row("Emas", q["gold"], prefix="$"), _row("Tembaga", q["copper"], prefix="$", suffix="/lb"),
        _monthly_row("Batubara", r["monthly"]["coal"]), _monthly_row("CPO", r["monthly"]["cpo"]), "",
        "Pasar Regional", _row("Nikkei", q["nikkei"], "{:,.0f}"), _row("Hang Seng", q["hsi"], "{:,.0f}"),
        _row("STI", q["sti"], "{:,.0f}"), _row("IHSG", q["ihsg"], "{:,.0f}"), "",
        "US Equities", _row("S&P 500", q["spx"], "{:,.0f}"), _row("Nasdaq", q["ndx"], "{:,.0f}"),
        _row("Dow", q["dji"], "{:,.0f}"), _row("NVDA", q["nvda"], prefix="$"), _row("ANT", q["ant"], prefix="$"), "",
        "Crypto", _row("BTC", q["btc"], "{:,.0f}", prefix="$"), _row("ETH", q["eth"], prefix="$"), _row("SOL", q["sol"], prefix="$"),
    ]
    fng = r["fng"]
    dash.append(f"Fear&Greed: {fng['value']} ({fng['label']})" if fng.get("ok") else "Fear&Greed: n/a")
    sec_dash = "<b>📊 Dashboard Harga</b>\n<pre>" + e("\n".join(dash)) + "</pre>"
    messages = ["\n\n".join([sec_roro, sec_dash])]

    # ---- broadcast (formatted), then a copy-paste block with WhatsApp markup
    wa = r["broadcast"]["wa"]
    messages += _chunk(wa_to_html(wa), TG_LIMIT)
    if os.getenv("SEND_WA_COPY", "1") == "1":
        for i, part in enumerate(_chunk(wa, TG_LIMIT - 120, cost=lambda s: len(html.escape(s, quote=False)))):
            title = "📋 Salin ke WhatsApp (ketuk teks untuk menyalin)" if i == 0 else "📋 Lanjutan (salin)"
            messages.append(f"<b>{title}</b>\n<pre>{e(part, quote=False)}</pre>")

    # ---- calendar + headlines + footer
    tail = []
    if r["calendar"]:
        icon = {"High": "🔴", "Medium": "🟠"}
        cal = "\n".join(
            f"{icon.get(c['impact'], '⚪')} {c['when']} [{c['ccy']}] {e(c['event'])}"
            + (f" (est {e(c['forecast'])}, prev {e(c['previous'])})" if c.get("forecast") or c.get("previous") else "")
            for c in r["calendar"][:10])
        tail.append("<b>🗓 Kalender Ekonomi (WIB)</b>\n" + cal)
    if r["news"]:
        lines = [f"• <a href=\"{e(n['link'])}\">{e(n['title'][:100])}</a> <i>({e(n['source'])})</i>" for n in r["news"][:8]]
        tail.append("<b>📰 Headline Terbaru</b>\n" + "\n".join(lines))
    tail.append("<i>Perubahan % = vs penutupan sesi sebelumnya (saat libur bursa, dibanding hari bursa terakhir). "
                "RORO = heuristik rule-based, bukan nasihat investasi.</i>")
    messages.append("\n\n".join(tail))
    return [m[:TG_LIMIT] if len(m) > TG_LIMIT else m for m in messages]
