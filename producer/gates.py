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
