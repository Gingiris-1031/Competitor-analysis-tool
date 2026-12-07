import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

class CommercialClaimsTest(unittest.TestCase):
    def test_free_allowance_and_cta(self):
        for name in ('similarweb', 'semrush'):
            html = (ROOT / 'static' / 'alternatives' / (name + '.html')).read_text()
            self.assertNotIn('Free (2/mo)', html)
            self.assertNotIn('Analyze any competitor in 60 seconds.', html)
            self.assertNotIn('2 complimentary reports', html)
            self.assertNotIn('$19/mo', html)
            self.assertIn('30 free credits to start', html)
            self.assertIn('seo_cta_click', html)

    def test_manual_stack_is_not_traffic_measurement(self):
        html = (ROOT / 'static/alternatives/similarweb.html').read_text()
        self.assertNotIn('most of what SimilarWeb provides', html)
        self.assertIn('not a substitute for a traffic-estimation dataset', html)

if __name__ == '__main__':
    unittest.main()
