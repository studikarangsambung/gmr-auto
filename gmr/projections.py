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


TIER1_MACRO_RE = (
    "fomc",
    "federal funds",
    "non-farm",
    "nonfarm",
    "cpi",
    "core pce",
    "gdp",
    "powell",
    "unemployment",
)
SCENARIO_SPECS = {
    "spx": ("S&P 500", "{:,.0f}", 0.012, 0.055),
    "btc": ("BTC", "${:,.0f}", 0.025, 0.150),
    "gold": ("Emas", "${:,.0f}", 0.012, 0.060),
    "usdidr": ("USD/IDR", "Rp {:,.0f}", 0.004, 0.025),
}


def _select_primary_catalyst(calendar: list[dict]) -> tuple[str, bool]:
    high_cal = [c for c in (calendar or []) if c.get("impact") == "High"]
    tier1 = [
        c for c in high_cal
        if any(tok in (c.get("event") or "").lower() for tok in TIER1_MACRO_RE)
    ]
    chosen = tier1[0] if tier1 else (high_cal[0] if high_cal else None)
    if chosen:
        return f"{chosen['event']} ({chosen['ccy']}, {chosen['when']} WIB)", bool(tier1)
    return "Data makro AS, arah suku bunga bank sentral (Fed/BOJ) & sentimen AI", False


def _scenario_sigma_1w(key: str, quotes: dict, is_tier1: bool) -> dict:
    _, _, lo_cap, hi_cap = SCENARIO_SPECS[key]
    q = quotes.get(key) or {}
    vol_20d = q.get("vol_20d")
    sigma_real = (float(vol_20d) * math.sqrt(5.0) / 100.0) if vol_20d else (lo_cap * 1.6)

    vix_q = quotes.get("vix") or {}
    sigma_vix = None
    if key == "spx" and vix_q.get("ok") and vix_q.get("price"):
        sigma_vix = float(vix_q["price"]) / math.sqrt(52.0) / 100.0
        base_sigma = 0.5 * sigma_real + 0.5 * sigma_vix
    else:
        base_sigma = sigma_real

    ev_mult = 1.15 if is_tier1 else 1.0
    sigma_1w = max(lo_cap, min(hi_cap, base_sigma * ev_mult))
    return {
        "sigma_1w": sigma_1w,
        "sigma_1w_pct": round(sigma_1w * 100.0, 2),
        "sigma_real_pct": round(sigma_real * 100.0, 2),
        "sigma_vix_pct": round(sigma_vix * 100.0, 2) if sigma_vix is not None else None,
        "event_mult": ev_mult,
    }


def _gold_regime(quotes: dict, fred: dict | None = None) -> str:
    g5 = (quotes.get("gold") or {}).get("pct_5d") or 0.0
    spx5 = (quotes.get("spx") or {}).get("pct_5d") or 0.0
    y_chg = (quotes.get("us10y") or {}).get("chg") or 0.0
    if g5 > 2.0 and (spx5 <= 0.0 or y_chg <= 0.0):
        return "stagflation_haven"
    return "real_yield_driven"


def _calibrate_probs(roro_score: float, quotes: dict, fng: dict | None, is_tier1: bool) -> tuple[int, int, int]:
    """Calibrate Base/Bearish/Bullish probabilities from RORO, VIX tail-pricing, and F&G."""
    vix_px = float((quotes.get("vix") or {}).get("price") or 18.0)
    fng_val = (fng or {}).get("value") if (fng or {}).get("ok") else None

    tail_shift = 0.0
    if vix_px > 20.0:
        tail_shift += min(8.0, (vix_px - 20.0) * 1.2)
    if is_tier1:
        tail_shift += 2.0

    base_p = max(42.0, min(58.0, 56.0 - tail_shift))
    rem = 100.0 - base_p

    # Tilt Bearish vs Bullish share using continuous RORO score + extreme F&G bounce factor
    bear_share = 0.54 - max(-0.20, min(0.20, roro_score / 200.0))
    if fng_val is not None and fng_val <= 15:
        bear_share -= 0.04  # Extreme fear adds short-covering upside tail while keeping bear elevated

    bear_p = round(rem * max(0.30, min(0.75, bear_share)))
    bull_p = round(rem - bear_p)
    base_i = 100 - bear_p - bull_p
    return int(base_i), int(bear_p), int(bull_p)


