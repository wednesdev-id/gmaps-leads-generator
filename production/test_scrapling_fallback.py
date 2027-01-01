"""Self-check for the Scrapling fallback parser (no network, no browser).

Run: python3 test_scrapling_fallback.py
"""
import sys

import scrapling_fallback as sf


def _card(name, phone, web, rating, count, cid, place_id):
    item = [None] * 200
    item[2] = ['Jl. Contoh No.1', 'Kel. Contoh', 'Kec. Contoh', 'Kota Semarang, Jawa Tengah 50100']
    item[7] = [web, 'example.com', None, None, ',AOvVaw,,']
    item[4] = [None, None, None, [None, '118 ulasan', None, 'x'], None, None, None, rating, count]
    item[10] = cid
    item[11] = name
    item[14] = 'Kec. Contoh'
    item[39] = 'Jl. Contoh No.1, Kel. Contoh, Kec. Contoh, Kota Semarang'
    item[78] = place_id
    item[157] = 'https://lh3.googleusercontent.com/photo.jpg'
    item[178] = [[phone, [[phone, 1], ['+62 ' + phone, 2]], None, 'x', None, ['tel:1']]]
    card = [None] * 15
    card[14] = item
    return card


def main():
    rows_in = [
        [None] * 11,  # ad / empty row, no name
        _card('Toko A', '0812-1111-2222', 'https://a.id/', 4.8, 118,
              '0x2e708c80041f38eb:0xa9e5637f3756dd79', 'ChIJabc'),
        _card('Toko B', '0822-3333-4444', 'https://instagram.com/b', 5, 12,
              '0x2e708c80041f38ec:0xa9e5637f3756dd70', 'ChIJdef'),
    ]

    calls = []

    def fake_search(query, daerah='', timeout=30, retries=3):
        calls.append(query)
        return rows_in, None

    sf.search = fake_search

    history = {'names': {}, 'urls': {}, 'phones': {}}
    cids = set()
    rows = sf.fetch_leads(
        'toko contoh', 'Semarang', 10, float('inf'), history, cids,
        lambda p: ''.join(c for c in p if c.isdigit()),
        lambda p: bool(p) and (p.startswith('08') or p.startswith('628')),
        lambda name, cid, cp, h, hc: cp not in h['phones'],
        lambda n: n.lower().replace(' ', ''),
        lambda href: href.split('1s')[-1] if '1s' in href else href,
        lambda addr, fallback='Jogja': fallback,
    )

    assert len(rows) == 2, f'expected 2 leads, got {len(rows)}'
    assert rows[0]['Nama Usaha'] == 'Toko A'
    assert rows[0]['Telepon / WA'] == '0812-1111-2222'
    assert rows[0]['Website'] == 'https://a.id/'
    assert rows[0]['Rating & Ulasan'] == '4.8 (118)'
    assert '1s0x2e708c80041f38eb:0xa9e5637f3756dd79' in rows[0]['URL Maps'], rows[0]['URL Maps']
    assert rows[1]['Punya Website'] == 'Tidak', 'social domain must not count as owned website'
    assert rows[1]['Website'] == 'https://instagram.com/b'
    # dedupe: phone is identity
    assert '081211112222' in history['phones']
    assert len(cids) == 2, cids
    assert calls == ['toko contoh']

    # second pass with same history must yield nothing (dedup)
    rows2 = sf.fetch_leads(
        'toko contoh', 'Semarang', 10, float('inf'), history, cids,
        lambda p: ''.join(c for c in p if c.isdigit()),
        lambda p: True,
        lambda name, cid, cp, h, hc: cp not in h['phones'],
        lambda n: n.lower().replace(' ', ''),
        lambda href: href.split('1s')[-1] if '1s' in href else href,
        lambda addr, fallback='Jogja': fallback,
    )
    assert rows2 == [], f'dedupe failed: {rows2}'
    print('scrapling fallback checks OK: parse, phone filter, dedupe, website, rating')


if __name__ == '__main__':
    sys.exit(main())
