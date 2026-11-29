"""Live market data fetchers.

Sources (all free, no API key):
  * Yahoo Finance chart endpoint  -> indices, FX, commodities, crypto, stocks
  * alternative.me                -> Crypto Fear & Greed Index
  * Public RSS feeds              -> headlines
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import requests

HEADERS = {"User-Agent": "Mozilla/5.0"}
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
STALE_AFTER = 5 * 24 * 3600  # quote older than 5 days is flagged stale
FX_SYMBOLS = {"IDR=X", "DX-Y.NYB"}

# key -> (yahoo symbol, label)
SYMBOLS = {
    "spx": ("^GSPC", "S&P 500"),
    "ndx": ("^IXIC", "Nasdaq Comp"),
    "dji": ("^DJI", "Dow Jones"),
    "vix": ("^VIX", "VIX"),
    "dxy": ("DX-Y.NYB", "DXY"),
    "us10y": ("^TNX", "US10Y"),
    "usdidr": ("IDR=X", "USD/IDR"),
    "brent": ("BZ=F", "Brent"),
    "wti": ("CL=F", "WTI"),
    "gold": ("GC=F", "Emas"),
    "copper": ("HG=F", "Tembaga"),
    "nikkei": ("^N225", "Nikkei"),
    "hsi": ("^HSI", "Hang Seng"),
    "sti": ("^STI", "STI"),
    "ihsg": ("^JKSE", "IHSG"),
    "btc": ("BTC-USD", "Bitcoin"),
    "eth": ("ETH-USD", "Ethereum"),
    "sol": ("SOL-USD", "Solana"),
    "nvda": ("NVDA", "Nvidia"),
    "ant": ("ANT", "Anthropic"),
}

NEWS_FEEDS = [
    ("CNBC", "https://www.cnbc.com/id/100003114/device/rss/rss.html"),
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
]


def fetch_quote(symbol: str) -> dict:
    """Price + daily change. Daily change = last price vs previous session close
    (closes[-2]); chartPreviousClose is NOT used because with range=5d it refers
    to the close *before* the 5-day window."""
    try:
        r = requests.get(
            YAHOO.format(symbol),
            params={"interval": "1d", "range": "5d"},
            headers=HEADERS,
            timeout=15,
        )
        r.raise_for_status()
        res = r.json()["chart"]["result"][0]
        meta = res["meta"]
        closes = [c for c in res["indicators"]["quote"][0]["close"] if c is not None]
        if symbol in FX_SYMBOLS and len(closes) >= 3:
            # Yahoo FX daily bars occasionally contain glitch values (seen: IDR=X 17,708
            # vs ~18,250). Drop bars >2% away from the median before taking the prior close.
            med = sorted(closes)[len(closes) // 2]
            closes = [c for c in closes if abs(c / med - 1) <= 0.02]
        price = float(meta["regularMarketPrice"])
        prev = float(closes[-2]) if len(closes) >= 2 else None
        ts = int(meta.get("regularMarketTime", 0))
        out = {
            "ok": True,
            "price": price,
            "prev": prev,
            "chg": (price - prev) if prev else None,
            "pct": ((price / prev - 1) * 100) if prev else None,
            "ts": ts,
            "stale": (time.time() - ts) > STALE_AFTER if ts else True,
        }
        return out
    except Exception as exc:  # network / schema errors must never crash a report
        return {"ok": False, "error": str(exc)[:120]}


def fetch_all_quotes() -> dict:
    keys = list(SYMBOLS)
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda k: fetch_quote(SYMBOLS[k][0]), keys))
    out = {}
    for k, res in zip(keys, results):
        res["label"] = SYMBOLS[k][1]
        res["symbol"] = SYMBOLS[k][0]
        out[k] = res
    return out


def fetch_fng() -> dict:
    try:
        r = requests.get("https://api.alternative.me/fng/?limit=2", timeout=15)
        r.raise_for_status()
        data = r.json()["data"]
        return {
            "ok": True,
            "value": int(data[0]["value"]),
            "label": data[0]["value_classification"],
            "prev": int(data[1]["value"]) if len(data) > 1 else None,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:120]}


def fetch_news(per_feed: int = 5) -> list[dict]:
    items: list[dict] = []
    for source, url in NEWS_FEEDS:
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            r.raise_for_status()
            root = ET.fromstring(r.content)
            for it in root.iter("item"):
                title = (it.findtext("title") or "").strip()
                link = (it.findtext("link") or "").strip()
                if title:
                    items.append({"source": source, "title": title, "link": link})
                if sum(1 for i in items if i["source"] == source) >= per_feed:
                    break
        except Exception:
            continue  # a dead feed just yields fewer headlines
    return items


# ---------------------------------------------------------------------------
# Coal & CPO: no free *daily* feed exists. FRED republishes the IMF monthly
# commodity prices (official, free, needs a free FRED_API_KEY).
# ---------------------------------------------------------------------------
FRED_MONTHLY = {
    "coal": ("PCOALAUUSDM", "Batubara (Australia)"),
    "cpo": ("PPOILUSDM", "CPO / Palm Oil"),
}


def fetch_fred_monthly(series_id: str) -> dict:
    key = os.getenv("FRED_API_KEY")
    if not key:
        return {"ok": False, "error": "FRED_API_KEY belum diisi"}
    try:
        r = requests.get(
            "https://api.stlouisfed.org/fred/series/observations",
            params={"series_id": series_id, "api_key": key, "file_type": "json", "sort_order": "desc", "limit": 6},
            timeout=20,
        )
        r.raise_for_status()
        obs = [(o["date"], float(o["value"])) for o in r.json()["observations"] if o["value"] not in (".", "")]
        (d0, v0), (_, v1) = obs[0], obs[1]
        return {"ok": True, "price": v0, "prev": v1, "pct": (v0 / v1 - 1) * 100, "date": d0}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:120]}


def fetch_monthly_commodities() -> dict:
    out = {}
    for k, (sid, label) in FRED_MONTHLY.items():
        res = fetch_fred_monthly(sid)
        res["label"] = label
        res["symbol"] = sid
        out[k] = res
    return out


# ---------------------------------------------------------------------------
# Economic calendar: Forex Factory / Fair Economy public JSON (no key).
# Rate limit is strict (~2 requests / 5 min / IP) -> cache for 1 hour on disk.
# Covers USD/EUR/GBP/JPY/CNY etc. It does NOT list Indonesian (BI/BPS) events.
# ---------------------------------------------------------------------------
FF_URLS = [
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
]
CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".cache")
CAL_TTL = 3600
RELEVANT_CCY = {"USD", "CNY", "EUR", "GBP", "JPY", "All"}  # skip CAD/AUD/CHF/NZD noise


def _load_calendar_raw() -> list[dict]:
    path = os.path.join(CACHE_DIR, "calendar.json")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < CAL_TTL:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    raw: list[dict] = []
    for url in FF_URLS:
        try:
            r = requests.get(url, headers=HEADERS, timeout=20)
            r.raise_for_status()
            raw += r.json()
        except Exception:
            continue  # rate-limit page / next week not published yet
    if raw:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(raw, f)
        return raw
    if os.path.exists(path):  # stale cache beats nothing
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return []


def fetch_calendar(tz, limit: int = 12) -> list[dict]:
    now = dt.datetime.now(tz)
    events = []
    for e in _load_calendar_raw():
        try:
            when = dt.datetime.fromisoformat(e["date"]).astimezone(tz)
        except Exception:
            continue
        impact, ccy = e.get("impact"), e.get("country", "")
        if when < now:
            continue
        if impact == "High" and ccy in RELEVANT_CCY or (impact == "Medium" and ccy in ("USD", "CNY", "All")):
            events.append(
                {
                    "when": when.strftime("%a %d %b %H:%M"),
                    "ts": when.isoformat(timespec="minutes"),
                    "ccy": ccy,
                    "impact": impact,
                    "event": e.get("title", ""),
                    "forecast": e.get("forecast", ""),
                    "previous": e.get("previous", ""),
                }
            )
    events.sort(key=lambda x: x["ts"])
    return events[:limit]
