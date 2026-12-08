"""Multi-source live news aggregator & Macro-Causal Transmission Engine.

Pulls real-time financial & macro news from:
  1. Finnhub API (general & crypto categories, using FINNHUB_API_KEY)
  2. NewsAPI (global macro EN + Indonesia IHSG/Rupiah ID, using NEWS_API_KEY)
  3. 8 verified public RSS feeds (CNBC Markets, CNBC World, MarketWatch, CoinDesk,
     Google News Macro, Google News Indonesia, CNBC Indonesia, BACOOR NEWS)
  4. BACOOR NEWS daily "Market in 24h" digest (#s9 Macro & Markets, 6h cached)

Each headline is tagged with macro-causal transmission rules (e.g., BOJ rate hike ->
Yen carry trade unwind -> BTC & Nasdaq bearish pressure) and cross-checked against
live market quotes to determine whether price action CONFIRMS or DIVERGES from news.
"""
from __future__ import annotations

import datetime as dt
import email.utils
import html as html_lib
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
WIB = dt.timezone(dt.timedelta(hours=7))

RSS_FEEDS = [
    ("CNBC Markets", "https://www.cnbc.com/id/100003114/device/rss/rss.html", "macro"),
    ("CNBC World", "https://www.cnbc.com/id/100727362/device/rss/rss.html", "macro"),
    ("MarketWatch", "https://feeds.content.dowjones.io/public/rss/mw_topstories", "equities"),
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/", "crypto"),
    (
        "Google News Macro",
        "https://news.google.com/rss/search?q=(Fed+OR+BOJ+OR+%22Bank+of+Japan%22+OR+ECB+OR+inflation+OR+tariff+OR+OPEC+OR+Nvidia+OR+Bitcoin)+when:2d&hl=en-US&gl=US&ceid=US:en",
        "macro",
    ),
    (
        "Google News ID",
        "https://news.google.com/rss/search?q=(IHSG+OR+Rupiah+OR+%22Bank+Indonesia%22+OR+MSCI+OR+BI-Rate)+when:2d&hl=id&gl=ID&ceid=ID:id",
        "indonesia",
    ),
    ("CNBC Indonesia", "https://www.cnbcindonesia.com/market/rss", "indonesia"),
    ("BACOOR NEWS", "https://news.bacoor.io/rss.xml", "crypto"),
]

_BACOOR_CACHE_PATH = Path(__file__).resolve().parent.parent / ".cache" / "bacoor_digest.json"
_BACOOR_CACHE_TTL = 6 * 3600

