#!/usr/bin/env python3
"""KuleshovAgent E2E 入口（spec v2：EP Agent 主循环接管驱动）。

  python runtime/run_e2e.py produce briefs/<brief>.json [--dry-run] [--runtime kimi_k3|gpt56sol]
  python runtime/run_e2e.py produce briefs/<brief>.json --legacy      # v0 程序主循环（对照/应急）
  python runtime/run_e2e.py record-score projects/<film> --score 4.5 --note "..."
  python runtime/run_e2e.py verify-tier seedance quality              # 档位活体验证登记

dry-run：推理真跑，付费媒体生成用 ffmpeg 占位产物，全部门禁与账本照常——
测的是 harness，不是画质。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from producer import gates  # noqa: E402
from producer.orchestrator import Brief, Orchestrator, record_score  # noqa: E402
from producer.toolface import NeedsUser  # noqa: E402


def _route_style(cfg: dict, accept: bool) -> int | None:
    from producer.orchestrator import route_style_pack
    rec = route_style_pack(cfg["topic"], cfg["audience"], cfg["format"])
    print(f"\n风格包路由推荐：{rec['recommended']}\n理由：{rec['reason']}")
    if rec.get("runner_up") and rec["runner_up"] != "none":
        print(f"次选：{rec['runner_up']}（{rec.get('runner_up_reason', '')}）")
    print(f"可用包：{rec['available']}")
    if rec["recommended"] == "none":
        # 公测兜底：路由说 none 也不空手——低置信一律落 whiteboard-generalist（§9）
        rec["recommended"] = "whiteboard-generalist"
        print("路由低置信——按 spec §9 落 whiteboard-generalist 兜底")
    if sys.stdin.isatty():
        ans = input(f"确认使用 {rec['recommended']}？[Y=确认 / 输入其他包名]: ").strip()
        cfg["style_pack"] = ans if ans and ans.upper() != "Y" else rec["recommended"]
    elif accept:
        cfg["style_pack"] = rec["recommended"]
        print("（--accept-style：非交互接受推荐，决策留痕为用户预授权）")
    else:
        print("⏸ 非交互环境需 --accept-style 或在 brief 里写死 style_pack")
        return 2
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("produce")
    p1.add_argument("brief", type=Path)
    p1.add_argument("--dry-run", action="store_true")
    p1.add_argument("--json", action="store_true",
                    help="作业模式（grain 对接契约 v1）：日志全走 stderr，结果 envelope "
                         "写 session/result.json；停点=needs_input 退出码 2，绝不碰 tty")
    p1.add_argument("--accept-style", action="store_true",
                    help="非交互环境接受路由推荐的风格包（预授权，留痕）")
    p1.add_argument("--legacy", action="store_true",
                    help="v0 程序主循环（orchestrator）——对照与应急通道")
    p1.add_argument("--runtime", default="gpt56sol", choices=["kimi_k3", "gpt56sol"],
                    help="EP runtime（默认 gpt56sol/codex，2026-07-23 拍板；kimi_k3 为 fallback）")
    p2 = sub.add_parser("record-score")
    p2.add_argument("project", type=Path)
    p2.add_argument("--score", type=float, required=True)
    p2.add_argument("--note", default="")
    p3 = sub.add_parser("verify-tier",
                        help="档位活体验证：真出一片并登记 tier_liveness.json（Pre-Hook 白名单）")
    p3.add_argument("provider")
    p3.add_argument("tier")
    p4 = sub.add_parser("interview",
                        help="Brief 访谈：一句话诉求 → EP 访谈 → schema 合法的 briefs/<film>.json"
                             "（spec §7.2；手写 JSON 仍是快速通道）")
    p4.add_argument("ask", nargs="?", default=None, help="一句话说清想要什么片子")
    p4.add_argument("--assume-defaults", action="store_true",
                    help="非交互：每问自动采用 agent 建议的默认值（系统代答留痕）")
    p4.add_argument("--runtime", default="gpt56sol", choices=["kimi_k3", "gpt56sol"])
    args = ap.parse_args()

    if args.cmd == "produce" and args.json:
        if args.legacy:
            print("⏸ --json 只支持 EP 主循环（v0 legacy 不进对接契约）")
            return 2
        from produce_json import run_json   # runtime/ 是脚本目录，天然在 sys.path[0]
        return run_json(args)

    if args.cmd == "interview":
        from interview import run_interview   # runtime/ 是脚本目录，天然在 sys.path[0]
        ask = args.ask
        if not ask:
            if not sys.stdin.isatty():
                print("⏸ 非交互环境必须把诉求作为参数传入：interview \"<一句话>\"")
                return 2
            ask = input("一句话说说你想要什么片子: ").strip()
            if not ask:
                print("⏸ 空诉求——退出")
                return 2
        return run_interview(ask, assume_defaults=args.assume_defaults,
                             runtime_name=args.runtime)

    if args.cmd == "record-score":
        try:
            record_score(args.project, args.score, args.note)
        except NeedsUser as e:
            print(f"⏸ 停点：{e}")
            return 2
        except Exception as e:      # v0 orchestrator 的 NeedsUser 兼容
            if type(e).__name__ == "NeedsUser":
                print(f"⏸ 停点：{e}")
                return 2
            raise
        return 0

    if args.cmd == "verify-tier":
        from producer.capabilities import verify_tier
        entry = verify_tier(args.provider, args.tier)
        print(json.dumps(entry, ensure_ascii=False, indent=1))
        return 0 if entry.get("verified_at") else 1

    cfg = json.loads(args.brief.read_text())
    if not cfg.get("style_pack"):
        rc = _route_style(cfg, args.accept_style)
        if rc is not None:
            return rc
        args.brief.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
        print(f"已选定 {cfg['style_pack']}（回写 brief 留痕）\n")

    project_dir = REPO_ROOT / "projects" / cfg["film"]
    try:
        lock = gates.acquire_project_lock(project_dir)
    except gates.ProjectLocked as e:
        print(f"\n⏸ {e}")
        return 2

    try:
        if args.legacy:
            known = {f.name for f in Brief.__dataclass_fields__.values()}
            orch = Orchestrator(Brief(**{k: v for k, v in cfg.items() if k in known}),
                                dry_run=args.dry_run)
            orch.run()
        else:
            from agent.loop import EPLoop
            loop = EPLoop(cfg, dry_run=args.dry_run, runtime_name=args.runtime)
            result = loop.run()
            print(f"\n✔ EP 主循环收束：{json.dumps(result, ensure_ascii=False)}")
            if result.get("status") == "deliver":
                print("  ✔ 成片已出厂（out/final.mp4）。修改意见直接说，走返工回路；"
                      "record-score 可随时登记评分语料（异步，不挡出厂）。")
    except NeedsUser as e:
        print(f"\n⏸ 停点问人：{e}")
        return 2
    except Exception as e:
        if type(e).__name__ == "NeedsUser":     # orchestrator 自带的 NeedsUser
            print(f"\n⏸ 停点问人：{e}")
            return 2
        raise
    finally:
        lock.release()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
