"""Institutional narrative & SEBAB -> DAMPAK causal broadcast synthesizer.

Combines live multi-source headlines, detected macro-causal transmission rules
(e.g. BOJ hike -> Yen carry unwind -> BTC bearish), and verified cross-asset
quotes to ensure zero contradictions between headlines and live price action.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re

import requests

SEP = "━" * 27
NUM = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣"]
DAYS = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
MONTHS = [
    "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
]

VOL = {
    "spx": 1.0, "ndx": 1.3, "dji": 0.9, "vix": 8.0, "dxy": 0.4, "brent": 2.0,
    "wti": 2.0, "gold": 1.0, "copper": 1.5, "btc": 2.5, "eth": 3.0, "sol": 3.5,
    "usdidr": 0.3, "usdjpy": 0.6, "ihsg": 1.0, "nikkei": 1.3, "hsi": 1.3,
    "nvda": 2.5, "ant": 4.0,
}


def _ok(q, k) -> bool:
    return bool((q.get(k) or {}).get("ok"))


def _px(q, k) -> float | None:
    v = q.get(k) or {}
    return v.get("price") if v.get("ok") else None


def _p(q, k) -> float | None:
    v = q.get(k) or {}
    return v.get("pct") if v.get("ok") else None


def _p5(q, k) -> float | None:
    v = q.get(k) or {}
    return v.get("pct_5d") if v.get("ok") else None


def _bps(q) -> float | None:
    v = q.get("us10y") or {}
    return (v.get("chg") or 0.0) * 100.0 if v.get("ok") and v.get("chg") is not None else None


def _z(q, k) -> float | None:
    if k == "us10y":
        b = _bps(q)
        return None if b is None else b / 5.0
    p = _p(q, k)
    return None if p is None else p / VOL.get(k, 1.5)


def _sg(x: float | None, d: int = 2) -> str:
    return "n/a" if x is None else f"{x:+.{d}f}%"


def _clean(s: str) -> str:
    return re.sub(r"[*`_]", "", s or "").strip()


def _find_headline(
    news: list[dict],
    patterns: list[str],
    exclude: list[str] | None = None,
    prefer_rule_id: str | None = None,
) -> str | None:
    if prefer_rule_id:
        for n in news or []:
            if (n.get("causal") or {}).get("rule_id") == prefer_rule_id:
                return f"{_clean(n['title'])[:92]} ({n.get('source', '')})"
    ex_pats = exclude or []
    for n in news or []:
        t = (n.get("title") or "").lower()
        if ex_pats and any(re.search(p, t) for p in ex_pats):
            continue
        if any(re.search(p, t) for p in patterns):
            return f"{_clean(n['title'])[:92]} ({n.get('source', '')})"
    return None


def _fmt_impacts(impacts: list[dict]) -> str:
    return " | ".join(f"{i['asset']}: {i['bias']}" for i in (impacts or [])[:4])


def _event_to_chain(ev: dict) -> dict:
    hls = ev.get("headlines") or []
    cite = f" Sumber: «{_clean(hls[0]['title'])[:90]}» ({hls[0]['source']})." if hls else ""
    status_id = {
        "CONFIRMED": "Terkonfirmasi pergerakan harga live",
        "DIVERGENT": "Pasar mulai mencerna / pergerakan harga masih beragam",
        "WATCH": "Menjadi katalis pantauan pasar",
    }.get(ev.get("status", "WATCH"), "")
    return {
        "rule_id": ev["id"],
        "sig": 3.0 + (1.5 if ev.get("status") == "CONFIRMED" else 0.0) + min(ev.get("count", 1) * 0.2, 1.0),
        "title": f"{ev['label']} ({_fmt_impacts(ev.get('impacts'))})",
        "cause": f"{ev['cause']}.{cite}",
        "effect": f"{ev['mechanism']}. Dampak aset: {_fmt_impacts(ev.get('impacts'))}. [{status_id}].",
    }


def _chain_equities(r: dict) -> dict | None:
    q, news = r["quotes"], r["news"]
    ps = [x for x in (_p(q, "spx"), _p(q, "ndx"), _p(q, "dji")) if x is not None]
    if not ps:
        return None
    avg = sum(ps) / len(ps)
    up, flat = avg > 0, abs(avg) < 0.30
    bps, d, v = _bps(q), _p(q, "dxy"), _p(q, "vix")
    idx = (
        f"S&P 500 {_sg(_p(q, 'spx'))} ({_px(q, 'spx'):,.0f}), "
        f"Nasdaq {_sg(_p(q, 'ndx'))} ({_px(q, 'ndx'):,.0f}), "
        f"Dow {_sg(_p(q, 'dji'))} ({_px(q, 'dji'):,.0f})"
    )
    ai = [(t, _p(q, k)) for t, k in (("NVDA", "nvda"), ("ANT", "ant")) if _p(q, k) is not None]
    ai_txt = ", ".join(f"{t} {_sg(p)}" for t, p in ai)

    # Identify strongest & weakest US sector ETF
    secs = [s for s in (r.get("sectors") or []) if s.get("pct") is not None]
    sec_txt = ""
    if len(secs) >= 2:
        secs_sorted = sorted(secs, key=lambda x: x["pct"], reverse=True)
        sec_txt = f" Sektor terkuat: {secs_sorted[0]['label']} ({_sg(secs_sorted[0]['pct'])}), terlemah: {secs_sorted[-1]['label']} ({_sg(secs_sorted[-1]['pct'])})."

    if flat:
        title = f"Wall Street Beragam: S&P 500 {_sg(_p(q, 'spx'))} ke {_px(q, 'spx'):,.0f}"
    elif up:
        title = f"Wall Street Menguat: S&P 500 {_sg(_p(q, 'spx'))} ke {_px(q, 'spx'):,.0f}"
    else:
        title = f"Wall Street Terkoreksi: S&P 500 {_sg(_p(q, 'spx'))} ke {_px(q, 'spx'):,.0f}"

    if not up and bps is not None and bps >= 3:
        cause = f"Yield US10Y naik {bps:.1f} bps ke {_px(q, 'us10y'):.3f}% menekan valuasi saham growth. {idx}."
    elif not up and d is not None and d >= 0.3:
        cause = f"Penguatan Dolar AS (DXY {_sg(d)}) memicu pengurangan risiko di ekuitas. {idx}."
    elif up and bps is not None and bps <= -3:
        cause = f"Penurunan yield US10Y {abs(bps):.1f} bps ke {_px(q, 'us10y'):.3f}% menopang valuasi saham. {idx}."
    elif ai and abs(sum(p for _, p in ai) / len(ai)) >= 1.5:
        cause = f"Pergerakan saham AI/chip ({ai_txt}) mengarahkan sentimen pasar. {idx}."
    else:
        cause = f"{'Aksi beli selektif' if up else 'Aksi ambil untung / rotasi sektor'} mendominasi sesi bursa AS. {idx}."
    hl = _find_headline(
        news,
        [r"\bstock", r"\bnasdaq\b", r"wall street", r"\bnvidia\b", r"\bs&p\b", r"\bdow\b", r"\banthropic\b"],
        prefer_rule_id=("ai_tech_rally" if up else "ai_tech_rout"),
    )
    if hl:
        cause += f" Headline: «{hl}»."

    v_txt = f"VIX {_px(q, 'vix'):.1f} ({_sg(v, 1)})" if v is not None else "VIX n/a"
    if flat:
        effect = f"Terjadi rotasi antar-sektor di pasar saham.{sec_txt} {v_txt}."
    elif up:
        effect = f"Selera risiko ekuitas membaik.{sec_txt} {v_txt}."
    else:
        effect = f"Manajer aset memangkas eksposur beta tinggi.{sec_txt} {v_txt}."

    return {"rule_id": "core_equities", "sig": max(abs(_z(q, k) or 0) for k in ("spx", "ndx", "dji")), "title": title, "cause": cause, "effect": effect}


def _chain_rates_fx(r: dict) -> dict | None:
    q = r["quotes"]
    bps, d = _bps(q), _p(q, "dxy")
    if bps is None and d is None:
        return None
    jpy_p = _p(q, "usdjpy")
    parts = []
    if bps is not None:
        parts.append(f"US10Y {_px(q, 'us10y'):.3f}% ({bps:+.1f} bps)")
    if d is not None:
        parts.append(f"DXY {_px(q, 'dxy'):.2f} ({_sg(d)})")
    if jpy_p is not None:
        parts.append(f"USD/JPY {_px(q, 'usdjpy'):.2f} ({_sg(jpy_p)})")
    title = "Imbal Hasil Obligasi & Kurs Dolar: " + " | ".join(parts[:2])

    cal = r.get("calendar") or []
    cal_txt = f" Agenda terdekat: {cal[0]['event']} ({cal[0]['when']} WIB)." if cal else ""
    if bps is not None and bps >= 3:
        cause = f"Pasar mengantisipasi suku bunga ketat lebih lama sehingga imbal hasil US10Y naik {bps:.1f} bps.{cal_txt}"
    elif bps is not None and bps <= -3:
        cause = f"Aliran dana aman (flight to bonds) atau spekulasi suku bunga melonggar menekan yield turun {abs(bps):.1f} bps.{cal_txt}"
    else:
        cause = f"Imbal hasil obligasi AS bergerak relatif terjaga ({' '.join(parts)}).{cal_txt}"

    if d is not None and d >= 0.2:
        effect = "Dolar AS menguat, memberi tekanan ke emas, kripto, dan mata uang negara berkembang (termasuk Rupiah)."
    elif d is not None and d <= -0.2:
        effect = "Dolar AS melemah, memberi ruang napas bagi komoditas, kripto, dan mata uang emerging markets."
    else:
        effect = "Arah USD cenderung datar; pasar menanti rilis data inflasi dan keputusan bank sentral berikutnya."
    return {"rule_id": "core_rates", "sig": max(abs(_z(q, "us10y") or 0), abs(_z(q, "dxy") or 0)), "title": title, "cause": cause, "effect": effect}


def _chain_oil(r: dict) -> dict | None:
    q, news = r["quotes"], r["news"]
    b = _p(q, "brent")
    w = _p(q, "wti")
    if b is None and w is None:
        return None
    # Guard against Brent front-month contract roll divergence (e.g. BZ=F rolls while WTI surges)
    roll_note = ""
    if b is not None and w is not None and b < -2.0 and w > 2.0:
        eff_move = w
        roll_note = " (Catatan: kontrak BZ=F sedang mengalami roll kontrak)."
    else:
        eff_move = b if b is not None else w
    w_txt = f" WTI ${_px(q, 'wti'):.2f} ({_sg(w)}), Brent ${_px(q, 'brent'):.2f} ({_sg(b)})." if (w is not None and b is not None) else ""
    if eff_move >= 0.8:
        hl = _find_headline(
            news,
            [r"\boil\b", r"\bbrent\b", r"\bwti\b", r"\bopec\b", r"\bhormuz\b", r"\bcrude\b", r"\bmideast\b"],
            exclude=[r"glut", r"surplus", r"slump", r"plunge", r"tumble", r"drop"],
            prefer_rule_id="oil_supply_shock",
        )
        hl_txt = f" Headline: «{hl}»." if hl else ""
        title = (
            f"Minyak Mentah Melonjak: WTI ${_px(q, 'wti'):.2f}/bbl ({_sg(w)})"
            if roll_note else f"Minyak Brent Menguat ke ${_px(q, 'brent'):.2f}/bbl ({_sg(b)})"
        )
        cause = f"Kekhawatiran gangguan pasokan energi atau eskalasi geopolitik mendorong harga minyak naik.{w_txt}{roll_note}{hl_txt}"
        effect = "Risiko inflasi energi meningkat: menekan ekspektasi pelonggaran moneter namun menopang sektor migas."
    elif eff_move <= -0.8:
        hl = _find_headline(
            news,
            [r"\boil\b", r"\bbrent\b", r"\bwti\b", r"\bopec\b", r"\bcrude\b"],
            exclude=[r"missile", r"attack", r"surge", r"jump", r"rally", r"war"],
            prefer_rule_id="oil_supply_glut",
        )
        hl_txt = f" Headline: «{hl}»." if hl else ""
        title = f"Minyak Brent Terkoreksi ke ${_px(q, 'brent'):.2f}/bbl ({_sg(b)})"
        cause = f"Ekspektasi surplus pasokan atau meredanya premi risiko geopolitik menekan harga minyak.{w_txt}{hl_txt}"
        effect = "Tekanan inflasi biaya energi mereda: katalis positif bagi negara importir BBM & daya beli konsumen."
    else:
        hl = _find_headline(news, [r"\boil\b", r"\bbrent\b", r"\bwti\b", r"\bopec\b", r"\bcrude\b"])
        hl_txt = f" Headline: «{hl}»." if hl else ""
        title = f"Minyak Brent Stabil di ${_px(q, 'brent'):.2f}/bbl ({_sg(b)})"
        cause = f"Pasar energi berkonsolidasi menyeimbangkan prospek pasokan OPEC+ dan permintaan global.{w_txt}{hl_txt}"
        effect = "Dampak inflasi energi sementara netral bagi kebijakan bank sentral."
    return {"rule_id": "core_oil", "sig": max(abs(_z(q, "brent") or 0), abs(_z(q, "wti") or 0)), "title": title, "cause": cause, "effect": effect}


def _chain_gold(r: dict) -> dict | None:
    q, news = r["quotes"], r["news"]
    g = _p(q, "gold")
    if g is None:
        return None
    px = _px(q, "gold")
    d, bps = _p(q, "dxy"), _bps(q)
    hl = _find_headline(
        news,
        [r"\bgold\b", r"\bbullion\b", r"\bxau\b", r"\bemas\b"],
        exclude=[r"golden dome", r"golden globe", r"golden state"],
        prefer_rule_id=("gold_haven" if g >= 0.4 else ("gold_pressure" if g <= -0.4 else None)),
    )
    hl_txt = f" Headline: «{hl}»." if hl else ""
    if g >= 0.4:
        title = f"Emas Spot Menguat ke ${px:,.1f}/oz ({_sg(g)})"
        cause = (
            f"Pelemahan Dolar (DXY {_sg(d)}) dan lindung nilai ketidakpastian makro memicu minat beli emas.{hl_txt}"
            if (d is not None and d < -0.15)
            else f"Aksi beli lindung nilai & dip-buying mengangkat emas meski USD bergerak di {_sg(d)}.{hl_txt}"
        )
        effect = "Selama bertahan di atas area support psikologis terdekat, momentum pemulihan logam mulia terjaga."
    elif g <= -0.4:
        title = f"Emas Spot Melemah ke ${px:,.1f}/oz ({_sg(g)})"
        cause = (
            f"Penguatan Dolar AS (DXY {_sg(d)}) dan ketatnya ekspektasi suku bunga menaikkan biaya peluang emas.{hl_txt}"
            if (d is not None and d > 0.15) or (bps is not None and bps > 1.5)
            else f"Aksi ambil untung dan penyeimbangan likuiditas portofolio menekan emas spot.{hl_txt}"
        )
        effect = "Investor berhati-hati menunggu stabilisasi harga sebelum menambah posisi baru."
    else:
        title = f"Emas Spot Konsolidasi di ${px:,.1f}/oz ({_sg(g)})"
        cause = f"Emas bergerak mendatar menanti sinyal suku bunga riil AS dan arah DXY.{hl_txt}"
        effect = "Logam mulia bertindak sebagai penyangga volatilitas portofolio tanpa tren harian dominan."
    return {"rule_id": "core_gold", "sig": abs(_z(q, "gold") or 0), "title": title, "cause": cause, "effect": effect}


def _chain_crypto(r: dict) -> dict | None:
    q, news, fng = r["quotes"], r["news"], r["fng"]
    b = _p(q, "btc")
    if b is None:
        return None
    px = _px(q, "btc")
    eth, sol = _p(q, "eth"), _p(q, "sol")
    fg_txt = f"Crypto Fear & Greed di {fng['value']} ({fng['label']})" if fng.get("ok") else "Sentimen kripto berhati-hati"
    hl = _find_headline(
        news,
        [r"\bbitcoin\b", r"\bbtc\b", r"\bcrypto\b", r"\bethereum\b", r"\bkripto\b"],
        prefer_rule_id=("crypto_outflow" if b <= -1.0 else ("crypto_inflow" if b >= 1.0 else None)),
    )
    hl_txt = f" Headline: «{hl}»." if hl else ""
    alt_txt = f"ETH {_sg(eth)}, SOL {_sg(sol)}" if eth is not None and sol is not None else ""
    if b <= -1.0:
        title = f"Kripto Tertekan: Bitcoin {_sg(b)} ke ${px:,.0f}"
        cause = f"{fg_txt}; sentimen risk-off dan tekanan arus modal membebani pasar aset digital.{hl_txt}"
        effect = f"Altcoin bergerak lebih lemah ({alt_txt}); pelaku pasar memantau pertahanan support kunci di bawah ${px * 0.96:,.0f}."
    elif b >= 1.0:
        title = f"Kripto Menguat: Bitcoin {_sg(b)} ke ${px:,.0f}"
        cause = f"Selera risiko membaik dengan dukungan akumulasi spot ({fg_txt}).{hl_txt}"
        effect = f"Likuiditas mengalir ke altcoin utama ({alt_txt}); menguji area resistensi di atas ${px * 1.04:,.0f}."
    else:
        title = f"Bitcoin Konsolidasi di ${px:,.0f} ({_sg(b)})"
        cause = f"{fg_txt}; pasar kripto menanti pemicu likuiditas dari saham teknologi dan kebijakan bank sentral.{hl_txt}"
        effect = f"Altcoin bergerak selektif ({alt_txt}) dalam rentang konsolidasi."
    return {"rule_id": "core_crypto", "sig": abs(_z(q, "btc") or 0), "title": title, "cause": cause, "effect": effect}


def _chain_indonesia(r: dict) -> dict | None:
    q, news = r["quotes"], r["news"]
    idr, ihsg = _p(q, "usdidr"), _p(q, "ihsg")
    if idr is None and ihsg is None:
        return None
    d = _p(q, "dxy")
    nk, hs = _p(q, "nikkei"), _p(q, "hsi")
    asia = ", ".join(f"{name} {_sg(val)}" for name, val in (("Nikkei", nk), ("Hang Seng", hs)) if val is not None)
    hl = _find_headline(news, [r"\bihsg\b", r"\brupiah\b", r"bank indonesia", r"\bmsci\b", r"bi-rate"])
    hl_txt = f" Headline: «{hl}»." if hl else ""

    idr_px = _px(q, "usdidr")
    ihsg_px = _px(q, "ihsg")
    title = (
        f"Indonesia: IHSG {ihsg_px:,.0f} ({_sg(ihsg)}) & Kurs Rp {idr_px:,.0f}/USD ({_sg(idr)})"
        if (ihsg_px and idr_px) else "Pasar Domestik Indonesia (IHSG & Rupiah)"
    )
    cause = f"Pergerakan DXY ({_sg(d)}) serta bursa Asia ({asia or 'regional'}) memengaruhi aliran dana portofolio ke pasar berkembang.{hl_txt}"
    idr_state = "tertekan melemah" if (idr or 0) > 0.2 else ("menguat" if (idr or 0) < -0.2 else "stabil")
    ihsg_state = "menguat" if (ihsg or 0) > 0.25 else ("terkoreksi" if (ihsg or 0) < -0.25 else "bergerak mendatar")
    effect = (
        f"Rupiah tercatat {idr_state} di Rp {idr_px:,.0f}/USD dan IHSG {ihsg_state} ke {ihsg_px:,.0f}; "
        f"emiten perbankan sensitif terhadap arus asing, sementara sektor komoditas mengikuti harga batubara & CPO."
    )
    return {"rule_id": "core_indonesia", "sig": 2.0, "title": title, "cause": cause, "effect": effect}


def _build_retrospective(r: dict) -> list[str]:
    q, fred, fng = r["quotes"], r["fred"], r["fng"]
    items = []
    if _ok(q, "spx") and _ok(q, "ndx"):
        nvda_5d = _p5(q, "nvda")
        nv_txt = f" dan Nvidia {_sg(nvda_5d)} (5H)" if nvda_5d is not None else ""
        items.append(
            f"Ekuitas AS (5 Hari): S&P 500 bergerak {_sg(_p5(q, 'spx'))}, Nasdaq {_sg(_p5(q, 'ndx'))}, "
            f"Dow {_sg(_p5(q, 'dji'))}{nv_txt}."
        )
    if _ok(q, "us10y") and _ok(q, "dxy"):
        jpy_5d = _p5(q, "usdjpy")
        j_txt = f", USD/JPY {_sg(jpy_5d)}" if jpy_5d is not None else ""
        items.append(
            f"Suku Bunga & Valas (5 Hari): US10Y kini di {_px(q, 'us10y'):.3f}% ({_sg(_p5(q, 'us10y'))} 5H), "
            f"DXY {_px(q, 'dxy'):.2f} ({_sg(_p5(q, 'dxy'))} 5H){j_txt}."
        )
    if _ok(q, "gold") and _ok(q, "brent"):
        coal = fred.get("coal") or {}
        c_txt = f", Batubara IMF ${coal['price']:,.1f}/t ({coal['pct']:+.1f}% m/m)" if coal.get("ok") else ""
        items.append(
            f"Komoditas (5 Hari): Emas Spot {_sg(_p5(q, 'gold'))} (${_px(q, 'gold'):,.0f}/oz), "
            f"Brent {_sg(_p5(q, 'brent'))} (${_px(q, 'brent'):.2f}/bbl){c_txt}."
        )
    if _ok(q, "btc") and _ok(q, "ihsg"):
        fg_avg = f" (rata-rata F&G 7H: {fng['avg_7d']})" if fng.get("ok") else ""
        items.append(
            f"Kripto & Indonesia (7 Hari/5 Hari): Bitcoin {_sg(_p5(q, 'btc'))} ke ${_px(q, 'btc'):,.0f}{fg_avg}; "
            f"IHSG {_sg(_p5(q, 'ihsg'))} ke {_px(q, 'ihsg'):,.0f} dengan USD/IDR {_sg(_p5(q, 'usdidr'))}."
        )
    return items


def _build_pillars(r: dict) -> list[dict]:
    q, events, fred = r["quotes"], r.get("events") or [], r.get("fred") or {}
    macro_evs = [e["label"] for e in events if e["category"] == "macro"][:2]
    fed_r = fred.get("fed_rate") or {}
    pce = fred.get("core_pce_yoy") or {}
    macro_stat = ""
    if fed_r.get("ok"):
        macro_stat += f"Target Fed Funds di {fed_r['value']:.2f}% ({fed_r['date']}). "
    if pce.get("ok"):
        macro_stat += f"Core PCE YoY resmi FRED {pce['yoy']:.2f}%."

    secs = sorted([s for s in (r.get("sectors") or []) if s.get("pct") is not None], key=lambda x: x["pct"], reverse=True)
    sec_str = f"Sektor terkuat: {secs[0]['label']} ({_sg(secs[0]['pct'])}), terlemah: {secs[-1]['label']} ({_sg(secs[-1]['pct'])})." if len(secs) >= 2 else ""

    return [
        {
            "title": "Bank Sentral & Dinamika Makro",
            "body": (
                f"Tema utama berita saat ini: {', '.join(macro_evs) if macro_evs else 'penantian data makro dan arah suku bunga global'}. "
                f"{macro_stat}US10Y berada di {_px(q, 'us10y'):.3f}% dan DXY di {_px(q, 'dxy'):.2f} ({_sg(_p(q, 'dxy'))})."
                if _ok(q, "us10y") and _ok(q, "dxy") else macro_stat or "Pasar memantau kebijakan bank sentral utama."
            ),
        },
        {
            "title": "Wall Street, AI & Rotasi Sektor",
            "body": (
                f"S&P 500 di {_px(q, 'spx'):,.0f} ({_sg(_p(q, 'spx'))}), Nasdaq {_px(q, 'ndx'):,.0f} ({_sg(_p(q, 'ndx'))}), "
                f"Dow {_px(q, 'dji'):,.0f} ({_sg(_p(q, 'dji'))}), VIX {_px(q, 'vix'):.2f}. {sec_str}"
                if _ok(q, "spx") and _ok(q, "vix") else sec_str
            ),
        },
        {
            "title": "Komoditas Energi, Logam Mulia & Industri",
            "body": (
                f"Brent di ${_px(q, 'brent'):.2f}/bbl ({_sg(_p(q, 'brent'))}), Emas spot ${_px(q, 'gold'):,.1f}/oz ({_sg(_p(q, 'gold'))}), "
                f"dan Tembaga ${_px(q, 'copper'):.2f}/lb ({_sg(_p(q, 'copper'))})."
                if _ok(q, "brent") and _ok(q, "gold") else "Komoditas bergerak mengikuti arah USD dan prospek manufaktur."
            ),
        },
        {
            "title": "Pasar Aset Kripto 24/7",
            "body": (
                f"Bitcoin di ${_px(q, 'btc'):,.0f} ({_sg(_p(q, 'btc'))} 24J / {_sg(_p5(q, 'btc'))} 7H), "
                f"ETH ${_px(q, 'eth'):,.0f} ({_sg(_p(q, 'eth'))}), SOL ${_px(q, 'sol'):.2f} ({_sg(_p(q, 'sol'))}). "
                f"Crypto Fear & Greed: {r['fng'].get('value', 'n/a')} ({r['fng'].get('label', 'n/a')})."
                if _ok(q, "btc") else "Menunggu data kripto."
            ),
        },
        {
            "title": "Ekonomi Indonesia & IHSG",
            "body": (
                f"IHSG ditutup di {_px(q, 'ihsg'):,.0f} ({_sg(_p(q, 'ihsg'))}) dan kurs USD/IDR di Rp {_px(q, 'usdidr'):,.0f} ({_sg(_p(q, 'usdidr'))}). "
                f"Arus asing dipengaruhi DXY, imbal hasil US Treasury, serta perkembangan isu indeks global & harga komoditas ekspor."
                if _ok(q, "ihsg") and _ok(q, "usdidr") else "Pasar domestik mencermati stabilitas Rupiah dan arus dana asing."
            ),
        },
    ]


def _maybe_llm_enrich(payload: dict) -> dict | None:
    """Optional OpenAI-compatible LLM narrative enrichment when LLM_API_KEY is configured."""
    key = os.getenv("LLM_API_KEY")
    if not key:
        return None
    base = (os.getenv("LLM_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("LLM_MODEL") or "gpt-4o-mini"
    prompt = {
        "roro": payload["roro"],
        "events": [{"label": e["label"], "status": e["status"], "impacts": e["impacts"], "headline": (e["headlines"][0]["title"] if e["headlines"] else "")} for e in payload["events"][:5]],
        "quotes_summary": {k: {"price": v.get("price"), "pct": v.get("pct")} for k, v in payload["quotes"].items() if v.get("ok")},
    }
    try:
        r = requests.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "temperature": 0.2,
                "response_format": {"type": "json_object"},
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "Anda Chief Macro Strategist. Gunakan HANYA angka dari JSON input. "
                            "Kembalikan JSON dengan kunci 'regime_brief' (2 kalimat Bahasa Indonesia) "
                            "yang merangkum pemicu berita utama dan arah aset lintas pasar."
                        ),
                    },
                    {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
                ],
            },
            timeout=20,
        )
        r.raise_for_status()
        txt = r.json()["choices"][0]["message"]["content"]
        return json.loads(txt)
    except Exception:
        return None


def _build_flow_stages(report: dict, tz) -> tuple[list[dict], str]:
    """Build exact vertical arrow-flow (↓) sentiment chain matching user's executive format."""
    q = report["quotes"]
    fred = report.get("fred") or {}
    events = report.get("events") or []
    news = report.get("news") or []
    sc = report.get("stablecoins") or {}
    ecb = report.get("ecb_fx") or {}
    fng = report.get("fng") or {}
    secs = sorted([s for s in (report.get("sectors") or []) if s.get("pct") is not None], key=lambda x: x["pct"], reverse=True)

    now = dt.datetime.now(tz)
    date_hdr = f"(Update Perdagangan: {DAYS[now.weekday()]}, {now.day} {MONTHS[now.month - 1]} {now.year} · {now:%H:%M} WIB)"

    stages: list[dict] = []

    # Stage 1: Macro Driver / Inflation & Labor / Top News
    top_ev = events[0] if events else None
    cpi = fred.get("cpi_yoy") or {}
    pce = fred.get("core_pce_yoy") or {}
    unr = fred.get("unrate") or {}
    m_stats = []
    if cpi.get("ok"):
        m_stats.append(f"CPI AS {cpi['yoy']:.2f}% YoY")
    if pce.get("ok"):
        m_stats.append(f"Core PCE {pce['yoy']:.2f}% YoY")
    if unr.get("ok"):
        m_stats.append(f"Pengangguran {unr['value']:.1f}%")
    if top_ev:
        s1_head = top_ev["label"]
        s1_det = [top_ev["cause"]]
        if m_stats:
            s1_det.append("Benchmark FRED: " + " | ".join(m_stats))
        if top_ev.get("headlines"):
            h = top_ev["headlines"][0]
            s1_det.append(f"Sumber: «{_clean(h['title'])[:88]}» ({h['source']})")
    else:
        s1_head = "Dinamika Data Makro AS & Sentimen Lintas Aset"
        s1_det = [" | ".join(m_stats) if m_stats else "Pasar menantikan rilis data inflasi, PMI, dan ketenagakerjaan."]
    stages.append({"title": s1_head, "details": s1_det})

    # Stage 2: Central Bank & Official Fed Net Liquidity
    fed_r = fred.get("fed_rate") or {}
    nliq = fred.get("net_liquidity") or {}
    real_y = fred.get("real_yield_10y") or {}
    hy = fred.get("hy_spread") or {}
    cb_parts = []
    if fed_r.get("ok"):
        cb_parts.append(f"Fed Target {fed_r['value']:.2f}%")
    if real_y.get("ok"):
        cb_parts.append(f"Real Yield 10Y {real_y['value']:.2f}%")
    if hy.get("ok"):
        cb_parts.append(f"HY Spread {hy['value']*100:.0f} bps")
    liq_txt = (
        f"Fed Net Liquidity ${nliq['net_bil']/1000.0:.2f}T (Δ4M {nliq['chg_4w_bil']:+.1f}B · {nliq['state']})"
        if nliq.get("ok") else "Likuiditas bank sentral dipantau ketat"
    )
    cb_head = (
        f"Kebijakan Moneter & Likuiditas: {nliq['state']}"
        if nliq.get("ok") else "Arah Kebijakan The Fed / BOJ Mengunci Sentimen Pasar"
    )
    stages.append({"title": cb_head, "details": [liq_txt, " | ".join(cb_parts)] if cb_parts else [liq_txt]})

    # Stage 3: US 10Y Yield, Curve & Volatility
    bps = _bps(q)
    y_px = _px(q, "us10y")
    v_px = _px(q, "vix")
    v_p = _p(q, "vix")
    s2s10 = report.get("us_2s10s_bps")
    if y_px is not None:
        y_verb = "Melompat" if (bps or 0) >= 4 else ("Melonjak" if (bps or 0) >= 1 else ("Turun" if (bps or 0) <= -1 else "Stabil"))
        y_head = f"US 10-Year Yield {y_verb} {bps:+.1f} bps ke Level {y_px:.3f}%"
    else:
        y_head = "Imbal Hasil US Treasury & Volatilitas Pasar"
    y_det = []
    if s2s10 is not None:
        y_det.append(f"Kurva 2s10s: {s2s10:+.1f} bps | VIX: {v_px:.2f} ({_sg(v_p)})" if v_px is not None else f"Kurva 2s10s: {s2s10:+.1f} bps")
    elif v_px is not None:
        y_det.append(f"Indeks Ketakutan VIX di {v_px:.2f} ({_sg(v_p)})")
    stages.append({"title": y_head, "details": y_det or ["Pasar obligasi menakar proyeksi suku bunga ke depan."]})

    # Stage 4: Dollar & Commodities (Gold + Oil with roll guard + Copper)
    d_px, d_p = _px(q, "dxy"), _p(q, "dxy")
    g_px, g_p = _px(q, "gold"), _p(q, "gold")
    b_px, b_p = _px(q, "brent"), _p(q, "brent")
    w_px, w_p = _px(q, "wti"), _p(q, "wti")
    d_verb = "Menguat" if (d_p or 0) > 0.2 else ("Melemah" if (d_p or 0) < -0.2 else "Stabil")
    c_head = (
        f"Dolar AS {d_verb} (DXY {d_px:.2f} / {_sg(d_p)}) Menggerakkan Komoditas"
        if d_px is not None else "Pergerakan Dolar AS & Instrumen Komoditas"
    )
    c_det = []
    if g_px is not None:
        g_verb = "menguat" if (g_p or 0) > 0.3 else ("melemah" if (g_p or 0) < -0.3 else "datar")
        c_det.append(f"Emas Spot {g_verb} {_sg(g_p)} ke level US$ {g_px:,.1f} / troy oz")
    if w_px is not None and b_px is not None:
        if b_p is not None and w_p is not None and b_p < -2.0 and w_p > 2.0:
            c_det.append(f"Minyak WTI melonjak {_sg(w_p)} ke US$ {w_px:.2f}/barel (Brent {b_px:.2f}, roll kontrak)")
        else:
            o_verb = "menguat" if (b_p or 0) > 0.5 else ("turun" if (b_p or 0) < -0.5 else "stabil")
            c_det.append(f"Minyak Brent {o_verb} {_sg(b_p)} ke US$ {b_px:.2f}/barel (WTI ${w_px:.2f})")
    if _ok(q, "copper"):
        c_det.append(f"Tembaga di US$ {_px(q, 'copper'):.2f}/lb ({_sg(_p(q, 'copper'))})")
    stages.append({"title": c_head, "details": c_det})

    # Stage 5: Wall Street & Sector Rotation
    spx_p, ndx_p, dji_p = _p(q, "spx"), _p(q, "ndx"), _p(q, "dji")
    avg_eq = sum(x for x in (spx_p, ndx_p, dji_p) if x is not None) / max(1, sum(1 for x in (spx_p, ndx_p, dji_p) if x is not None))
    eq_verb = "Menguat" if avg_eq > 0.25 else ("Tertekan" if avg_eq < -0.25 else "Ditutup Beragam")
    eq_head = f"Wall Street {eq_verb}: S&P 500 {_sg(spx_p)}, Nasdaq {_sg(ndx_p)}, Dow {_sg(dji_p)}"
    eq_det = []
    ai_bits = [f"{t} {_sg(_p(q, k))}" for t, k in (("Nvidia", "nvda"), ("Anthropic", "ant")) if _p(q, k) is not None]
    if ai_bits:
        eq_det.append("Pergerakan AI/Chip: " + ", ".join(ai_bits))
    if len(secs) >= 2:
        eq_det.append(f"Sektor terkuat: {secs[0]['label']} ({_sg(secs[0]['pct'])}), terlemah: {secs[-1]['label']} ({_sg(secs[-1]['pct'])})")
    hl_eq = _find_headline(news, [r"\bstock", r"\bnasdaq\b", r"\bnvidia\b", r"\bs&p\b", r"\bdow\b"], prefer_rule_id=("ai_tech_rally" if avg_eq >= 0 else "ai_tech_rout"))
    if hl_eq:
        eq_det.append(f"Berita terkait: «{hl_eq}»")
    stages.append({"title": eq_head, "details": eq_det})

    # Stage 6: Crypto & Stablecoin Liquidity
    btc_px, btc_p = _px(q, "btc"), _p(q, "btc")
    eth_p, sol_p = _p(q, "eth"), _p(q, "sol")
    c_verb = "Menguat" if (btc_p or 0) > 1.0 else ("Terkoreksi" if (btc_p or 0) < -1.0 else "Konsolidasi")
    cr_head = f"Pasar Kripto {c_verb}: Likuiditas & Sentimen ({fng['value']} {fng['label']})" if fng.get("ok") else f"Pasar Kripto {c_verb}"
    cr_det = []
    if sc.get("ok"):
        cr_det.append(f"Pasokan stablecoin global US$ {sc['total_bil']:.2f} Miliar (7H: {sc['delta_7d_bil']:+.2f}B / {sc['delta_7d_pct']:+.2f}%)")
    if btc_px is not None:
        cr_det.append(f"BTC ${_px(q, 'btc'):,.0f} ({_sg(btc_p)}), ETH {_sg(eth_p)}, SOL {_sg(sol_p)}")
    ctop = sorted([c for c in (report.get("crypto_top") or []) if c.get("symbol") not in {"BTC", "ETH", "SOL"}], key=lambda x: abs(x.get("pct_24h") or 0), reverse=True)
    if ctop:
        cr_det.append(f"Top mover 24J: {ctop[0]['symbol']} ({ctop[0]['pct_24h']:+.2f}%)")
    stages.append({"title": cr_head, "details": cr_det})

    # Stage 7: Indonesia Impact (IHSG & Rupiah)
    ihsg_px, ihsg_p = _px(q, "ihsg"), _p(q, "ihsg")
    idr_px, idr_p = _px(q, "usdidr"), _p(q, "usdidr")
    id_head = (
        f"Dampak ke Indonesia: IHSG {ihsg_px:,.0f} ({_sg(ihsg_p)}) & USD/IDR Rp {idr_px:,.0f}"
        if (ihsg_px and idr_px) else "Dampak ke Pasar Indonesia (IHSG & Rupiah)"
    )
    id_det = []
    if ecb.get("ok") and ecb.get("IDR"):
        id_det.append(f"Spot Rp {idr_px:,.0f} ({_sg(idr_p)}) · Ref Resmi ECB Rp {ecb['IDR']:,.0f} ({ecb['date']})")
    coal = fred.get("coal") or {}
    cpo = fred.get("cpo") or {}
    if coal.get("ok") and cpo.get("ok"):
        id_det.append(f"Komoditas ekspor (FRED {coal['date'][:7]}): Batubara ${coal['price']:,.1f}/t ({coal['pct']:+.1f}% m/m), CPO ${cpo['price']:,.1f}/t ({cpo['pct']:+.1f}% m/m)")
    stages.append({"title": id_head, "details": id_det or ["Pasar domestik memantau arus asing & stabilitas BI."]})

    blocks = []
    for st in stages:
        b = [st["title"]] + st["details"]
        blocks.append("\n".join(b))
    flow_text = f"GLOBAL Market Review\n{date_hdr}\n\n" + "\n↓\n".join(blocks)
    return stages, flow_text


