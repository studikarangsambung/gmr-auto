"""Assemble live GMR report, render GMR_latest.md, and format Telegram HTML messages."""
from __future__ import annotations

import datetime as dt
import html
import os
import re
from zoneinfo import ZoneInfo

from gmr.data import (
    SECTOR_KEYS,
    apply_crypto_overlay,
    apply_fx_and_brent_overlay,
    compute_derived_metrics,
    fetch_all_quotes,
    fetch_calendar,
    fetch_crypto_markets,
    fetch_ecb_fx,
    fetch_fng,
    fetch_fred_data,
    fetch_stablecoin_liquidity,
)
from gmr.narrative import build_narrative
from gmr.news import fetch_news_and_events
from gmr.projections import build_projections, build_scenarios_with_meta
from gmr.roro import compute_roro
from gmr.validation import CORE_VAL_KEYS, compute_tech_levels, run_walkforward_backtest

TG_LIMIT = 4000


def _tz() -> ZoneInfo:
    return ZoneInfo(os.getenv("TIMEZONE", "Asia/Jakarta"))


def _arrow(pct: float | None) -> str:
    if pct is None:
        return "▬"
    return "▲" if pct > 0.25 else ("▼" if pct < -0.25 else "▬")


def _fmt_row(label: str, q: dict, num_fmt: str = "{:,.2f}", prefix: str = "", suffix: str = "") -> str:
    if not q or not q.get("ok"):
        return f"{label:<10}: n/a"
    val = f"{prefix}{num_fmt.format(q['price'])}{suffix}"
    pct = f" ({q['pct']:+.2f}%)" if q.get("pct") is not None else ""
    flag = " ⚠️lama" if q.get("stale") else ""
    return f"{label:<10}: {val:<13}{pct} {_arrow(q.get('pct'))}{flag}"


def _fmt_monthly(label: str, m: dict) -> str:
    if not m or not m.get("ok"):
        return f"{label:<10}: n/a"
    return f"{label:<10}: ${m['price']:,.1f}/t ({m['pct']:+.1f}% m/m · {m['date'][:7]}) {_arrow(m['pct'])}"


