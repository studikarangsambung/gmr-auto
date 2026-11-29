"""Build the report dict and render it as Telegram-HTML messages."""
from __future__ import annotations

import datetime as dt
import html
import json
import os
from zoneinfo import ZoneInfo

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


def _chains(q: dict, fng: dict) -> list[str]:
    """Rule-based cause -> effect lines built ONLY from live moves.
    Templated narrative: it states what the numbers imply, not verified news."""
    out = []

    def p(k):
        return q[k].get("pct") if q[k].get("ok") else None

    eq = [x for x in (p("spx"), p("ndx"), p("dji")) if x is not None]
    if eq:
        avg = sum(eq) / len(eq)
        if avg <= -1:
            out.append(f"Ekuitas AS jatuh (rata-rata {avg:+.2f}%) ➔ selera risiko turun, VIX dan hedging naik")
        elif avg >= 1:
            out.append(f"Ekuitas AS menguat (rata-rata {avg:+.2f}%) ➔ short-covering, tekanan volatilitas mereda")
    if q["vix"].get("ok") and q["vix"]["price"] >= 25:
        out.append(f"VIX {q['vix']['price']:.1f} (≥25) ➔ zona panik, rawan likuidasi lintas aset")
    y, d = q["us10y"], p("dxy")
    if y.get("ok") and y.get("chg") is not None and abs(y["chg"]) >= 0.05:
        out.append(f"Yield US10Y {y['chg']*100:+.1f} bps ({y['price']:.3f}%) ➔ biaya modal {'naik' if y['chg']>0 else 'turun'}, valuasi growth/EM terdampak")
    if d is not None and abs(d) >= 0.3:
        out.append(f"DXY {d:+.2f}% ➔ dolar {'menguat: EM, emas, kripto tertekan' if d>0 else 'melemah: ruang bagi EM dan emas'}")
    g = p("gold")
    if g is not None and abs(g) >= 1:
        out.append(f"Emas {g:+.2f}% ➔ {'permintaan lindung nilai/dip-buying' if g>0 else 'tekanan suku bunga & likuidasi margin'}")
    b = p("brent")
    if b is not None and abs(b) >= 1.5:
        out.append(f"Brent {b:+.2f}% ➔ ekspektasi inflasi energi {'naik' if b>0 else 'turun'}")
    cu = p("copper")
    if cu is not None and abs(cu) >= 1.5:
        out.append(f"Tembaga {cu:+.2f}% ➔ sinyal pertumbuhan industri {'membaik' if cu>0 else 'memburuk'}")
    btc = p("btc")
    if btc is not None and abs(btc) >= 1.5:
        extra = f", Fear&Greed {fng['value']} ({fng['label']})" if fng.get("ok") else ""
        out.append(f"BTC {btc:+.2f}%{extra} ➔ likuiditas aset digital {'membaik' if btc>0 else 'mengetat'}")
    idr, ihsg = q["usdidr"], p("ihsg")
    if idr.get("ok") and ihsg is not None:
        out.append(f"USD/IDR {idr['price']:,.0f} & IHSG {ihsg:+.2f}% ➔ arus dana asing ke pasar Indonesia {'positif' if ihsg>0 else 'selektif/negatif'}")
    return out or ["Pergerakan pasar relatif tenang; tidak ada pemicu kuat yang terdeteksi"]


def build_report() -> dict:
    q = fetch_all_quotes()
    fng = fetch_fng()
    news = fetch_news()
    cal = sorted(fetch_calendar(_tz()) + load_calendar(), key=lambda x: x["ts"])
    return {
        "generated_at": dt.datetime.now(_tz()).isoformat(timespec="seconds"),
        "quotes": q,
        "monthly": fetch_monthly_commodities(),
        "fng": fng,
        "roro": compute_roro(q, fng),
        "chains": _chains(q, fng),
        "news": news,
        "calendar": cal[:14],
    }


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


