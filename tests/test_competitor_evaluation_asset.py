import csv
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CompetitorEvaluationAssetTest(unittest.TestCase):
    def test_blank_asset_and_handoff(self):
        with (ROOT / 'static/downloads/competitor-tool-evaluation.csv').open() as f:
            rows = list(csv.reader(f))
        self.assertEqual(len(rows), 1, 'Do not publish customer or fabricated result rows')
        self.assertEqual(len(rows[0]), 15)
        self.assertEqual(len(set(rows[0])), 15)
        for field in ('evidence_type', 'source_url', 'observed_at', 'missing_data', 'next_action'):
            self.assertIn(field, rows[0])
        html = (ROOT / 'static/blog/best-competitor-analysis-tools-2026.html').read_text()
        self.assertIn('href="/downloads/competitor-tool-evaluation.csv" download', html)
        self.assertIn('not an AnyRival report export', html)
        self.assertIn("placement:'evaluation_download'", html)
        self.assertIn("placement:'evaluation_start'", html)
        self.assertIn('href="/#url-input"', html)
        self.assertIn('id="url-input"', (ROOT / 'static/index.html').read_text())
        section = html.split('<section id="evaluation-worksheet"', 1)[1].split('</section>', 1)[0]
        for event in re.findall(r"analookTrack\('seo_cta_click', (.*?)\);", section):
            self.assertNotIn('competitor_domain', event)
            self.assertNotIn('source_url', event)


if __name__ == '__main__':
    unittest.main()