def build_report() -> dict:
    tz = _tz()
    quotes = fetch_all_quotes()
    crypto_markets = fetch_crypto_markets()
    apply_crypto_overlay(quotes, crypto_markets)
    fng = fetch_fng()
    fred = fetch_fred_data()
    stablecoins = fetch_stablecoin_liquidity()
    ecb_fx = fetch_ecb_fx()
    apply_fx_and_brent_overlay(quotes, ecb_fx)
    derived = compute_derived_metrics(quotes, fred)
    calendar = fetch_calendar(tz)
    news, events = fetch_news_and_events(quotes=quotes)

    def _sector_quad(p1: float | None, p5: float | None) -> str:
        if p1 is None or p5 is None:
            return "NEUTRAL"
        if p1 >= 0 and p5 >= 0:
            return "LEADING"
        if p1 >= 0 and p5 < 0:
            return "IMPROVING"
        if p1 < 0 and p5 >= 0:
            return "WEAKENING"
        return "LAGGING"

    sectors = [
        {
            "key": k,
            "symbol": quotes[k]["symbol"],
            "label": quotes[k]["label"],
            "price": quotes[k].get("price"),
            "pct": quotes[k].get("pct"),
            "pct_5d": quotes[k].get("pct_5d"),
            "quadrant": _sector_quad(quotes[k].get("pct"), quotes[k].get("pct_5d")),
        }
        for k in SECTOR_KEYS
        if (quotes.get(k) or {}).get("ok")
    ]

    breadth_keys = (
        "spx", "ndx", "dji", "nvda", "ant", "aapl", "msft", "amzn", "googl", "meta",
        "tsla", "amd", "mu", "avgo", "xlk", "xlf", "xlv", "xle", "xlp", "xly", "xli",
        "xlc", "nikkei", "hsi", "sti", "ihsg", "brent", "wti", "gold", "copper", "btc", "eth", "sol",
    )
    b_vals = [quotes[k] for k in breadth_keys if (quotes.get(k) or {}).get("ok") and quotes[k].get("pct") is not None]
    b_up = sum(1 for q in b_vals if q["pct"] > 0.25)
    b_down = sum(1 for q in b_vals if q["pct"] < -0.25)
    b_flat = len(b_vals) - b_up - b_down
    b_20 = [q for q in b_vals if q.get("pct_20d") is not None]
    above_20d_pct = round(sum(1 for q in b_20 if q["pct_20d"] > 0) / len(b_20) * 100.0, 1) if b_20 else None
    breadth = {
        "total": len(b_vals),
        "up": b_up,
        "down": b_down,
        "flat": b_flat,
        "above_20d_pct": above_20d_pct,
    }

    roro = compute_roro(quotes, fng, us_2s10s_bps=derived["us_2s10s_bps"])
    projections = build_projections(quotes, roro, events)
    scenarios, scenario_meta = build_scenarios_with_meta(
        quotes, roro, calendar, events, fng=fng, fred=fred
    )
    tech_levels = {
        k: compute_tech_levels(quotes[k])
        for k in CORE_VAL_KEYS
        if (quotes.get(k) or {}).get("ok")
    }
    backtest_60d = run_walkforward_backtest(quotes)
    validation = {
        "scenario_meta": scenario_meta,
        "tech_levels": tech_levels,
        "backtest_60d": backtest_60d,
        "live_log": {},
    }

    sources_meta = [
        {"name": "St. Louis Fed (FRED)", "role": "Net Liquidity (WALCL/TGA/RRP), TIPS Real Yield, HY Spread, NFCI, CPI/PCE, Coal/CPO"},
        {"name": "Yahoo Finance", "role": "Indeks Ekuitas Global, 8 Sector ETF, DXY, Treasury Yields, Komoditas & Histori 60H"},
        {"name": "CoinGecko & Alternative.me", "role": "Harga Kripto 24/7 (Top 15 Non-Stablecoin) & Crypto Fear & Greed Index"},
        {"name": "DeFiLlama API", "role": "Pasokan Stablecoin Global (USDT, USDC, Total & Perubahan 7H)"},
        {"name": "Frankfurter (ECB)", "role": "Kurs Referensi Resmi Bank Sentral Eropa (USD/IDR, JPY, EUR, CNY)"},
        {"name": "Finnhub API & NewsAPI", "role": "Berita Pasar Global & Indonesia Terverifikasi + Tag Kausalitas"},
        {"name": "RSS Penerbit Resmi", "role": "CNBC, MarketWatch, CoinDesk, Google News, CNBC Indonesia"},
        {"name": "BACOOR NEWS (RSS + 24h)", "role": "Radar berita kripto/keamanan & ringkasan Market in 24h (agregator AI)"},
        {"name": "Fair Economy JSON", "role": "Kalender Ekonomi High/Medium Impact (WIB)"},
    ]

    now = dt.datetime.now(tz)
    report = {
        "generated_at": now.isoformat(timespec="seconds"),
        "generated_wib": now.strftime("%A, %d %b %Y %H:%M WIB"),
        "dashboard_url": "https://studikarangsambung.github.io/gmr-auto/",
        "quotes": quotes,
        "sectors": sectors,
        "breadth": breadth,
        "crypto_top": crypto_markets.get("coins", []),
        "fng": fng,
        "fred": fred,
        "stablecoins": stablecoins,
        "ecb_fx": ecb_fx,
        "energy_spread": derived["energy_spread"],
        "us_2s10s_bps": derived["us_2s10s_bps"],
        "roro": roro,
        "news": news,
        "events": events,
        "calendar": calendar,
        "projections": projections,
        "scenarios": scenarios,
        "validation": validation,
        "sources_meta": sources_meta,
    }
    report["narrative"] = build_narrative(report, tz)
    return report


