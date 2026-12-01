"""Dynamic scenario matrix & 1-week quantitative asset projections."""
from __future__ import annotations

import math

PROJ_SPECS = [
    ("spx", "S&P 500", "{:,.0f}", 0.012, 0.045, "Ekuitas AS"),
    ("dji", "Dow Jones", "{:,.0f}", 0.010, 0.040, "Blue-Chip AS"),
    ("ndx", "Nasdaq Comp", "{:,.0f}", 0.016, 0.060, "Teknologi & AI"),
    ("nvda", "Nvidia (NVDA)", "${:,.2f}", 0.030, 0.120, "Semikonduktor"),
    ("btc", "Bitcoin (BTC)", "${:,.0f}", 0.025, 0.095, "Kripto Utama"),
    ("gold", "Emas (XAU/USD)", "${:,.0f}", 0.012, 0.050, "Logam Mulia"),
    ("brent", "Brent Crude", "${:,.2f}", 0.020, 0.075, "Energi Global"),
    ("usdidr", "USD/IDR", "Rp {:,.0f}", 0.005, 0.020, "Kurs Domestik"),
    ("ihsg", "IHSG (IDX)", "{:,.0f}", 0.010, 0.040, "Saham RI"),
]


def _event_bias_for(key: str, events: list[dict]) -> tuple[int, str | None]:
    asset_aliases = {
        "spx": ("S&P 500", "Ekuitas"),
        "dji": ("Dow", "Ekuitas", "Defensif"),
        "ndx": ("Nasdaq", "Ekuitas"),
        "nvda": ("Nasdaq", "Chip", "AI"),
        "btc": ("BTC", "Kripto"),
        "gold": ("Emas",),
        "brent": ("Brent/WTI",),
        "usdidr": ("USD/IDR",),
        "ihsg": ("IHSG",),
    }.get(key, ())
    score = 0
    note = None
    for ev in events or []:
        for imp in ev.get("impacts") or []:
            if any(a.lower() in imp["asset"].lower() for a in asset_aliases):
                if imp["bias"] == "BULLISH":
                    score += 1
                    note = note or imp["note"]
                elif imp["bias"] == "BEARISH":
                    score -= 1
                    note = note or imp["note"]
    return score, note


def build_projections(quotes: dict, roro: dict, events: list[dict]) -> list[dict]:
    """Compute volatility-scaled 1-week range and tactical bias for 9 core assets."""
    roro_score = (roro or {}).get("score", 0)
    out = []
    for key, label, fmt, min_band, max_band, group in PROJ_SPECS:
        q = quotes.get(key) or {}
        if not q.get("ok"):
            continue
        px = float(q["price"])
        vol = q.get("vol_20d")
        half = (vol * math.sqrt(5.0) / 100.0) if vol else (min_band * 1.6)
        half = max(min_band, min(max_band, half))

        ev_tilt, ev_note = _event_bias_for(key, events)
        pct_1d = q.get("pct") or 0.0
        pct_5d = q.get("pct_5d") or 0.0

        # For USD/IDR, higher number = weaker Rupiah (risk-off moves IDR higher)
        if key == "usdidr":
            dir_score = (-roro_score / 40.0) + (pct_1d * 0.5)
            skew = max(-0.35, min(0.35, dir_score * 0.15))
            bias = "RUPAH TERTEKAN" if pct_1d > 0.25 or roro_score <= -30 else (
                "RUPAH MENGUAT" if pct_1d < -0.25 or roro_score >= 30 else "STABIL-TERKAWAL"
            )
        else:
            dir_score = (roro_score / 40.0) + (ev_tilt * 0.7) + (pct_1d * 0.25) + (pct_5d * 0.1)
            skew = max(-0.35, min(0.35, dir_score * 0.15))
            if dir_score >= 1.0:
                bias = "BULLISH TAKTIKAL"
            elif dir_score <= -1.0:
                bias = "BEARISH / DEFENSIF"
            elif abs(pct_1d) > 1.8:
                bias = "VOLATIL / KONSOLIDASI"
            else:
                bias = "NETRAL-SELEKTIF"

        lo = px * (1.0 - half * (1.0 - skew))
        hi = px * (1.0 + half * (1.0 + skew))
        default_note = ev_note or (
            f"Tren 5H {pct_5d:+.2f}%, rentang berbasis volatilitas 20H ({vol:.2f}%/hari)"
            if vol is not None else "Rentang berbasis rentang defensif standar"
        )
        out.append({
            "key": key,
            "label": label,
            "group": group,
            "current": fmt.format(px),
            "pct_1d": q.get("pct"),
            "pct_5d": q.get("pct_5d"),
            "range": f"{fmt.format(lo)} – {fmt.format(hi)}",
            "bias": bias,
            "note": default_note,
        })
    return out


