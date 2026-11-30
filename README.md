# GMR Auto â€” laporan pasar otomatis ke Telegram + dashboard (tanpa laptop)

Berjalan 24/7 di **GitHub Actions** (gratis). Dashboard di **GitHub Pages**. Laptop boleh mati.

## Deploy (sekali saja, ~5 menit)

1. Buat repo **public** baru di GitHub (Pages gratis hanya untuk repo public), mis. `gmr-auto`.
2. Push folder ini:
   ```powershell
   cd gmr-auto
   git remote add origin https://github.com/<USERNAME>/gmr-auto.git
   git branch -M main
   git push -u origin main
   ```
3. Repo -> **Settings -> Secrets and variables -> Actions -> New repository secret**, tambahkan:
   | Nama | Isi |
   |---|---|
   | `TELEGRAM_BOT_TOKEN` | token bot dari @BotFather |
   | `TELEGRAM_CHAT_ID` | chat id tujuan |
   | `FRED_API_KEY` | key gratis dari fred.stlouisfed.org (untuk batubara & CPO) |
4. Repo -> **Settings -> Pages** -> Source: *Deploy from a branch* -> Branch `main`, folder `/docs`.
5. Repo -> **Actions** -> pilih *GMR - Kirim laporan Telegram* -> **Run workflow** untuk uji pertama.

Dashboard: `https://<USERNAME>.github.io/gmr-auto/`

## Jadwal (UTC di workflow, WIB di tabel)
| Workflow | Waktu | Fungsi |
|---|---|---|
| `send.yml` | 07:00 & 19:30 WIB setiap hari | kirim Telegram + update dashboard |
| `refresh.yml` | tiap 30 mnt (Sen-Jum), tiap 3 jam (Sab-Min) | update dashboard saja |

Ubah jam di `.github/workflows/send.yml` (cron = UTC, WIB = UTC+7). Cron GitHub itu *best-effort*: menit :00/:30 paling padat dan bisa telat 30-60 mnt, jadi dipasang di menit sepi (:47, :17) agar laporan tiba mendekati 07:00 & 19:30 WIB. Untuk presisi ketat perlu server sendiri.

## Sumber data (gratis)
| Data | Sumber | Catatan |
|---|---|---|
| Indeks, FX, minyak, emas, tembaga, kripto, saham | Yahoo Finance chart API | tidak resmi, bisa berubah |
| Fear & Greed | alternative.me | |
| **Batubara & CPO** | **IMF via FRED** (`PCOALAUUSDM`, `PPOILUSDM`) | **bulanan**, bukan harga harian |
| **Kalender ekonomi** | Forex Factory / Fair Economy JSON | minggu ini + depan; USD/CNY/EUR/GBP/JPY; cache 1 jam (rate limit ketat) |
| Headline | RSS CNBC & CoinDesk | |

## Batasan jujur
- Tidak ada feed **gratis & harian** untuk Newcastle coal / FCPO Bursa Malaysia (sudah diuji Yahoo, Stooq, DBnomics). Data bulanan IMF adalah yang valid & gratis.
- Kalender **tidak** memuat rilis Indonesia (BI/BPS). Tambahkan manual di `calendar.json`: `[{"date":"2026-12-01","time":"11:00","event":"Rilis Inflasi BPS"}]`.
- RORO = heuristik rule-based (`gmr/roro.py`); rantai sebab-akibat dibuat dari template pergerakan harga.
- Repo public: **jangan commit `.env`** (sudah di `.gitignore`). Secret hanya di GitHub Secrets.
- Repo yang tidak aktif 60 hari bisa dinonaktifkan jadwalnya oleh GitHub; commit otomatis dashboard membantu menjaganya aktif.

## Menjalankan lokal (opsional)
```powershell
pip install -r requirements.txt
python app.py            # dashboard interaktif di http://127.0.0.1:8000
python run_once.py --dry # cetak pesan tanpa kirim
python run_once.py --send
```

