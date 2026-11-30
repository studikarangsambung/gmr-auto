"""Broadcast builder: WhatsApp/Telegram "MARKET FLASH ALERT" with a cause -> effect sentiment chain.

Everything is derived from the live report dict (quotes, monthly commodities, Fear & Greed,
RORO, headlines, calendar). Wording branches on direction/size of each move, so the narrative
changes whenever the data changes. It is a rule-based narrative: the SEBAB lines state the
macro driver the numbers imply and, when a matching headline exists, cite it. It does not
claim news causality that the data cannot show.
"""
from __future__ import annotations

import datetime as dt
import math
import re

SEP = "━" * 27
NUM = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣"]
DAYS = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
MONTHS = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus",
          "September", "Oktober", "November", "Desember"]

# typical daily % volatility, used to size a move (z = pct / vol)
VOL = {"spx": 1.0, "ndx": 1.3, "dji": 0.9, "vix": 8.0, "dxy": 0.4, "brent": 2.0, "wti": 2.0,
       "gold": 1.0, "copper": 1.5, "btc": 2.5, "eth": 3.0, "usdidr": 0.3, "ihsg": 1.0,
       "nikkei": 1.3, "hsi": 1.3, "nvda": 2.5, "ant": 4.0}


# ---------------------------------------------------------------- helpers
def _p(q, k):
    v = q.get(k) or {}
    return v.get("pct") if v.get("ok") else None


def _px(q, k):
    v = q.get(k) or {}
    return v.get("price") if v.get("ok") else None


def _bps(q):
    v = q.get("us10y") or {}
    return (v.get("chg") or 0) * 100 if v.get("ok") else None


def _z(q, k):
    if k == "us10y":
        b = _bps(q)
        return None if b is None else b / 5
    p = _p(q, k)
    return None if p is None else p / VOL[k]


def _clean(s: str) -> str:
    return re.sub(r"[*`_]", "", s).strip()


def _news(r, kws):
    for n in r.get("news", []):
        t = n["title"].lower()
        if any(k in t for k in kws):
            return _clean(n["title"])[:95]
    return None


def _verb(z, words):
    """words = (strong up, up, down, strong down)"""
    if z is None:
        return ""
    if z >= 2.5:
        return words[0]
    if z > 0:
        return words[1]
    if z <= -2.5:
        return words[3]
    return words[2]


def _sg(x, d=2):
    return f"{x:+.{d}f}%"