def build_scenarios_with_meta(
    quotes: dict,
    roro: dict,
    calendar: list[dict],
    events: list[dict],
    fng: dict | None = None,
    fred: dict | None = None,
) -> tuple[list[dict], dict]:
    """Build volatility/VIX-calibrated 3-scenario macro matrix + calibration metadata."""
    catalyst, is_tier1 = _select_primary_catalyst(calendar)
    score = float((roro or {}).get("score", 0))
    probs = _calibrate_probs(score, quotes, fng, is_tier1)
    gold_mode = _gold_regime(quotes, fred)

    sigmas = {k: _scenario_sigma_1w(k, quotes, is_tier1) for k in SCENARIO_SPECS}
    vix_q = quotes.get("vix") or {}
    vix_1w = round(float(vix_q["price"]) / math.sqrt(52.0), 2) if vix_q.get("ok") and vix_q.get("price") else None

    def _band_vals(k: str, lo_z: float, hi_z: float) -> tuple[float, float, str] | None:
        q = quotes.get(k) or {}
        if not q.get("ok"):
            return None
        _, fmt, _, _ = SCENARIO_SPECS[k]
        p = float(q["price"])
        s = sigmas[k]["sigma_1w"]
        lo = p * (1.0 + lo_z * s)
        hi = p * (1.0 + hi_z * s)
        return round(lo, 2), round(hi, 2), f"{fmt.format(lo)}–{fmt.format(hi)}"

    def _pack(z_map: dict[str, tuple[float, float]]) -> tuple[dict, str]:
        bands = {}
        parts = []
        for k in ("spx", "btc", "gold", "usdidr"):
            lbl = SCENARIO_SPECS[k][0]
            res = _band_vals(k, *z_map[k])
            if res is None:
                parts.append(f"{lbl} n/a")
            else:
                bands[k] = [res[0], res[1]]
                parts.append(f"{lbl} {res[2]}")
        return bands, "; ".join(parts)

    base_z = {"spx": (-0.65, 0.65), "btc": (-0.65, 0.65), "gold": (-0.65, 0.65), "usdidr": (-0.65, 0.65)}
    bear_gold_z = (-0.50, 1.25) if gold_mode == "stagflation_haven" else (-1.50, -0.25)
    bear_z = {"spx": (-1.75, -0.50), "btc": (-1.75, -0.50), "gold": bear_gold_z, "usdidr": (0.50, 1.75)}
    bull_z = {"spx": (0.50, 1.75), "btc": (0.50, 1.75), "gold": (0.50, 1.75), "usdidr": (-1.75, -0.50)}

    base_bands, base_imp = _pack(base_z)
    bear_bands, bear_imp = _pack(bear_z)
    bull_bands, bull_imp = _pack(bull_z)

    top_ev = events[0]["label"] if events else "Volatilitas suku bunga & arus likuiditas"
    gold_note = "Emas berbias safe-haven/stagflasi" if gold_mode == "stagflation_haven" else "Emas sensitif real-yield"
    scenarios = [
        {
            "name": "Base Case: Konsolidasi & Rotasi Selektif",
            "prob": probs[0],
            "trigger": f"Rilis {catalyst} sesuai konsensus; narasi «{top_ev}» mereda bertahap (±0.65σ).",
            "impact": base_imp,
            "bands": base_bands,
        },
        {
            "name": "Bearish Risk: Pengetatan Likuiditas / Kejutan Hawkish",
            "prob": probs[1],
            "trigger": f"Kejutan hawkish pada {catalyst} menekan selera risiko (-0.5σ s.d. -1.75σ; {gold_note}).",
            "impact": bear_imp,
            "bands": bear_bands,
        },
        {
            "name": "Bullish Relief: Disinflasi & Short-Covering",
            "prob": probs[2],
            "trigger": f"{catalyst} lebih jinak / sinyal dovish memicu rebound likuiditas (+0.5σ s.d. +1.75σ).",
            "impact": bull_imp,
            "bands": bull_bands,
        },
    ]
    meta = {
        "method": "Volatilitas Aktual 20H (σ_1W) + VIX Implied (VIX/√52) + Event-Vol 1.15x",
        "disclaimer": "Kalibrasi volatilitas statistik & walk-forward 60H; bobot probabilitas berbasis RORO/VIX/F&G (non-CME FedWatch).",
        "catalyst": catalyst,
        "is_tier1": is_tier1,
        "vix_implied_1w_pct": vix_1w,
        "gold_regime": gold_mode,
        "sigma_table": sigmas,
    }
    return scenarios, meta


def build_scenarios(quotes: dict, roro: dict, calendar: list[dict], events: list[dict]) -> list[dict]:
    """Backwards-compatible wrapper returning scenario list."""
    scenarios, _ = build_scenarios_with_meta(quotes, roro, calendar, events)
    return scenarios
