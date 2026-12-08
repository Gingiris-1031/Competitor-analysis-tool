"""Run the v2 engine on the agreed benchmark cases and save report + score JSON.

Usage: AISA_API_KEY=... python3 scripts/report_v2_bench.py waffo [--runs 3] [--out bench_out]
"""
import argparse
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from modules.report_v2.engine import Engine  # noqa: E402
from modules.report_v2.service import OSS_DATA_BUDGET_USD, _validate_oss  # noqa: E402

CASES = {
    "waffo": ({"name": "Waffo", "url": "https://www.waffo.ai"}, [{"name": "Creem", "url": "https://www.creem.io"}]),
    "stagewise": ({"name": "Stagewise", "description": "The first AI copilot for event organizers：面向线下品牌活动的 AI 运营系统，"
                   "结合公司职责与审批规则，把活动需求组织成跨团队计划，集中呈现进度、风险和待决策事项。目前为演示版，尚无公开官网和客户案例。"},
                  [{"name": "Nowadays", "url": "https://www.nowadays.ai"}]),
    "lovable": ({"name": "Lovable", "url": "https://lovable.dev"}, [{"name": "Bolt", "url": "https://bolt.new"}]),
}
OSS_CASES = {
    "oss-browser-use": {"repo": "browser-use/browser-use"},
    "oss-openagents": {"repo": "openagents-org/openagents", "my_url": "https://www.analook.com"},
    "oss-markitdown": {"repo": "microsoft/markitdown"},
}


async def one(case, run, out, lang="zh"):
    stem = os.path.join(out, f"{case}-{lang}-run{run}" if lang != "zh" else f"{case}-run{run}")
    if case in OSS_CASES:
        spec, err = _validate_oss(OSS_CASES[case])
        assert spec, err
        brand, comps, extra = spec["brand"], spec["competitors"], {"kind": "oss", "data_budget_usd": OSS_DATA_BUDGET_USD}
    else:
        (brand, comps), extra = CASES[case], {}
    eng = Engine(brand, comps, lang=lang, progress=lambda *a: print(case, run, *a, flush=True),
                 on_draft=lambda md: open(stem + "-draft.md", "w").write(md), **extra)
    res = await eng.run()
    open(stem + ".md", "w").write(res.pop("markdown"))
    json.dump(res, open(stem + ".json", "w"), ensure_ascii=False, indent=1)
    print(f"DONE {case} run{run}: {res['status']} score={res['score']} redlines={len(res['rounds'][-1]['redlines'])} "
          f"rounds={len(res['rounds'])} data=${res['data_cost_usd']} time={res['timing']} A={res['a_chars']} B={res['b_chars']}", flush=True)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", nargs="+")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--out", default="bench_out")
    ap.add_argument("--lang", default="zh", choices=("zh", "en"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    await asyncio.gather(*[one(c, r, a.out, a.lang) for c in a.cases for r in range(1, a.runs + 1)])


if __name__ == "__main__":
    t = time.time()
    asyncio.run(main())
    print("elapsed", round(time.time() - t))