# ---------------------------------------------------------------- chains
def _c_equities(r):
    q = r["quotes"]
    ps = [x for x in (_p(q, "spx"), _p(q, "ndx"), _p(q, "dji")) if x is not None]
    if not ps:
        return None
    avg = sum(ps) / len(ps)
    up = avg > 0
    flat = abs(avg) < 0.3
    bps, d, v = _bps(q), _p(q, "dxy"), _p(q, "vix")
    idx = (f"S&P 500 {_sg(_p(q,'spx'))} ({_px(q,'spx'):,.0f}), Nasdaq {_sg(_p(q,'ndx'))} "
           f"({_px(q,'ndx'):,.0f}), Dow {_sg(_p(q,'dji'))} ({_px(q,'dji'):,.0f})")
    ai = [(t, _p(q, k)) for t, k in (("NVDA", "nvda"), ("ANT", "ant")) if _p(q, k) is not None]
    ai_txt = ", ".join(f"`{t}` {_sg(p)}" for t, p in ai)

    if flat:
        title = f"Wall Street Terbelah: S&P 500 {_sg(_p(q,'spx'))} ke {_px(q,'spx'):,.0f}"
    elif up:
        title = f"Wall Street Menguat: S&P 500 {_sg(_p(q,'spx'))} ke {_px(q,'spx'):,.0f}"
    else:
        title = f"Wall Street Tertekan: S&P 500 {_sg(_p(q,'spx'))} ke {_px(q,'spx'):,.0f}"

    if not up and bps is not None and bps >= 3:
        cause = f"Yield US10Y naik {bps:.1f} bps ke {_px(q,'us10y'):.3f}% menaikkan biaya modal dan menekan valuasi saham growth/AI. {idx}."
    elif not up and d is not None and d >= 0.3:
        cause = f"Dolar menguat (DXY {_sg(d)}) membuat investor global memangkas eksposur saham. {idx}."
    elif up and bps is not None and bps <= -3:
        cause = f"Yield US10Y turun {abs(bps):.1f} bps ke {_px(q,'us10y'):.3f}% meringankan beban valuasi saham. {idx}."
    elif ai and abs(sum(p for _, p in ai) / len(ai)) >= 2:
        cause = f"Rotasi saham AI/semikonduktor memimpin arah indeks ({ai_txt}). {idx}."
    else:
        cause = f"{'Aksi beli selektif' if up else 'Aksi ambil untung/penurunan eksposur'} tanpa pemicu makro tunggal yang dominan. {idx}."
    hl = _news(r, ["stock", "nasdaq", "wall street", "nvidia", "dow", "s&p", "ai "])
    if hl:
        cause += f" Headline terkait: «{hl}»."

    vtxt = f"VIX {_px(q,'vix'):.1f} ({_sg(v,1)})" if v is not None else "VIX n/a"
    if flat:
        effect = f"Pasar menunggu katalis berikutnya; {ai_txt or 'saham teknologi'} menjadi penentu arah. {vtxt}."
    elif up:
        effect = f"Short-covering dan beli saat harga turun menopang indeks{(' ('+ai_txt+')') if ai_txt else ''}; volatilitas {'mereda' if (v or 0) < 0 else 'belum sepenuhnya turun'}. {vtxt}."
    else:
        effect = f"Selera risiko turun dan manajer dana mengurangi eksposur{(' ('+ai_txt+')') if ai_txt else ''}; hedging meningkat. {vtxt}."
    return {"sig": abs(avg) / 1.0 + 0.5, "title": title, "cause": cause, "effect": effect}


def _c_vix(r):
    q = r["quotes"]
    v, vp, spx = _px(q, "vix"), _p(q, "vix"), _p(q, "spx")
    if v is None or vp is None:
        return None
    word = "Meroket" if vp >= 10 else "Naik" if vp > 2 else "Anjlok" if vp <= -10 else "Turun" if vp < -2 else "Stabil"
    zone = " (zona panik, di atas 25)" if v >= 25 else " (di bawah 20, tenang)" if v < 20 else " (waspada, 20-25)"
    title = f"VIX {word} ke {v:.1f}{zone}"
    if vp > 0:
        cause = f"Permintaan opsi put dan hedging naik ({_sg(vp,1)}) di tengah pergerakan S&P 500 {_sg(spx) if spx is not None else 'n/a'}."
    else:
        cause = f"Tekanan jual mereda dan hedging dilepas ({_sg(vp,1)}) setelah S&P 500 {_sg(spx) if spx is not None else 'n/a'}."
    if v >= 25:
        effect = "Risiko margin call dan likuidasi lintas aset (*cross-asset selling*) meningkat; ayunan harga harian membesar."
    elif v >= 20:
        effect = "Volatilitas masih di atas normal; reli maupun koreksi rawan berbalik arah."
    else:
        effect = "Lingkungan volatilitas rendah mendukung strategi beli saat koreksi dan *carry trade*."
    return {"sig": abs(vp) / 8 + (2 if v >= 25 else 0.3), "title": title, "cause": cause, "effect": effect}


