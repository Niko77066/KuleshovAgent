"""Film IR API 接入（Producer 门禁的执行内核）。

母仓 kuleshov-film-ir 是唯一实现（read/patch/validate/execute 四动词 +
G1 十二门 + style.contract 三门 + migrate 收编器），本仓依赖引入不复制——
品味合同与门禁逻辑在母仓随片库进化，Producer 只做调度与状态转换。

集成边界 = CLI JSON stdout（与 grain 集成同一契约，M1 拍板）：
走母仓 venv 的 kuleshov-ir 可执行文件，退出码 0 成功 / 1 门禁不过（stdout 仍是
JSON 报告）/ 2 用法寻址错 / 3 引擎执行失败。不做 Python import 级耦合——
依赖环境互不污染，推理执行器换语言也不影响此边界。

已验证资产（2026-07-21，61 项测试 + 六片回归）：
- validate 激活合同门（styles/<pack>/contract.json 双点校验：storyboard 声明预检 /
  review 按 evidence/render-metrics.json 实测终检）
- execute 的 Rule Zero 前置授权：IR 查无条目即拒（先写 IR 再花钱）
- patch 乐观锁 + ledger 自动 append + 守卫钩拦直写
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

_CLI_CANDIDATES = (
    Path.home() / "kuleshov" / "film-ir" / ".venv" / "bin" / "kuleshov-ir",
)


def _cli() -> str:
    for c in _CLI_CANDIDATES:
        if c.is_file():
            return str(c)
    from shutil import which
    found = which("kuleshov-ir")
    if not found:
        raise RuntimeError("找不到 kuleshov-ir CLI——门禁内核缺席不许静默运行"
                           "（母仓 film-ir/.venv 未建？）")
    return found


def _run(args: list[str], *, ok_codes=(0,), stdin: str | None = None) -> dict:
    r = subprocess.run([_cli(), *args], capture_output=True, text=True, input=stdin)
    if r.returncode not in ok_codes:
        raise RuntimeError(f"kuleshov-ir {args[0]} 失败 rc={r.returncode}: "
                           f"{(r.stderr or r.stdout)[:500]}")
    return json.loads(r.stdout)


def validate(project: str, stage: str | None = None) -> dict:
    """Producer 状态转换前的唯一校验入口。rc=1（门禁不过）也返回报告——由调用方裁决。"""
    args = ["validate", str(project)]
    if stage:
        args += ["--stage", stage]
    return _run(args, ok_codes=(0, 1))


def patch(project: str, ops: list[dict], revision: str | None = None) -> dict:
    """一切 IR 写入走这里——Director/子导演无直写权。"""
    args = ["patch", str(project), "--stdin"]
    if revision:
        args += ["--revision", revision]
    return _run(args, stdin=json.dumps(ops, ensure_ascii=False))


def execute(project: str, targets: list[str], *, dry_run: bool = False) -> dict:
    """Rule Zero 前置授权的生成执行入口。"""
    args = ["execute", str(project), *targets] + (["--dry-run"] if dry_run else [])
    return _run(args)


def read(project: str, selector: str):
    return _run(["read", str(project), selector])


# ---------------------------------------------------------------- 直写防护与门禁汇总

def lock_film(project: str | Path) -> None:
    """film.json 常态 0444——Director 沙箱内直写直接 EACCES（结构性执法，不靠提示词）。"""
    f = Path(project) / "film.json"
    if f.is_file():
        f.chmod(0o444)


def guarded_patch(project: str | Path, ops: list[dict], revision: str | None = None) -> dict:
    """Producer 唯一写入口：解锁 → kuleshov-ir patch（乐观锁+不变量）→ 回锁。"""
    f = Path(project) / "film.json"
    if f.is_file():
        f.chmod(0o644)
    try:
        return patch(str(project), ops, revision)
    finally:
        lock_film(project)


# validate 的 gates_ran 用函数名，violations 用点分 gate id——两套词表的显式映射
_GATE_FN_TO_ID = {
    "refs_integrity": "refs",
    "timeline_coverage": "timeline.coverage",
    "commitment_duration": "timeline.commitment",
    "groups_arithmetic": "groups.arithmetic",
    "slides_risk": "slides.risk",
    "edit_transitions": "edit.transitions",
    "baked_evidence": "baked.evidence",
    "budget_guard": "budget",
    "visual_change": "visual.change",
    "framing_repeat": "framing.repeat",
    "motion_word": "intent.motion",
    "gen_traceability": "gen.trace",
    "style_contract_plan": "style.contract.plan",
    "style_contract_render": "style.contract.render",
    "style_contract_amend": "style.contract.amend",
}


def green_film_ir_gates(project: str | Path, stage: str | None = None) -> tuple[set[str], list[dict]]:
    """跑 validate，返回（无 error 的 gate id 集合, error 级违规列表）。

    warn 不挡门（与母仓口径一致）；报告本身由调用方存证据。
    """
    report = validate(str(project), stage)
    bad = [v for v in report.get("violations", []) if v.get("severity") == "error"]
    bad_gates = {v.get("gate") for v in bad}
    green = {_GATE_FN_TO_ID.get(g, g) for g in report.get("gates_ran", [])}
    return green - bad_gates, bad
