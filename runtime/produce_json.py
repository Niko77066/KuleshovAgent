"""produce --json 作业皮（grain 对接契约 v1，docs/grain-integration-contract.md）。

皮只是"外面套一层"：EPLoop / 护栏 Hook / toolface 的语义一行不动。
- stdout 在 fd 层并入 stderr（codex/ffmpeg 子进程也污染不了真实 stdout）；
  真实 stdout 只在退出前写一份 envelope 副本——权威落点是 session/result.json（原子写）；
- 作业级 flock 互斥：同一 project 并发重入立即 PROJECT_BUSY 退出（防双 EPLoop 打架）；
- SIGTERM/SIGINT = 优雅取消：主线程抛 JobCancelled，当前批次（在途 + 已排队）镜头
  在 worker 线程内跑完并逐镜落账后收束 CANCELLED（settle 在 worker 内，活体验证
  零重付成立；取消延迟 ≈ 剩余整批生成时长）——强杀（SIGKILL）才会留网关孤儿+重付，
  契约 §6#5 已标注；
- NeedsUser 停点结构化为 needs_input{code,hint,resume}，退出码 2，永不阻塞 tty；
- 错误收敛为可枚举 code（契约 §4），traceback 只落盘留证，不当接口。
"""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import signal
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

ENVELOPE_V = "produce/v1"
EXIT_CODES = {"deliver": 0, "needs_input": 2, "failed": 3}
BRIEF_SCHEMA = REPO_ROOT / "schemas" / "brief.schema.json"


class JobCancelled(BaseException):
    """SIGTERM/SIGINT 优雅取消（BaseException：不被通用 except Exception 吞掉）。"""


def run_json(args) -> int:
    """produce --json 入口。返回进程退出码（0 deliver / 2 needs_input / 3 failed）。"""
    real_stdout = os.dup(1)
    os.dup2(2, 1)          # fd 层改道：此后一切 stdout（含子进程继承的）都进 stderr
    t0 = time.time()
    resume_cmd = ["runtime/.venv/bin/python", "runtime/run_e2e.py", "produce",
                  str(args.brief), "--json"] \
        + (["--dry-run"] if args.dry_run else []) \
        + (["--accept-style"] if args.accept_style else []) \
        + (["--runtime", args.runtime] if args.runtime != "gpt56sol" else [])

    cfg, project, lock_fd = None, None, None
    envelope: dict = {"envelope": ENVELOPE_V, "status": "failed", "film": None,
                      "project": None, "dry_run": bool(args.dry_run), "resumed": False,
                      "gates": {"green": []},
                      "ledger": {"cost_usd": 0.0, "runtime": args.runtime,
                                 "wallclock_s": 0.0}}
    try:
        v = _preflight()
        if v:
            envelope["error"] = {"code": "ENV_MISSING", "message": "; ".join(v),
                                 "hint": "先跑 runtime/bootstrap.sh（幂等，含活体预检）"}
            return _finish(envelope, None, real_stdout, t0)

        cfg = _load_brief(Path(args.brief))
        if isinstance(cfg, dict) and cfg.get("_invalid"):
            envelope["error"] = {"code": "BRIEF_INVALID", "message": cfg["_invalid"],
                                 "hint": "按 schemas/brief.schema.json 修 brief 后重跑"}
            return _finish(envelope, None, real_stdout, t0)
        envelope["film"] = cfg["film"]
        project = REPO_ROOT / "projects" / cfg["film"]
        envelope["project"] = str(project.relative_to(REPO_ROOT))
        # "resumed" = 起跑时项目已有 film.json（陈旧空目录不算；曾开工但 film.json
        # 未落盘的极早期中断会误报 false——语义是"续跑既有 IR"，可接受）
        envelope["resumed"] = (project / "film.json").exists()

        lock_fd = _acquire_job_lock(project)
        if lock_fd is None:
            envelope["error"] = {"code": "PROJECT_BUSY",
                                 "message": f"项目 {cfg['film']} 已有作业持锁（job.lock）",
                                 "hint": "等既有作业退出后 resume；不要并发重入"}
            # 不持锁不碰 session/（result.json 归持锁作业所有）——envelope 只走 stdout 副本
            return _finish(envelope, None, real_stdout, t0)
        _write_job_meta(project, args)

        if not cfg.get("style_pack"):
            done = _style_or_stop(cfg, Path(args.brief), args.accept_style,
                                  envelope, resume_cmd)
            if done:
                return _finish(envelope, project, real_stdout, t0)

        signal.signal(signal.SIGTERM, _raise_cancel)
        signal.signal(signal.SIGINT, _raise_cancel)

        from agent.loop import EPLoop
        loop = EPLoop(cfg, dry_run=args.dry_run, runtime_name=args.runtime)
        result = loop.run()
        envelope["ledger"]["runtime"] = loop.runtime_name    # fallback 切换后的实况
        _map_result(result, envelope, resume_cmd)
    except JobCancelled as e:
        envelope["error"] = {"code": "CANCELLED",
                             "message": f"收到 {e}，在途生成已落账后收束",
                             "hint": "resume 重跑同一命令即可续跑（幂等键零重付）"}
    except Exception as e:                                   # noqa: BLE001 —— 收敛为可枚举 code
        envelope.update(_classify_exception(e, project, resume_cmd))
    return _finish(envelope, project, real_stdout, t0)