CAUSAL_RULES = [
    {
        "id": "boj_hawkish",
        "category": "macro",
        "label_id": "BOJ Hawkish / Suku Bunga Jepang Naik",
        "severity": 3,
        "must_match_any": [r"\bboj\b", r"bank of japan", r"\bueda\b", r"japanese yield", r"jgb yield", r"yen surges?"],
        "context_match_any": [r"hik", r"rais", r"tighten", r"hawkish", r"rate", r"yield", r"climb", r"surge", r"jump", r"yen"],
        "exclude_any": [r"hold steady", r"keep rates unchanged", r"dovish", r"delay hike", r"cut rate"],
        "cause_id": "Bank of Japan (BOJ) memberi sinyal atau menaikkan suku bunga / imbal hasil JGB menguat",
        "mechanism_id": "Penguatan Yen memicu pembongkaran Yen Carry Trade global dan menyedot likuiditas aset berisiko tinggi",
        "impacts": [
            {"asset": "BTC", "bias": "BEARISH", "note": "BTC tertekan pengetatan likuiditas yen carry trade"},
            {"asset": "Nasdaq", "bias": "BEARISH", "note": "Saham growth & AI rentan pengurangan leverage"},
            {"asset": "USD/JPY", "bias": "BEARISH", "note": "Yen menguat terhadap Dolar AS"},
            {"asset": "Nikkei", "bias": "BEARISH", "note": "Eksportir Jepang tertekan penguatan Yen"},
        ],
        "confirm_checks": [("btc", "<", 0), ("usdjpy", "<", 0), ("ndx", "<", 0)],
    },
    {
        "id": "boj_dovish",
        "category": "macro",
        "label_id": "BOJ Dovish / Tahan Suku Bunga",
        "severity": 2,
        "must_match_any": [r"\bboj\b", r"bank of japan", r"\bueda\b"],
        "context_match_any": [r"hold", r"dovish", r"unchanged", r"delay", r"stimulus", r"accommodative", r"pause"],
        "exclude_any": [],
        "cause_id": "Bank of Japan mempertahankan sikap dovish atau menunda kenaikan suku bunga",
        "mechanism_id": "Likuiditas Yen Carry Trade tetap longgar menopang aset berisiko global",
        "impacts": [
            {"asset": "BTC", "bias": "BULLISH", "note": "Likuiditas global tetap terjaga"},
            {"asset": "Nikkei", "bias": "BULLISH", "note": "Yen melemah menguntungkan eksportir Jepang"},
            {"asset": "Nasdaq", "bias": "BULLISH", "note": "Sentimen risk-on ekuitas terjaga"},
        ],
        "confirm_checks": [("btc", ">", 0), ("nikkei", ">", 0)],
    },
    {
        "id": "fed_hawkish",
        "category": "macro",
        "label_id": "The Fed Hawkish / Suku Bunga Tinggi Lebih Lama",
        "severity": 3,
        "must_match_any": [r"\bfed\b", r"federal reserve", r"\bfomc\b", r"\bpowell\b", r"\bwarsh\b", r"\bwaller\b"],
        "context_match_any": [r"hike", r"hawkish", r"higher for longer", r"tighten", r"raise", r"skip cut", r"pause cut", r"no cut"],
        "exclude_any": [r"rate cut", r"cuts? interest", r"dovish pivot"],
        "cause_id": "Pejabat The Fed / ekspektasi FOMC mengarah pada sikap hawkish & suku bunga tinggi lebih lama",
        "mechanism_id": "Biaya modal dan imbal hasil riil AS tetap ketat, menekan valuasi aset tanpa imbal hasil & growth",
        "impacts": [
            {"asset": "DXY", "bias": "BULLISH", "note": "Dolar AS menguat menarik arus dana global"},
            {"asset": "Emas", "bias": "BEARISH", "note": "Biaya peluang memegang emas meningkat"},
            {"asset": "BTC", "bias": "BEARISH", "note": "Likuiditas dolar mengetat menekan kripto"},
            {"asset": "Nasdaq", "bias": "BEARISH", "note": "Valuasi saham teknologi sensitif terhadap yield"},
            {"asset": "USD/IDR", "bias": "VOLATIL", "note": "Rupiah berpotensi tertekan penguatan USD"},
        ],
        "confirm_checks": [("dxy", ">", 0), ("gold", "<", 0), ("us10y", ">", 0)],
    },
    {
        "id": "fed_dovish",
        "category": "macro",
        "label_id": "The Fed Dovish / Peluang Pemangkasan Suku Bunga",
        "severity": 3,
        "must_match_any": [r"\bfed\b", r"federal reserve", r"\bfomc\b", r"\bpowell\b", r"\bwarsh\b"],
        "context_match_any": [r"rate cut", r"cuts? rate", r"dovish", r"easing", r"pivot", r"lower rate"],
        "exclude_any": [r"rule out", r"unlikely to cut", r"against cut"],
        "cause_id": "Sinyal dovish The Fed membuka peluang pelonggaran kebijakan moneter / pemangkasan suku bunga",
        "mechanism_id": "Ekspektasi turunnya biaya pinjaman melonggarkan kondisi keuangan global dan melemahkan Dolar AS",
        "impacts": [
            {"asset": "Nasdaq", "bias": "BULLISH", "note": "Saham growth & AI mendapat re-rating valuasi"},
            {"asset": "Emas", "bias": "BULLISH", "note": "Pelemahan USD & real yield mendorong emas"},
            {"asset": "BTC", "bias": "BULLISH", "note": "Ekspansi likuiditas mendukung aset kripto"},
            {"asset": "IHSG", "bias": "BULLISH", "note": "Arus modal asing berpeluang kembali ke EM"},
        ],
        "confirm_checks": [("spx", ">", 0), ("gold", ">", 0), ("btc", ">", 0)],
    },
    {
        "id": "inflation_hot",
        "category": "macro",
        "label_id": "Inflasi Global Memanas (CPI / PCE / PPI)",
        "severity": 3,
        "must_match_any": [r"\bcpi\b", r"\bpce\b", r"\bppi\b", r"\bu\.?s\.?\s+inflation\b", r"\bcore inflation\b"],
        "context_match_any": [r"hot", r"surge", r"jump", r"accelerat", r"above", r"sticky", r"ris", r"higher", r"heat"],
        "exclude_any": [r"cool", r"slow", r"ease", r"below", r"melandai", r"turun", r"beras", r"pangan"],
        "cause_id": "Data inflasi global (CPI/PCE/PPI) tetap membandel atau naik melampaui perkiraan pasar",
        "mechanism_id": "Mempersempit ruang pelonggaran bank sentral dan mendorong imbal hasil obligasi naik",
        "impacts": [
            {"asset": "US10Y", "bias": "BULLISH", "note": "Yield obligasi pemerintah AS terdorong naik"},
            {"asset": "Nasdaq", "bias": "BEARISH", "note": "Tekanan valuasi pada saham durasi panjang"},
            {"asset": "BTC", "bias": "BEARISH", "note": "Sentimen pengetatan likuiditas membebani kripto"},
        ],
        "confirm_checks": [("us10y", ">", 0), ("ndx", "<", 0)],
    },
    {
        "id": "inflation_cool",
        "category": "macro",
        "label_id": "Inflasi Global Melandai / Disinflasi",
        "severity": 2,
        "must_match_any": [r"\bcpi\b", r"\bpce\b", r"\bppi\b", r"\bu\.?s\.?\s+inflation\b", r"\bcore inflation\b"],
        "context_match_any": [r"cool", r"slow", r"ease", r"drop", r"below", r"soft"],
        "exclude_any": [r"beras", r"pangan"],
        "cause_id": "Tekanan inflasi global melandai lebih cepat dari kekhawatiran pasar",
        "mechanism_id": "Memberikan ruang bagi bank sentral bersikap lebih akomodatif dan meredakan yield obligasi",
        "impacts": [
            {"asset": "S&P 500", "bias": "BULLISH", "note": "Selera risiko ekuitas meningkat"},
            {"asset": "Emas", "bias": "BULLISH", "note": "Yield turun menopang harga logam mulia"},
            {"asset": "BTC", "bias": "BULLISH", "note": "Aset berisiko menguat seiring meredanya yield"},
        ],
        "confirm_checks": [("us10y", "<", 0), ("spx", ">", 0)],
    },
    {
        "id": "us_tariffs",
        "category": "commodities",
        "label_id": "Eskalasi Tarif Dagang & Sanksi",
        "severity": 3,
        "must_match_any": [r"tariff", r"tarif", r"trade war", r"perang dagang", r"import dut"],
        "context_match_any": [r"china", r"tiongkok", r"eu", r"trump", r"new", r"hike", r"broad", r"threat", r"impos", r"baru", r"naik"],
        "exclude_any": [r"ease tariff", r"lift tariff", r"drop tariff"],
        "cause_id": "Pemerintah AS menyiapkan atau memberlakukan tarif dagang baru terhadap mitra dagang utama",
        "mechanism_id": "Mengganggu rantai pasok manufaktur global, menekan ekspor Asia & komoditas industri, serta memicu risiko stagflasi",
        "impacts": [
            {"asset": "Tembaga", "bias": "BEARISH", "note": "Prospek permintaan manufaktur global tertekan"},
            {"asset": "Hang Seng", "bias": "BEARISH", "note": "Saham Tiongkok/Asia terkena sentimen tarif"},
            {"asset": "DXY", "bias": "BULLISH", "note": "Dolar AS menguat secara defensif"},
            {"asset": "BTC", "bias": "BEARISH", "note": "Ketidakpastian makro memicu pengurangan risiko"},
        ],
        "confirm_checks": [("copper", "<", 0), ("hsi", "<", 0)],
    },
    {
        "id": "oil_supply_shock",
        "category": "commodities",
        "label_id": "Risiko Pasokan Minyak / Geopolitik Timur Tengah",
        "severity": 2,
        "must_match_any": [r"\boil\b", r"brent", r"\bwti\b", r"crude", r"hormuz", r"opec", r"minyak"],
        "context_match_any": [r"attack", r"tanker", r"disrupt", r"cut", r"surge", r"jump", r"iran", r"middle east", r"war", r"sanction", r"serangan", r"naik"],
        "exclude_any": [r"glut", r"surplus", r"slump", r"plunge", r"tumble"],
        "cause_id": "Gangguan pasokan energi / ketegangan geopolitik jalur minyak (Selat Hormuz / OPEC+)",
        "mechanism_id": "Premi risiko energi meningkat sehingga harga minyak mentah naik dan menahan laju disinflasi global",
        "impacts": [
            {"asset": "Brent/WTI", "bias": "BULLISH", "note": "Harga minyak menguat terdorong premi pasokan"},
            {"asset": "Inflasi", "bias": "VOLATIL", "note": "Biaya energi membebani importir BBM & bank sentral"},
        ],
        "confirm_checks": [("brent", ">", 0), ("wti", ">", 0)],
    },
    {
        "id": "oil_supply_glut",
        "category": "commodities",
        "label_id": "Kelebihan Pasokan / Pelemahan Minyak",
        "severity": 2,
        "must_match_any": [r"\boil\b", r"brent", r"\bwti\b", r"crude", r"opec", r"minyak"],
        "context_match_any": [r"glut", r"surplus", r"drop", r"fall", r"slump", r"plunge", r"tumble", r"decline", r"output rise", r"turun", r"anjlok"],
        "exclude_any": [],
        "cause_id": "Sinyal surplus pasokan / peningkatan produksi menekan harga minyak mentah",
        "mechanism_id": "Tekanan inflasi biaya energi mereda sehingga menguntungkan negara importir minyak",
        "impacts": [
            {"asset": "Brent/WTI", "bias": "BEARISH", "note": "Harga minyak mentah terkoreksi"},
            {"asset": "Ekuitas", "bias": "BULLISH", "note": "Beban biaya energi industri berkurang"},
        ],
        "confirm_checks": [("brent", "<", 0)],
    },
    {
        "id": "ai_tech_rout",
        "category": "equities",
        "label_id": "Tekanan Valuasi & Aksi Jual Sektor AI / Chip",
        "severity": 2,
        "must_match_any": [r"nvidia", r"\bnvda\b", r"anthropic", r"semiconductor", r"\bchip", r"\bai\b"],
        "context_match_any": [r"rout", r"plunge", r"selloff", r"sell-off", r"slump", r"drop", r"fall", r"tumble", r"bubble", r"capex", r"probe", r"ban", r"below ipo", r"sink", r"fear", r"subpoena", r"contradict", r"weak"],
        "exclude_any": [],
        "cause_id": "Kekhawatiran valuasi, belanja modal (capex) besar, atau aksi ambil untung menekan saham AI & chip",
        "mechanism_id": "Dana institusional berputar keluar dari saham teknologi berbeta tinggi menuju sektor defensif & value",
        "impacts": [
            {"asset": "Nasdaq", "bias": "BEARISH", "note": "Tekanan jual terkonsentrasi di semikonduktor & AI"},
            {"asset": "Defensif (XLV/XLP)", "bias": "BULLISH", "note": "Rotasi ke sektor kesehatan & konsumsi pokok"},
        ],
        "confirm_checks": [("ndx", "<", 0), ("nvda", "<", 0)],
    },
    {
        "id": "ai_tech_rally",
        "category": "equities",
        "label_id": "Reli Sektor AI & Semikonduktor",
        "severity": 2,
        "must_match_any": [r"nvidia", r"\bnvda\b", r"anthropic", r"semiconductor", r"\bchip", r"\bai\b"],
        "context_match_any": [r"surge", r"rally", r"soar", r"jump", r"rebound", r"beat", r"boom", r"climb", r"gain", r"menguat", r"melonjak"],
        "exclude_any": [r"sink", r"plunge", r"drop", r"fall", r"fear", r"weak", r"subpoena", r"contradict"],
        "cause_id": "Katalis positif korporasi AI dan permintaan komputasi memicu aksi beli pada saham semikonduktor",
        "mechanism_id": "Selera risiko teknologi kembali menguat mengangkat indeks Nasdaq dan S&P 500",
        "impacts": [
            {"asset": "Nasdaq", "bias": "BULLISH", "note": "Chip & megacap AI memimpin penguatan indeks"},
            {"asset": "S&P 500", "bias": "BULLISH", "note": "Bobot teknologi mendorong reli pasar luas"},
        ],
        "confirm_checks": [("ndx", ">", 0)],
    },
    {
        "id": "crypto_outflow",
        "category": "crypto",
        "label_id": "Tekanan Outflow ETF & Likuidasi Kripto",
        "severity": 2,
        "must_match_any": [r"bitcoin", r"\bbtc\b", r"crypto", r"ethereum", r"\beth\b", r"kripto"],
        "context_match_any": [r"outflow", r"withdraw", r"liquidat", r"crash", r"plunge", r"slump", r"drop", r"fall", r"underwater", r"selloff", r"turun", r"anjlok"],
        "exclude_any": [],
        "cause_id": "Arus keluar (outflow) dana ETF / aksi de-leveraging melanda pasar aset kripto",
        "mechanism_id": "Penjualan spot dan likuidasi kontrak berjangka memperdalam tekanan jangka pendek pada BTC & altcoin",
        "impacts": [
            {"asset": "BTC", "bias": "BEARISH", "note": "Menguji area support psikologis utama"},
            {"asset": "Altcoins", "bias": "BEARISH", "note": "Beta tinggi turun lebih tajam dibanding BTC"},
        ],
        "confirm_checks": [("btc", "<", 0)],
    },
    {
        "id": "crypto_inflow",
        "category": "crypto",
        "label_id": "Arus Masuk Institusional & Reli Kripto",
        "severity": 2,
        "must_match_any": [r"bitcoin", r"\bbtc\b", r"crypto", r"ethereum", r"\beth\b", r"kripto"],
        "context_match_any": [r"inflow", r"surge", r"rally", r"soar", r"jump", r"reclaim", r"breakout", r"adopt", r"etf buy", r"menguat", r"naik"],
        "exclude_any": [],
        "cause_id": "Arus masuk dana ETF dan akumulasi institusional mendorong sentimen pasar kripto",
        "mechanism_id": "Permintaan spot menyerap pasokan bursa dan memicu short-covering di derivatif",
        "impacts": [
            {"asset": "BTC", "bias": "BULLISH", "note": "Momentum penguatan kembali terbentuk"},
            {"asset": "ETH/SOL", "bias": "BULLISH", "note": "Likuiditas berputar ke altcoin berkapitalisasi besar"},
        ],
        "confirm_checks": [("btc", ">", 0)],
    },
    {
        "id": "gold_haven",
        "category": "commodities",
        "label_id": "Permintaan Safe-Haven & Beli Emas",
        "severity": 2,
        "must_match_any": [r"\bgold\b", r"bullion", r"xau", r"emas"],
        "context_match_any": [r"surge", r"rally", r"safe haven", r"safe-haven", r"rebound", r"climb", r"gain", r"record", r"dip buying", r"naik", r"menguat"],
        "exclude_any": [],
        "cause_id": "Permintaan aset lindung nilai (safe-haven) atau pelemahan USD mendorong pembelian emas",
        "mechanism_id": "Investor mengalihkan dana ke logam mulia di tengah ketidakpastian geopolitik atau ekspektasi pelonggaran suku bunga",
        "impacts": [{"asset": "Emas (XAU/USD)", "bias": "BULLISH", "note": "Tren permintaan aset riil menguat"}],
        "confirm_checks": [("gold", ">", 0)],
    },
    {
        "id": "gold_pressure",
        "category": "commodities",
        "label_id": "Tekanan Jual Emas / Penguatan USD",
        "severity": 2,
        "must_match_any": [r"\bgold\b", r"bullion", r"xau", r"emas"],
        "context_match_any": [r"fall", r"drop", r"slump", r"plunge", r"low", r"retreat", r"weigh", r"melemah", r"turun", r"anjlok"],
        "exclude_any": [],
        "cause_id": "Kenaikan Dolar AS, imbal hasil obligasi, atau kebutuhan likuidasi menekan harga emas spot",
        "mechanism_id": "Biaya peluang memegang logam mulia meningkat sehingga memicu aksi ambil untung",
        "impacts": [{"asset": "Emas (XAU/USD)", "bias": "BEARISH", "note": "Menguji support jangka pendek"}],
        "confirm_checks": [("gold", "<", 0)],
    },
    {
        "id": "bi_indonesia",
        "category": "indonesia",
        "label_id": "Kebijakan Bank Indonesia & Stabilitas Rupiah",
        "severity": 2,
        "must_match_any": [r"bank indonesia", r"bi-rate", r"bi rate", r"rupiah", r"srbi", r"jisdor"],
        "context_match_any": [r"suku bunga", r"intervensi", r"stabil", r"menguat", r"melemah", r"tekan", r"naik", r"tahan", r"inflasi", r"rate"],
        "exclude_any": [],
        "cause_id": "Dinamika kebijakan moneter Bank Indonesia dan pergerakan kurs Rupiah di tengah arus modal global",
        "mechanism_id": "Suku bunga domestik & intervensi BI menentukan daya tarik imbal hasil SBN serta stabilitas perbankan IHSG",
        "impacts": [
            {"asset": "USD/IDR", "bias": "VOLATIL", "note": "Sensitif terhadap DXY & langkah stabilisasi BI"},
            {"asset": "IHSG", "bias": "VOLATIL", "note": "Saham perbankan besar mengikuti arah arus asing"},
        ],
        "confirm_checks": [],
    },
    {
        "id": "msci_indonesia",
        "category": "indonesia",
        "label_id": "Kajian Indeks MSCI & Arus Asing IHSG",
        "severity": 3,
        "must_match_any": [r"\bmsci\b"],
        "context_match_any": [r"indonesia", r"ihsg", r"standalone", r"emerging", r"reklasifikasi", r"bobot", r"asing"],
        "exclude_any": [],
        "cause_id": "Perkembangan tinjauan atau reklasifikasi indeks MSCI terhadap pasar modal Indonesia",
        "mechanism_id": "Perubahan bobot atau status indeks memengaruhi alokasi dana pasif institusi global ke saham unggulan IDX",
        "impacts": [
            {"asset": "IHSG", "bias": "VOLATIL", "note": "Saham blue-chip berkapitalisasi besar sensitif arus keluar-masuk asing"},
        ],
        "confirm_checks": [],
    },
    {
        "id": "us_growth_weak",
        "category": "macro",
        "label_id": "Perlambatan Ekonomi & Data Tenaga Kerja AS",
        "severity": 2,
        "must_match_any": [r"payroll", r"unemployment", r"jobless", r"recession", r"\bgdp\b", r"\bpmi\b", r"home sales"],
        "context_match_any": [r"miss", r"weak", r"slump", r"contract", r"slow", r"low", r"layoff", r"cool", r"melambat", r"turun"],
        "exclude_any": [],
        "cause_id": "Indikator pertumbuhan / tenaga kerja AS menunjukkan sinyal perlambatan aktivitas ekonomi",
        "mechanism_id": "Investor cenderung masuk ke obligasi pemerintah AS (yield turun) namun mencemaskan prospek laba korporasi siklikal",
        "impacts": [
            {"asset": "US10Y", "bias": "BEARISH", "note": "Permintaan safe-haven obligasi menekan yield"},
            {"asset": "Komoditas Industri", "bias": "BEARISH", "note": "Kekhawatiran permintaan global membebani tembaga/energi"},
        ],
        "confirm_checks": [("us10y", "<", 0)],
    },
    {
        "id": "ism_jolts_strong",
        "category": "macro",
        "label_id": "Ekonomi & Manufaktur AS Solid (ISM / JOLTS)",
        "severity": 3,
        "must_match_any": [r"\bism\b", r"\bjolts\b", r"job openings", r"manufacturing pmi", r"payrolls?"],
        "context_match_any": [r"strong", r"beat", r"ris", r"expand", r"surge", r"jump", r"above", r"55\.4", r"7\.74", r"stabil"],
        "exclude_any": [r"miss", r"slump", r"weak", r"contract"],
        "cause_id": "Data manufaktur ISM / lowongan kerja JOLTS AS mencerminkan aktivitas ekonomi yang tetap ekspansif",
        "mechanism_id": "Mendorong kenaikan yield US Treasury dan Dolar AS; saham siklikal/AI terbantu pertumbuhan, sementara emas & kripto tertekan suku bunga ketat",
        "impacts": [
            {"asset": "US10Y", "bias": "BULLISH", "note": "Imbal hasil obligasi AS terdorong naik"},
            {"asset": "DXY", "bias": "BULLISH", "note": "Dolar AS menguat menopang sentimen hawkish"},
            {"asset": "Emas", "bias": "BEARISH", "note": "Tekanan kenaikan yield & USD membatasi emas"},
            {"asset": "BTC", "bias": "VOLATIL", "note": "Likuiditas ketat menantang aset berisiko"},
        ],
        "confirm_checks": [("us10y", ">", 0), ("dxy", ">", 0)],
    },
    {
        "id": "yen_weakening_carry",
        "category": "macro",
        "label_id": "Pelemahan Yen & Risk-On Ekuitas Asia",
        "severity": 2,
        "must_match_any": [r"\byen\b", r"usd/jpy", r"\bjpy\b"],
        "context_match_any": [r"weaken", r"falls?", r"slips?", r"drops?", r"advance", r"carry"],
        "exclude_any": [r"surges?", r"strengthens?", r"jumps?"],
        "cause_id": "Pelemahan Yen Jepang terhadap Dolar AS meredakan kekhawatiran pembongkaran carry trade",
        "mechanism_id": "Likuiditas global lebih stabil menopang bursa Asia dan aset berisiko",
        "impacts": [
            {"asset": "Nikkei", "bias": "BULLISH", "note": "Saham eksportir Jepang menguat"},
            {"asset": "USD/JPY", "bias": "BULLISH", "note": "Dolar menguat atas Yen"},
        ],
        "confirm_checks": [("usdjpy", ">", 0), ("nikkei", ">", 0)],
    },
]


