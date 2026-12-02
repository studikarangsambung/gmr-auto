"""Live market data fetchers for GMR-AUTO.

Sources:
  * Yahoo Finance chart endpoint -> indices, mega-AI, 8 US sector ETFs, FX, yields, commodities, regional
  * CoinGecko markets API        -> 24/7 live top-15 crypto prices, 24h % and 7d %
  * alternative.me               -> Crypto Fear & Greed Index (7-day series)
  * FRED API                     -> IMF monthly coal & CPO, Fed target rate, CPI YoY, Core PCE YoY
  * Fair Economy JSON            -> Economic calendar (WIB, cached 1h on disk)
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor

import requests

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
COINGECKO_URL = "https://api.coingecko.com/api/v3/coins/markets"
FNG_URL = "https://api.alternative.me/fng/?limit=7"
FRED_URL = "https://api.stlouisfed.org/fred/series/observations"
FF_URLS = [
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
]

STALE_AFTER = 5 * 24 * 3600
FX_SYMBOLS = {"IDR=X", "DX-Y.NYB", "JPY=X", "MYR=X"}
CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".cache")
CAL_TTL = 3600
RELEVANT_CCY = {"USD", "JPY", "EUR", "GBP", "CNY", "All"}

STABLE_OR_WRAPPED = {
    "usdt", "usdc", "dai", "usds", "fdusd", "tusd", "usde", "pyusd",
    "steth", "wsteth", "wbtc", "weth", "bsc-usd", "weeth", "cbbtc",
}

# key -> (yahoo symbol, display label)
SYMBOLS = {
    # US Equities & Mega-AI
    "spx": ("^GSPC", "S&P 500"),
    "ndx": ("^IXIC", "Nasdaq Comp"),
    "dji": ("^DJI", "Dow Jones"),
    "nvda": ("NVDA", "Nvidia"),
    "ant": ("ANT", "Anthropic"),
    "aapl": ("AAPL", "Apple"),
    "msft": ("MSFT", "Microsoft"),
    "amzn": ("AMZN", "Amazon"),
    "googl": ("GOOGL", "Alphabet"),
    "meta": ("META", "Meta"),
    "tsla": ("TSLA", "Tesla"),
    "amd": ("AMD", "AMD"),
    "mu": ("MU", "Micron"),
    "avgo": ("AVGO", "Broadcom"),
    # US Sector ETFs
    "xlk": ("XLK", "Technology"),
    "xlf": ("XLF", "Financials"),
    "xlv": ("XLV", "Healthcare"),
    "xle": ("XLE", "Energy"),
    "xlp": ("XLP", "Consumer Def"),
    "xly": ("XLY", "Consumer Cyc"),
    "xli": ("XLI", "Industrials"),
    "xlc": ("XLC", "Comm Services"),
    # FX, Risk & Rates
    "vix": ("^VIX", "VIX"),
    "dxy": ("DX-Y.NYB", "DXY"),
    "us10y": ("^TNX", "US10Y"),
    "us2y": ("2YY=F", "US2Y"),
    "usdidr": ("IDR=X", "USD/IDR"),
    "usdjpy": ("JPY=X", "USD/JPY"),
    "usdmyr": ("MYR=X", "USD/MYR"),
    # Commodities (Coal & CPO fetched via FRED monthly)
    "brent": ("BZ=F", "Brent"),
    "wti": ("CL=F", "WTI"),
    "gold": ("GC=F", "Emas"),
    "copper": ("HG=F", "Tembaga"),
    # Regional Equities
    "nikkei": ("^N225", "Nikkei"),
    "hsi": ("^HSI", "Hang Seng"),
    "sti": ("^STI", "STI"),
    "ihsg": ("^JKSE", "IHSG"),
    # Crypto baseline (updated 24/7 via CoinGecko when available)
    "btc": ("BTC-USD", "Bitcoin"),
    "eth": ("ETH-USD", "Ethereum"),
    "sol": ("SOL-USD", "Solana"),
}

SECTOR_KEYS = ("xlk", "xlf", "xlv", "xle", "xlp", "xly", "xli", "xlc")
PRIMARY_CHART_KEYS = {
    "ihsg", "spx", "ndx", "dji", "vix", "dxy",
    "us10y", "usdidr", "usdjpy", "brent", "gold", "btc",
}


def fetch_quote(symbol: str, include_history: bool = False) -> dict:
    """Fetch 3-month daily bars from Yahoo Finance (~60 trading days) and compute 1D/5D/20D changes."""
    try:
        r = requests.get(
            YAHOO_URL.format(symbol),
            params={"interval": "1d", "range": "3mo"},
            headers=HEADERS,
            timeout=15,
        )
        r.raise_for_status()
        res = r.json()["chart"]["result"][0]
        meta = res["meta"]
        raw_ts = res.get("timestamp") or []
        raw_closes = res["indicators"]["quote"][0].get("close") or []
        last_bar_is_none = bool(raw_closes) and (raw_closes[-1] is None)
        pairs = [
            (int(t), float(c))
            for t, c in zip(raw_ts, raw_closes)
            if t is not None and c is not None and float(c) > 0
        ]
        if not pairs and raw_closes:
            pairs = [(0, float(c)) for c in raw_closes if c is not None and float(c) > 0]

        if symbol in FX_SYMBOLS and len(pairs) >= 5:
            cleaned = []
            for idx, (t, c) in enumerate(pairs):
                win = sorted(x for _, x in pairs[max(0, idx - 4) : min(len(pairs), idx + 5)])
                local_med = win[len(win) // 2]
                if abs(c / local_med - 1.0) <= 0.025:
                    cleaned.append((t, c))
            if len(cleaned) >= 3:
                pairs = cleaned

        closes = [c for _, c in pairs]
        price = float(meta["regularMarketPrice"])
        if last_bar_is_none and closes and abs(price / closes[-1] - 1.0) > 1e-6:
            prev = float(closes[-1])
            ref_5d = float(closes[-5]) if len(closes) >= 5 else float(closes[0])
        else:
            prev = float(closes[-2]) if len(closes) >= 2 else (
                float(meta["chartPreviousClose"]) if meta.get("chartPreviousClose") else None
            )
            ref_5d = float(closes[-6]) if len(closes) >= 6 else (float(closes[0]) if len(closes) >= 2 else None)
        ref_20d = float(closes[-21]) if len(closes) >= 21 else (float(closes[0]) if len(closes) >= 10 else None)

        vol_20d = None
        tail_closes = closes[-21:]
        if len(tail_closes) >= 5:
            rets = [(tail_closes[i] / tail_closes[i - 1] - 1.0) * 100.0 for i in range(1, len(tail_closes))]
            if len(rets) >= 3:
                vol_20d = round(statistics.stdev(rets), 3)

        ts = int(meta.get("regularMarketTime", 0))
        out = {
            "ok": True,
            "price": price,
            "prev": prev,
            "chg": (price - prev) if prev else None,
            "pct": ((price / prev - 1.0) * 100.0) if prev else None,
            "pct_5d": ((price / ref_5d - 1.0) * 100.0) if ref_5d else None,
            "pct_20d": ((price / ref_20d - 1.0) * 100.0) if ref_20d else None,
            "vol_20d": vol_20d,
            "ts": ts,
            "stale": (time.time() - ts) > STALE_AFTER if ts else True,
            "source": "Yahoo Finance",
        }
        if include_history and pairs:
            out["history"] = [
                {
                    "date": dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%d") if t else f"D{i}",
                    "close": round(c, 4),
                }
                for i, (t, c) in enumerate(pairs[-60:])
            ]
        return out
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:120], "source": "Yahoo Finance"}


def fetch_all_quotes() -> dict:
    keys = list(SYMBOLS)
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(lambda k: fetch_quote(SYMBOLS[k][0], include_history=(k in PRIMARY_CHART_KEYS)), keys))
    out = {}
    for k, res in zip(keys, results):
        res["label"] = SYMBOLS[k][1]
        res["symbol"] = SYMBOLS[k][0]
        out[k] = res
    return out


def fetch_crypto_markets() -> dict:
    """Fetch 24/7 live crypto top-15 movers from CoinGecko (excluding stablecoins/wrapped)."""
    try:
        r = requests.get(
            COINGECKO_URL,
            params={
                "vs_currency": "usd",
                "order": "market_cap_desc",
                "per_page": 25,
                "page": 1,
                "price_change_percentage": "24h,7d",
            },
            headers=HEADERS,
            timeout=15,
        )
        r.raise_for_status()
        rows = []
        for item in r.json():
            cid = (item.get("id") or "").lower()
            sym = (item.get("symbol") or "").lower()
            if cid in STABLE_OR_WRAPPED or sym in STABLE_OR_WRAPPED:
                continue
            price = item.get("current_price")
            if price is None:
                continue
            rows.append({
                "id": cid,
                "symbol": sym.upper(),
                "name": item.get("name", sym.upper()),
                "price": float(price),
                "pct_24h": float(item.get("price_change_percentage_24h") or 0.0),
                "pct_7d": float(item.get("price_change_percentage_7d_in_currency") or 0.0),
                "mcap": float(item.get("market_cap") or 0.0),
                "vol": float(item.get("total_volume") or 0.0),
            })
            if len(rows) >= 15:
                break
        return {"ok": True, "coins": rows, "source": "CoinGecko"}
    except Exception as exc:
        return {"ok": False, "coins": [], "error": str(exc)[:120], "source": "CoinGecko"}


def apply_crypto_overlay(quotes: dict, crypto_markets: dict) -> None:
    """Refresh BTC/ETH/SOL quotes with 24/7 CoinGecko figures while retaining 20D volatility."""
    if not crypto_markets.get("ok"):
        return
    by_sym = {c["symbol"]: c for c in crypto_markets.get("coins", [])}
    for k, sym in (("btc", "BTC"), ("eth", "ETH"), ("sol", "SOL")):
        cg = by_sym.get(sym)
        if not cg:
            continue
        q = quotes.get(k) or {"label": sym, "symbol": f"{sym}-USD"}
        price = cg["price"]
        pct24 = cg["pct_24h"]
        prev = price / (1.0 + pct24 / 100.0) if (1.0 + pct24 / 100.0) > 0 else q.get("prev")
        q.update({
            "ok": True,
            "price": price,
            "prev": prev,
            "chg": (price - prev) if prev else None,
            "pct": pct24,
            "pct_5d": cg["pct_7d"],
            "ts": int(time.time()),
            "stale": False,
            "source": "CoinGecko",
        })
        quotes[k] = q


def fetch_fng() -> dict:
    try:
        r = requests.get(FNG_URL, timeout=15)
        r.raise_for_status()
        data = r.json()["data"]
        vals = [int(d["value"]) for d in data]
        return {
            "ok": True,
            "value": vals[0],
            "label": data[0]["value_classification"],
            "prev": vals[1] if len(vals) > 1 else None,
            "avg_7d": round(sum(vals) / len(vals), 1),
            "history": vals,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:120]}


def _fetch_fred_obs(series_id: str, limit: int = 15) -> list[tuple[str, float]]:
    key = os.getenv("FRED_API_KEY")
    if not key:
        raise RuntimeError("FRED_API_KEY belum diisi")
    r = requests.get(
        FRED_URL,
        params={
            "series_id": series_id,
            "api_key": key,
            "file_type": "json",
            "sort_order": "desc",
            "limit": limit,
        },
        timeout=20,
    )
    r.raise_for_status()
    return [(o["date"], float(o["value"])) for o in r.json()["observations"] if o["value"] not in (".", "")]


def _fred_monthly_series(series_id: str, label: str) -> dict:
    try:
        obs = _fetch_fred_obs(series_id, limit=6)
        (d0, v0), (_, v1) = obs[0], obs[1]
        return {
            "ok": True,
            "label": label,
            "symbol": series_id,
            "price": v0,
            "prev": v1,
            "pct": (v0 / v1 - 1.0) * 100.0,
            "date": d0,
        }
    except Exception as exc:
        return {"ok": False, "label": label, "symbol": series_id, "error": str(exc)[:120]}


def _fred_yoy_series(series_id: str, label: str) -> dict:
    try:
        obs = _fetch_fred_obs(series_id, limit=16)
        if len(obs) < 14:
            raise ValueError("observasi YoY tidak cukup")
        d0, v0 = obs[0]
        _, v12 = obs[12]
        _, v1_prev = obs[1]
        _, v13 = obs[13]
        yoy = (v0 / v12 - 1.0) * 100.0
        prev_yoy = (v1_prev / v13 - 1.0) * 100.0
        return {
            "ok": True,
            "label": label,
            "symbol": series_id,
            "yoy": round(yoy, 2),
            "prev_yoy": round(prev_yoy, 2),
            "date": d0,
        }
    except Exception as exc:
        return {"ok": False, "label": label, "symbol": series_id, "error": str(exc)[:120]}


def _fred_latest_rate(series_id: str, label: str) -> dict:
    try:
        obs = _fetch_fred_obs(series_id, limit=5)
        d0, v0 = obs[0]
        return {"ok": True, "label": label, "symbol": series_id, "value": v0, "date": d0}
    except Exception as exc:
        return {"ok": False, "label": label, "symbol": series_id, "error": str(exc)[:120]}


def fetch_fred_data() -> dict:
    """Fetch IMF monthly commodities + US official macro benchmarks from FRED."""
    with ThreadPoolExecutor(max_workers=5) as pool:
        f_coal = pool.submit(_fred_monthly_series, "PCOALAUUSDM", "Batubara (Australia)")
        f_cpo = pool.submit(_fred_monthly_series, "PPOILUSDM", "CPO / Palm Oil")
        f_fed = pool.submit(_fred_latest_rate, "DFEDTARU", "Fed Funds Target Upper")
        f_cpi = pool.submit(_fred_yoy_series, "CPIAUCSL", "US CPI YoY")
        f_pce = pool.submit(_fred_yoy_series, "PCEPILFE", "US Core PCE YoY")
        return {
            "coal": f_coal.result(),
            "cpo": f_cpo.result(),
            "fed_rate": f_fed.result(),
            "cpi_yoy": f_cpi.result(),
            "core_pce_yoy": f_pce.result(),
        }


def compute_derived_metrics(quotes: dict, fred: dict) -> dict:
    wti = quotes.get("wti") or {}
    coal = (fred or {}).get("coal") or {}
    energy_spread = None
    if wti.get("ok") and coal.get("ok") and coal["price"] > 0 and wti["price"] > 0:
        cur_ln = math.log(wti["price"] / coal["price"])
        prev_ln = (
            math.log(wti["prev"] / coal["prev"])
            if wti.get("prev") and coal.get("prev") and wti["prev"] > 0 and coal["prev"] > 0
            else None
        )
        energy_spread = {
            "ok": True,
            "value": round(cur_ln, 3),
            "delta_pct": round((cur_ln - prev_ln) * 100.0, 2) if prev_ln is not None else None,
        }

    us10y = quotes.get("us10y") or {}
    us2y = quotes.get("us2y") or {}
    us_2s10s_bps = None
    if us10y.get("ok") and us2y.get("ok"):
        us_2s10s_bps = round((us10y["price"] - us2y["price"]) * 100.0, 1)

    return {"energy_spread": energy_spread, "us_2s10s_bps": us_2s10s_bps}


def _load_calendar_raw() -> list[dict]:
    path = os.path.join(CACHE_DIR, "calendar.json")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < CAL_TTL:
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    raw: list[dict] = []
    for url in FF_URLS:
        try:
            r = requests.get(url, headers=HEADERS, timeout=20)
            r.raise_for_status()
            data = r.json()
            if isinstance(data, list):
                raw += data
        except Exception:
            continue
    if raw:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(raw, f)
        return raw
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []


def fetch_calendar(tz, limit: int = 14) -> list[dict]:
    now = dt.datetime.now(tz) - dt.timedelta(hours=2)
    events = []
    for e in _load_calendar_raw():
        try:
            when = dt.datetime.fromisoformat(e["date"]).astimezone(tz)
        except Exception:
            continue
        impact, ccy = e.get("impact"), e.get("country", "")
        if when < now:
            continue
        if (impact == "High" and ccy in RELEVANT_CCY) or (impact == "Medium" and ccy in ("USD", "JPY", "CNY", "All")):
            events.append({
                "when": when.strftime("%a %d %b %H:%M"),
                "ts": when.isoformat(timespec="minutes"),
                "ccy": ccy,
                "impact": impact,
                "event": e.get("title", ""),
                "forecast": e.get("forecast", ""),
                "previous": e.get("previous", ""),
            })
    events.sort(key=lambda x: x["ts"])
    return events[:limit]