# ---------------------------------------------------------------- 预检与 brief

def _preflight() -> list[str]:
    """廉价在场性快检（活体预检归 bootstrap.sh，grain 拉起前负责跑）。"""
    v = []
    if not (REPO_ROOT / ".env").is_file():
        v.append(".env 缺席（按 .env.example 配置）")
    venv_py = REPO_ROOT / "runtime" / ".venv" / "bin" / "python"
    if not venv_py.is_file():
        v.append("runtime/.venv 缺席（契约 §5 地基）")
    elif Path(sys.executable).resolve() != venv_py.resolve():
        # 不硬拒：KULESHOV_PYTHON 等自定义解释器是合法用法，但 grain 契约口径是 venv
        print(f"⚠ 当前解释器 {sys.executable} ≠ runtime/.venv（契约建议用 venv 拉起）",
              file=sys.stderr)
    for tool in ("codex", "ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            v.append(f"{tool} 缺席")
    if not (REPO_ROOT / "runtime" / "codex-home" / "config.toml").is_file():
        v.append("runtime/codex-home/config.toml 缺席（应随仓提交）")
    return v


def _load_brief(path: Path) -> dict:
    """权威校验 = schemas/brief.schema.json（不自造字段子集——评审中1）。"""
    if not path.is_file():
        return {"_invalid": f"brief 文件不存在: {path}"}
    try:
        cfg = json.loads(path.read_text())
    except ValueError as e:
        return {"_invalid": f"brief 非法 JSON: {e}"}
    import jsonschema
    schema = json.loads(BRIEF_SCHEMA.read_text())
    errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(cfg),
                    key=lambda e: list(e.absolute_path))
    if errors:
        detail = "; ".join(f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: "
                           f"{e.message}" for e in errors[:6])
        return {"_invalid": f"brief 不合 schema（{len(errors)} 处）: {detail}"}
    return cfg


