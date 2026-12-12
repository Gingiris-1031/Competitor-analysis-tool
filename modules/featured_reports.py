"""Reports listed on /reports/: current-engine (v2) reports Iris approved for public view.

Each must be a completed v2 report with sharing on, so /api/v2/shared/{id} can serve it.
"""

FEATURED = [
    {"id": "gp-a349d6d2a7", "product": "Lovable", "domain": "lovable.dev", "competitors": ["Bolt"],
     "category": "AI / Developer Tools", "created_at": "2026-12-10"},
    {"id": "gp-c9215d1b9c", "product": "Linear", "domain": "linear.app", "competitors": ["Atlassian (incl. Jira)"],
     "category": "Productivity", "created_at": "2026-12-12"},
    {"id": "gp-c087d1ce47", "product": "Vercel", "domain": "vercel.com", "competitors": ["Netlify"],
     "category": "Developer Infrastructure", "created_at": "2026-12-12"},
]


def gallery_items(zh: bool = False) -> list[dict]:
    out = []
    for r in FEATURED:
        href = (f"/zh/growth-plan.html?job={r['id']}&shared=1&lang=zh" if zh
                else f"/growth-plan.html?job={r['id']}&shared=1")
        out.append({"id": r["id"], "title": f"{r['product']} vs {', '.join(r['competitors'])}",
                    "product_name": r["product"], "domain": r["domain"], "kind": "growth-plan",
                    "category": r["category"], "created_at": r["created_at"], "href": href})
    return out