def _clean_text(s: str) -> str:
    txt = html_lib.unescape(s or "")
    txt = re.sub(r"<[^>]+>", " ", txt)
    return re.sub(r"\s+", " ", txt).strip()


def _parse_ts(val) -> int:
    if isinstance(val, (int, float)) and val > 0:
        return int(val)
    if not val:
        return int(time.time())
    s = str(val).strip()
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return int(dt.datetime.fromisoformat(s).timestamp())
    except Exception:
        pass
    try:
        parsed = email.utils.parsedate_to_datetime(s)
        if parsed is not None:
            return int(parsed.timestamp())
    except Exception:
        pass
    return int(time.time())


def _match_rule(title: str, summary: str) -> dict | None:
    text = f"{title} {summary}".lower()
    best = None
    best_score = -1
    for rule in CAUSAL_RULES:
        if rule["exclude_any"] and any(re.search(pat, text) for pat in rule["exclude_any"]):
            continue
        if not any(re.search(pat, text) for pat in rule["must_match_any"]):
            continue
        ctx_hits = sum(1 for pat in rule["context_match_any"] if re.search(pat, text))
        if ctx_hits == 0:
            continue
        title_hit = any(re.search(pat, title.lower()) for pat in rule["must_match_any"])
        score = rule["severity"] * 10 + ctx_hits * 2 + (5 if title_hit else 0)
        if score > best_score:
            best_score = score
            best = rule
    return best