def _dashboard_block(r: dict) -> str:
    q = r["quotes"]
    y = q.get("us10y") or {}
    if y.get("ok"):
        bps = (y.get("chg") or 0.0) * 100.0
        y_line = f"{'US10Y':<10}: {y['price']:.3f}% ({bps:+.1f} bps) {_arrow(y.get('pct'))}"
    else:
        y_line = f"{'US10Y':<10}: n/a"

    es = r.get("energy_spread")
    es_line = f"E.Spread  : ln(WTI/Coal)={es['value']} (Δ{es['delta_pct']:+.2f}%)" if es and es.get("delta_pct") is not None else (
        f"E.Spread  : ln(WTI/Coal)={es['value']}" if es else "E.Spread  : n/a"
    )
    fng = r.get("fng") or {}
    fng_line = f"Fear&Greed: {fng['value']} ({fng['label']})" if fng.get("ok") else "Fear&Greed: n/a"
    fred = r.get("fred") or {}
    nliq = fred.get("net_liquidity") or {}
    real_y = fred.get("real_yield_10y") or {}
    hy = fred.get("hy_spread") or {}
    sc = r.get("stablecoins") or {}

    macro_lines = [
        "Likuiditas & Kredit (FRED/DeFiLlama)",
        (f"Fed NetLiq: ${nliq['net_bil']:,.1f}B ({nliq['chg_4w_bil']:+.1f}B 4M · {nliq['state']})" if nliq.get("ok") else "Fed NetLiq: n/a"),
        (f"Real 10Y  : {real_y['value']:.2f}% ({real_y['date']})" if real_y.get("ok") else "Real 10Y  : n/a"),
        (f"HY Spread : {hy['value']*100:.0f} bps ({hy['date']})" if hy.get("ok") else "HY Spread : n/a"),
        (f"Stablecoin: ${sc['total_bil']:.2f}B ({sc['delta_7d_bil']:+.2f}B / {sc['delta_7d_pct']:+.2f}% 7H)" if sc.get("ok") else "Stablecoin: n/a"),
    ]

    lines = [
        "Kurs & Risk",
        _fmt_row("DXY", q.get("dxy")),
        _fmt_row("USD/IDR", q.get("usdidr"), "{:,.0f}"),
        _fmt_row("USD/JPY", q.get("usdjpy"), "{:,.2f}"),
        _fmt_row("VIX", q.get("vix")),
        y_line,
        "",
        *macro_lines,
        "",
        "🛢️ Komoditas",
        _fmt_row("Brent", q.get("brent"), prefix="$"),
        _fmt_row("WTI Oil", q.get("wti"), prefix="$"),
        _fmt_monthly("Batubara", (r.get("fred") or {}).get("coal")),
        _fmt_monthly("CPO", (r.get("fred") or {}).get("cpo")),
        _fmt_row("Emas", q.get("gold"), "{:,.1f}", prefix="$"),
        _fmt_row("Tembaga", q.get("copper"), "{:,.2f}", prefix="$", suffix="/lb"),
        es_line,
        "",
        "Pasar Regional",
        _fmt_row("Nikkei", q.get("nikkei"), "{:,.0f}"),
        _fmt_row("Hang Seng", q.get("hsi"), "{:,.0f}"),
        _fmt_row("STI", q.get("sti"), "{:,.0f}"),
        _fmt_row("IHSG", q.get("ihsg"), "{:,.0f}"),
        "",
        "US Equities",
        _fmt_row("S&P 500", q.get("spx"), "{:,.0f}"),
        _fmt_row("Nasdaq", q.get("ndx"), "{:,.0f}"),
        _fmt_row("Dow Jones", q.get("dji"), "{:,.0f}"),
        _fmt_row("NVDA", q.get("nvda"), prefix="$"),
        _fmt_row("ANT", q.get("ant"), prefix="$"),
        "",
        "Crypto (24/7)",
        _fmt_row("BTC", q.get("btc"), "{:,.0f}", prefix="$"),
        _fmt_row("ETH", q.get("eth"), "{:,.1f}", prefix="$"),
        _fmt_row("SOL", q.get("sol"), "{:,.2f}", prefix="$"),
        fng_line,
    ]
    return "\n".join(lines)


