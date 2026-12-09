from google.oauth2 import service_account
from googleapiclient.discovery import build
import datetime
import sys
import pandas as pd

def upload_to_sheets(df, sheet_id=None, batch_date=None):
    import os
    sheet_id = sheet_id or os.environ.get('LEADS_SPREADSHEET_ID', '')
    creds_file = os.environ.get('GOOGLE_SERVICE_ACCOUNT_FILE', './service-account.json')
    scopes = ['https://www.googleapis.com/auth/spreadsheets']
    
    try:
        creds = service_account.Credentials.from_service_account_file(creds_file, scopes=scopes)
        service = build('sheets', 'v4', credentials=creds)
        
        sheet_title = batch_date if batch_date else datetime.datetime.now().strftime("%Y-%m-%d")
        
        res = service.spreadsheets().get(spreadsheetId=sheet_id).execute()
        existing_sheets = [s['properties']['title'] for s in res.get('sheets', [])]
        
        # 1. Pastikan tab harian ada
        if sheet_title not in existing_sheets:
            add_sheet_request = {
                'requests': [{
                    'addSheet': {
                        'properties': {'title': sheet_title}
                    }
                }]
            }
            service.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body=add_sheet_request).execute()
        
        # Siapkan data harian: headers + rows
        headers = list(df.columns)
        values = [headers]
        for row in df.values.tolist():
            values.append([str(v) if pd.notnull(v) else "" for v in row])
            
        range_name = f"'{sheet_title}'!A1"
        service.spreadsheets().values().update(
            spreadsheetId=sheet_id,
            range=range_name,
            valueInputOption='USER_ENTERED',
            body={'values': values}
        ).execute()

        # Format tab harian
        sheet_meta = service.spreadsheets().get(
            spreadsheetId=sheet_id, fields='sheets(properties,bandedRanges)'
        ).execute()
        sheet = next(
            s for s in sheet_meta['sheets']
            if s['properties']['title'] == sheet_title
        )
        sheet_gid = sheet['properties']['sheetId']
        row_count = len(values)
        column_count = len(headers)
        banded_id = sheet.get('bandedRanges', [{}])[0].get('bandedRangeId')
        banding_request = (
            {'updateBanding': {
                'bandedRange': {
                    'bandedRangeId': banded_id,
                    'range': {
                        'sheetId': sheet_gid,
                        'startRowIndex': 0,
                        'endRowIndex': row_count,
                        'startColumnIndex': 0,
                        'endColumnIndex': column_count
                    }
                },
                'fields': 'range'
            }} if banded_id else
            {'addBanding': {'bandedRange': {
                'range': {
                    'sheetId': sheet_gid,
                    'startRowIndex': 0,
                    'endRowIndex': row_count,
                    'startColumnIndex': 0,
                    'endColumnIndex': column_count
                },
                'rowProperties': {
                    'headerColor': {'red': 0.1, 'green': 0.2, 'blue': 0.35},
                    'firstBandColor': {'red': 1, 'green': 1, 'blue': 1},
                    'secondBandColor': {'red': 0.94, 'green': 0.96, 'blue': 0.98}
                }
            }}}
        )
        requests = [
            {'updateSheetProperties': {
                'properties': {
                    'sheetId': sheet_gid,
                    'gridProperties': {'frozenRowCount': 1}
                },
                'fields': 'gridProperties.frozenRowCount'
            }},
            {'repeatCell': {
                'range': {
                    'sheetId': sheet_gid,
                    'startRowIndex': 0,
                    'endRowIndex': 1,
                    'startColumnIndex': 0,
                    'endColumnIndex': column_count
                },
                'cell': {'userEnteredFormat': {
                    'backgroundColor': {'red': 0.1, 'green': 0.2, 'blue': 0.35},
                    'textFormat': {
                        'foregroundColor': {'red': 1, 'green': 1, 'blue': 1},
                        'bold': True
                    },
                    'horizontalAlignment': 'CENTER',
                    'verticalAlignment': 'MIDDLE'
                }},
                'fields': 'userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment)'
            }},
            {'setBasicFilter': {'filter': {'range': {
                'sheetId': sheet_gid,
                'startRowIndex': 0,
                'endRowIndex': row_count,
                'startColumnIndex': 0,
                'endColumnIndex': column_count
            }}}},
            banding_request
        ]
        service.spreadsheets().batchUpdate(
            spreadsheetId=sheet_id, body={'requests': requests}
        ).execute()

        # 2. Sinkronkan juga ke tab "Master Data (Semua)" tanpa duplikasi
        sync_to_master(service, sheet_id, df, sheet_title)

        # 3. Sinkronkan langsung ke PostgreSQL Support CRM (support.wednesdev.id)
        try:
            from crm_sync import sync_leads_to_support_crm
            crm_res = sync_leads_to_support_crm(df.to_dict(orient='records'))
            print(f"Sinkron ke Support CRM: {crm_res.get('inserted', 0)} baru masuk, {crm_res.get('already_existed', 0)} sudah ada.")
        except Exception as e:
            print(f"Peringatan: Gagal sinkron ke Support CRM: {e}")

        return True
    except Exception as e:
        print(f"GAGAL UPLOAD KE GOOGLE SHEETS: {e}")
        return False

