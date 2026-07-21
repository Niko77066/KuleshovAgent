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
    p1.add_argument("--accept-style", action="store_true",
                    help="非交互环境接受路由推荐的风格包（预授权，留痕）")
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
    # 风格包路由层：brief 未指定 style_pack 时 Director 推荐、用户确认（确认权不可代理）
    if not cfg.get("style_pack"):
        from producer.orchestrator import route_style_pack
        rec = route_style_pack(cfg["topic"], cfg["audience"], cfg["format"])
        print(f"\n风格包路由推荐：{rec['recommended']}\n理由：{rec['reason']}")
        if rec.get("runner_up") and rec["runner_up"] != "none":
            print(f"次选：{rec['runner_up']}（{rec.get('runner_up_reason', '')}）")
        print(f"可用包：{rec['available']}")
        if rec["recommended"] == "none":
            print("⏸ 路由认为没有合适的包——请人工指定或先建新包"); return 2
        if sys.stdin.isatty():
            ans = input(f"确认使用 {rec['recommended']}？[Y=确认 / 输入其他包名]: ").strip()
            cfg["style_pack"] = ans if ans and ans.upper() != "Y" else rec["recommended"]
        elif args.accept_style:
            cfg["style_pack"] = rec["recommended"]
            print("（--accept-style：非交互接受推荐，决策留痕为用户预授权）")
        else:
            print("⏸ 非交互环境需 --accept-style 或在 brief 里写死 style_pack"); return 2
        args.brief.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
        print(f"已选定 {cfg['style_pack']}（回写 brief 留痕）\n")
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
