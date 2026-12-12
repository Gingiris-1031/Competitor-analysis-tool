# Analook conversion funnel

One funnel from "arrived" to "paid and used the report". Payments, signups and
credit use are reported by the server, so a closed tab never loses them.
All events live in PostHog; the browser identifies signed-in users as
`user:<auth uuid>` and the server uses the same `distinct_id`.

| # | Step | Event | Sent by |
|---|------|-------|---------|
| 1 | Page really loaded | `$pageview` | browser |
| 2 | Started a report | `report_generation_started` (`surface`) | browser |
| 3 | Account created | `signup_completed` | server (`/api/me`, first day of the account) |
| 4 | Saw the paywall | `paywall_viewed` | browser |
| 5 | Opened checkout | `checkout_started` (`plan`, `placement`) | browser |
| 6 | Paid | `purchase_completed` (`plan`, `kind`, `revenue` USD, `provider`) | server (Clink webhook, once per payment) |
| 7 | Spent credits on a job | `credits_charged` (`amount`, `reason`, `surface`) | server |
| 8 | Shared or downloaded | `report_shared`, `report_downloaded` | browser |

Other browser events: `sample_plan_clicked` (`surface=growth_plan_preview`).

Other server events: `credits_refunded` (failed job returned credits),
`subscription_canceled`.

## Counting rules

- **Denominator:** step 1 (`$pageview`) only fires when the page's JavaScript
  ran, so scripts and crawlers that never render are already out. PostHog's
  default bot filter removes self-declared bots. Never use raw server hits.
- **Internal and test accounts** (`@gingiris.com`, plus emails in
  `ANALYTICS_EXCLUDE_EMAILS`) are dropped by the server before sending.
- **Judge changes by money:** revenue in the 48 hours after a visitor saw a
  version, divided by visitors who saw it. Not click rate, not pay rate alone.
- **Break every number down** by device, first-touch source and market, and
  compare the same hours of the day, not whole days.
- **Privacy:** no emails, typed URLs, report contents or payment IDs in event
  properties.