def _c_rates_usd(r):
    q = r["quotes"]
    y, bps, d, dx = _px(q, "us10y"), _bps(q), _p(q, "dxy"), _px(q, "dxy")
    if y is None or d is None:
        return None
    title = f"Yield US10Y {y:.3f}% ({(bps or 0):+.1f} bps) & Dolar DXY {dx:.2f} ({_sg(d)})"
    if (bps or 0) >= 3:
        cause = f"Imbal hasil obligasi AS naik {bps:.1f} bps; pasar memperhitungkan Fed yang lebih lama/lebih ketat."
    elif (bps or 0) <= -3:
        cause = f"Imbal hasil turun {abs(bps):.1f} bps: permintaan aset aman atau ekspektasi pelonggaran meningkat."
    else:
        cause = "Imbal hasil relatif stabil; pasar menunggu data dan sinyal Fed berikutnya."
    ev = next((c for c in r.get("calendar", []) if c.get("ccy") == "USD"), None)
    if ev:
        cause += f" Katalis terdekat: {ev['event']} ({ev['when']} WIB)."
    hl = _news(r, ["fed", "yield", "treasury", "inflation", "rate hike", "tariff"])
    if hl:
        cause += f" Headline terkait: «{hl}»."
    if d > 0.15:
        usd = "Dolar menguat menekan emas, kripto, dan mata uang negara berkembang (termasuk Rupiah)."
    elif d < -0.15:
        usd = "Dolar melemah memberi ruang bagi emas, kripto, dan mata uang negara berkembang."
    else:
        usd = "Dolar relatif datar."
    if (bps or 0) >= 3:
        effect = f"Biaya modal naik: menekan valuasi saham growth/teknologi dan obligasi berdurasi panjang. {usd}"
    elif (bps or 0) <= -3:
        effect = f"Biaya modal turun: meringankan valuasi saham growth/teknologi. {usd}"
    else:
        effect = f"{usd} Arah aset berisiko lebih ditentukan sentimen ekuitas dan data berikutnya."
    return {"sig": max(abs(bps or 0) / 5, abs(d) / 0.4), "title": title, "cause": cause, "effect": effect}


def _c_gold(r):
    q = r["quotes"]
    g, px, d, y = _p(q, "gold"), _px(q, "gold"), _p(q, "dxy"), _px(q, "us10y")
    if g is None:
        return None
    word = _verb(g / VOL["gold"], ("Melonjak", "Menguat", "Melemah", "Anjlok"))
    title = f"Emas Spot {word} ke ${px:,.0f}/oz ({_sg(g)})"
    if g < 0:
        cause = (f"Dolar {'menguat' if (d or 0) > 0 else 'stabil'} (DXY {_sg(d or 0)}) dan yield {y:.3f}% menaikkan biaya peluang memegang emas; "
                 "likuidasi margin call turut menekan.")
    else:
        d_txt = "dolar melemah" if (d or 0) < -0.15 else "di tengah penguatan dolar" if (d or 0) > 0.15 else "dolar relatif datar"
        cause = f"Pemulihan harga mengindikasikan aksi beli saat harga turun (*dip-buying*) {d_txt} (DXY {_sg(d or 0)})."
    hl = _news(r, ["gold"])
    if hl:
        cause += f" Headline terkait: «{hl}»."
    sup = math.floor(px * 0.985 / 50) * 50
    if g < 0:
        effect = f"Emas belum berfungsi sebagai safe haven jangka pendek; support terdekat sekitar ${sup:,.0f}."
    else:
        effect = f"Permintaan lindung nilai pulih; selama bertahan di atas ${sup:,.0f}, tren pemulihan berlanjut."
    return {"sig": abs(g) / 1.0, "title": title, "cause": cause, "effect": effect}


def _c_oil(r):
    q = r["quotes"]
    b, px, w, wpx = _p(q, "brent"), _px(q, "brent"), _p(q, "wti"), _px(q, "wti")
    if b is None:
        return None
    title = f"Minyak Brent {'Naik' if b > 0 else 'Turun'} ke ${px:.2f}/bbl ({_sg(b)})"
    wtxt = f" WTI ${wpx:.2f} ({_sg(w)})." if w is not None else ""
    hl = _news(r, ["oil", "crude", "hormuz", "opec", "brent"])
    if b > 0:
        cause = f"Kenaikan harga mengisyaratkan premi risiko pasokan/geopolitik meningkat atau stok menipis.{wtxt}"
    else:
        cause = f"Penurunan harga mengisyaratkan ekspektasi pasokan lebih longgar dan premi risiko berkurang.{wtxt}"
    if hl:
        cause += f" Headline terkait: «{hl}»."
    if b > 0:
        effect = "Ekspektasi inflasi energi naik, mempersempit ruang pelonggaran moneter; saham energi diuntungkan."
    else:
        effect = "Tekanan inflasi energi mereda: positif bagi importir BBM dan prospek inflasi global; saham energi tertekan."
    return {"sig": abs(b) / 2.0, "title": title, "cause": cause, "effect": effect}


