#!/usr/bin/env python3
"""shadow A/B 设施（迁移清单 #11 脚手架）：同 brief 双 runtime 对比报告。

  runtime/.venv/bin/python evals/shadow_compare.py briefs/<brief>.json [--dry-run]

同一 brief 分别以 kimi_k3 / gpt56sol 跑到 review（项目名加 -shadow-<runtime> 后缀），
从两边账本抽取：门禁结果、成本、时延、usage——产出 evals/shadow-<film>.json。
判据（§4.6）：无门禁回归、golden 回归分不降、成本/时延在预算内——三关证据齐才切默认。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))


def ledger_digest(project: Path) -> dict:
    gates_latest: dict[str, str] = {}
    cost = 0.0
    usage_tokens = 0
    fallbacks = []
    f = project / "events.ndjsonl"
    if f.is_file():
        for ln in f.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            rec = json.loads(ln)
            if rec.get("kind") == "gate":
                gates_latest[rec["gate"]] = rec["status"]
            elif rec.get("kind") == "cost" and rec.get("usd"):
                cost += float(rec["usd"])
            elif rec.get("kind") == "ep_turn":
                usage_tokens += int((rec.get("usage") or {}).get("total_tokens") or 0)
            elif rec.get("kind") == "runtime_fallback":
                fallbacks.append(rec)
    return {"gates": gates_latest, "cost_usd": round(cost, 4),
            "ep_tokens": usage_tokens, "runtime_fallbacks": fallbacks}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("brief", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--runtimes", nargs=2, default=["kimi_k3", "gpt56sol"])
    args = ap.parse_args()

    from agent.loop import EPLoop
    from producer.toolface import NeedsUser

    base = json.loads(args.brief.read_text())
    report = {"brief": str(args.brief), "dry_run": args.dry_run, "arms": {}}
    for rt in args.runtimes:
        cfg = dict(base)
        cfg["film"] = f"{base['film']}-shadow-{rt.replace('_', '-')}"
        t0 = time.time()
        arm = {"runtime": rt, "outcome": None}
        try:
            loop = EPLoop(cfg, dry_run=args.dry_run, runtime_name=rt, fallback_name=None)
            result = loop.run()
            arm["outcome"] = result
        except NeedsUser as e:
            arm["outcome"] = {"needs_user": str(e)[:400]}
        except Exception as e:
            arm["outcome"] = {"error": f"{type(e).__name__}: {str(e)[:400]}"}
        arm["wallclock_s"] = round(time.time() - t0, 1)
        arm["ledger"] = ledger_digest(REPO_ROOT / "projects" / cfg["film"])
        report["arms"][rt] = arm

    a, b = (report["arms"][r] for r in args.runtimes)
    ga, gb = a["ledger"]["gates"], b["ledger"]["gates"]
    report["gate_regressions"] = sorted(
        g for g in set(ga) | set(gb)
        if ga.get(g) == "pass" and gb.get(g) != "pass"
        or gb.get(g) == "pass" and ga.get(g) != "pass")
    out = REPO_ROOT / "evals" / f"shadow-{base['film']}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(json.dumps({k: {"cost": v["ledger"]["cost_usd"],
                          "wallclock_s": v["wallclock_s"],
                          "outcome": v["outcome"]}
                      for k, v in report["arms"].items()},
                     ensure_ascii=False, indent=1))
    print(f"门禁回归差异: {report['gate_regressions']}\n→ {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
