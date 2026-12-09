# Analook decision log

Newest first. Each entry: decision (who decided, quoted verbatim), data,
change, and what happened afterwards. Fill in "After" when the result is in.

## Who decides

| Matter | Who decides |
|---|---|
| Prices, new products, real ad spend, deleting customer data, legal pages, merging PRs | Ask Iris first |
| Copy, layout, new landing pages, small reversible fixes (as PRs) | Devin does it, then reports |
| Support replies, returning credits for failed jobs | Devin handles |

---

## D1 · 2026-12-09 · Server-side funnel events and a written funnel

- **Decision:** Iris, after reading the web.cafe AI-driven operations guide: "可以"
- **Data:** Clink payments, Google signups and credit use never reached
  PostHog; a buyer who closed the checkout tab was lost from the funnel.
- **Change:** `purchase_completed`, `signup_completed`, `credits_charged`,
  `credits_refunded`, `subscription_canceled` sent by the server; funnel defined
  in `docs/funnel.md`.
- **After:** check in one week whether PostHog purchases match Clink orders,
  then pick the step with the largest drop as the first thing to test.