def build_scenarios(quotes: dict, roro: dict, calendar: list[dict], events: list[dict]) -> list[dict]:
    """Build 3-scenario macro matrix anchored on nearest high-impact catalyst."""
    high_cal = [c for c in (calendar or []) if c.get("impact") == "High"]
    catalyst = (
        f"{high_cal[0]['event']} ({high_cal[0]['ccy']}, {high_cal[0]['when']} WIB)"
        if high_cal else "Data makro AS, arah suku bunga bank sentral (Fed/BOJ) & sentimen AI"
    )
    score = (roro or {}).get("score", 0)
    if score <= -35:
        probs = (50, 35, 15)
    elif score >= 25:
        probs = (50, 20, 30)
    else:
        probs = (55, 25, 20)

    def _band(k, lo_m, hi_m, fmt):
        q = quotes.get(k) or {}
        if not q.get("ok"):
            return "n/a"
        p = float(q["price"])
        return f"{fmt.format(p * lo_m)}–{fmt.format(p * hi_m)}"

    top_ev = events[0]["label"] if events else "Volatilitas suku bunga & arus likuiditas"
    return [
        {
            "name": "Base Case: Konsolidasi & Rotasi Selektif",
            "prob": probs[0],
            "trigger": f"Rilis {catalyst} sesuai konsensus; narasi «{top_ev}» mereda bertahap.",
            "impact": (
                f"S&P 500 {_band('spx', 0.985, 1.015, '{:,.0f}')}; "
                f"BTC {_band('btc', 0.96, 1.04, '${:,.0f}')}; "
                f"Emas {_band('gold', 0.985, 1.015, '${:,.0f}')}; "
                f"USD/IDR {_band('usdidr', 0.995, 1.006, 'Rp {:,.0f}')}"
            ),
        },
        {
            "name": "Bearish Risk: Pengetatan Likuiditas / Kejutan Hawkish",
            "prob": probs[1],
            "trigger": f"Kejutan negatif pada {catalyst} atau eskalasi berita hawkish/tarif menekan selera risiko.",
            "impact": (
                f"S&P 500 {_band('spx', 0.955, 0.985, '{:,.0f}')}; "
                f"BTC {_band('btc', 0.90, 0.96, '${:,.0f}')}; "
                f"Emas {_band('gold', 0.96, 0.995, '${:,.0f}')}; "
                f"USD/IDR {_band('usdidr', 1.005, 1.018, 'Rp {:,.0f}')}"
            ),
        },
        {
            "name": "Bullish Relief: Disinflasi & Short-Covering",
            "prob": probs[2],
            "trigger": f"{catalyst} lebih jinak dari perkiraan atau sinyal dovish bank sentral memicu kembalinya likuiditas.",
            "impact": (
                f"S&P 500 {_band('spx', 1.015, 1.045, '{:,.0f}')}; "
                f"BTC {_band('btc', 1.04, 1.10, '${:,.0f}')}; "
                f"Emas {_band('gold', 1.015, 1.045, '${:,.0f}')}; "
                f"USD/IDR {_band('usdidr', 0.985, 0.996, 'Rp {:,.0f}')}"
            ),
        },
    ]