def _c_copper(r):
    q = r["quotes"]
    c, px = _p(q, "copper"), _px(q, "copper")
    if c is None:
        return None
    word = _verb(c / VOL["copper"], ("Melesat", "Naik", "Turun", "Anjlok"))
    title = f"Tembaga {word} ke ${px:.2f}/lb ({_sg(c)})"
    cause = f"Tembaga sebagai barometer permintaan industri bergerak {_sg(c)}."
    hl = _news(r, ["tariff", "copper"])
    if hl:
        cause += f" Headline terkait: «{hl}»."
    m = r.get("monthly", {})
    coal, cpo = m.get("coal", {}), m.get("cpo", {})
    mtxt = ""
    if coal.get("ok") and cpo.get("ok"):
        mon = dt.datetime.strptime(coal["date"], "%Y-%m-%d").strftime("%b-%Y")
        mtxt = (f" Komoditas ekspor Indonesia (rata-rata {mon}): batubara ${coal['price']:,.0f}/t ({_sg(coal['pct'],1)} m/m), "
                f"CPO ${cpo['price']:,.0f}/t ({_sg(cpo['pct'],1)} m/m).")
    effect = f"Sinyal prospek pertumbuhan global {'membaik' if c > 0 else 'memburuk'}.{mtxt}"
    return {"sig": abs(c) / 1.5, "title": title, "cause": cause, "effect": effect}


def _c_crypto(r):
    q, f = r["quotes"], r.get("fng", {})
    b, px = _p(q, "btc"), _px(q, "btc")
    if b is None:
        return None
    word = _verb(b / VOL["btc"], ("Melonjak", "Menguat", "Melemah", "Anjlok"))
    title = f"Bitcoin {word} ke ${px:,.0f} ({_sg(b)})"
    fng = f"Fear & Greed {f['value']} ({f['label']})" if f.get("ok") else "Fear & Greed n/a"
    d, bps = _p(q, "dxy") or 0, _bps(q) or 0
    liq = "likuiditas global mengetat (dolar/yield naik)" if (d > 0.15 or bps > 3) else "tekanan likuiditas dari dolar/yield tidak dominan"
    cause = f"{fng}; {liq}."
    hl = _news(r, ["bitcoin", "btc", "crypto", "ether", "etf"])
    if hl:
        cause += f" Headline terkait: «{hl}»."
    sup, res = math.floor(px * 0.97 / 1000) * 1000, math.ceil(px * 1.03 / 1000) * 1000
    alts = ", ".join(f"{t} {_sg(_p(q,k))}" for t, k in (("ETH", "eth"), ("SOL", "sol")) if _p(q, k) is not None)
    effect = f"Level kunci: support ${sup:,.0f}, resistance ${res:,.0f}. Altcoin: {alts or 'n/a'}."
    fv = f.get("value", 50) if f.get("ok") else 50
    return {"sig": abs(b) / 2.5 + max(0, (30 - fv) / 30), "title": title, "cause": cause, "effect": effect}


def _c_indonesia(r):
    q = r["quotes"]
    idr, ih = _px(q, "usdidr"), _px(q, "ihsg")
    if idr is None or ih is None:
        return None
    ip, d, y = _p(q, "ihsg") or 0, _p(q, "dxy") or 0, _px(q, "us10y")
    title = f"Dampak ke Indonesia: Rupiah Rp {idr:,.0f}/USD & IHSG {ih:,.0f} ({_sg(ip)})"
    cause = f"DXY {_sg(d)} dan yield US10Y {y:.3f}% menentukan arus modal ke pasar berkembang."
    asia = ", ".join(f"{t} {_sg(_p(q,k))}" for t, k in (("Nikkei", "nikkei"), ("Hang Seng", "hsi")) if _p(q, k) is not None)
    if asia:
        cause += f" Bursa Asia: {asia}."
    hl = _news(r, ["indonesia", "rupiah", "jakarta"])
    if hl:
        cause += f" Headline terkait: «{hl}»."
    idr_p = _p(q, "usdidr") or 0
    fx = "Rupiah tertekan" if idr_p > 0.3 else "Rupiah relatif terjaga" if abs(idr_p) <= 0.3 else "Rupiah menguat"
    eq = "IHSG menguat, arus asing cenderung positif" if ip > 0.5 else "IHSG melemah, risiko net sell asing" if ip < -0.5 else "IHSG bergerak terbatas, arus asing selektif"
    effect = f"{fx} ({_sg(idr_p)}); {eq}. Emiten batubara/CPO mengikuti harga komoditas."
    return {"sig": 0, "title": title, "cause": cause, "effect": effect}


