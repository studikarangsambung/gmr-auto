"""Quantitative validation, technical anchors, 60-day walk-forward backtest, and forward audit log."""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import statistics

CORE_VAL_KEYS = ("spx", "btc", "gold", "usdidr")
LABELS = {
    "spx": "S&P 500",
    "btc": "Bitcoin",
    "gold": "Emas Spot",
    "usdidr": "USD/IDR",
}


def compute_tech_levels(quote: dict) -> dict:
    """Compute moving averages and 20D/60D support-resistance bands from quote history."""
    hist = quote.get("history") or []
    closes = [float(p["close"]) for p in hist if p.get("close") is not None]
    if not closes:
        return {"ok": False}
    px = float(quote.get("price") or closes[-1])
    tail20 = closes[-20:]
    ma20 = sum(tail20) / len(tail20)
    ma50 = sum(closes[-50:]) / len(closes[-50:]) if len(closes) >= 30 else ma20
    return {
        "ok": True,
        "bars": len(closes),
        "ma20": round(ma20, 4),
        "ma50": round(ma50, 4),
        "low_20d": round(min(tail20), 4),
        "high_20d": round(max(tail20), 4),
        "low_60d": round(min(closes), 4),
        "high_60d": round(max(closes), 4),
        "vs_ma20_pct": round((px / ma20 - 1.0) * 100.0, 2) if ma20 else None,
        "vs_ma50_pct": round((px / ma50 - 1.0) * 100.0, 2) if ma50 else None,
    }


def run_walkforward_backtest(quotes: dict, keys: tuple[str, ...] = CORE_VAL_KEYS) -> dict:
    """Evaluate rolling 20-day realized-vol 1-week bands out-of-sample across 60D history."""
    per_asset: dict[str, dict] = {}
    tot_win = 0
    tot_1s = 0
    tot_env = 0
    tot_base = 0
    ae_sum = 0.0

    for k in keys:
        q = quotes.get(k) or {}
        hist = q.get("history") or []
        closes = [float(p["close"]) for p in hist if p.get("close") is not None and float(p["close"]) > 0]
        if len(closes) < 26:
            continue

        n_win = 0
        h_1s = 0
        h_env = 0
        h_base = 0
        err_pcts = []
        sigmas = []

        for t in range(20, len(closes) - 5):
            rets = [(closes[i] / closes[i - 1] - 1.0) * 100.0 for i in range(t - 19, t + 1)]
            if len(rets) < 5:
                continue
            vol_20d = statistics.stdev(rets)
            sigma_1w = max(0.004, min(0.15, vol_20d * math.sqrt(5.0) / 100.0))
            fwd_ret = closes[t + 5] / closes[t] - 1.0

            n_win += 1
            sigmas.append(sigma_1w * 100.0)
            err_pcts.append(abs(fwd_ret) * 100.0)
            if abs(fwd_ret) <= sigma_1w:
                h_1s += 1
            if abs(fwd_ret) <= 1.75 * sigma_1w:
                h_env += 1
            if abs(fwd_ret) <= 0.65 * sigma_1w:
                h_base += 1

        if n_win == 0:
            continue

        per_asset[k] = {
            "label": LABELS.get(k, k.upper()),
            "n_windows": n_win,
            "avg_sigma_1w_pct": round(sum(sigmas) / n_win, 2),
            "hit_base_pct": round(h_base / n_win * 100.0, 1),
            "hit_1s_pct": round(h_1s / n_win * 100.0, 1),
            "hit_env_pct": round(h_env / n_win * 100.0, 1),
            "mae_pct": round(sum(err_pcts) / n_win, 2),
        }
        tot_win += n_win
        tot_1s += h_1s
        tot_env += h_env
        tot_base += h_base
        ae_sum += sum(err_pcts)

    return {
        "method": "Rolling 20D Volatility (sqrt(5) 1W Horizon, Walk-Forward Leak-Free)",
        "total_windows": tot_win,
        "overall_hit_base_pct": round(tot_base / tot_win * 100.0, 1) if tot_win else None,
        "overall_hit_1s_pct": round(tot_1s / tot_win * 100.0, 1) if tot_win else None,
        "overall_hit_env_pct": round(tot_env / tot_win * 100.0, 1) if tot_win else None,
        "overall_mae_pct": round(ae_sum / tot_win, 2) if tot_win else None,
        "assets": per_asset,
    }


