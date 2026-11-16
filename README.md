# Google Maps Leads Generator

Standalone Python CLI for collecting public business details from Google Maps. No API key, cookies, production history, or external database required.

## Setup

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

If Chromium is already installed elsewhere, set `CHROMIUM_PATH=/path/to/chromium`.

## Usage

```bash
python maps_leads.py --query "coffee shop" --location "Bandung" --limit 30 --output leads.csv
python maps_leads.py --query "dentist" --location "Jakarta" --limit 50 --timeout 300 --output leads.json
```

Arguments:

- `--query`: required business keyword
- `--location`: required city or area
- `--limit`: 1–250, default 30
- `--timeout`: whole-run deadline in seconds, default 240
- `--output`: `.csv` or `.json`, default `maps_leads.csv`
- `--headed`: show browser for debugging

Output includes name, rating, review count, category, address, phone, website, and Maps URL. Listings deduplicate by canonical Maps URL during collection and phone during detail extraction. Missing public fields remain empty.

## Tests

```bash
python -m unittest -v
python -m py_compile maps_leads.py test_maps_leads.py
```

Google changes rendered selectors periodically. Tests cover deterministic parsing, normalization, validation, and output. Live scrape is integration check.

Use responsibly and comply with Google terms, local law, privacy rules, and rate limits.
