import unittest

from bs4 import BeautifulSoup

from modules.pricing import _extract_pricing, _find_price_cards, _regex_extract_tiers


class WixPricingExtractionTests(unittest.TestCase):
    def test_split_free_price_and_paid_cards_extract_expected_wix_plans(self):
        html = """
        <main>
          <p>All plans include a 14-day money-back guarantee.</p>
          <section>
            <article><h2>Free</h2><p>No credit card required</p>
              <div><span>$</span><span>0</span></div>
              <button>Start for Free</button>
              <ul><li>Reliable web hosting</li><li>AI creation tools</li><li>24/7 customer care</li></ul>
            </article>
            <article><h2>Light</h2><p><span>$</span><span>17</span><span>/mo</span></p><p>Custom domain and 2 GB storage space</p></article>
            <article><h2>Core</h2><p><span>$</span><span>29</span><span>/mo</span></p><p>Multiple collaborators and site analytics</p></article>
            <article><h2>Business</h2><p><span>$</span><span>39</span><span>/mo</span></p><p>Advanced marketing and ecommerce tools</p></article>
            <article><h2>Business Elite</h2><p><span>$</span><span>159</span><span>/mo</span></p><p>Priority support and enterprise-scale operations</p></article>
          </section>
        </main>
        """
        soup = BeautifulSoup(html, "html.parser")
        result = _extract_pricing(soup, soup.get_text(" ", strip=True), "https://www.wix.com/plans", "Wix")

        self.assertEqual(result["model"], "freemium")
        self.assertTrue(result["free_plan"])
        self.assertFalse(result["free_trial"])
        self.assertEqual(
            [(tier["name"], tier["price_monthly"]) for tier in result["tiers"]],
            [("Free", 0.0), ("Light", 17.0), ("Core", 29.0), ("Business", 39.0), ("Business Elite", 159.0)],
        )

    def test_free_migration_copy_does_not_inherit_a_sibling_plan_price(self):
        html = """
        <section>
          <article><h2>Enterprise</h2><p>Contact sales</p><p>Includes free migration</p></article>
          <article><h2>Pro</h2><p>$10/mo</p></article>
        </section>
        """
        soup = BeautifulSoup(html, "html.parser")
        result = _extract_pricing(soup, soup.get_text("\n", strip=True), "https://example.test/plans", "Example")

        self.assertEqual([(tier["name"], tier["price_monthly"]) for tier in result["tiers"]], [("Pro", 10.0)])

    def test_billing_heading_does_not_replace_plan_name(self):
        html = """
        <div><h3>Light</h3><p><strong>Billed monthly</strong> $17/mo</p>
          <ul><li>Custom domain and website storage</li></ul>
        </div>
        """
        soup = BeautifulSoup(html, "html.parser")

        self.assertEqual(
            [(tier["name"], tier["price_monthly"]) for tier in _find_price_cards(soup)],
            [("Light", 17.0)],
        )

    def test_plan_cards_in_header_and_table_cells_are_retained(self):
        html = """
        <section>
          <header><h3>Free Forever</h3><p>$0</p><p>No credit card required</p></header>
          <table><tbody><tr><td><h3>Standard</h3><p>$10/month</p>
            <p>Custom domain and website storage</p></td></tr></tbody></table>
        </section>
        """
        soup = BeautifulSoup(html, "html.parser")

        self.assertEqual(
            [(tier["name"], tier["price_monthly"]) for tier in _find_price_cards(soup)],
            [("Free Forever", 0.0), ("Standard", 10.0)],
        )

    def test_promotional_and_metered_prices_are_not_plan_cards(self):
        html = """
        <section>
          <div><h3>Key-value stores</h3><p>Then $2 per 1M operations</p>
            <p>Surge protection is included.</p></div>
          <div><h3>Book an onboarding call</h3>
            <p>Get 30 minutes with an expert for $80.</p></div>
          <div><h3>Point in Time Recovery</h3>
            <p>Starts from $100/month. Roll back to a specific point in time.</p></div>
          <li><strong>Customer Success Management:</strong>
            Customer Success is included with select custom plans that spend at least
            $299 per month. All calls are currently only available in English.</li>
          <div><h3>Hurry:</h3><p>Act now and get $0 off your first order.</p></div>
        </section>
        """
        soup = BeautifulSoup(html, "html.parser")

        self.assertEqual(_find_price_cards(soup), [])

    def test_question_and_price_copy_headings_are_not_plan_names(self):
        headings = (
            "How do I know how to use this platform?",
            "Our guide to all the features included in this plan?",
            "0/month†per month†",
            "$17/month",
            "Premium per month",
            "Pro /mo",
            "Book an onboarding call",
            "Save 15%",
        )
        for heading in headings:
            with self.subTest(heading=heading):
                soup = BeautifulSoup(
                    f"<div><h3>{heading}</h3><p>$0/mo</p><ul><li>Detailed product features and support</li></ul></div>",
                    "html.parser",
                )
                self.assertEqual(_find_price_cards(soup), [])

    def test_trial_requires_explicit_trial_wording(self):
        soup = BeautifulSoup("<article><h2>Basic</h2><p>$10/month</p></article>", "html.parser")
        cases = (
            ("14-day free trial", True),
            ("Start your 30-day trial", True),
            ("Try it free for 14 days", True),
            ("14 days free", True),
            ("14-day money-back guarantee", False),
            ("Try it for free", False),
            ("Start for Free", False),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                result = _extract_pricing(soup, text, "https://example.test/plans", "Example")
                self.assertEqual(result["free_trial"], expected)

    def test_credit_card_copy_is_not_usage_based_credit_pricing(self):
        soup = BeautifulSoup("<article><h2>Basic</h2><p>$10/month</p></article>", "html.parser")

        credits = _extract_pricing(soup, "usage-based credits", "https://example.test/plans", "Example")
        credit_card = _extract_pricing(
            soup, "No credit card required; usage details are available.", "https://example.test/plans", "Example"
        )

        self.assertEqual(credits["model"], "usage-based")
        self.assertNotEqual(credit_card["model"], "usage-based")

    def test_free_domain_promotion_is_not_a_zero_price_tier(self):
        tiers = _regex_extract_tiers("Free domain for 1 year\n$0/month\nFree\n$0/month\nBasic\n$17/month")
        self.assertEqual([(tier["name"], tier["price_monthly"]) for tier in tiers], [("Free", 0.0), ("Basic", 17.0)])

    def test_single_line_free_plan_row_is_kept_but_free_domain_is_not(self):
        tiers = _regex_extract_tiers("Free plan $0/month\nPro $20/month")
        self.assertEqual(
            [(tier["name"], tier["price_monthly"]) for tier in tiers],
            [("Free plan $0/month", 0.0), ("Pro $20/month", 20.0)],
        )
        self.assertEqual(_regex_extract_tiers("Free domain for 1 year $29"), [])

    def test_single_line_free_plan_forever_row_is_kept(self):
        tiers = _regex_extract_tiers("Free plan (forever) $0/month")
        self.assertEqual([(tier["name"], tier["price_monthly"]) for tier in tiers], [("Free plan (forever) $0/month", 0.0)])

    def test_free_edition_is_kept_by_text_fallback(self):
        html = "<main><p>Free Edition</p><p>$0/month</p><p>Pro</p><p>$20/month</p></main>"
        soup = BeautifulSoup(html, "html.parser")
        result = _extract_pricing(soup, soup.get_text("\n", strip=True), "https://example.test/plans", "Example")

        self.assertTrue(result["free_plan"])
        self.assertEqual(result["model"], "freemium")
        self.assertEqual(
            [(tier["name"], tier["price_monthly"]) for tier in result["tiers"]],
            [("Free Edition", 0.0), ("Pro", 20.0)],
        )

    def test_compact_setup_fee_is_not_a_monthly_plan(self):
        html = "<article><h3>Setup fee</h3><p>$49</p></article>"
        soup = BeautifulSoup(html, "html.parser")
        result = _extract_pricing(soup, "Setup fee\n$49", "https://example.test/plans", "Example")

        self.assertFalse(result["found"])
        self.assertEqual(result["tiers"], [])


if __name__ == "__main__":
    unittest.main()