def _classify_band(val: float, base: list[float], bear: list[float], bull: list[float]) -> tuple[bool, str]:
    lo_all = min(base[0], bear[0], bull[0])
    hi_all = max(base[1], bear[1], bull[1])
    in_env = lo_all <= val <= hi_all
    if base[0] <= val <= base[1]:
        return True, "Base Case"
    if bear[0] <= val <= bear[1]:
        return True, "Bearish Risk"
    if bull[0] <= val <= bull[1]:
        return True, "Bullish Relief"
    return in_env, ("Dalam Envelope" if in_env else "Di Luar Rentang")


def update_validation_log(log_path: str, report: dict) -> dict:
    """Persist daily scenario snapshot and score mature (>= 7 calendar days) forecasts."""
    data = {"snapshots": []}
    if os.path.exists(log_path):
        try:
            with open(log_path, encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict) and isinstance(loaded.get("snapshots"), list):
                    data = loaded
        except Exception:
            pass

    today_str = str(report.get("generated_at", ""))[:10]
    try:
        today_dt = dt.date.fromisoformat(today_str)
    except Exception:
        today_dt = dt.date.today()
        today_str = today_dt.isoformat()

    quotes = report.get("quotes") or {}
    scenarios = report.get("scenarios") or []
    sc_meta = (report.get("validation") or {}).get("scenario_meta") or {}
    sigma_tbl = sc_meta.get("sigma_table") or {}

    base_b = (scenarios[0].get("bands") or {}) if len(scenarios) > 0 else {}
    bear_b = (scenarios[1].get("bands") or {}) if len(scenarios) > 1 else {}
    bull_b = (scenarios[2].get("bands") or {}) if len(scenarios) > 2 else {}

    assets_snap = {}
    for k in CORE_VAL_KEYS:
        q = quotes.get(k) or {}
        if not q.get("ok"):
            continue
        assets_snap[k] = {
            "price": round(float(q["price"]), 4),
            "sigma_1w_pct": (sigma_tbl.get(k) or {}).get("sigma_1w_pct"),
            "base": base_b.get(k),
            "bear": bear_b.get(k),
            "bull": bull_b.get(k),
        }

    new_entry = {
        "date": today_str,
        "generated_wib": report.get("generated_wib"),
        "roro_score": (report.get("roro") or {}).get("score"),
        "catalyst": sc_meta.get("catalyst"),
        "assets": assets_snap,
        "evaluated": None,
    }

    snaps = [s for s in data["snapshots"] if isinstance(s, dict) and s.get("date") != today_str]
    snaps.append(new_entry)
    snaps.sort(key=lambda x: str(x.get("date", "")))
    snaps = snaps[-90:]

    eval_hits = 0
    eval_total = 0
    evaluated_days = 0
    for s in snaps:
        try:
            s_dt = dt.date.fromisoformat(str(s.get("date", "")))
        except Exception:
            continue
        age_days = (today_dt - s_dt).days
        if age_days >= 7 and s.get("evaluated") is None:
            res = {}
            for k, rec in (s.get("assets") or {}).items():
                cur_q = quotes.get(k) or {}
                if not cur_q.get("ok") or not (rec.get("base") and rec.get("bear") and rec.get("bull")):
                    continue
                cur_px = round(float(cur_q["price"]), 4)
                hit, regime = _classify_band(cur_px, rec["base"], rec["bear"], rec["bull"])
                res[k] = {"actual": cur_px, "hit": hit, "matched": regime}
            if res:
                s["evaluated"] = {"eval_date": today_str, "assets": res}
        if isinstance(s.get("evaluated"), dict):
            ev_assets = s["evaluated"].get("assets") or {}
            if ev_assets:
                evaluated_days += 1
                for rec in ev_assets.values():
                    eval_total += 1
                    if rec.get("hit"):
                        eval_hits += 1

    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with open(log_path, "w", encoding="utf-8") as f:
        json.dump({"snapshots": snaps}, f, ensure_ascii=False, indent=2)

    live_hit = round(eval_hits / eval_total * 100.0, 1) if eval_total else None
    first_dt = snaps[0].get("date") if snaps else today_str
    status_text = (
        f"{len(snaps)} hari tercatat · {evaluated_days} hari matang ({live_hit}% hit)"
        if evaluated_days
        else f"{len(snaps)} hari tercatat (mulai {first_dt}; evaluasi matang T+7 hari)"
    )
    return {
        "total_snapshots": len(snaps),
        "evaluated_days": evaluated_days,
        "live_hit_rate_pct": live_hit,
        "first_recorded_date": first_dt,
        "status_text": status_text,
    }
