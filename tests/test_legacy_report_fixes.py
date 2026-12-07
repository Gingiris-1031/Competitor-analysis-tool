import unittest

from bs4 import BeautifulSoup

from modules.bizmodel import analyze_bizmodel
from modules.pricing import _extract_pricing
from modules.social import merge_declared_links

CREEM_LIKE = """
<html><head><title>Creem Pricing: 3.9% + $0.40 | No Monthly Fees</title></head><body>
<h1>One simple price.</h1><p>3.9% + $0.40 per successful transaction</p>
<div><h3>$3,180.00 a year</h3><p>Enter $100–$50,000 in monthly sales.</p><p>Save up to $265.00 / month</p></div>
<table><tr><td>Creem</td><td>3.9% + $0.40</td></tr><tr><td>Other</td><td>5% + $0.50</td></tr></table>
<p>No hidden fees, ever. You pay 3.9% + $0.40 per successful transaction. No setup fees, no monthly fees.</p>
</body></html>
"""

SAAS = """
<html><body>
<div><h3>Free</h3><p>$0 / month</p><ul><li>1 project</li></ul></div>
<div><h3>Pro</h3><p>$29 / month</p><ul><li>Unlimited projects</li></ul></div>
<div><h3>Team</h3><p>$99 per month</p><ul><li>5 seats</li></ul></div>
</body></html>
"""


def _extract(html):
    soup = BeautifulSoup(html, "html.parser")
    return _extract_pricing(soup, soup.get_text("\n", strip=True), "https://example.com/pricing", "X")


class TransactionPricingTests(unittest.TestCase):
    def test_transaction_fee_is_not_a_monthly_plan(self):
        p = _extract(CREEM_LIKE)
        self.assertEqual("transaction-fee", p["model"])
        self.assertEqual({"percent": 3.9, "fixed_usd": 0.4}, {k: p["transaction_fee"][k] for k in ("percent", "fixed_usd")})
        self.assertTrue(p["transaction_fee"]["no_monthly_fee"])
        self.assertTrue(all(t["price_monthly"] is None for t in p["tiers"]))

    def test_no_traffic_based_revenue_for_transaction_pricing(self):
        biz = analyze_bizmodel("creem.io", "Creem", pricing=_extract(CREEM_LIKE),
                               traffic={"domain_rank": {"organic_traffic": 1578}})
        self.assertIsNone(biz["revenue_estimate"]["arr_low"])
        self.assertTrue(any("3.9%" in x for x in biz["model_type"]["primary"]))

    def test_subscription_tiers_still_parsed(self):
        p = _extract(SAAS)
        self.assertNotEqual("transaction-fee", p["model"])
        self.assertEqual({0.0, 29.0, 99.0}, {t["price_monthly"] for t in p["tiers"]})


class DeclaredSocialLinkTests(unittest.TestCase):
    def test_site_links_fill_undetected_channels(self):
        channels = {"twitter": {"platform": "Twitter", "detected": False, "note": "API unavailable"},
                    "tiktok": {"platform": "TikTok", "detected": False}}
        merge_declared_links(channels, {
            "twitter": {"handle": "creem_io", "url": "https://twitter.com/creem_io"},
            "discord": {"handle": "q3GKZs92Av", "url": "https://discord.gg/q3GKZs92Av"},
        })
        self.assertTrue(channels["twitter"]["detected"])
        self.assertEqual("creem_io", channels["twitter"]["handle"])
        self.assertEqual("Discord", channels["discord"]["platform"])
        self.assertFalse(channels["tiktok"]["detected"])

    def test_verified_channel_is_kept(self):
        channels = {"twitter": {"detected": True, "handle": "real", "followers": 10}}
        merge_declared_links(channels, {"twitter": {"handle": "other", "url": "https://x.com/other"}})
        self.assertEqual(10, channels["twitter"]["followers"])


if __name__ == "__main__":
    unittest.main()