POOL = (_c_equities, _c_vix, _c_rates_usd, _c_gold, _c_oil, _c_copper, _c_crypto)


# ---------------------------------------------------------------- title / tags / actions
def _title(r):
    q = r["quotes"]
    cands = []
    eq = [x for x in (_z(q, "spx"), _z(q, "ndx"), _z(q, "dji")) if x is not None]
    if eq:
        cands.append((abs(sum(eq) / len(eq)), sum(eq) / len(eq), "WALL STREET", ("MELONJAK", "MENGUAT", "MELEMAH", "ANJLOK")))
    for k, name, words in (("gold", "EMAS", ("MELONJAK", "MENGUAT", "MELEMAH", "ANJLOK")),
                           ("btc", "BITCOIN", ("MELONJAK", "MENGUAT", "MELEMAH", "ANJLOK")),
                           ("brent", "MINYAK BRENT", ("MELONJAK", "NAIK", "TURUN", "ANJLOK")),
                           ("copper", "TEMBAGA", ("MELESAT", "NAIK", "TURUN", "ANJLOK")),
                           ("vix", "VIX", ("MELEDAK", "NAIK", "TURUN", "AMBLES")),
                           ("dxy", "DOLAR AS", ("MELONJAK", "MENGUAT", "MELEMAH", "ANJLOK"))):
        z = _z(q, k)
        if z is not None:
            cands.append((abs(z), z, name, words))
    cands.sort(key=lambda c: -c[0])
    parts = [f"{n} {_verb(z, w)}" for _, z, n, w in cands[:2]]
    return " & ".join(parts) if parts else "RINGKASAN PASAR GLOBAL"


def _tags(r):
    q, ro, f = r["quotes"], r["roro"], r.get("fng", {})
    t = []
    eq = [x for x in (_p(q, "spx"), _p(q, "ndx"), _p(q, "dji")) if x is not None]
    if eq:
        a = sum(eq) / len(eq)
        t.append((abs(a), "Reli Ekuitas AS" if a > 0.3 else "Aksi Jual Ekuitas AS" if a < -0.3 else "Ekuitas AS Terbelah"))
    ai = [x for x in (_p(q, "nvda"), _p(q, "ant")) if x is not None]
    if ai:
        a = sum(ai) / len(ai)
        t.append((abs(a) / 2.5, "Rotasi AI/Chip Menguat" if a > 0 else "Tekanan AI/Chip"))
    v = _px(q, "vix")
    if v is not None:
        t.append((abs(_p(q, "vix") or 0) / 8 + (2 if v >= 25 else 0), f"VIX {'Panik' if v >= 25 else 'Waspada' if v >= 20 else 'Tenang'} ({v:.0f})"))
    d = _p(q, "dxy")
    if d is not None:
        t.append((abs(d) / 0.4, "Dolar Menguat" if d > 0 else "Dolar Melemah"))
    b = _bps(q)
    if b is not None:
        t.append((abs(b) / 5, f"Yield US10Y {_px(q,'us10y'):.2f}% {'Naik' if b > 0 else 'Turun'}"))
    g = _p(q, "gold")
    if g is not None:
        t.append((abs(g), "Emas Rebound" if g > 0 else "Emas Tertekan"))
    if f.get("ok"):
        t.append(((50 - f["value"]) / 25 if f["value"] < 50 else 0, f"Crypto {f['label']}"))
    t.sort(key=lambda x: -x[0])
    return [x[1] for x in t[:3]]


