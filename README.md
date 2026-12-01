# GMR-AUTO — Global Market Review, Causal News Engine & Telegram Bot

Platform otomatis riset makro lintas aset (setara format `GMR_24Nov2026.md`) yang menggabungkan data pasar *live*, agregator berita finansial multi-sumber, mesin kausalitas **SEBAB ➔ DAMPAK**, perhitungan **Indeks Kuantitatif RORO**, pengiriman otomatis ke **Telegram**, serta **Web Dashboard & Terminal Berita Live** di GitHub Pages.

- **Live Web Dashboard:** https://studikarangsambung.github.io/gmr-auto/
- **JSON Endpoints:** `report.json`, `news.json`, dan `GMR_latest.md`

## Arsitektur & Sumber Data

1. **Market Data (`gmr/data.py`)**
   - **Yahoo Finance:** Indeks AS (`^GSPC`, `^IXIC`, `^DJI`), Volatilitas (`^VIX`), Dolar & Kurs (`DX-Y.NYB`, `IDR=X`, `JPY=X`, `MYR=X`), Imbal Hasil Obligasi (`^TNX`, `2YY=F`), Komoditas (`BZ=F`, `CL=F`, `GC=F`, `HG=F`), Bursa Regional (`^N225`, `^HSI`, `^STI`, `^JKSE`), Mega-AI (`NVDA`, `ANT`, `AAPL`, `MSFT`, `AMZN`, `GOOGL`, `META`, `TSLA`, `AMD`, `MU`, `AVGO`), dan 8 Sector ETF (`XLK`, `XLF`, `XLV`, `XLE`, `XLP`, `XLY`, `XLI`, `XLC`).
   - **CoinGecko & Alternative.me:** Harga kripto 24/7 (`BTC`, `ETH`, `SOL`, Top 15 non-stablecoin) serta *Crypto Fear & Greed Index*.
   - **FRED API:** Batubara Australia (`PCOALAUUSDM`), CPO (`PPOILUSDM`), Fed Funds Target (`DFEDTARU`), CPI YoY (`CPIAUCSL`), dan Core PCE YoY (`PCEPILFE`).
   - **Kalender Ekonomi:** Jadwal rilis High/Medium Impact dalam zona waktu WIB (`Asia/Jakarta`).
2. **Causal News Engine (`gmr/news.py`)**
   - Mengambil berita real-time dari **Finnhub**, **NewsAPI**, dan **7 RSS Feed Terverifikasi** (`CNBC Markets`, `CNBC World`, `MarketWatch`, `CoinDesk`, `Google News Macro`, `Google News Indonesia`, `CNBC Indonesia`).
   - Mendeteksi 18+ pemicu kausal makro (misal: *BOJ menaikkan suku bunga -> Yen Carry Trade unwind -> BTC & Nasdaq tertekan [BEARISH]*, *The Fed Hawkish*, *Tarif Baru AS*, *Guncangan Minyak Hormuz*, *Outflow ETF Kripto*, *Kebijakan BI & MSCI Indonesia*) dan mengonfirmasinya dengan arah harga *live*.
3. **RORO Index, Proyeksi & Narasi (`gmr/roro.py`, `gmr/projections.py`, `gmr/narrative.py`)**
   - Menghitung Indeks RORO `[-100, +100]` dari 6 pilar terbobot.
   - Menyusun matriks skenario, rentang proyeksi 1 pekan berbasis volatilitas 20 hari, laporan Markdown `GMR_latest.md`, serta siaran **MARKET FLASH ALERT** format Telegram & WhatsApp.
4. **Otomasi GitHub Actions (`.github/workflows/`)**
   - `refresh.yml`: Memperbarui dashboard web & berita otomatis setiap ~30 menit pada hari kerja (dan tiap 2 jam di akhir pekan).
   - `send.yml`: Mengirim laporan lengkap ke Telegram pada jadwal pagi (~07:00 WIB) & malam (~19:30 WIB), atau manual via `workflow_dispatch`.

## Menjalankan Secara Lokal

```bash
pip install -r requirements.txt
cp .env.example .env   # isi API key Anda

# Uji tanpa mengirim ke Telegram (membangun docs/ & mencetak pesan)
python run_once.py --dry

# Bangun laporan, perbarui docs/, dan kirim ke Telegram
python run_once.py --send
```

## GitHub Secrets yang Dibutuhkan

Pastikan secret berikut terdaftar di *Repository Settings → Secrets and variables → Actions*:
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`
- `FRED_API_KEY`
- `FINNHUB_API_KEY`
- `NEWS_API_KEY`
- *(Opsional)* `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` untuk pengayaan narasi AI.
