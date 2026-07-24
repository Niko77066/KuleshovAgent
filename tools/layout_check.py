#!/usr/bin/env python3
"""compose 版式硬门：跑 `hyperframes check --json`，把渲染态版式问题固化成会开火的门。

背景（2026-07-24 用户拍板，dvorak 片实测）：tools/lint.py 只做静态正则，看不到**渲染后**
的文字溢出/重叠；评委看帧本该抓却漏了（"版式设计和文字重叠"两处未及时发现返工）。
hyperframes check 本就能测（text_box_overflow / *overlap / caption-zone），但它把溢出评为
info 级、且流水线 compose.lint 门用的是 lint.py 不是 check——两头脱节。本门补齐：
- 用 headless 真渲染多点抽样（--at-transitions 抓转场瞬时重叠）；
- 文字溢出 / 元素重叠 / 字幕带压内容 = **error（禁出厂）**，不管 hyperframes 自评什么级；
- 对比度不达标 = warning（报告不拦，避免风格性大字误杀）。

用法: python3 tools/layout_check.py projects/<片名> [--json]
退出码 1 = 有 error（禁渲染/出厂）。
"""
from __future__ import annotations
import json, subprocess, sys
import os
from pathlib import Path

# 与 render_http.render_local 共用同一 env 覆写：版式门审的像素应与实际渲染引擎同版
# （远程渲染机仍钉 0.7.3——已知版本差，渲染机 VPN 恢复后统一；本地渲染期两者一致）
HF_VERSION = os.environ.get("KULESHOV_LOCAL_RENDER_HF_VERSION", "0.7.68")
# 渲染态版式硬伤（不论 hyperframes 自评级别，一律升级为 error）
BLOCK_CODES = ("text_box_overflow", "text_overlap", "element_overlap", "overlap",
               "caption_zone_breach", "caption_overlap", "offscreen", "clipped")


def run_check(compose_dir: Path, *, timeout_s: int = 240) -> dict:
    """跑 hyperframes check --json；返回解析后的报告（失败抛异常）。"""
    r = subprocess.run(
        ["npx", "--yes", f"hyperframes@{HF_VERSION}", "check", str(compose_dir),
         "--json", "--at-transitions"],
        capture_output=True, encoding="utf-8", errors="replace", timeout=timeout_s)
    # --json 把报告写 stdout；退出码非 0 只表示有 warning/error，不代表工具崩
    txt = r.stdout.strip()
    start = txt.find("{")
    if start < 0:
        raise RuntimeError(f"hyperframes check 无 JSON 输出：{(r.stderr or txt)[-300:]}")
    return json.loads(txt[start:])


def collect(report: dict) -> tuple[list[dict], list[dict]]:
    """返回 (errors, warns)。溢出/重叠升级 error；对比度降 warning。

    fail-closed 两层（评审补洞：词表认不出的硬伤不能放行）：
    ① 词表命中 BLOCK_CODES → error（不论 hyperframes 自评级别）；
    ② 词表没命中但 hyperframes 自评 severity=error（且非对比度）→ 照样 error——
      canvas_overflow / escaped_container / sweep_static 等 gating 码不在词表里，
      纯词表匹配会把 check 自己都判失败的合成放成绿。
    """
    errors, warns = [], []
    for sect in ("layout", "motion", "contrast"):
        for f in (report.get(sect) or {}).get("findings", []) or []:
            code = (f.get("code") or "").lower()
            severity = (f.get("severity") or "").lower()
            entry = {"code": f.get("code"), "t": f.get("time"),
                     "selector": f.get("selector"), "text": (f.get("text") or "")[:40],
                     "message": f.get("message"), "fixHint": f.get("fixHint")}
            if any(b in code for b in BLOCK_CODES) or \
                    (severity == "error" and "contrast" not in code):
                errors.append(entry)
            elif "contrast" in code:
                warns.append(entry)
            # 其它 info（pointer_events / track_too_dense）忽略
    return errors, warns


def check(compose_dir: str | Path) -> dict:
    """供 toolface 调用：{ok, errors, warns}。工具本身失败按 error 计（宁拦不漏）。"""
    compose_dir = Path(compose_dir)
    try:
        report = run_check(compose_dir)
    except Exception as e:
        return {"ok": False, "errors": [{"code": "LAYOUT_CHECK_FAILED",
                "message": f"版式门未能运行：{type(e).__name__}: {str(e)[:200]}"}], "warns": []}
    errors, warns = collect(report)
    # 报告级兜底：hyperframes 自评 ok=false 而上面一条 error 都没收集到（lint/runtime 段
    # 的失败、或没见过的 finding 形状）——宁拦不漏，按 error 计，不静默放行
    if report.get("ok") is False and not errors:
        errors.append({"code": "HF_CHECK_NOT_OK",
                       "message": "hyperframes check 自评 ok=false 且未命中已知升级码——"
                                  "见 evidence/layout-check.json 原始报告（lint/runtime 段）"})
        return {"ok": False, "errors": errors, "warns": warns, "report": report}
    return {"ok": not errors, "errors": errors, "warns": warns}


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    as_json = "--json" in sys.argv
    proj = Path(args[0].rstrip("/")) if args else Path(".")
    res = check(proj / "compose")
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"=== layout-check: {proj}/compose ===")
        for w in res["warns"]:
            print(f"  ⚠️  WARN  {w['code']} t={w.get('t')} {w.get('text','')} — {w.get('message','')}")
        for e in res["errors"]:
            print(f"  ❌  ERROR {e['code']} t={e.get('t')} “{e.get('text','')}” — "
                  f"{e.get('message','')}"
                  + (f"\n         fix: {e['fixHint']}" if e.get("fixHint") else ""))
        if res["ok"] and not res["warns"]:
            print("  ✅ 版式全过")
        elif res["ok"]:
            print(f"  ✅ 无版式 error（{len(res['warns'])} 条对比度 warning 待确认）")
    sys.exit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
