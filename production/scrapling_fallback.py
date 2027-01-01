"""Scrapling HTTP fallback for the Google Maps scraper.

No browser: hits the same Maps XHR endpoint the web app calls
(`/search?tbm=map&pb=...`) with a curl_cffi TLS fingerprint (via Scrapling's
Fetcher) and parses the proto-JSON reply. Used when Cloakbrowser/Chromium
cannot be launched, or when SCRAPER_ENGINE=scrapling is set.

Returns rows in exactly the schema the browser path produces, so upload_sheets
and crm_sync need no changes.
"""
import json
import os
import re
import time
import urllib.parse

# Same result-card fields the browser scraper reads, at their proto-JSON offsets.
IDX_NAME = 11
IDX_ADDRESS = 39
IDX_PHONE = 178
IDX_WEBSITE = 7
IDX_RATING = 4
IDX_PHOTO = 157
IDX_HEX_CID = 10
IDX_PLACE_ID = 78

SOCIAL_DOMAINS = ('instagram.com', 'facebook.com', 'bit.ly', 'drive.google.com',
                  'linktr.ee', 'localo.site', 'sites.google.com')

# Viewport/city hint block in the pb query param; Google ignores unknown parts.
PB_TEMPLATE = ("!4m12!1m3!1d3960!2d{lon}!3d{lat}!2m3!1f0!2f0!3f0!3m2!1i1280!2i800"
               "!4f13.1!7i20!10b1!12m8!1m3!18b1!30b1!34e1!2m3!6e0!7e2!8j0!9j0"
               "!15m2!1e2!2e3!20e3!24m1!1e0")


def _fetcher():
    from scrapling.fetchers import Fetcher
    return Fetcher


def _dig(node, *path):
    """Follow list indices, returning None instead of raising."""
    cur = node
    for idx in path:
        try:
            cur = cur[idx]
        except (IndexError, TypeError):
            return None
    return cur


def _phone(item):
    raw = _dig(item, IDX_PHONE, 0, 0)
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return '-'


def _website(item):
    url = item[IDX_WEBSITE][0] if len(item) > IDX_WEBSITE and isinstance(item[IDX_WEBSITE], list) else None
    return url.strip() if isinstance(url, str) and url.strip() else '-'


def _address(item):
    addr = item[IDX_ADDRESS] if len(item) > IDX_ADDRESS else None
    if isinstance(addr, str) and addr.strip():
        return addr.strip()
    parts = item[2] if len(item) > 2 and isinstance(item[2], list) else []
    joined = ', '.join(p for p in parts if isinstance(p, str) and p.strip())
    return joined or '-'


def _rating(item):
    block = item[IDX_RATING] if len(item) > IDX_RATING else None
    if not isinstance(block, list):
        return '-'
    score = block[7] if len(block) > 7 else None
    count = block[8] if len(block) > 8 else None
    if isinstance(score, (int, float)):
        return f'{score} ({count})' if count else str(score)
    return '-'


def _maps_url(item):
    """Build a Maps URL carrying the 0x…:0x… place identity.

    The browser path's href contains `1s<cid>` and place_id() keys dedupe off
    that, so the fallback must produce a href with the same shape.
    """
    hex_cid = item[IDX_HEX_CID] if len(item) > IDX_HEX_CID else None
    name = item[IDX_NAME] if len(item) > IDX_NAME else ''
    if not isinstance(hex_cid, str) or ':' not in hex_cid:
        place = item[IDX_PLACE_ID] if len(item) > IDX_PLACE_ID else None
        return f'https://www.google.com/maps/place/?q=place_id:{place}' if place else '-'
    slug = re.sub(r'\s+', '+', str(name or 'place'))
    return (f'https://www.google.com/maps/place/{slug}/data=!4m2!3m1!1s{hex_cid}')


