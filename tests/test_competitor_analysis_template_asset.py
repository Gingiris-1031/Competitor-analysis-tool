import csv
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CompetitorAnalysisTemplateAssetTest(unittest.TestCase):
    def test_blank_template_and_download_links(self):
        with (ROOT / 'static/downloads/competitor-analysis-template.csv').open() as f:
            rows = list(csv.reader(f))
        self.assertEqual(len(rows), 1, 'Do not publish customer or fabricated rows')
        self.assertEqual(len(rows[0]), 17)
        self.assertEqual(len(set(rows[0])), 17)
        html = (ROOT / 'static/blog/competitive-analysis-template-2026.html').read_text()
        self.assertIn('<title>Competitor Analysis Template: Free Excel &amp; Google Sheets CSV (2026)</title>', html)
        self.assertIn('href="/downloads/competitor-analysis-template.csv" download', html)
        self.assertIn("placement:'template_download'", html)
        self.assertIn('href="/#url-input"', html)


if __name__ == '__main__':
    unittest.main()
