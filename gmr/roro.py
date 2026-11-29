"""RORO (Risk-On / Risk-Off) index.

A transparent, rule-based heuristic: six weighted components, each scored in
[-100, +100], then summed. It is a decision aid, NOT a validated forecasting
model. Formulas are intentionally simple so they can be audited and tuned.
"""
from __future__ import annotations


def _clamp(x: float, lo: float = -100.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


def _pct(q: dict):
    return q.get("pct") if q.get("ok") else None


def _regime(score: float) -> tuple[str, str]:
    if score >= 50:
        return "RISK-ON KUAT", "🟢"
    if score >= 15:
        return "RISK-ON TAKTIKAL", "🟢"
    if score > -15:
        return "TIDAK MENENTU", "🟡"
    if score > -50:
        return "RISK-OFF", "🟠"
    return "EKSTREM RISK-OFF", "🔴"


def compute_roro(q: dict, fng: dict) -> dict:
    comps = []

    def add(name, weight, score, detail):
        comps.append(
            {
                "name": name,
                "weight": weight,
                "score": round(score),
                "contrib": round(weight * score / 100, 2),
                "detail": detail,
            }
        )

    # 1) US equities breadth/momentum: avg daily % of SPX/NDX/DJI, 4% move = full score
    eq = [p for p in (_pct(q["spx"]), _pct(q["ndx"]), _pct(q["dji"])) if p is not None]
    if eq:
        avg = sum(eq) / len(eq)
        add("US Equities", 20, _clamp(avg * 25), f"rata-rata SPX/IXIC/DJI {avg:+.2f}%")
    else:
        add("US Equities", 20, 0, "data tidak tersedia")

    # 2) Volatility: VIX level (20 neutral, each point = 8 pts)
    if q["vix"].get("ok"):
        v = q["vix"]["price"]
        add("Volatilitas (VIX)", 15, _clamp((20 - v) * 8), f"VIX {v:.2f}")
    else:
        add("Volatilitas (VIX)", 15, 0, "data tidak tersedia")

    # 3) Rates: level above 4.0% hurts risk, rising yield hurts further
    if q["us10y"].get("ok"):
        y = q["us10y"]["price"]
        bps = (q["us10y"].get("chg") or 0) * 100
        add("Suku Bunga (US10Y)", 15, _clamp(-(y - 4.0) * 40 - bps * 2), f"{y:.3f}% ({bps:+.1f} bps)")
    else:
        add("Suku Bunga (US10Y)", 15, 0, "data tidak tersedia")

    # 4) Dollar liquidity: stronger USD = risk-off
    d = _pct(q["dxy"])
    add("Dolar (DXY)", 15, _clamp(-d * 80) if d is not None else 0, f"DXY {d:+.2f}%" if d is not None else "data tidak tersedia")

    # 5) Real assets: copper (growth) and gold, daily %
    cu, au = _pct(q["copper"]), _pct(q["gold"])
    if cu is not None and au is not None:
        add("Komoditas", 15, _clamp(cu * 15 + au * 10), f"Cu {cu:+.2f}%, Au {au:+.2f}%")
    else:
        add("Komoditas", 15, 0, "data tidak tersedia")

    # 6) Crypto: BTC daily % + Fear&Greed deviation from 50
    btc = _pct(q["btc"])
    if btc is not None and fng.get("ok"):
        add("Crypto", 20, _clamp(btc * 15 + (fng["value"] - 50) * 1.5), f"BTC {btc:+.2f}%, F&G {fng['value']}")
    elif btc is not None:
        add("Crypto", 20, _clamp(btc * 15), f"BTC {btc:+.2f}% (F&G n/a)")
    else:
        add("Crypto", 20, 0, "data tidak tersedia")

    score = round(sum(c["contrib"] for c in comps))
    label, emoji = _regime(score)
    return {"score": score, "regime": label, "emoji": emoji, "components": comps}
