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

## D2 · 2026-12-09 · PostHog moves to Iris's own project

- **Decision:** Iris: "历史数据你全部保存一份 后续都改到新项目吧"
- **Data:** the old PostHog project (key `phc_syZTd93…`, set up in August) is
  not in any account Iris can log into, so nobody here can read its funnel.
- **Change:** browser and server now send to project 803308 in Iris's PostHog
  organization "Gingiris" (`static/js/posthog.js`, Fly `POSTHOG_API_KEY`).
- **After:** history before the switch stays in the old project until its owner
  invites iris.wei@gingiris.com or exports it. Funnels count from the switch.

## D1 · 2026-12-09 · Server-side funnel events and a written funnel

- **Decision:** Iris, after reading the web.cafe AI-driven operations guide: "可以"
- **Data:** Clink payments, Google signups and credit use never reached
  PostHog; a buyer who closed the checkout tab was lost from the funnel.
- **Change:** `purchase_completed`, `signup_completed`, `credits_charged`,
  `credits_refunded`, `subscription_canceled` sent by the server; funnel defined
  in `docs/funnel.md`.
- **After:** check in one week whether PostHog purchases match Clink orders,
  then pick the step with the largest drop as the first thing to test.
