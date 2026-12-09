"""
Module for syncing leads from Google Sheets / scraper to PostgreSQL database of support.wednesdev.id
"""
import uuid
import re
import subprocess
import datetime

def normalize_phone(val: str) -> str:
    """Normalize phone string to standard 628... format."""
    digits = re.sub(r'\D', '', str(val or ''))
    if digits.startswith('0'):
        digits = '62' + digits[1:]
    return digits

def is_valid_wa(phone: str) -> bool:
    """Check if number is a valid Indonesian mobile WA number."""
    return bool(phone.startswith('628') and len(phone) >= 10 and len(phone) <= 15)

def escape_sql_str(val: str | None) -> str:
    """Escape string for SQL literal."""
    if val is None:
        return 'NULL'
    # Double single quotes
    clean = str(val).replace("'", "''")
    return f"'{clean}'"

def sync_leads_to_support_crm(leads_data: list[dict]) -> dict:
    """
    Sync a list of lead dicts into the Postgres container used by the Support CRM.
    Container name and database come from CRM_PG_CONTAINER / CRM_PG_DATABASE.
    Each dict should have keys like:
      - name / Nama Usaha
      - phone / Telepon / WA
      - daerah / Daerah
      - website / Website
      - rating / Rating & Ulasan
      - alamat / Alamat
      - maps_url / URL Maps
      - draft / Draft Pesan Penawaran
      - batch_date / Batch / Tanggal
    """
    if not leads_data:
        return {"total": 0, "inserted": 0, "skipped": 0}

    valid_leads = []
    seen_phones = set()

    for item in leads_data:
        name = (item.get('name') or item.get('Nama Usaha') or item.get('Nama Usaha / Klien') or '').strip()
        raw_phone = item.get('phone') or item.get('Telepon / WA') or ''
        phone = normalize_phone(raw_phone)

        if not is_valid_wa(phone):
            continue
        if phone in seen_phones:
            continue
        seen_phones.add(phone)

        daerah = (item.get('daerah') or item.get('Daerah') or '').strip()
        if daerah == '-': daerah = ''
        
        website = (item.get('website') or item.get('Website') or '').strip()
        if website == '-': website = ''

        rating = (item.get('rating') or item.get('Rating & Ulasan') or '').strip()
        alamat = (item.get('alamat') or item.get('Alamat') or '').strip()
        maps_url = (item.get('maps_url') or item.get('URL Maps') or '').strip()
        draft = (item.get('draft') or item.get('Draft Pesan Penawaran') or '').strip()
        batch_date = (item.get('batch_date') or item.get('Batch / Tanggal') or datetime.date.today().isoformat()).strip()

        notes_parts = []
        if rating and rating != '-': notes_parts.append(f"Rating: {rating}")
        if alamat and alamat != '-': notes_parts.append(f"Alamat: {alamat}")
        if maps_url and maps_url != '-': notes_parts.append(f"Maps: {maps_url}")
        if draft and draft != '-': notes_parts.append(f"Draft Penawaran: {draft}")
        if batch_date: notes_parts.append(f"Batch: {batch_date}")
        
        notes = "\n".join(notes_parts) if notes_parts else None

        valid_leads.append({
            'name': name or 'Prospek',
            'phone': phone,
            'organization': daerah or None,
            'projectName': name or None,
            'projectUrl': website or None,
            'notes': notes
        })

    if not valid_leads:
        return {"total": len(leads_data), "inserted": 0, "skipped": len(leads_data)}

    # Build SQL batch insert with ON CONFLICT (phone) DO NOTHING
    sql_values = []
    for l in valid_leads:
        lead_id = str(uuid.uuid4())
        name_sql = escape_sql_str(l['name'])
        phone_sql = escape_sql_str(l['phone'])
        org_sql = escape_sql_str(l['organization'])
        proj_name_sql = escape_sql_str(l['projectName'])
        proj_url_sql = escape_sql_str(l['projectUrl'])
        notes_sql = escape_sql_str(l['notes'])

        row_sql = (
            f"({escape_sql_str(lead_id)}, {name_sql}, {phone_sql}, "
            f"{org_sql}, {proj_name_sql}, {proj_url_sql}, 'LEAD', 'lead', "
            f"'MANAGED', 'UNPAID', 'ACTIVE', false, false, {notes_sql}, "
            f"false, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        )
        sql_values.append(row_sql)

    # Chunk into batches of 100 to keep SQL statements reasonable
    chunk_size = 100
    total_inserted = 0

    for i in range(0, len(sql_values), chunk_size):
        chunk = sql_values[i:i + chunk_size]
        query = (
            f'INSERT INTO "Contact" ('
            f'  "id", "name", "phone", "organization", "projectName", "projectUrl", '
            f'  "leadStatus", "tier", "computeMode", "billingStatus", "serviceStatus", '
            f'  "hasVault", "hasStorage", "notes", "isCustomer", "createdAt", "updatedAt"'
            f') VALUES \n' + ",\n".join(chunk) + "\n"
            f'ON CONFLICT ("phone") DO NOTHING;'
        )

        import os
        container = os.environ.get('CRM_PG_CONTAINER', '')
        db = os.environ.get('CRM_PG_DATABASE', '')
        if not container or not db:
            raise RuntimeError('CRM_PG_CONTAINER dan CRM_PG_DATABASE wajib diset')
        proc = subprocess.run([
            'docker', 'exec', '-i', container,
            'psql', '-U', db, '-d', db
        ], input=query, capture_output=True, text=True, check=True)

        # Parse INSERT 0 N from proc.stdout
        for line in proc.stdout.splitlines():
            if line.startswith('INSERT 0 '):
                try:
                    total_inserted += int(line.split()[2])
                except Exception:
                    pass

    return {
        "total": len(leads_data),
        "valid_wa": len(valid_leads),
        "inserted": total_inserted,
        "already_existed": len(valid_leads) - total_inserted
    }
