import os
import glob
import time
import re
import datetime
import json
import pandas as pd
from playwright.sync_api import sync_playwright

HISTORY_FILE = os.environ.get('SCRAPE_HISTORY_FILE', './data/scraped_history.json')
SPREADSHEET_ID = os.environ.get('LEADS_SPREADSHEET_ID', '')

def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, 'r') as f:
                return json.load(f)
        except:
            pass
    return {'names': {}, 'urls': {}, 'phones': {}}

def save_history(history):
    os.makedirs(os.path.dirname(HISTORY_FILE), exist_ok=True)
    with open(HISTORY_FILE, 'w') as f:
        json.dump(history, f, indent=2)

def norm_name(n):
    return re.sub(r'[^a-z0-9]', '', str(n or '').lower())

def is_valid_wa(phone):
    if not phone:
        return False
    digits = re.sub(r'\D', '', phone)
    if digits.startswith('628') or digits.startswith('08'):
        return True
    return False

def clean_phone(p):
    digits = re.sub(r'\D', '', str(p or ''))
    if digits.startswith('08'): digits = '62' + digits[1:]
    return digits if len(digits) >= 8 else ''


# History in memory, persisted only after a successful Sheets upload so a failed
# run never burns leads (previously saved before upload -> leads lost forever).
_LAST_HISTORY = None


def place_id(href):
    m = re.search(r'1s(0x[0-9a-f]+:0x[0-9a-f]+)', href or '')
    return m.group(1) if m else (href or '')


def is_new_lead(name, cid, cp, history, history_cids):
    """Phone is identity: same name with a new phone is a new lead (chain branch).
    No usable phone -> fall back to place identity (cid, then normalized name)."""
    if cp:
        return cp not in history['phones']
    return cid not in history_cids and norm_name(name) not in history['names']

def extract_city(address, fallback="Jogja"):
    if not address or address == "-":
        return fallback
    m = re.search(r'(Kota [^,]+|Kabupaten [^,]+|Kecamatan [^,]+|Daerah Istimewa Yogyakarta|Yogyakarta|Sleman|Bantul|Gunungkidul|Kulon Progo)', address, re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return fallback

def scrape_maps(query="resto atau cafe", daerah="Jogja", max_results=50):
    chrome_path = os.path.expanduser('~/.cloakbrowser/chromium-146.0.7680.177.5/chrome')
    results = []
    links = []
    
    history = load_history()
    history_cids = {re.search(r'1s(0x[0-9a-f]+:0x[0-9a-f]+)', u).group(1) for u in history['urls'].keys() if re.search(r'1s(0x[0-9a-f]+:0x[0-9a-f]+)', u)}
    
    terms = [q.strip() for q in re.split(r'\s+atau\s+|\s*,\s*|\s*/\s*', query) if q.strip()]
    if not terms: terms = [query]
    
    variations = []
    for t in terms:
        variations.extend([
            f"{t} {daerah}",
            f"{t} di {daerah}",
            f"rekomendasi {t} {daerah}",
            f"daftar {t} {daerah}",
            f"{t} terbaik di {daerah}",
            f"{t} {daerah} Timur",
            f"{t} {daerah} Selatan",
            f"{t} {daerah} Barat",
            f"{t} {daerah} Utara"
        ])
    
    candidate_target = int(max_results * 1.3) + 10
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=chrome_path, headless=True)
        context = b.new_context(viewport={'width': 1280, 'height': 800})
        context.route(re.compile(r'\.(png|jpg|jpeg|webp|woff|ttf)'), lambda r: r.abort())
        page = context.new_page()
        
        for search_query in variations:
            if len(links) >= candidate_target:
                break
            print(f"Mencari dengan keyword: '{search_query}'...")
            search_url = f"https://www.google.com/maps/search/{search_query.replace(' ', '+')}"
            try:
                page.goto(search_url, timeout=20000)
                page.wait_for_selector('[role="feed"]', timeout=8000)
            except:
                print("Tidak menemukan feed.")
                continue
            
            feed = page.locator('[role="feed"]')
            prev_seen_count = 0
            no_new_links_count = 0
            
            for _ in range(15):
                elements = page.query_selector_all('a[href*="/maps/place/"]')
                # Track raw elements seen (not just new ones) so a saturated
                # history does not fake "feed exhausted" after 2 scrolls.
                seen_count = len(elements)
                for el in elements:
                    href = el.get_attribute('href')
                    name = el.get_attribute('aria-label')
                    
                    if not href or not name: continue
                    
                    # Same place = same lead, skip before the costly detail
                    # visit. Name alone is NOT an identity (chains repeat
                    # names), so no name prefilter: phone decides later.
                    if place_id(href) in history_cids: continue
                    
                    if any(l['href'] == href for l in links): continue
                    
                    
                    links.append({"name": name, "href": href})
                
                if len(links) >= candidate_target:
                    break
                    
                # Exhaustion = the feed stopped rendering NEW result cards.
                # Counting "new after dedupe" would break early whenever the
                # history already covers most of the listing.
                if seen_count <= prev_seen_count:
                    no_new_links_count += 1
                else:
                    no_new_links_count = 0
                    
                prev_seen_count = seen_count
                
                if no_new_links_count >= 3:
                    break
                    
                try:
                    feed.hover(timeout=1000)
                    page.mouse.wheel(0, 10000)
                    time.sleep(0.5)
                except:
                    break
                
        print(f"Mengumpulkan link kandidat selesai. Memulai ekstraksi detail sampai dapat {max_results} data BARU...")
        
        for item in links:
            if len(results) >= max_results:
                break
            name = item['name']
            href = item['href']
            print(f"[{len(results)+1}/{max_results}] Detail: {name}")
            try:
                page.goto(href, timeout=15000)
                time.sleep(0.8)
                
                website_el = page.query_selector('a[data-item-id="authority"]')
                website = website_el.get_attribute('href') if website_el else "-"
                
                phone_el = page.query_selector('button[data-item-id*="phone"]')
                phone = phone_el.inner_text().replace('\ue0b0', '').strip() if phone_el else "-"
                
                addr_el = page.query_selector('button[data-item-id="address"]')
                addr = addr_el.inner_text().replace('\ue0c8', '').strip() if addr_el else "-"
                
                rating_el = page.query_selector('div.F7nice')
                rating = rating_el.inner_text().replace('\n', ' ') if rating_el else "-"
                
                photo_el = page.query_selector('button img')
                photo = photo_el.get_attribute('src') if photo_el else "-"
                
                has_web = "Ya" if website != "-" and not any(x in website.lower() for x in ('instagram.com', 'facebook.com', 'bit.ly', 'drive.google.com', 'linktr.ee', 'localo.site', 'sites.google.com')) else "Tidak"
                
                cp = clean_phone(phone)
                cid = place_id(href)
                
                # Phone-based dedup: same name with a NEW phone = new lead
                # (chain branches share a name). Duplicate phone = skip.
                # Missing phone falls back to place identity (cid + name).
                if not is_new_lead(name, cid, cp, history, history_cids):
                    print(f"  -> Skip (dup): {name}")
                    continue
                
                daerah_val = extract_city(addr, fallback=daerah)
                
                results.append({
                    "Nama Usaha": name,
                    "Daerah": daerah_val,
                    "Rating & Ulasan": rating,
                    "Telepon / WA": phone,
                    "Status WA": "Belum diverifikasi",
                    "Punya Website": has_web,
                    "Website": website,
                    "Alamat": addr,
                    "Foto": photo,
                    "URL Maps": href
                })
                
                # Add to history
                history['names'][norm_name(name)] = name
                history['urls'][href] = name
                if cp:
                    history['phones'][cp] = name
                history_cids.add(cid)
                    
            except Exception as e:
                continue
                
        b.close()
    
    # Do NOT persist yet: history is saved by the caller only after the Sheets
    # upload succeeds, so a failed run cannot lose these leads forever.
    global _LAST_HISTORY
    _LAST_HISTORY = history
    return results

