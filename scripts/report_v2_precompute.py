"""Pre-generate sellable v2 growth plans for popular pairs so users who ask for the same pair get them at once.

Run (anywhere with AISA_API_KEY):   python3 scripts/report_v2_precompute.py run scripts/precompute_pairs.json --out pre --limit 5
Import (on a production machine):  python3 scripts/report_v2_precompute.py import pre --user-id <internal user id>
Only reports that pass the 75-point, zero-redline bar are written out; served copies expire after CACHE_DAYS.
"""
import argparse
import asyncio
import glob
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from modules.report_v2 import service  # noqa: E402
from modules.report_v2.engine import Engine  # noqa: E402
from modules.report_v2.translate import to_english  # noqa: E402


def specs(path: str, langs: list[str]) -> list[dict]:
    out = []
    for pair in json.load(open(path)):
        for lang in langs:
            spec, err = service.validate({"own_url": pair["brand"]["url"], "own_name": pair["brand"]["name"],
                                          "competitor_urls": pair["competitors"], "lang": lang}, "plan")
            if err:
                raise SystemExit(f"{pair}: {err}")
            out.append(spec)
    return out


async def one(spec: dict, out: str, sem: asyncio.Semaphore) -> None:
    label = f"{spec['brand']['name']} vs {'/'.join(c['name'] for c in spec['competitors'])} [{spec['lang']}]"
    async with sem:
        t0 = time.time()
        try:
            eng = Engine(spec["brand"], spec["competitors"], lang="zh", kind="plan")
            res = await eng.run()
            if spec["lang"] == "en" and res["status"] == "sellable":
                res.update(await to_english(eng.llm, res["markdown"], res["card"]))
        except Exception as exc:
            print(f"FAIL {label}: {type(exc).__name__} {str(exc)[:200]}", flush=True)
            return
        sellable = res["status"] == "sellable"
        print(f"{'OK' if sellable else 'BELOW'} {label}: score={res['score']} "
              f"redlines={len(res['rounds'][-1]['redlines'])} s={round(time.time() - t0)}", flush=True)
        if not sellable:
            return
        job_id = f"gp-{os.urandom(5).hex()}"
        job = {"status": "completed", "stage": "done", "spec": spec, "result": res, "started_at": t0,
               "drafted": [], "round": 0, "resumes": 0}
        view = service.public_view(job_id, job)
        view["quality"] = service.quality_summary(res)
        json.dump({"job_id": job_id, "url": spec["brand"]["url"], "name": spec["brand"]["name"], "view": view},
                  open(os.path.join(out, f"{job_id}.json"), "w"), ensure_ascii=False, default=str)


async def run(a) -> None:
    os.makedirs(a.out, exist_ok=True)
    todo = specs(a.pairs, a.langs.split(","))[: a.limit or None]
    sem = asyncio.Semaphore(a.concurrency)
    await asyncio.gather(*(one(s, a.out, sem) for s in todo))


async def load(a) -> None:
    from modules import insforge_client
    for path in sorted(glob.glob(os.path.join(a.dir, "gp-*.json"))):
        rec = json.load(open(path))
        ok = await insforge_client.save_report(rec["job_id"], a.user_id, rec["url"], rec["name"],
                                               {"report_v2": rec["view"]}, rec["view"].get("markdown") or "",
                                               False, "completed")
        print("saved" if ok else "FAILED", rec["job_id"], rec["name"], rec["view"]["lang"], flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("pairs")
    r.add_argument("--out", default="precomputed")
    r.add_argument("--langs", default="zh,en")
    r.add_argument("--limit", type=int, default=0)
    r.add_argument("--concurrency", type=int, default=3)
    i = sub.add_parser("import")
    i.add_argument("dir")
    i.add_argument("--user-id", required=True)
    a = ap.parse_args()
    asyncio.run(run(a) if a.cmd == "run" else load(a))


if __name__ == "__main__":
    main()
