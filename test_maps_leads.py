import csv
import json
import tempfile
import unittest
from pathlib import Path

from maps_leads import clean_text, normalize_url, parse_listing_cards, save_results, scrape


class MapsLeadsTests(unittest.TestCase):
    def test_parse_cards_deduplicates_and_ignores_noise(self):
        html = '''
        <a aria-label="Cafe Satu" href="https://www.google.com/maps/place/Cafe+Satu/data=!4m2?hl=en"></a>
        <a aria-label="Cafe Satu" href="https://www.google.com/maps/place/Cafe+Satu/data=!4m2?hl=en"></a>
        <a href="https://example.com">noise</a>
        <a aria-label="Cafe Dua" href="https://www.google.com/maps/place/Cafe+Dua/data=!4m2"></a>
        '''
        rows = parse_listing_cards(html)
        self.assertEqual([r["name"] for r in rows], ["Cafe Satu", "Cafe Dua"])
        self.assertEqual(len(rows), 2)

    def test_text_and_url_normalization(self):
        self.assertEqual(clean_text("  Jalan\n  Mawar \ue0c8 "), "Jalan Mawar")
        self.assertEqual(normalize_url("https://x.test/place?a=1&hl=en"), "https://x.test/place?a=1")

    def test_validation(self):
        with self.assertRaises(ValueError):
            scrape("", "Bandung", 10)
        with self.assertRaises(ValueError):
            scrape("cafe", "Bandung", 0)

    def test_csv_and_json_output(self):
        row = {"name": "Cafe Satu", "maps_url": "https://maps.test/1"}
        with tempfile.TemporaryDirectory() as directory:
            csv_path = save_results([row], Path(directory) / "out.csv")
            json_path = save_results([row], Path(directory) / "out.json")
            with csv_path.open(encoding="utf-8-sig") as handle:
                self.assertEqual(list(csv.DictReader(handle))[0]["name"], "Cafe Satu")
            self.assertEqual(json.loads(json_path.read_text())[0]["name"], "Cafe Satu")


if __name__ == "__main__":
    unittest.main()