def render_markdown(r: dict) -> str:
    """Render full GMR_24Nov2026.md-format institutional Markdown report."""
    roro = r["roro"]
    nar = r["narrative"]
    md = [
        "# GLOBAL MARKET REVIEW & CROSS-ASSET STRATEGY",
        "**MEMORANDUM INSTITUSIONAL | GMR-AUTO LIVE RESEARCH**  ",
        f"**Edisi:** {r['generated_wib']}  ",
        f"**Rezim Pasar:** {roro['emoji']} **{roro['regime'].upper()} (Indeks RORO: {roro['score']:+d})**  ",
        f"**Web Live:** {r['dashboard_url']}  ",
        "",
        "---",
        "",
        "## 1. RINGKASAN EKSEKUTIF - DASHBOARD HARGA TERVERIFIKASI",
        "",
        "```text",
        _dashboard_block(r),
        "",
        f"🚦 Rezim RORO: {roro['emoji']} {roro['regime']} ({roro['score']:+d})",
        nar["regime_brief"],
        "```",
        "",
        "---",
        "",
        "## 2. RETROSPEKTIF PASAR SEPEKAN TERAKHIR (5H / 7H)",
        "",
    ]
    for item in nar["retrospective_1w"]:
        md.append(f"- {item}")

    md += ["", "---", "", "## 3. SINTESIS MAKRO GLOBAL, BERITA & NARASI KAUSAL", ""]
    for pil in nar["pillars"]:
        md.append(f"### {pil['title']}")
        md.append(pil["body"])
        md.append("")

    if r.get("events"):
        md += ["### Pemicu Berita Kausal Terdeteksi (Live Engine)", ""]
        for ev in r["events"][:6]:
            imps = ", ".join(f"{i['asset']} ({i['bias']})" for i in ev["impacts"])
            md.append(f"- **{ev['label']}** `[{ev['status']}]` → {imps}")
            if ev["headlines"]:
                md.append(f"  - *Headline:* {ev['headlines'][0]['title']} ({ev['headlines'][0]['source']})")
        md.append("")

    md += [
        "---",
        "",
        "## 4. PERHITUNGAN KUANTITATIF RORO INDEX",
        "",
        f"**Total Skor RORO:** `{roro['score']:+d}` → **{roro['emoji']} {roro['regime']}**",
        "",
        "| Komponen | Bobot | Indikator Riil | Skor | Kontribusi |",
        "| :--- | :---: | :--- | :---: | :---: |",
    ]
    for c in roro["components"]:
        md.append(f"| **{c['name']}** | {c['weight']}% | {c['detail']} | {c['score']:+d} | **{c['contrib']:+.2f}** |")

    md += [
        "",
        "---",
        "",
        "## 5. MATRIKS SKENARIO & PROYEKSI LINTAS ASET (1 PEKAN)",
        "",
        "| Skenario | Probabilitas | Pemicu Utama | Dampak Lintas Aset |",
        "| :--- | :---: | :--- | :--- |",
    ]
    for sc in r["scenarios"]:
        md.append(f"| **{sc['name']}** | {sc['prob']}% | {sc['trigger']} | {sc['impact']} |")

    md += [
        "",
        "| Aset | Harga Saat Ini | Rentang Proyeksi 1P | Bias Taktikal | Catatan |",
        "| :--- | :---: | :---: | :--- | :--- |",
    ]
    for p in r["projections"]:
        md.append(f"| **{p['label']}** | {p['current']} | {p['range']} | {p['bias']} | {p['note']} |")

    val = r.get("validation") or {}
    bt = val.get("backtest_60d") or {}
    sc_meta = val.get("scenario_meta") or {}
    tech = val.get("tech_levels") or {}
    llog = val.get("live_log") or {}
    if bt.get("assets"):
        md += [
            "",
            "### Validasi Kuantitatif & Walk-Forward Backtest (60H)",
            f"- **Metode Skenario:** {sc_meta.get('method', '-')}",
            f"- **Catatan Kalibrasi:** {sc_meta.get('disclaimer', '-')}",
            f"- **Walk-Forward 60H ({bt.get('total_windows', 0)} jendela uji):** Hit 1σ `{bt.get('overall_hit_1s_pct')}%` · Hit Envelope 3-Skenario `{bt.get('overall_hit_env_pct')}%` · MAE `{bt.get('overall_mae_pct')}%`",
            f"- **Audit Log Forward:** {llog.get('status_text', '-')}",
            "",
            "| Aset | σ 1P (Vol) | MA20 | Rentang 20H | Hit 1σ | Hit 3-Skenario | MAE |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
        sig_tbl = sc_meta.get("sigma_table") or {}
        for k, row in bt["assets"].items():
            tl = tech.get(k) or {}
            sg = (sig_tbl.get(k) or {}).get("sigma_1w_pct", row["avg_sigma_1w_pct"])
            ma20 = f"{tl['ma20']:,.2f}" if tl.get("ok") else "-"
            r20 = f"{tl['low_20d']:,.2f}–{tl['high_20d']:,.2f}" if tl.get("ok") else "-"
            md.append(
                f"| **{row['label']}** | ±{sg}% | {ma20} | {r20} | {row['hit_1s_pct']}% | **{row['hit_env_pct']}%** | {row['mae_pct']}% |"
            )

    md += [
        "",
        "---",
        "",
        "## 6. KALENDER EKONOMI UTAMA (WIB)",
        "",
        "| Waktu (WIB) | Wilayah | Agenda / Data Ekonomi | Perkiraan | Sebelumnya | Dampak |",
        "| :--- | :---: | :--- | :---: | :---: | :---: |",
    ]
    for c in r.get("calendar") or []:
        md.append(f"| {c['when']} | {c['ccy']} | **{c['event']}** | {c.get('forecast') or '-'} | {c.get('previous') or '-'} | {c['impact']} |")

    md += [
        "",
        "---",
        "",
        "## 7. RANTAI SENTIMEN UNTUK WHATSAPP & TELEGRAM (SEBAB ➔ DAMPAK)",
        "",
        "```markdown",
        nar["wa_text"],
        "```",
    ]
    return "\n".join(md)


def _wa_to_html(wa: str) -> str:
    """Convert WhatsApp markdown (*bold*, _italic_, `code`) safely into Telegram HTML."""
    out = []
    for line in wa.splitlines():
        s = html.escape(line, quote=False)
        s = re.sub(r"\*([^*\n]+)\*", r"<b>\1</b>", s)
        s = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", s)
        s = re.sub(r"(?<![A-Za-z0-9_])_([^_\n]+)_(?![A-Za-z0-9_])", r"<i>\1</i>", s)
        out.append(s)
    return "\n".join(out)


def _chunk_lines(text: str, limit: int = TG_LIMIT) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks, cur = [], ""
    for line in text.splitlines(keepends=True):
        if len(cur) + len(line) > limit and cur:
            chunks.append(cur.rstrip())
            cur = line
        else:
            cur += line
    if cur.strip():
        chunks.append(cur.rstrip())
    return chunks


def render_telegram(r: dict) -> list[str]:
    """Render concise, multi-part institutional Telegram HTML messages <= 4000 chars each."""
    e = html.escape
    roro = r["roro"]
    nar = r["narrative"]

    # Message 1: RORO Score + Verified Dashboard
    comp_lines = "\n".join(
        f"{c['name']:<18} {c['weight']:>2}% {c['score']:>+4} ({c['contrib']:>+5.1f})  {c['detail']}"
        for c in roro["components"]
    )
    msg1 = (
        f"<b>🌐 GLOBAL MARKET REVIEW</b> · <i>{e(r['generated_wib'])}</i>\n\n"
        f"<b>{roro['emoji']} Rezim RORO: {roro['score']:+d} — {e(roro['regime'])}</b>\n"
        f"{e(nar['regime_brief'])}\n"
        f"<pre>{e(comp_lines)}</pre>\n\n"
        f"<b>📊 Dashboard Harga Terverifikasi</b>\n"
        f"<pre>{e(_dashboard_block(r))}</pre>"
    )

    messages = _chunk_lines(msg1, TG_LIMIT)

    # Message 2: Vertical arrow-flow (↓) Rantai Sentimen + Panduan Aksi
    flow_html_blocks = []
    for st in nar.get("flow_stages") or []:
        det_lines = "\n".join(e(d) for d in st.get("details") or [])
        flow_html_blocks.append(f"<b>{e(st['title'])}</b>\n{det_lines}" if det_lines else f"<b>{e(st['title'])}</b>")
    if flow_html_blocks:
        guide_html = "\n".join(f"• <b>{e(g.partition(': ')[0])}:</b> {e(g.partition(': ')[2])}" for g in nar["action_guide"])
        msg2_html = (
            f"<b>GLOBAL Market Review</b>\n"
            f"<i>(Update: {e(r['generated_wib'])})</i>\n\n"
            + "\n<b>↓</b>\n".join(flow_html_blocks)
            + f"\n\n<b>🎯 PANDUAN AKSI CEPAT</b>\n{guide_html}"
        )
        messages.extend(_chunk_lines(msg2_html, TG_LIMIT))
    else:
        messages.extend(_chunk_lines(_wa_to_html(nar["wa_text"]), TG_LIMIT))

    # Message 3: Projections + Calendar + Top Headlines + Web Link
    proj_lines = "\n".join(
        f"• <b>{e(p['label'])}</b> ({e(p['current'])}): <code>{e(p['range'])}</code> — <i>{e(p['bias'])}</i>"
        for p in r["projections"][:7]
    )
    tail = [f"<b>🎯 Proyeksi Rentang 1 Pekan</b>\n{proj_lines}"]

    bt = (r.get("validation") or {}).get("backtest_60d") or {}
    sc_meta = (r.get("validation") or {}).get("scenario_meta") or {}
    if bt.get("total_windows"):
        tail.append(
            f"<b>📐 Validasi Walk-Forward 60H</b>\n"
            f"• <b>Metode:</b> {e(sc_meta.get('method', 'Vol-Scaled + VIX'))}\n"
            f"• <b>Akurasi Out-of-Sample ({bt['total_windows']} uji):</b> "
            f"Hit 1σ <code>{bt['overall_hit_1s_pct']}%</code> · Hit 3-Skenario <code>{bt['overall_hit_env_pct']}%</code> · MAE <code>{bt['overall_mae_pct']}%</code>"
        )

    if r.get("calendar"):
        icon = {"High": "🔴", "Medium": "🟠"}
        cal_lines = "\n".join(
            f"{icon.get(c['impact'], '⚪')} {e(c['when'])} [{e(c['ccy'])}] <b>{e(c['event'])}</b>"
            + (f" (est {e(c['forecast'])}, prev {e(c['previous'])})" if c.get("forecast") or c.get("previous") else "")
            for c in r["calendar"][:8]
        )
        tail.append("<b>🗓 Kalender Ekonomi (WIB)</b>\n" + cal_lines)

    if r.get("news"):
        news_lines = "\n".join(
            f"• <a href=\"{e(n['link'])}\">{e(n['title'][:95])}</a> <i>({e(n['source'])})</i>"
            for n in r["news"][:6]
        )
        tail.append("<b>📰 Berita Live Teratas</b>\n" + news_lines)

    tail.append(
        f"🖥 <b>Web Live Dashboard &amp; Berita Otomatis:</b>\n"
        f"<a href=\"{e(r['dashboard_url'])}\">{e(r['dashboard_url'])}</a>"
    )
    messages.extend(_chunk_lines("\n\n".join(tail), TG_LIMIT))

    # Message 4: Tap-to-copy raw WhatsApp broadcast (preserve intact <pre> tags)
    if os.getenv("SEND_WA_COPY", "1") == "1":
        for i, part in enumerate(_chunk_lines(nar["wa_text"], TG_LIMIT - 250)):
            hdr = "📋 <b>Salin ke WhatsApp (ketuk kotak untuk menyalin)</b>" if i == 0 else "📋 <b>Lanjutan (salin)</b>"
            escaped_part = e(part, quote=False)
            if len(hdr) + len(escaped_part) + 15 > TG_LIMIT:
                escaped_part = escaped_part[: TG_LIMIT - len(hdr) - 18]
            messages.append(f"{hdr}\n<pre>{escaped_part}</pre>")

    return messages
