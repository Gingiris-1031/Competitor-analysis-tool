import json
import re
import unittest
from html import unescape
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
SLUGS = ('how-to-find-competitor-traffic-sources', 'how-to-track-competitor-pricing-changes', 'best-competitor-analysis-tools-2026')


class BlogEvidenceIntegrityTest(unittest.TestCase):
    def test_pages(self):
        sitemap = ET.parse(ROOT / 'static/sitemap.xml')
        ns = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
        for slug in SLUGS:
            with self.subTest(slug=slug):
                html = (ROOT / f'static/blog/{slug}.html').read_text()
                url = f'https://www.anyrival.com/blog/{slug}.html'
                self.assertEqual(re.findall(r'<link rel="canonical" href="([^"]+)"', html), [url])
                self.assertEqual(html.count('<style>'), html.count('</style>'))
                self.assertEqual(html.count('<h1 '), 1)
                schemas = [json.loads(x) for x in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)]
                expected = {'Article', 'BreadcrumbList', 'FAQPage'}
                if slug == 'best-competitor-analysis-tools-2026':
                    expected.add('ItemList')
                    items = next(x for x in schemas if x['@type'] == 'ItemList')
                    self.assertEqual(items['itemListOrder'], 'https://schema.org/ItemListUnordered')
                    self.assertEqual(items['numberOfItems'], 12)
                    self.assertEqual(len(items['itemListElement']), 12)
                    self.assertEqual(len(re.findall(r'<section id="tool-\d+"', html)), 12)
                    for forbidden in ('15+ data sources', '60 seconds', '60-second', '3 reports/mo', '80% of what', 'only remote MCP', 'no sign-up form', '$800', '$139', '5 checks/day'):
                        self.assertNotIn(forbidden, html)
                    self.assertIn('We build AnyRival.', html)
                    self.assertIn('not an independent benchmark', html)
                    self.assertIn('verification pending', html)
                self.assertEqual({x['@type'] for x in schemas}, expected)
                visible = unescape(re.sub('<[^>]+>', '', html.split('<body', 1)[1]))
                faq = next(x for x in schemas if x['@type'] == 'FAQPage')
                for q in faq['mainEntity']:
                    self.assertIn(q['name'], visible)
                    self.assertIn(q['acceptedAnswer']['text'], visible)
                self.assertIn('seo_cta_click', html)
                self.assertIn('window.analookTrack', html)
                self.assertIn('href="/pricing.html"', html)
                self.assertIn('December 5, 2026', visible)
                article = next(x for x in schemas if x['@type'] == 'Article')
                modified = '2026-12-06' if slug == 'best-competitor-analysis-tools-2026' else '2026-12-05'
                self.assertEqual(article['dateModified'], modified)
                entry = next(x for x in sitemap.findall('s:url', ns) if x.findtext('s:loc', namespaces=ns) == url)
                self.assertEqual(entry.findtext('s:lastmod', namespaces=ns), modified)
                for unsupported in ('autopilot $49', '70% of the actual pricing signal', 'Wait 60 days', 'inflated by 20-40%', '50K followers', 'Within an hour'):
                    self.assertNotIn(unsupported, html)


if __name__ == '__main__':
    unittest.main()
