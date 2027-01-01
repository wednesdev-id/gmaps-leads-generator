# Production scraper (no-agent cron)

Script asli yang dipakai cron `daily-google-maps-scraper` (job `0359c6b84960`).
Versi di sini sudah diparametrisasi: sheet ID, path kredensial, path history,
dan nama container DB diambil dari environment, bukan hardcoded.

## Alur

1. `scrape_maps.py` — ambil bisnis dari Google Maps lewat Scrapling HTTP (fetch Maps XHR via curl_cffi TLS fingerprint, tanpa browser), parser proto-JSON card. Chromium/Cloakbrowser hanya fallback bila HTTP gagal atau `SCRAPER_ENGINE=browser`. Dedup berbasis nomor telepon/Place ID lewat `SCRAPE_HISTORY_FILE`.
2. `upload_sheets.py` — tulis tab harian + Master Data, dedup nama & telepon.
3. `crm_sync.py` — dorong lead ber-no-WA valid ke tabel `Contact` Support CRM.

## Set sekali

```bash
cd production
cp .env.example .env          # isi LEADS_SPREADSHEET_ID dst.
cp /path/service-account.json ./service-account.json
chmod 600 .env service-account.json
```

`service-account.json` harus punya akses edit ke spreadsheet tujuan.
File itu dan `.env` tidak ikut git.

## Jalankan manual

```bash
./scrape_maps_daily.sh                                  # auto-niche harian
./scrape_maps_daily.sh --query "klinik gigi" --daerah "Jakarta" --limit 50
```

## Engine

`SCRAPER_ENGINE=auto` (default): Scrapling HTTP dulu (0 browser, ~20 detik per 50 lead); kalau gagal/yield kosong, baru Chromium/Cloakbrowser.

- `SCRAPER_ENGINE=scrapling` — cuma HTTP, jangan pernah buka browser.
- `SCRAPER_ENGINE=browser` — skip Scrapling, pakai Playwright + Cloakbrowser (`--headed` opsional buat CAPTCHA manual).

Deps Scrapling (lihat `requirements-scraper.txt`): `scrapling==0.5.4`, `curl_cffi==0.18.0`, `patchright==1.66.1`, `browserforge==2.1.1`, `playwright-blocker==1.2.0`.

## Pasang ke cron Hermes (nol token LLM)

```bash
hermes cron edit 0359c6b84960 --script scrape_maps_daily.sh --no-agent
```

Script harus ada di `$HERMES_HOME/scripts/`; jalankan lewat wrapper tipis yang
`cd` ke folder ini, atau salin seluruh folder dan set `SCRAPER_PYTHON`.

## Catatan operasional

- History hanya disimpan setelah upload Sheets sukses, jadi run gagal tidak
  membakar lead.
- Lead tanpa nomor WA valid tidak dikirim ke CRM.
- `--limit` default 50; kalau satu niche sudah saturasi, script otomatis pindah
  ke niche cadangan berikutnya.

## 100 lead valid / run
Atur di `.env`:
```
SCRAPE_LIMIT=100       # target lead valid per run
LEADS_TARGET=100       # sama (diwarisi SCRAPE_LIMIT bila kosong)
SCRAPE_MINUTES=30      # batas waktu run, menit
MAX_SCROLLS=40         # seberapa dalam feed discroll per variasi keyword
CANDIDATE_FACTOR=3     # berapa kali jumlah kandidat vs target lead
```
Lead tanpa nomor telepon Indonesia valid (`08`/`628`) dibuang otomatis
(`REQUIRE_PHONE=1`). Matikan dengan `REQUIRE_PHONE=0`.

## Backoff & CAPTCHA
- Semua navigasi lewat `goto_with_retry`: exponential backoff + jitter.
- Challenge (captcha / unusual traffic) dideteksi lewat URL dan widget;
  feed dianggap mati bila `reached the end of the list`.
- Jika ada solver (2captcha-protocol), token otomatis diinjeksi ke widget.
- Tanpa solver: mode headed (`--headed`) menunggu manusia selesaikan captcha;
  mode headless memakai cooldown + reload. Semua batas terbatas, tidak hang.

## Env tambahan
```
# CAPTCHA_API_KEY=     # API key 2captcha-protocol (opsional)
# CAPTCHA_SOLVER_URL=https://2captcha.com
# CAPTCHA_TIMEOUT=120
# REQUIRE_PHONE=1
```
