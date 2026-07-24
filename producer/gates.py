"""Film IR API 接入（Producer 门禁的执行内核）。

film-ir 已 vendor 进本仓 ir/（spec v2 §12.1，独立仓拍板取代"依赖引入不复制"
旧口径）：read/patch/validate/execute 四动词 + G1 门套件 + style.contract 双点门 +
migrate 收编器，由本仓 venv 安装并跑其测试套件。

集成边界 = CLI JSON stdout（与 grain 集成同一契约，M1 拍板）：
走本仓 venv 的 kuleshov-ir 可执行文件，退出码 0 成功 / 1 门禁不过（stdout 仍是
JSON 报告）/ 2 用法寻址错 / 3 引擎执行失败。不做 Python import 级耦合——
依赖环境互不污染，推理执行器换语言也不影响此边界。

已验证资产（2026-07-21，61 项测试 + 六片回归）：
- validate 激活合同门（contracts/styles/<id>.contract.json 双点校验：storyboard
  声明预检 / review 按 evidence/render-metrics.json 实测终检）
- execute 的 Rule Zero 前置授权：IR 查无条目即拒（先写 IR 再花钱）
- patch 乐观锁 + ledger 自动 append + 守卫钩拦直写
"""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_CLI_CANDIDATES = (
    _REPO_ROOT / "runtime" / ".venv" / "bin" / "kuleshov-ir",
)


def _cli() -> str:
    for c in _CLI_CANDIDATES:
        if c.is_file():
            return str(c)
    from shutil import which
    found = which("kuleshov-ir")
    if not found:
        raise RuntimeError("找不到 kuleshov-ir CLI——门禁内核缺席不许静默运行"
                           "（runtime/bootstrap.sh 未跑？venv 未装 ir/？）")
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


# ---------------------------------------------------------------- 项目级 produce 互斥锁

class ProjectLocked(RuntimeError):
    """项目已被另一个存活进程持有 produce 锁（projects/<name>/.produce.lock）。"""

    def __init__(self, message: str, *, holder: dict | None = None):
        super().__init__(message)
        self.holder = holder or {}


_PRODUCE_LOCK_NAME = ".produce.lock"


def _produce_lock_path(project: str | Path) -> Path:
    return Path(project) / _PRODUCE_LOCK_NAME


def _read_lock_holder(path: Path) -> dict:
    """读锁文件里的诊断元数据（谁持有/何时起）。仅供报错信息——可能陈旧/损坏/写到一半，
    绝不作为执法依据（执法靠 flock，见 ProjectLock）。"""
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


class ProjectLock:
    """项目级 produce 互斥锁。真正的互斥由 fcntl.flock 保证——内核原子获取，持有进程
    无论怎么死（含 SIGKILL）内核都会自动释放它持有的 flock。锁文件里写的 PID+起始时间
    只是给人看的诊断元数据（拒绝时报"被谁占用"），不是执法依据。

    与 lock_film()（把 film.json chmod 0444 防同进程内绕过 guarded_patch 直写）是两回事——
    这把锁防的是跨进程并发（事故复盘：两个 Claude Code 会话几乎同时对同一项目跑 produce，
    一个的 dry-run 进程被另一个当"污染产物"清空重建目录连锅端；另一次续跑进程刚起几秒
    就静默退出）。

    为什么用 flock 不用"读 PID + os.kill 判活 + 覆写接管"：后者有两个洞——
    ① 判活到覆写之间是 TOCTOU 窗口，两个进程可能同时判定陈旧、同时接管；
    ② SIGKILL 不给任何清理机会，只能靠判活兜底，而判活本身又踩①。
    flock 把这两件事一次性交给内核：抢锁是单次系统调用（原子无 TOCTOU），持有者一死
    锁立即失效（陈旧锁"接管"退化成"直接就能抢到"，无需判活），锁文件是否赖在磁盘上都
    无所谓（flock 锁的是"打开的文件描述"，不是文件的存在性）。也正因执法落在同一个
    .produce.lock 文件上，裸 produce 与 produce --json 两条入口共用它即天然互斥——
    不再各锁各的文件互相看不见（跨入口并发的根因）。
    """

    def __init__(self, project: str | Path):
        self.path = _produce_lock_path(project)
        self._fd: int | None = None

    def acquire(self) -> "ProjectLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            holder = _read_lock_holder(self.path)   # 仅供报错，可能陈旧/空
            os.close(fd)
            raise ProjectLocked(
                f"项目 {self.path.parent.name} 正被 PID {holder.get('pid')} 占用"
                f"（启动于 {holder.get('started_at', '?')}）——"
                "先确认该进程是否还需要，或等它结束后再重试",
                holder=holder)
        # 抢到锁：截断重写自己的 PID+时间，作废上一个持有者（可能已被 SIGKILL）留下的
        # 陈旧内容。写失败不影响锁本身——执法是 flock，这段文本只是给人读的。
        try:
            os.ftruncate(fd, 0)
            os.write(fd, json.dumps({
                "pid": os.getpid(),
                "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }, ensure_ascii=False).encode())
            os.fsync(fd)
        except OSError:
            pass
        self._fd = fd
        return self

    def release(self) -> None:
        """关闭 fd 即释放 flock。故意不 unlink 锁文件：删文件会与"另一进程正 open 同名
        文件准备抢锁"竞态——删掉后对方的 open 会新建一个 inode，两边各 flock 一个 inode
        就都以为抢到了。文件留在 gitignore 的 projects/ 下无害，下一个获取者 open 同一
        inode 再 flock 即可。"""
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> "ProjectLock":
        return self.acquire()

    def __exit__(self, *exc) -> None:
        self.release()


def acquire_project_lock(project: str | Path) -> ProjectLock:
    """获取项目级 produce 锁并返回句柄；被存活进程占用时抛 ProjectLocked。调用方负责
    结束时 release()（或用 with）。裸 produce 与 produce --json 两条入口共用同一把锁
    （同一 .produce.lock 文件 + flock），因此互相排斥。"""
    return ProjectLock(project).acquire()


_PATCH_LOCK = __import__("threading").Lock()


def guarded_patch(project: str | Path, ops: list[dict], revision: str | None = None) -> dict:
    """Producer 唯一写入口：解锁 → kuleshov-ir patch（乐观锁+不变量）→ 回锁。

    进程内串行（threading.Lock）：批量并发的 worker 只并发 provider IO，
    IR 落账必须串行——否则解锁/回锁 chmod 与乐观锁互相踩（并发实测竞态）。
    """
    with _PATCH_LOCK:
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
