"""Config wiring check for the production scraper: no hardcoded machine paths.

Run: python3 production/test_config.py
"""
import ast
import pathlib
import py_compile
import tempfile
import os

BASE = pathlib.Path(__file__).parent
MODULES = ['scrape_maps.py', 'upload_sheets.py', 'crm_sync.py']

for name in MODULES:
    path = BASE / name
    py_compile.compile(str(path), doraise=True)
    tree = ast.parse(path.read_text())
    strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    leaked = [s for s in strings if s.startswith('/home/') or s.startswith('/Users/')]
    assert not leaked, f'{name} masih hardcode path mesin: {leaked}'

os.environ['LEADS_SPREADSHEET_ID'] = 'SHEET_UNDER_TEST'
os.environ['SCRAPE_HISTORY_FILE'] = '/tmp/hist_under_test.json'
os.environ['CRM_PG_CONTAINER'] = 'pg_under_test'
os.environ['CRM_PG_DATABASE'] = 'db_under_test'

import importlib.util


def load(name):
    spec = importlib.util.spec_from_file_location(name, BASE / f'{name}.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sm = load('scrape_maps')
assert sm.SPREADSHEET_ID == 'SHEET_UNDER_TEST', sm.SPREADSHEET_ID
assert sm.HISTORY_FILE == '/tmp/hist_under_test.json', sm.HISTORY_FILE

crm = load('crm_sync')
src = (BASE / 'crm_sync.py').read_text()
assert "os.environ.get('CRM_PG_CONTAINER'" in src
assert "os.environ.get('CRM_PG_DATABASE'" in src

up = (BASE / 'upload_sheets.py').read_text()
assert "GOOGLE_SERVICE_ACCOUNT_FILE" in up
assert 'def upload_to_sheets(df, sheet_id=None' in up

print('production config checks OK: 3 modules compile, no machine paths, env wiring live')