if __name__ == '__main__':
    import argparse
    import urllib.parse
    
    parser = argparse.ArgumentParser()
    parser.add_argument('--query', type=str, default="")
    parser.add_argument('--daerah', type=str, default="")
    parser.add_argument('--limit', type=int, default=50)
    args = parser.parse_args()
    
    schedule = {
        0: ("resto atau cafe", "Jogja"),
        1: ("villa atau homestay", "Bali"),
        2: ("klinik kecantikan atau barbershop", "Jakarta"),
        3: ("notaris atau konsultan pajak", "Surabaya"),
        4: ("bengkel detailing atau cuci mobil", "Semarang"),
        5: ("spa atau wellness", "Bali"),
        6: ("gym atau studio pilates", "Bandung")
    }
    # Cadangan: vertikal yang belum banyak tersentuh di history.
    pool = [
        ("laundry kiloan", "Bandung"),
        ("catering harian", "Surabaya"),
        ("toko kue", "Jakarta"),
        ("apotek", "Semarang"),
        ("percetakan digital", "Jogja"),
        ("bimbel", "Bandung"),
        ("toko bangunan", "Surabaya"),
        ("salon rambut", "Malang"),
        ("servis AC", "Jakarta"),
        ("pet shop", "Bandung"),
    ]
    auto_niche = not args.query or not args.daerah
    if auto_niche:
        day = datetime.datetime.now().weekday()
        order = [schedule[day]] + [schedule[(day + i) % 7] for i in range(1, 7)]
        niches = order + pool
    else:
        niches = [(args.query, args.daerah)]

    data = []
    for q, d in niches:
        data = scrape_maps(q, d, args.limit)
        if data:
            args.query, args.daerah = q, d
            break
        if not auto_niche:
            break
        print(f"Niche '{q}' di {d} kosong (semua sudah ada di history). Coba niche berikutnya...")
    if not data:
        print("Tidak ada usaha BARU yang ditemukan/diekstrak.")
        exit(1)
        
    df = pd.DataFrame(data)
    
    # Tambahkan draf template
    df['Draft Pesan Penawaran'] = ""
    df['Link WA Sekali Klik'] = ""
    
    social_domains = ('instagram.com','facebook.com','linktr.ee','drive.google.com','bit.ly','sites.google.com','localo.site')
    
    for idx, row in df.iterrows():
        nama = str(row['Nama Usaha'] or '')
        phone = str(row['Telepon / WA'] or '')
        web = str(row['Website'] or '-')
        
        c_phone = clean_phone(phone)
            
        if web != '-' and not any(s in web.lower() for s in social_domains):
            pesan = (
                f"Halo Kak, salam kenal saya dari tim WednesDev. "
                f"Kami lihat {nama} di Google Maps review-nya bagus banget, selamat ya Kak! "
                f"Kami perhatikan {nama} juga sudah memiliki website resmi. "
                f"Kami dari WednesDev ingin menawarkan solusi upgrade untuk kemudahan operasional {nama}, "
                f"seperti penambahan Sistem Reservasi Mandiri (langsung bayar DP), integrasi POS kasir, atau optimasi UI/UX website agar lebih cepat diakses. "
                f"Boleh kami kirimkan portofolio atau berdiskusi singkat terkait kebutuhan sistem {nama}? Terima kasih Kak."
            )
        else:
            pesan = (
                f"Halo Kak, salam kenal saya dari tim WednesDev. "
                f"Kami lihat {nama} di Google Maps review-nya bagus banget! "
                f"Kami ingin bantu buatkan Landing Page & Menu Digital interaktif untuk {nama} (bisa diakses pelanggan lewat scan QR di meja atau link bio medsos). "
                f"Pelanggan bisa langsung lihat foto menu, harga terupdate, dan promo dengan cepat & profesional. "
                f"Biaya pembuatannya sangat terjangkau, mulai Rp 500rb sudah siap pakai. Boleh kami kirimkan contoh demo/portofolionya Kak? Terima kasih."
            )
            
        df.at[idx, 'Draft Pesan Penawaran'] = pesan
        if c_phone.startswith('628'):
            link = f"https://wa.me/{c_phone}?text={urllib.parse.quote(pesan)}"
            # Excel formula hyperlink so it stays clickable if saved correctly, but openpyxl handles it better
            df.at[idx, 'Link WA Sekali Klik'] = link
        else:
            df.at[idx, 'Link WA Sekali Klik'] = "Nomor bukan WA"

    today = datetime.datetime.now().strftime("%Y-%m-%d_%H%M")
    filename = f"/tmp/Data_Usaha_GoogleMaps_{args.daerah}_NEW_{today}.xlsx"
    
    # Hapus file output sementara lama di /tmp
    for old_f in glob.glob('/tmp/Data_Usaha_GoogleMaps_*.xlsx'):
        try:
            if os.path.getmtime(old_f) < time.time() - 3600:
                os.remove(old_f)
        except:
            pass
            
    # -- Upload to Google Sheets --
    import sys
    # Impor modul lokal (upload_sheets, crm_sync) dari folder script ini.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        from upload_sheets import upload_to_sheets
        print("Mengupload ke Google Sheets...")
        success = upload_to_sheets(df)
    except Exception as e:
        print(f"Error integrasi Google Sheets: {e}")
        success = False

    if not success:
        print("Sinkronisasi Master Data gagal. Hasil tidak dikirim ke Telegram.")
        raise SystemExit(1)
    
    # Persist history only AFTER upload success so a failed run can re-run
    # and re-extract the same leads (no history-before-upload loss).
    if _LAST_HISTORY is not None:
        save_history(_LAST_HISTORY)
        _LAST_HISTORY = None
    # -----------------------------
    
    today_date = datetime.datetime.now().strftime("%Y-%m-%d")
    sheets_url = f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID}/edit"
    
    print(f"\nSelesai! {len(data)} data BARU berhasil disinkronkan ke:")
    print(f"- Google Sheets: {sheets_url}")
    print(f"  • Tab Harian: {today_date}")
    print(f"  • Tab Master: Master Data (Semua)")
    print(f"- Support CRM (support.wednesdev.id): Langsung masuk ke daftar kontak CS\n")
    
    print("Ringkasan 5 Usaha Baru (Target):")
    for i, d in enumerate(data[:5], 1):
        website = d.get('Website', '-')
        if website == '-':
            print(f"- {d['Nama Usaha']} | {d['Telepon / WA']} | Web: Tidak")
        else:
            print(f"- {d['Nama Usaha']} | {d['Telepon / WA']} | Web: Ya | URL: {website}")

    # Include website URLs in cron output for every scraped lead that has one.
    with_website = [d for d in data if d.get('Website') and d['Website'] != '-']
    if with_website:
        print("\nTautan website prospek:")
        for d in with_website:
            print(f"- {d['Nama Usaha']}: {d['Website']}")
    else:
        print("\nTidak ada website resmi pada prospek kali ini.")
