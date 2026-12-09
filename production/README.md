# Production scraper (no-agent cron)

Script asli yang dipakai cron `daily-google-maps-scraper` (job `0359c6b84960`).
Versi di sini sudah diparametrisasi: sheet ID, path kredensial, path history,
dan nama container DB diambil dari environment, bukan hardcoded.

## Alur

1. `scrape_maps.py` — ambil bisnis dari Google Maps (Playwright, tanpa API key),
   dedup berbasis nomor telepon/Place ID lewat `SCRAPE_HISTORY_FILE`.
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