def _fetch_finnhub(category: str, limit: int = 16) -> list[dict]:
    key = os.getenv("FINNHUB_API_KEY")
    if not key:
        return []
    try:
        r = requests.get(
            "https://finnhub.io/api/v1/news",
            params={"category": category, "token": key},
            headers=HEADERS,
            timeout=12,
        )
        r.raise_for_status()
        out = []
        cat = "crypto" if category == "crypto" else "macro"
        for it in (r.json() or [])[:limit]:
            title = _clean_text(it.get("headline", ""))
            if not title:
                continue
            out.append({
                "source": f"Finnhub ({it.get('source', 'Market')})",
                "source_type": "API Resmi",
                "title": title,
                "summary": _clean_text(it.get("summary", ""))[:220],
                "link": it.get("url", ""),
                "ts": _parse_ts(it.get("datetime")),
                "category": cat,
            })
        return out
    except Exception:
        return []


def _fetch_newsapi(query: str, lang: str, category: str, page_size: int = 15) -> list[dict]:
    key = os.getenv("NEWS_API_KEY")
    if not key:
        return []
    try:
        from_dt = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)).strftime("%Y-%m-%d")
        r = requests.get(
            "https://newsapi.org/v2/everything",
            params={
                "q": query,
                "language": lang,
                "from": from_dt,
                "sortBy": "publishedAt",
                "pageSize": page_size,
                "apiKey": key,
            },
            headers=HEADERS,
            timeout=12,
        )
        r.raise_for_status()
        out = []
        for art in r.json().get("articles") or []:
            title = _clean_text(art.get("title", ""))
            if not title or title == "[Removed]":
                continue
            src_name = (art.get("source") or {}).get("name") or "NewsAPI"
            out.append({
                "source": f"{src_name} (NewsAPI)",
                "source_type": "API Resmi",
                "title": title,
                "summary": _clean_text(art.get("description") or "")[:220],
                "link": art.get("url", ""),
                "ts": _parse_ts(art.get("publishedAt")),
                "category": category,
            })
        return out
    except Exception:
        return []