def build_narrative(report: dict, tz) -> dict:
    """Assemble full dynamic narrative, vertical arrow-flow chain, action guide, and WhatsApp broadcast."""
    q = report["quotes"]
    roro = report["roro"]
    events = report.get("events") or []

    chains: list[dict] = []
    for ev in events:
        if ev["id"] in {
            "boj_hawkish", "boj_dovish", "fed_hawkish", "fed_dovish",
            "inflation_hot", "inflation_cool", "us_tariffs", "ism_jolts_strong", "yen_weakening_carry",
        }:
            chains.append(_event_to_chain(ev))
            break

    core_builders = [_chain_equities, _chain_rates_fx, _chain_oil, _chain_gold, _chain_crypto, _chain_indonesia]
    for fn in core_builders:
        c = fn(report)
        if c:
            chains.append(c)
        if len(chains) >= 7:
            break

    flow_stages, flow_text = _build_flow_stages(report, tz)

    if events and events[0].get("status") == "CONFIRMED":
        headline = events[0]["label"].upper()
    elif abs(_p(q, "spx") or 0) >= 1.2:
        headline = "WALL STREET MENGUAT TAJAM" if (_p(q, "spx") or 0) > 0 else "TEKANAN JUAL MELANDA WALL STREET"
    elif abs(_p(q, "btc") or 0) >= 3.0:
        headline = "BITCOIN MELONJAK" if (_p(q, "btc") or 0) > 0 else "KRIPTO TERTEKAN AKSI JUAL"
    else:
        headline = "SENTIMEN PASAR GLOBAL BERAGAM & SELEKTIF"

    spx_p = _p(q, "spx")
    btc_p = _p(q, "btc")
    dxy_p = _p(q, "dxy")
    top_ev_txt = ", ".join(e["label"] for e in events[:3]) if events else "dinamika suku bunga & aliran likuiditas"
    regime_brief = (
        f"Indeks RORO berada di {roro['score']:+d} ({roro['regime']}). "
        f"Narasi berita dominan: {top_ev_txt}. "
        f"S&P 500 {_sg(spx_p)}, DXY {_sg(dxy_p)}, dan Bitcoin {_sg(btc_p)}."
    )

    llm = _maybe_llm_enrich({"roro": roro, "events": events, "quotes": q})
    if llm and llm.get("regime_brief"):
        regime_brief = llm["regime_brief"]

    score = roro["score"]
    cal = report.get("calendar") or []
    btc_px = _px(q, "btc")
    au_px = _px(q, "gold")
    guide = [
        ("Saham / Ekuitas: " + (
            "Bias defensif; prioritaskan kas & sektor defensif, hindari saham bervaluasi mahal."
            if score <= -25 else
            ("Selektif ikuti momentum sektor terkuat dengan trailing stop ketat." if score >= 25 else "Wait & see; fokus pada kualitas fundamental.")
        )),
        f"Emas: {'Pantau stabilisasi di atas $' + f'{au_px * 0.98:,.0f}' if au_px else 'Tunggu konfirmasi support'} sebelum akumulasi bertahap.",
        f"Kripto: {'Pasang batas risiko di bawah $' + f'{btc_px * 0.95:,.0f}' if btc_px else 'Batasi leverage'} dan cermati berita likuiditas global (BOJ/Fed/ETF).",
        "Valas / IDR & IHSG: Pantau arah DXY & imbal hasil US Treasury; perhatikan saham perbankan & komoditas.",
        f"Agenda Penentu: {cal[0]['event']} ({cal[0]['when']} WIB)." if cal else "Pantau rilis data makro AS & pernyataan pejabat bank sentral.",
    ]

    tags = [ev["label"] for ev in events[:3]] or ["Cross-Asset Monitor", f"RORO {score:+d}"]

    wa_lines = [
        flow_text,
        "",
        SEP,
        f"🚦 *Rezim RORO:* {roro['emoji']} *{roro['regime']} ({score:+d})*",
        "🎯 *PANDUAN AKSI CEPAT:*",
    ]
    for g in guide:
        head_g, _, tail_g = g.partition(": ")
        wa_lines.append(f"• *{head_g}:* {tail_g}")
    wa_lines += [
        SEP,
        "_Sumber resmi: FRED (St. Louis Fed), Yahoo Finance, CoinGecko, DeFiLlama, Frankfurter (ECB), Finnhub, NewsAPI, RSS Penerbit. Bukan nasihat investasi._",
    ]

    return {
        "headline": headline,
        "regime_brief": regime_brief,
        "retrospective_1w": _build_retrospective(report),
        "pillars": _build_pillars(report),
        "chains": chains[:7],
        "flow_stages": flow_stages,
        "flow_text": flow_text,
        "action_guide": guide,
        "tags": tags,
        "wa_text": "\n".join(wa_lines),
    }
