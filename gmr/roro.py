"""Quantitative Risk-On / Risk-Off (RORO) Index engine [-100, +100]."""
from __future__ import annotations


def _clamp(x: float, lo: float = -100.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


def _pct(q: dict) -> float | None:
    return q.get("pct") if q and q.get("ok") else None


def _regime(score: float) -> tuple[str, str]:
    if score <= -60:
        return "Ekstrem Risk-Off / Kapitulasi", "🔴"
    if score <= -25:
        return "Risk-Off / Rotasi Defensif", "🔴"
    if score < 25:
        return "Netral / Transisi", "🟡"
    if score < 60:
        return "Risk-On Taktikal", "🟢"
    return "Ekstrem Risk-On", "🟢"


def compute_roro(quotes: dict, fng: dict, us_2s10s_bps: float | None = None) -> dict:
    """Compute weighted 6-pillar RORO score from live market quotes & Fear & Greed."""
    comps: list[dict] = []

    def add(name: str, weight: int, raw: float, detail: str) -> None:
        s = round(_clamp(raw))
        comps.append({
            "name": name,
            "weight": weight,
            "score": s,
            "contrib": round(s * weight / 100.0, 2),
            "detail": detail,
        })

    # 1) US Equities (20%): index avg daily % + defensive vs cyclical ETF spread
    eq = [p for p in (_pct(quotes.get("spx")), _pct(quotes.get("ndx")), _pct(quotes.get("dji"))) if p is not None]
    xlk, xly = _pct(quotes.get("xlk")), _pct(quotes.get("xly"))
    xlv, xlp = _pct(quotes.get("xlv")), _pct(quotes.get("xlp"))
    rot_tilt = 0.0
    if None not in (xlk, xly, xlv, xlp):
        rot_tilt = ((xlk + xly) / 2.0 - (xlv + xlp) / 2.0) * 10.0
    if eq:
        avg_eq = sum(eq) / len(eq)
        add("US Equities", 20, avg_eq * 35.0 + rot_tilt, f"avg indeks {avg_eq:+.2f}%, rotasi {rot_tilt / 10.0:+.2f}%")
    else:
        add("US Equities", 20, 0.0, "data tidak tersedia")

    # 2) Volatility / VIX (15%)
    vix = quotes.get("vix") or {}
    if vix.get("ok"):
        vix_p = vix["price"]
        vp = vix.get("pct") or 0.0
        add("Volatilitas (VIX)", 15, (20.0 - vix_p) * 6.0 - vp * 2.0, f"VIX {vix_p:.2f} ({vp:+.1f}%)")
    else:
        add("Volatilitas (VIX)", 15, 0.0, "data tidak tersedia")

    # 3) Rates & Yield Curve (15%)
    us10y = quotes.get("us10y") or {}
    if us10y.get("ok"):
        bps = (us10y.get("chg") or 0.0) * 100.0
        lvl = us10y["price"]
        level_pen = max(0.0, (lvl - 4.50)) * 40.0
        curve_pen = 15.0 if (us_2s10s_bps is not None and us_2s10s_bps < 0) else 0.0
        raw_rate = -bps * 5.0 - level_pen - curve_pen
        c_txt = f", 2s10s {us_2s10s_bps:+.0f} bps" if us_2s10s_bps is not None else ""
        add("Rates & Yield Curve", 15, raw_rate, f"US10Y {lvl:.3f}% ({bps:+.1f} bps{c_txt})")
    else:
        add("Rates & Yield Curve", 15, 0.0, "data tidak tersedia")

    # 4) FX & Liquidity (DXY + Yen Carry proxy) (15%)
    dxy_p = _pct(quotes.get("dxy"))
    jpy_p = _pct(quotes.get("usdjpy"))
    if dxy_p is not None:
        yen_pen = (jpy_p * 25.0) if (jpy_p is not None and jpy_p <= -0.5) else 0.0
        jpy_txt = f", JPY {jpy_p:+.2f}%" if jpy_p is not None else ""
        add("FX & Likuiditas", 15, -dxy_p * 75.0 + yen_pen, f"DXY {dxy_p:+.2f}%{jpy_txt}")
    else:
        add("FX & Likuiditas", 15, 0.0, "data tidak tersedia")

    # 5) Commodities & Real Assets (15%)
    cu_p = _pct(quotes.get("copper"))
    au_p = _pct(quotes.get("gold"))
    br_p = _pct(quotes.get("brent"))
    spx_p = _pct(quotes.get("spx"))
    if cu_p is not None and au_p is not None:
        stag_pen = -15.0 if (br_p is not None and br_p > 2.0 and spx_p is not None and spx_p < 0) else 0.0
        add("Komoditas", 15, cu_p * 15.0 + au_p * 8.0 + stag_pen, f"Cu {cu_p:+.2f}%, Au {au_p:+.2f}%")
    else:
        add("Komoditas", 15, 0.0, "data tidak tersedia")

    # 6) Crypto & Sentiment (20%)
    btc_p = _pct(quotes.get("btc"))
    if btc_p is not None and fng.get("ok"):
        fg = fng["value"]
        add("Crypto & Sentimen", 20, btc_p * 15.0 + (fg - 50.0) * 1.4, f"BTC {btc_p:+.2f}%, F&G {fg}")
    elif btc_p is not None:
        add("Crypto & Sentimen", 20, btc_p * 15.0, f"BTC {btc_p:+.2f}% (F&G n/a)")
    else:
        add("Crypto & Sentimen", 20, 0.0, "data tidak tersedia")

    score = round(sum(c["contrib"] for c in comps))
    label, emoji = _regime(score)
    return {"score": score, "regime": label, "emoji": emoji, "components": comps}
