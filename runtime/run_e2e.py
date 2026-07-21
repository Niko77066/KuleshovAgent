#!/usr/bin/env python3
"""KuleshovAgent E2E 入口。

  python runtime/run_e2e.py produce briefs/<brief>.json [--dry-run]
  python runtime/run_e2e.py record-score projects/<film> --score 4.5 --note "..."

dry-run：Director 推理真跑（gpt-5.6-sol），一切付费媒体生成用 ffmpeg 占位产物，
全部门禁与账本照常——测的是 harness，不是画质。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from producer.orchestrator import Brief, NeedsUser, Orchestrator, record_score  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("produce")
    p1.add_argument("brief", type=Path)
    p1.add_argument("--dry-run", action="store_true")
    p2 = sub.add_parser("record-score")
    p2.add_argument("project", type=Path)
    p2.add_argument("--score", type=float, required=True)
    p2.add_argument("--note", default="")
    args = ap.parse_args()

    if args.cmd == "record-score":
        try:
            record_score(args.project, args.score, args.note)
        except NeedsUser as e:
            print(f"⏸ 停点：{e}")
            return 2
        return 0

    cfg = json.loads(args.brief.read_text())
    brief = Brief(**cfg)
    orch = Orchestrator(brief, dry_run=args.dry_run)
    try:
        orch.run()
    except NeedsUser as e:
        print(f"\n⏸ 停点问人：{e}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