def _fetch_rss(source: str, url: str, category: str, limit: int = 10) -> list[dict]:
    try:
        r = requests.get(url, headers=HEADERS, timeout=12)
        r.raise_for_status()
        root = ET.fromstring(r.content)
        is_bacoor = source.startswith("BACOOR")
        src_type = "RSS Agregator AI" if is_bacoor else "RSS Penerbit"
        out = []
        for it in root.iter("item"):
            title = _clean_text(it.findtext("title") or "")
            link = (it.findtext("link") or "").strip()
            desc = _clean_text(it.findtext("description") or "")[:220]
            pub = it.findtext("pubDate") or it.findtext("{http://purl.org/dc/elements/1.1/}date")
            item_cat = category
            if is_bacoor:
                rss_cats = {_clean_text(c.text or "").lower() for c in it.findall("category") if c.text}
                if "markets" in rss_cats:
                    item_cat = "macro"
            if title:
                out.append({
                    "source": source,
                    "source_type": src_type,
                    "title": title,
                    "summary": desc,
                    "link": link,
                    "ts": _parse_ts(pub),
                    "category": item_cat,
                })
            if len(out) >= limit:
                break
        return out
    except Exception:
        return []


def _fetch_bacoor_daily_digest() -> list[dict]:
    """Fetch latest BACOOR NEWS 'Market in 24h' (#s9 Macro & Markets) with 6h JSON cache.

    Strictly respects robots.txt (Allow: /; never accesses /data/, /frag/, or /__).
    """
    cached: dict = {}
    try:
        if _BACOOR_CACHE_PATH.exists():
            cached = json.loads(_BACOOR_CACHE_PATH.read_text(encoding="utf-8"))
            if (
                isinstance(cached, dict)
                and cached.get("items")
                and (time.time() - float(cached.get("fetched_at", 0))) < _BACOOR_CACHE_TTL
            ):
                return cached["items"]
    except Exception:
        cached = {}

    try:
        sm = requests.get("https://news.bacoor.io/news-sitemap.xml", headers=HEADERS, timeout=12)
        sm.raise_for_status()
        matches = re.findall(r"(https://news\.bacoor\.io/market-(\d{4}-\d{2}-\d{2})/)", sm.text)
        if not matches:
            return cached.get("items", []) if isinstance(cached, dict) else []

        latest_url, date_str = max(matches, key=lambda pair: pair[1])
        page = requests.get(latest_url, headers=HEADERS, timeout=12)
        page.raise_for_status()
        body = page.text

        title_m = re.search(r"<title[^>]*>(.*?)</title>", body, re.S | re.I)
        raw_title = _clean_text(title_m.group(1)) if title_m else f"Market in 24h ({date_str})"
        title = re.sub(r"\s*\|\s*BACOOR NEWS\s*$", "", raw_title, flags=re.I).strip()

        sec_m = re.search(
            r'<h2\b[^>]*\bid=["\']s9["\'][^>]*>.*?</h2>(.*?)(?=<h[12]\b|</article|</main|</body>)',
            body,
            re.S | re.I,
        )
        summary = ""
        if sec_m:
            sec_html = re.sub(r"<svg\b.*?</svg>", "", sec_m.group(1), flags=re.S | re.I)
            paras = [_clean_text(p) for p in re.findall(r"<p\b[^>]*>(.*?)</p>", sec_html, re.S | re.I)]
            paras = [re.sub(r"([+\-])\s+(\d)", r"\1\2", p) for p in paras if p]
            summary = " · ".join(paras) if paras else _clean_text(sec_html)
        if not summary:
            meta_m = re.search(
                r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']',
                body,
                re.S | re.I,
            )
            summary = _clean_text(meta_m.group(1)) if meta_m else ""

        pub_m = re.search(
            r'<meta[^>]+property=["\']article:published_time["\'][^>]+content=["\'](.*?)["\']',
            body,
            re.S | re.I,
        )
        pub_raw = pub_m.group(1).strip() if pub_m else f"{date_str}T00:00:00Z"

        item = {
            "source": "BACOOR NEWS (24h Digest)",
            "source_type": "RSS Agregator AI",
            "title": title,
            "summary": summary[:280],
            "link": f"{latest_url}#s9",
            "ts": _parse_ts(pub_raw),
            "category": "macro",
        }
        try:
            _BACOOR_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            _BACOOR_CACHE_PATH.write_text(
                json.dumps({"fetched_at": int(time.time()), "items": [item]}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass
        return [item]
    except Exception:
        return cached.get("items", []) if isinstance(cached, dict) else []


def _dedupe(articles: list[dict]) -> list[dict]:
    kept: list[dict] = []
    seen_tokens: list[set[str]] = []
    for art in articles:
        toks = {w for w in re.findall(r"[a-z0-9]{3,}", art["title"].lower()) if w not in {"the", "and", "for", "with", "that", "from", "yang", "dan"}}
        if not toks:
            continue
        dup = False
        for prev in seen_tokens:
            inter = len(toks & prev)
            union = len(toks | prev)
            if union > 0 and (inter / union) >= 0.60:
                dup = True
                break
        if not dup:
            seen_tokens.append(toks)
            kept.append(art)
    return kept


def _confirm_event(rule: dict, quotes: dict) -> str:
    checks = rule.get("confirm_checks") or []
    if not checks or not quotes:
        return "WATCH"
    evaluated = 0
    matched = 0
    for key, op, thresh in checks:
        q = quotes.get(key) or {}
        if not q.get("ok") or q.get("pct") is None:
            continue
        evaluated += 1
        val = q["pct"]
        if (op == "<" and val < thresh) or (op == ">" and val > thresh):
            matched += 1
    if evaluated == 0:
        return "WATCH"
    return "CONFIRMED" if matched >= 1 else "DIVERGENT"


def fetch_news_and_events(
    quotes: dict | None = None,
    max_items: int = 70,
) -> tuple[list[dict], list[dict]]:
    """Fetch live news in parallel from accountable APIs (Finnhub, NewsAPI) & publisher RSS feeds."""
    tasks = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        tasks.append(pool.submit(_fetch_finnhub, "general", 20))
        tasks.append(pool.submit(_fetch_finnhub, "crypto", 14))
        tasks.append(pool.submit(
            _fetch_newsapi,
            '("Federal Reserve" OR "Bank of Japan" OR BOJ OR ISM OR JOLTS OR inflation OR tariff OR OPEC OR Nvidia OR Bitcoin)',
            "en",
            "macro",
            18,
        ))
        tasks.append(pool.submit(
            _fetch_newsapi,
            '(IHSG OR Rupiah OR "Bank Indonesia" OR MSCI OR "BI-Rate")',
            "id",
            "indonesia",
            12,
        ))
        for src, url, cat in RSS_FEEDS:
            tasks.append(pool.submit(_fetch_rss, src, url, cat, 10))
        tasks.append(pool.submit(_fetch_bacoor_daily_digest))
        raw: list[dict] = []
        for t in tasks:
            raw.extend(t.result())

    cutoff = int(time.time()) - 72 * 3600
    fresh = [a for a in raw if a.get("ts", 0) >= cutoff]
    fresh.sort(key=lambda x: x["ts"], reverse=True)
    deduped = _dedupe(fresh)
    articles = deduped[:max_items]
    digest = next((a for a in deduped if a.get("source") == "BACOOR NEWS (24h Digest)"), None)
    if digest and digest not in articles and max_items > 0:
        articles = articles[: max_items - 1] + [digest]

    now_ts = int(time.time())
    grouped: dict[str, dict] = {}
    for art in articles:
        dt_wib = dt.datetime.fromtimestamp(art["ts"], tz=WIB)
        age_m = max(1, (now_ts - art["ts"]) // 60)
        art["published_wib"] = dt_wib.strftime("%d %b %H:%M WIB")
        art["age_label"] = f"{age_m}m lalu" if age_m < 60 else (f"{age_m // 60}j lalu" if age_m < 1440 else f"{age_m // 1440}h lalu")

        rule = _match_rule(art["title"], art["summary"])
        if rule:
            art["category"] = rule["category"]
            art["causal"] = {
                "rule_id": rule["id"],
                "label": rule["label_id"],
                "cause": rule["cause_id"],
                "mechanism": rule["mechanism_id"],
                "impacts": rule["impacts"],
            }
            if rule["id"] not in grouped:
                grouped[rule["id"]] = {
                    "id": rule["id"],
                    "category": rule["category"],
                    "label": rule["label_id"],
                    "severity": rule["severity"],
                    "cause": rule["cause_id"],
                    "mechanism": rule["mechanism_id"],
                    "impacts": rule["impacts"],
                    "status": _confirm_event(rule, quotes or {}),
                    "count": 0,
                    "headlines": [],
                }
            g = grouped[rule["id"]]
            g["count"] += 1
            if len(g["headlines"]) < 2:
                g["headlines"].append({
                    "title": art["title"],
                    "source": art["source"],
                    "link": art["link"],
                    "published_wib": art["published_wib"],
                })
        else:
            art["causal"] = None

    events = sorted(
        grouped.values(),
        key=lambda e: (1 if e["status"] == "CONFIRMED" else 0, e["severity"], e["count"]),
        reverse=True,
    )
    return articles, events


def analyze_synthetic_headlines(headlines: list[dict], quotes: dict) -> tuple[list[dict], list[dict]]:
    """Helper for deterministic causal-chain unit testing on arbitrary headlines."""
    grouped: dict[str, dict] = {}
    tagged = []
    for h in headlines:
        title = h.get("title", "")
        summary = h.get("summary", "")
        rule = _match_rule(title, summary)
        item = dict(h)
        if rule:
            item["causal"] = {
                "rule_id": rule["id"],
                "label": rule["label_id"],
                "cause": rule["cause_id"],
                "mechanism": rule["mechanism_id"],
                "impacts": rule["impacts"],
            }
            if rule["id"] not in grouped:
                grouped[rule["id"]] = {
                    "id": rule["id"],
                    "category": rule["category"],
                    "label": rule["label_id"],
                    "severity": rule["severity"],
                    "cause": rule["cause_id"],
                    "mechanism": rule["mechanism_id"],
                    "impacts": rule["impacts"],
                    "status": _confirm_event(rule, quotes),
                    "count": 0,
                    "headlines": [],
                }
            grouped[rule["id"]]["count"] += 1
            grouped[rule["id"]]["headlines"].append(item)
        else:
            item["causal"] = None
        tagged.append(item)
    events = sorted(grouped.values(), key=lambda e: (e["severity"], e["count"]), reverse=True)
    return tagged, events