def sync_to_master(service, sheet_id, df, batch_date):
    # Let failures reach upload_to_sheets so callers cannot report false success.
    res_master = service.spreadsheets().values().get(
        spreadsheetId=sheet_id, range="'Master Data (Semua)'!A:M"
    ).execute()
    existing_rows = res_master.get('values', [])
    # Ignore trailing empty rows/columns while retaining physical row positions.
    current_total = len(existing_rows)

    def norm_name(val):
        return ''.join(c for c in str(val or '').lower() if c.isalnum())

    def norm_phone(val):
        digits = ''.join(c for c in str(val or '') if c.isdigit())
        if digits.startswith('0'):
            digits = '62' + digits[1:]
        return digits if len(digits) >= 8 else ''

    existing_names = {norm_name(r[0]) for r in existing_rows[1:] if r}
    existing_phones = {norm_phone(r[3]) for r in existing_rows[1:] if len(r) > 3 and norm_phone(r[3])}

    new_rows = []
    for row in df.values.tolist():
        name = str(row[0]) if len(row) > 0 and pd.notnull(row[0]) else ''
        phone = str(row[3]) if len(row) > 3 and pd.notnull(row[3]) else ''
        n_name = norm_name(name)
        n_phone = norm_phone(phone)

        if n_name and n_name in existing_names:
            continue
        if n_phone and n_phone in existing_phones:
            continue

        r_vals = [str(v) if pd.notnull(v) else "" for v in row]
        r_vals = r_vals + [""] * (12 - len(r_vals))
        r_vals = r_vals[:12] + [batch_date]
        new_rows.append(r_vals)
        if n_name:
            existing_names.add(n_name)
        if n_phone:
            existing_phones.add(n_phone)

    if not new_rows:
        print("Semua data sudah ada di Master Data (Semua).")
        return 0

    next_row = current_total + 1
    end_row = current_total + len(new_rows)
    range_append = f"'Master Data (Semua)'!A{next_row}:M{end_row}"

    # Grow master grid when full so values().update cannot fail with an
    # out-of-bounds range. Only the master sheet grid is resized; daily
    # tabs, CRM and other data stay untouched.
    master_meta = service.spreadsheets().get(
        spreadsheetId=sheet_id, fields='sheets(properties,bandedRanges,basicFilter)'
    ).execute()
    master_sheet = next(
        s for s in master_meta['sheets']
        if s['properties']['title'] == 'Master Data (Semua)'
    )
    m_gid = master_sheet['properties']['sheetId']
    grid_rows = master_sheet['properties'].get('gridProperties', {}).get('rowCount', 0)
    if end_row > grid_rows:
        service.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={'requests': [{
            'updateSheetProperties': {
                'properties': {'sheetId': m_gid, 'gridProperties': {'rowCount': end_row}},
                'fields': 'gridProperties.rowCount'
            }
        }]}).execute()

    service.spreadsheets().values().update(
        spreadsheetId=sheet_id,
        range=range_append,
        valueInputOption='USER_ENTERED',
        body={'values': new_rows}
    ).execute()

    banded_id = master_sheet.get('bandedRanges', [{}])[0].get('bandedRangeId')
    requests = [
        {'updateSheetProperties': {
            'properties': {'sheetId': m_gid, 'gridProperties': {'frozenRowCount': 1}},
            'fields': 'gridProperties.frozenRowCount'
        }},
        {'setBasicFilter': {'filter': {'range': {
            'sheetId': m_gid, 'startRowIndex': 0, 'endRowIndex': end_row,
            'startColumnIndex': 0, 'endColumnIndex': 13
        }}}}
    ]
    if banded_id:
        requests.append({'updateBanding': {
            'bandedRange': {
                'bandedRangeId': banded_id,
                'range': {
                    'sheetId': m_gid, 'startRowIndex': 0, 'endRowIndex': end_row,
                    'startColumnIndex': 0, 'endColumnIndex': 13
                }
            },
            'fields': 'range'
        }})
    else:
        requests.append({'addBanding': {'bandedRange': {
            'range': {
                'sheetId': m_gid, 'startRowIndex': 0, 'endRowIndex': end_row,
                'startColumnIndex': 0, 'endColumnIndex': 13
            },
            'rowProperties': {
                'headerColor': {'red': 0.098, 'green': 0.2, 'blue': 0.35},
                'firstBandColor': {'red': 1, 'green': 1, 'blue': 1},
                'secondBandColor': {'red': 0.94, 'green': 0.96, 'blue': 0.98}
            }
        }}})

    service.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={'requests': requests}).execute()
    print(f"Berhasil sinkronkan {len(new_rows)} baris baru ke Master Data (Semua). Total baris sekarang: {end_row}")
    return len(new_rows)
