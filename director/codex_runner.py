"""Director 推理执行器边界：codex exec --json 的有界会话驱动。

调研结论的代码化（codex-sdk-agent-research-2026-07-21.md）：
- 事件流是生产接口：逐行消费 JSONL、落盘、以"最近事件时间"做 stall 检测；
- 硬预算：总时长超时 + stall 超时 + 每阶段一次有界调用；
- env allowlist：子进程只拿 PATH/HOME/CODEX_HOME/NEW_API_KEY，不继承整个进程环境；
- thread 与任务一一映射：三处全局屏障（剧本/音频时间线/分镜）经 resume 串同一会话，
  并行区各开新会话（窄任务卡）；
- 结构化输出（--output-schema）只是声明，验收永远由 Producer 独立跑门。

角色卡 director/ROLE.md 作为每会话首条提示的前缀注入——Codex 无 CLAUDE.md 等价物
时不依赖仓内文件发现（AGENTS.md 后续做发现层，MVP 先显式注入）。
"""

from __future__ import annotations

import json
import os
import selectors
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CODEX_HOME = REPO_ROOT / "runtime" / "codex-home"
ROLE_CARD = (Path(__file__).parent / "ROLE.md").read_text() + """

## 执行环境（重要）

你在 Codex 执行环境里工作，有 shell 可用（当前目录 = 本片项目目录）。
任务卡要求的文件产物（research.md / script.md / narration.json / compose/ …）
必须先用 shell 真实落盘——"对 Producer 只说结构化提案"指的是你的**最终回复**格式，
不是让你跳过干活：空手提案会被 Producer 实测直接拒绝（它只认文件，不认声明）。
顺序永远是：干活（写文件）→ 自查（读回来确认）→ 最后一条消息输出提案 JSON。
film.json 是只读的（权限 444），不要试图改它——一切 IR 修改走 patch_ir 提案。"""

DEFAULT_TURN_TIMEOUT_S = 1800     # 单阶段总时长
DEFAULT_STALL_TIMEOUT_S = 300     # 无新事件即判 stall


class DirectorError(RuntimeError):
    def __init__(self, message: str, *, kind: str):
        super().__init__(message)
        self.kind = kind              # timeout / stall / process_exit / bad_output


@dataclass
class TurnResult:
    thread_id: str | None
    final_text: str
    events: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    wallclock_s: float = 0.0

    def final_json(self) -> dict:
        text = self.final_text.strip()
        if text.startswith("```"):
            text = text.strip("`\n")
            if text.startswith("json"):
                text = text[4:]
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise DirectorError(f"Director 最终输出非 JSON: {e}: {text[:300]}",
                                kind="bad_output")


_key_counter = 0


def _env_allowlist() -> dict[str, str]:
    """env allowlist + key 池轮换：每次调用换下一把 gpt-5.6 渠道 key（中转站并发闸/坏窗口）。"""
    global _key_counter
    from producer.util import key_pool
    e = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
         "HOME": os.environ.get("HOME", str(Path.home())),
         "CODEX_HOME": str(CODEX_HOME)}
    pool = key_pool("NEW_API_KEY")
    if pool:
        e["NEW_API_KEY"] = pool[_key_counter % len(pool)]
        _key_counter += 1
    return e


def run_turn(prompt: str, *, cwd: Path, resume_thread: str | None = None,
             output_schema: dict | None = None, with_role_card: bool = False,
             network: bool = False, events_log: Path | None = None,
             turn_timeout_s: int = DEFAULT_TURN_TIMEOUT_S,
             stall_timeout_s: int = DEFAULT_STALL_TIMEOUT_S) -> TurnResult:
    """一次有界 Director 调用。resume_thread 串上下文，否则新会话。"""
    if with_role_card:
        prompt = ROLE_CARD + "\n\n---\n\n" + prompt

    # exec resume 的参数面比 exec 窄（无 -C/--sandbox/--color）——沙箱经 -c 传，
    # cwd 由被恢复会话自带（会话与项目一一绑定）
    if resume_thread:
        cmd = ["codex", "exec", "resume", resume_thread, "--json",
               "--skip-git-repo-check", "-c", 'sandbox_mode="workspace-write"']
    else:
        cmd = ["codex", "exec", "--json", "--skip-git-repo-check",
               "--sandbox", "workspace-write", "-C", str(cwd), "--color", "never"]
    if network:
        cmd += ["-c", "sandbox_workspace_write.network_access=true"]
    schema_file = None
    if output_schema is not None:
        schema_file = cwd / ".codex-output-schema.json"
        schema_file.write_text(json.dumps(output_schema, ensure_ascii=False))
        cmd += ["--output-schema", str(schema_file)]
    cmd += [prompt]

    t0 = time.time()
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True,
                            env=_env_allowlist(), cwd=str(cwd))
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ)

    events: list[dict] = []
    thread_id, final_text, usage = resume_thread, "", {}
    last_event_at = time.time()
    log_f = open(events_log, "a", encoding="utf-8") if events_log else None
    try:
        while True:
            if time.time() - t0 > turn_timeout_s:
                proc.kill()
                raise DirectorError(f"阶段超时 {turn_timeout_s}s", kind="timeout")
            if time.time() - last_event_at > stall_timeout_s:
                proc.kill()
                raise DirectorError(f"stall：{stall_timeout_s}s 无新事件", kind="stall")
            ready = sel.select(timeout=5)
            if not ready:
                if proc.poll() is not None:
                    break
                continue
            line = proc.stdout.readline()
            if not line:
                if proc.poll() is not None:
                    break
                continue
            last_event_at = time.time()
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            events.append(ev)
            if log_f:
                log_f.write(line + "\n")
                log_f.flush()
            et = ev.get("type")
            if et == "thread.started":
                thread_id = ev.get("thread_id")
            elif et == "item.completed":
                item = ev.get("item", {})
                if item.get("type") == "agent_message":
                    final_text = item.get("text", final_text)
            elif et == "turn.completed":
                usage = ev.get("usage", {})
            elif et == "turn.failed":
                raise DirectorError(f"turn.failed: {json.dumps(ev)[:300]}",
                                    kind="process_exit")
        rc = proc.wait(timeout=10)
        if rc != 0 and not final_text:
            raise DirectorError(f"codex 退出 rc={rc}: {proc.stderr.read()[:400]}",
                                kind="process_exit")
    finally:
        if log_f:
            log_f.close()
        sel.close()
        if schema_file is not None:
            schema_file.unlink(missing_ok=True)
        if proc.poll() is None:
            proc.kill()
    return TurnResult(thread_id=thread_id, final_text=final_text, events=events,
                      usage=usage, wallclock_s=round(time.time() - t0, 1))