def _style_or_stop(cfg: dict, brief_path: Path, accept: bool,
                   envelope: dict, resume_cmd: list[str]) -> bool:
    """风格包路由（--json 下绝不碰 tty）。返回 True = 停点收束（envelope 已填）。"""
    from producer.orchestrator import route_style_pack
    rec = route_style_pack(cfg["topic"], cfg["audience"], cfg["format"])
    if rec["recommended"] == "none":
        rec["recommended"] = "whiteboard-generalist"     # spec §9 低置信兜底
    if accept:
        cfg["style_pack"] = rec["recommended"]
        brief_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
        print(f"（--accept-style）路由选定 {cfg['style_pack']}，回写 brief 留痕",
              file=sys.stderr)
        return False
    envelope["status"] = "needs_input"
    envelope["needs_input"] = {
        "code": "STYLE_UNSET",
        "hint": f"brief 未定风格包。路由推荐 {rec['recommended']}（{rec['reason'][:200]}），"
                f"可用包 {rec['available']}",
        "resume": {"how": "brief 里写死 style_pack，或加 --accept-style 接受推荐后重跑",
                   "cmd": resume_cmd}}
    return True


# ---------------------------------------------------------------- 作业锁与元数据

def _acquire_job_lock(project: Path):
    """flock 排他非阻塞。抢不到返回 None。fd 持有到进程退出（不显式释放）。"""
    project.mkdir(parents=True, exist_ok=True)
    fd = os.open(project / "job.lock", os.O_CREAT | os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def _write_job_meta(project: Path, args) -> None:
    sd = project / "session"
    sd.mkdir(exist_ok=True)
    (sd / "job.json").write_text(json.dumps({
        "pid": os.getpid(),
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "brief": str(args.brief), "dry_run": bool(args.dry_run),
        "runtime": args.runtime}, ensure_ascii=False, indent=1))


def _raise_cancel(signum, frame):
    raise JobCancelled(signal.Signals(signum).name)


# ---------------------------------------------------------------- 结果映射与错误分类

def _map_result(result: dict, envelope: dict, resume_cmd: list[str]) -> None:
    """EPLoop.run() 的 result dict → envelope 三态。"""
    envelope["gates"]["green"] = result.get("green_gates") or []
    if result.get("status") == "deliver":
        envelope["status"] = "deliver"
        envelope["final"] = result.get("final", "out/final.mp4")
    elif result.get("contract_violation_hold"):
        envelope["status"] = "needs_input"
        envelope["needs_input"] = {
            "code": "CONTRACT_VIOLATION",
            "hint": "review 门绿但合同违约标记在场，禁 deliver（spec §5.4 候审）——"
                    "人工裁决（带宽 revision / 返工）后 resume",
            "resume": {"how": "裁决落账本后重跑同一命令", "cmd": resume_cmd}}
    elif result.get("deliver_blocked"):
        envelope["status"] = "failed"
        envelope["gates"]["blocking"] = result["deliver_blocked"]
        envelope["error"] = {"code": "DELIVER_BLOCKED",
                             "message": f"review 门绿但 deliver 门缺项: {result['deliver_blocked']}",
                             "hint": "内部不一致，上报人工，勿盲 resume"}
    else:
        envelope["status"] = "failed"
        envelope["error"] = {"code": "INTERNAL",
                             "message": f"EPLoop 收束于未映射状态: "
                                        f"{json.dumps(result, ensure_ascii=False)[:400]}"}


def _classify_exception(e: Exception, project: Path | None,
                        resume_cmd: list[str]) -> dict:
    """异常 → 封闭 code 表（契约 §4）。新 code 必须先记入契约文档再加这里。

    分类全部类型化（异常类 / NeedsUser.code / GatewayError.status），零文本嗅探——
    本仓边界与 grain 同规：禁 parse message（评审中2）。GATEWAY_524 / RENDER_FAILED /
    BUDGET_EXCEEDED 在契约表为预留 code：这三类当前在 EP 回路内按 violations 消化，
    不以异常形态上浮到作业级；若未来上浮，在抛出点带类型化 code 后再接分支。"""
    from producer.toolface import NeedsUser
    msg = str(e)
    if isinstance(e, NeedsUser) or type(e).__name__ == "NeedsUser":
        code = getattr(e, "code", None)
        # EPLoop 把 runtime 双腿俱失/空转也包成 NeedsUser——那些是 failed 不是问人
        if code and code.startswith("RUNTIME_"):
            return {"status": "failed", "error": {
                "code": code, "message": msg[:600],
                "hint": "timeout/stall 退避后 resume；auth 先修 key"}}
        if code == "EP_NO_CONVERGENCE":
            return {"status": "failed", "error": {
                "code": code, "message": msg[:600],
                "hint": "上报人工；resume 通常无益"}}
        if code == "ELICITATION":
            questions = getattr(e, "payload", None) or []
            return {"status": "needs_input", "needs_input": {
                "code": "ELICITATION", "hint": f"EP 有 {len(questions)} 个结构化问题待答",
                "questions": questions,
                "resume": {"how": "答案按问题 id 写 <project>/session/answers.json，"
                                  "重跑同一命令（EP 重问时命中答案继续）",
                           "cmd": resume_cmd}}}
        return {"status": "needs_input", "needs_input": {
            "code": "NEEDS_USER", "hint": msg[:600],
            "resume": {"how": "人读 hint 裁决后按指引 resume", "cmd": resume_cmd}}}

    from agent.runtime.agent_runtime import TurnFailed
    if isinstance(e, TurnFailed):
        return {"status": "failed", "error": {
            "code": f"RUNTIME_{e.kind.upper()}", "message": msg[:600]}}
    from producer.util import GatewayError
    if isinstance(e, GatewayError):
        status = getattr(e, "status", None)
        return {"status": "failed", "error": {
            "code": "GATEWAY_524" if status == 524 else "PROVIDER_FAILURE",
            "message": msg[:600],
            "hint": "看账本 tool_failure 事件定位通路后 resume"
                    + ("；retryable" if getattr(e, "retryable", False) else "")}}
    tb = traceback.format_exc()
    if project is not None:
        sd = project / "session"
        sd.mkdir(parents=True, exist_ok=True)
        (sd / "last-traceback.txt").write_text(tb)
    print(tb, file=sys.stderr)
    return {"status": "failed", "error": {
        "code": "INTERNAL", "message": msg[:600],
        "hint": "traceback 见 session/last-traceback.txt——上报人工"}}


# ---------------------------------------------------------------- 收束

def _finish(envelope: dict, project: Path | None, real_stdout: int, t0: float) -> int:
    envelope["ledger"]["wallclock_s"] = round(time.time() - t0, 1)
    if project is not None and (project / "events.ndjsonl").is_file():
        try:
            from producer.hooks.post import spent_usd
            from producer.ledger import Ledger
            led = Ledger(project)
            envelope["ledger"]["cost_usd"] = round(spent_usd(led), 4)
            if not envelope["gates"]["green"]:
                envelope["gates"]["green"] = sorted(led.green_gates())
        except Exception as e:                                # noqa: BLE001
            print(f"账本快照失败（envelope 照发）: {e}", file=sys.stderr)
    payload = json.dumps(envelope, ensure_ascii=False, indent=1)
    written = None
    if project is not None:            # None = 未持锁/项目未知，不碰别人的 session/
        sd = project / "session"
        sd.mkdir(parents=True, exist_ok=True)
        tmp = sd / "result.json.tmp"
        tmp.write_text(payload)                               # 原子写：不给半个 JSON
        os.replace(tmp, sd / "result.json")
        written = f"{envelope.get('project')}/session/result.json"
    # 便利副本进真实 stdout（fd 层已隔离，这里是本进程唯一能写它的通道）；
    # 权威仍是 result.json——契约 §0.3。result.json 未写时（BUSY/BRIEF_INVALID/
    # ENV_MISSING）stdout 副本就是唯一结果通道。
    os.write(real_stdout, payload.encode() + b"\n")
    print(f"\n[produce --json] status={envelope['status']} "
          f"result={written or 'stdout-only（未持锁/项目未知）'}", file=sys.stderr)
    return EXIT_CODES[envelope["status"]]
