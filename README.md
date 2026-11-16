# Google Maps Leads Generator

Token-free Playwright scraper for collecting publicly visible Google Maps business leads by keyword and location.

## Install

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

If Chromium already exists, set `CHROMIUM_PATH=/path/to/chrome`.

## Usage

```bash
python maps_leads.py --query "cafe" --location "Bandung" --limit 30 --output leads.csv
```

JSON output:

```bash
python maps_leads.py --query "dokter gigi" --location "Jakarta Selatan" --limit 50 --output leads.json
```

Options:

- `--query`: business keyword
- `--location`: city or area
- `--limit`: 1-250 results
- `--timeout`: run deadline in seconds, default 240
- `--output`: `.csv` or `.json`
- `--headed`: show browser

## Deduplication

Phone number is primary business identity. Different phone numbers remain separate leads even when names match. Records without a phone fall back to Google Maps place URL.

## Test

```bash
python -m unittest -v
```