def _actions(r):
    q, ro = r["quotes"], r["roro"]
    s = ro["score"]
    a = []
    if s <= -50:
        a.append("• *Saham / Ekuitas:* Hindari menangkap pisau jatuh (*don't catch a falling knife*). Pertahankan porsi kas tinggi.")
    elif s <= -15:
        a.append("• *Saham / Ekuitas:* Bias defensif; kurangi leverage dan eksposur saham bervaluasi tinggi.")
    elif s < 15:
        a.append("• *Saham / Ekuitas:* Rezim tidak menentu; selektif, tunggu konfirmasi arah sebelum menambah posisi.")
    else:
        a.append("• *Saham / Ekuitas:* Bias beli saat koreksi dengan stop ketat; hindari mengejar harga (FOMO).")
    gp, g = _px(q, "gold"), _p(q, "gold")
    if gp is not None:
        sup = math.floor(gp * 0.985 / 50) * 50
        a.append(f"• *Emas:* {'Tahan pembelian hingga terbentuk pola stabil di atas support' if (g or 0) < 0 else 'Pertahankan posisi swing dengan batas risiko di'} ${sup:,.0f}.")
    bp = _px(q, "btc")
    if bp is not None:
        stop = math.floor(bp * 0.97 / 1000) * 1000
        a.append(f"• *Kripto:* Pasang stop-loss ketat di bawah ${stop:,.0f} bagi posisi swing BTC.")
    if (_p(q, "usdidr") or 0) > 0.3 or (_p(q, "dxy") or 0) > 0.3:
        a.append("• *Valas / IDR:* Kurangi eksposur aset rupiah yang sensitif suku bunga; pantau intervensi BI.")
    else:
        a.append("• *Valas / IDR:* Rupiah relatif terjaga; tetap pantau DXY dan yield US10Y sebagai pemicu tekanan.")
    ev = next((c for c in r.get("calendar", []) if c.get("ccy") == "USD"), None)
    if ev:
        a.append(f"• *Agenda Penentu:* {ev['event']} ({ev['when']} WIB).")
    return a


# ---------------------------------------------------------------- main
def build_broadcast(r: dict) -> dict:
    now = dt.datetime.fromisoformat(r["generated_at"])
    h = now.hour
    part = "Pagi" if 4 <= h < 11 else "Siang" if 11 <= h < 15 else "Sore" if 15 <= h < 18 else "Malam"
    ro = r["roro"]
    icon = "🚨" if ro["score"] <= -15 else "🚀" if ro["score"] >= 15 else "📊"

    pool_res = [(fn, self_try(fn, r)) for fn in POOL]
    pool = sorted((c for _, c in pool_res if c), key=lambda c: -c["sig"])
    chains = pool[:6]
    crypto = next((c for fn, c in pool_res if fn is _c_crypto and c), None)
    if crypto and crypto not in chains:  # crypto is part of the standard format: always show it
        chains[-1] = crypto
    ind = self_try(_c_indonesia, r)
    if ind:
        chains.append(ind)

    lines = [
        f"{icon} *MARKET FLASH ALERT: {_title(r)}* {icon}",
        f"*{DAYS[now.weekday()]} {part}, {now.day} {MONTHS[now.month - 1]} {now.year} | Tim Riset Makro Institusional*",
        "",
        f"Rezim Pasar: {ro['emoji']} *{ro['regime']} (Indeks RORO: {ro['score']:+d})*",
        f"Sentimen: *{' | '.join(_tags(r))}*",
        "",
        SEP,
        "🔗 *RANTAI SENTIMEN GLOBAL (SEBAB ➔ AKIBAT)*",
        SEP,
    ]
    for i, c in enumerate(chains):
        lines += ["", f"{NUM[i]} *{c['title']}*", f"➔ *SEBAB:* {c['cause']}", f"➔ *AKIBAT:* {c['effect']}"]
    lines += ["", SEP, "🎯 *PANDUAN AKSI CEPAT:*"] + _actions(r) + [
        SEP, "_Data live: Yahoo Finance, FRED, alternative.me, RSS. Narasi disusun otomatis (rule-based) dari data. Bukan nasihat investasi._"]
    return {"wa": "\n".join(lines), "chains": chains, "tags": _tags(r), "title": _title(r)}


def self_try(fn, r):
    try:
        return fn(r)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None