def render_telegram(r: dict) -> list[str]:
    q, ro = r["quotes"], r["roro"]
    now = dt.datetime.fromisoformat(r["generated_at"]).strftime("%d %b %Y %H:%M WIB")
    e = html.escape

    head = f"<b>🌐 GLOBAL MARKET REVIEW (LIVE)</b>\n<i>{now}</i>\n\n<b>🚦 Rezim RORO: {ro['emoji']} {ro['regime']} ({ro['score']:+d})</b>\n"
    comp_lines = [f"{c['name']:<20}{c['score']:>5} ({c['contrib']:+.1f})  {c['detail']}" for c in ro["components"]]
    sec_roro = head + "<pre>" + e("\n".join(comp_lines)) + "</pre>"

    y = q["us10y"]
    y_line = (
        f"{'US10Y':<10}: {y['price']:.3f}% ({(y.get('chg') or 0)*100:+.1f} bps) {_arrow(y.get('pct'))}"
        if y.get("ok") else f"{'US10Y':<10}: n/a"
    )
    dash = [
        "Kurs & Risk",
        _row("DXY", q["dxy"]),
        _row("USD/IDR", q["usdidr"], "{:,.0f}"),
        _row("VIX", q["vix"]),
        y_line,
        "",
        "Komoditas",
        _row("Brent", q["brent"], prefix="$"),
        _row("WTI", q["wti"], prefix="$"),
        _row("Emas", q["gold"], prefix="$"),
        _row("Tembaga", q["copper"], prefix="$", suffix="/lb"),
        _monthly_row("Batubara", r["monthly"]["coal"]),
        _monthly_row("CPO", r["monthly"]["cpo"]),
        "",
        "Pasar Regional",
        _row("Nikkei", q["nikkei"], "{:,.0f}"),
        _row("Hang Seng", q["hsi"], "{:,.0f}"),
        _row("STI", q["sti"], "{:,.0f}"),
        _row("IHSG", q["ihsg"], "{:,.0f}"),
        "",
        "US Equities",
        _row("S&P 500", q["spx"], "{:,.0f}"),
        _row("Nasdaq", q["ndx"], "{:,.0f}"),
        _row("Dow", q["dji"], "{:,.0f}"),
        _row("NVDA", q["nvda"], prefix="$"),
        _row("ANT", q["ant"], prefix="$"),
        "",
        "Crypto",
        _row("BTC", q["btc"], "{:,.0f}", prefix="$"),
        _row("ETH", q["eth"], prefix="$"),
        _row("SOL", q["sol"], prefix="$"),
    ]
    fng = r["fng"]
    dash.append(f"Fear&Greed: {fng['value']} ({fng['label']})" if fng.get("ok") else "Fear&Greed: n/a")
    sec_dash = "<b>📊 Dashboard Harga</b>\n<pre>" + e("\n".join(dash)) + "</pre>"

    sec_chain = "<b>🔗 Rantai Sentimen (Sebab ➔ Dampak)</b>\n" + "\n".join(f"{i}️⃣ {e(c)}" if i < 10 else e(c) for i, c in enumerate(r["chains"], 1))

    # Message 1: RORO + price dashboard. Message 2: narrative, calendar, headlines.
    # Fixed grouping (not greedy packing) so a <pre> block is never cut in half.
    msg2 = [sec_chain]
    if r["calendar"]:
        icon = {"High": "🔴", "Medium": "🟠"}
        cal = "\n".join(
            f"{icon.get(c['impact'], '⚪')} {c['when']} [{c['ccy']}] {e(c['event'])}"
            + (f" (est {e(c['forecast'])}, prev {e(c['previous'])})" if c.get("forecast") or c.get("previous") else "")
            for c in r["calendar"][:10]
        )
        msg2.append("<b>🗓 Kalender Ekonomi (WIB)</b>\n" + cal)
    if r["news"]:
        lines = [f"• <a href=\"{e(n['link'])}\">{e(n['title'][:100])}</a> <i>({e(n['source'])})</i>" for n in r["news"][:8]]
        msg2.append("<b>📰 Headline Terbaru</b>\n" + "\n".join(lines))
    msg2.append(
        "<i>Perubahan % = vs penutupan sesi sebelumnya (saat libur bursa, dibanding hari bursa terakhir). "
        "Sumber: Yahoo Finance, alternative.me, RSS. RORO = heuristik rule-based, bukan nasihat investasi.</i>"
    )
    messages = ["\n\n".join([sec_roro, sec_dash]), "\n\n".join(msg2)]
    return [m for m in messages if len(m) <= TG_LIMIT] or [m[:TG_LIMIT] for m in messages]