def search(query, daerah='', timeout=30, retries=3):
    """Fetch the raw result list for one keyword. Returns (rows, error)."""
    lat, lon = os.environ.get('SCRAPLING_LAT', '-7.017'), os.environ.get('SCRAPLING_LON', '110.405')
    pb = PB_TEMPLATE.format(lat=lat, lon=lon)
    url = ('https://www.google.com/search?tbm=map&authuser=0&hl=id&gl=id&q='
           + urllib.parse.quote(query) + '&pb=' + urllib.parse.quote(pb, safe=''))
    fetcher = _fetcher()
    last = None
    for attempt in range(retries):
        try:
            resp = fetcher.get(url, timeout=timeout)
            body = resp.body.decode('utf-8', 'replace') if isinstance(resp.body, bytes) else str(resp.body)
            if resp.status != 200:
                last = f'HTTP {resp.status}'
                time.sleep(2 * (attempt + 1))
                continue
            if '/sorry/' in body[:2000] or 'unusual traffic' in body.lower()[:2000]:
                last = 'challenge'
                time.sleep(5 * (attempt + 1))
                continue
            data = json.loads(body.split(")]}'", 1)[-1])
            results = _dig(data, 0, 1) or []
            return results, None
        except Exception as exc:  # noqa: BLE001 - fallback path, report and retry
            last = f'{type(exc).__name__}: {exc}'
            time.sleep(2 * (attempt + 1))
    return [], last


def fetch_leads(query, daerah, max_results, deadline, history, history_cids,
                clean_phone, is_valid_wa, is_new_lead, norm_name, place_id,
                extract_city, require_phone=True):
    """Keyword -> rows in the browser scraper's schema.

    Dedupe/history mutation mirrors the browser path exactly (phone is the
    identity; place id then normalized name when there is no phone).
    """
    results, err = search(query, daerah)
    if err:
        print(f'[scrapling] gagal: {err}', flush=True)
        return []
    rows = []
    for item in results:
        if time.monotonic() >= deadline or len(rows) >= max_results:
            break
        # Result cards wrap the place record one level down (item[14]); bare
        # items (ads, "see more" rows) carry no name and are skipped.
        if isinstance(item, list) and len(item) > 14 and isinstance(item[14], list):
            if not (len(item) > IDX_NAME and isinstance(item[IDX_NAME], str) and item[IDX_NAME].strip()):
                item = item[14]
        if not isinstance(item, list) or len(item) <= IDX_NAME:
            continue
        name = item[IDX_NAME]
        if not isinstance(name, str) or not name.strip():
            continue
        phone = _phone(item)
        href = _maps_url(item)
        addr = _address(item)
        website = _website(item)
        cp = clean_phone(phone) if phone != '-' else ''
        cid = place_id(href)

        if require_phone and not is_valid_wa(phone):
            print(f'  -> Skip (tanpa telepon valid): {name}', flush=True)
            continue
        if not is_new_lead(name, cid, cp, history, history_cids):
            print(f'  -> Skip (dup): {name}', flush=True)
            continue

        history['names'][norm_name(name)] = name
        history['urls'][href] = name
        if cp:
            history['phones'][cp] = name
        history_cids.add(cid)

        has_web = 'Ya' if website != '-' and not any(s in website.lower() for s in SOCIAL_DOMAINS) else 'Tidak'
        rows.append({
            'Nama Usaha': name,
            'Daerah': extract_city(addr, fallback=daerah),
            'Rating & Ulasan': _rating(item),
            'Telepon / WA': phone,
            'Status WA': 'Belum diverifikasi',
            'Punya Website': has_web,
            'Website': website,
            'Alamat': addr,
            'Foto': _photo(item),
            'URL Maps': href,
        })
        print(f'[{len(rows)}/{max_results}] OK: {name}', flush=True)
    return rows


def _photo(item):
    url = item[IDX_PHOTO] if len(item) > IDX_PHOTO else None
    return url if isinstance(url, str) and url else '-'
