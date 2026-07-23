"""CodexExecRuntime：GPT-5.6-sol 走 codex exec --json 子进程（fallback + 过渡期主力）。

不迁 Codex SDK（§4.1）：官方 SDK 是 CLI 子进程 + JSONL 的薄封装，网关约束
（multi_agent 必关、wire_api 只认 responses、strict schema 不可用、并发闸紧）
全部在 CLI 层实测踩平——换封装等于重踩一遍。

工具回路的形态差异：codex 有自己的沙箱 shell（文件类工作它自己干），护栏面工具
经 JSON 协议仿真——模型最终回复若是 {"tool_calls":[{name, arguments}...]}，
harness 经 dispatch 执行后 resume 回喂；否则即为最终答案。这保证两个 runtime
对 agent/loop.py 呈现同一契约。

低层事件泵承继 director/codex_runner.py 的实测代码（stall 双闸、env allowlist、
key 池轮换、resume 参数面窄的坑）。
"""

from __future__ import annotations

import json
import os
import selectors
import subprocess
import time
import uuid
from pathlib import Path

from . import context_economy as ce
from .agent_runtime import (
    DispatchFn, EventLog, SessionHandle, TaskCard, ToolCall, ToolSpec,
    TurnBudget, TurnFailed, TurnResult,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CODEX_HOME = REPO_ROOT / "runtime" / "codex-home"

_key_counter = 0

TOOL_PROTOCOL = """
## 工具协议（护栏面）

除了沙箱 shell（写文件用它），一切副作用（写 IR / 花钱 / 生成媒体 / 状态推进）
必须经 Producer 工具。调用方式：最终回复只输出一个 JSON 对象：
{"tool_calls": [{"name": "<工具名>", "arguments": {…}}, …]}
（同质批量放同一数组，harness 有界并发执行。）结果会在下一轮回喂，含 violations。
不调工具时，最终回复输出任务卡要求的最终 JSON。可用工具与参数 schema：
"""


class CodexExecRuntime:
    name = "codex_exec"

    def __init__(self, *, reasoning: str = "high", network: bool = False):
        self.reasoning = reasoning
        self.network = network
        self._last: TurnResult | None = None

    # ------------------------------------------------------------ 接口

    def start(self, task: TaskCard, *, tools: list[ToolSpec], dispatch: DispatchFn,
              session_dir: Path, budget: TurnBudget | None = None,
              cwd: Path | None = None) -> SessionHandle:
        session = SessionHandle(session_id=uuid.uuid4().hex[:12], runtime=self.name,
                                session_dir=session_dir)
        session_dir.mkdir(parents=True, exist_ok=True)
        log = EventLog(session_dir)
        log.emit("session.started", session_id=session.session_id,
                 runtime=self.name, model="gpt-5.6-sol")
        prompt = task.prompt
        if task.system:
            prompt = task.system + "\n\n---\n\n" + prompt
        tools_now = tools() if callable(tools) else tools
        if tools_now:
            prompt += TOOL_PROTOCOL + json.dumps(
                [{"name": t.name, "description": t.description, "parameters": t.parameters}
                 for t in tools_now], ensure_ascii=False, indent=1)
        self._last = self._tool_loop(session, prompt, task, tools, dispatch,
                                     budget or TurnBudget(), log,
                                     cwd=cwd or session_dir)
        return session

    def resume(self, session: SessionHandle, feedback: str, *,
               tools: list[ToolSpec], dispatch: DispatchFn,
               budget: TurnBudget | None = None,
               task: TaskCard | None = None) -> TurnResult:
        if session.ended:
            raise TurnFailed("session 已结束，不可 resume", kind="process_exit")
        log = EventLog(session.session_dir)
        self._last = self._tool_loop(session, feedback, task or TaskCard("resume", feedback),
                                     tools, dispatch, budget or TurnBudget(), log,
                                     cwd=session.session_dir)
        return self._last

    def cancel(self, session: SessionHandle, *, reason: str) -> None:
        if not session.ended:
            session.ended = True
            EventLog(session.session_dir).emit(
                "session.ended", reason=f"cancelled: {reason}",
                note="副作用清单从项目账本 events.ndjsonl 反查")

    def last_turn(self, session: SessionHandle) -> TurnResult:
        return self._last

    # ------------------------------------------------------------ 工具回路（JSON 协议仿真）

    def _tool_loop(self, session: SessionHandle, prompt: str, task: TaskCard,
                   tools, dispatch: DispatchFn, budget: TurnBudget,
                   log: EventLog, *, cwd: Path) -> TurnResult:
        """tools 可为 list 或零参可调用（每轮求值）；集合变化时把新工具面写进下一条提示
        ——工具面随阶段推进必须带内广播（K3 冒烟教训，两 runtime 同规）。"""
        t0 = time.time()
        usage: dict = {}
        cur_prompt = prompt
        prev_names: set[str] | None = None
        for round_ in range(budget.max_tool_rounds):
            tools_now = tools() if callable(tools) else tools
            names = {t.name for t in tools_now}
            if prev_names is not None and names != prev_names:
                cur_prompt = ("（系统通知）工具面已随阶段更新，当前可用工具与 schema：\n" +
                              json.dumps([{"name": t.name, "description": t.description,
                                           "parameters": t.parameters} for t in tools_now],
                                         ensure_ascii=False, indent=1) +
                              "\n\n" + cur_prompt)
            prev_names = names
            remaining = budget.turn_timeout_s - (time.time() - t0)
            if remaining <= 0:
                log.emit("turn.failed", kind="timeout", detail=f"{budget.turn_timeout_s}s")
                raise TurnFailed(f"turn 超时 {budget.turn_timeout_s}s", kind="timeout")
            text, usage = self._codex_turn(session, cur_prompt, log, cwd=cwd,
                                           turn_timeout_s=int(remaining),
                                           stall_timeout_s=budget.stall_timeout_s)
            calls = _extract_tool_calls(text)
            if calls is None:
                log.emit("message.completed", text=text[:2000])
                log.emit("turn.completed", usage=usage, finish_reason="stop")
                return TurnResult(final_text=text, usage=usage, finish_reason="stop",
                                  tool_rounds=round_,
                                  wallclock_s=round(time.time() - t0, 1))
            tool_calls = [ToolCall(tool_call_id=f"call_{uuid.uuid4().hex[:8]}",
                                   name=c.get("name", ""),
                                   arguments=c.get("arguments") or {}) for c in calls]
            for c in tool_calls:
                log.emit("tool.requested", tool_call_id=c.tool_call_id, name=c.name,
                         args_digest=json.dumps(c.arguments, ensure_ascii=False)[:200])
            results = dispatch(tool_calls)
            # 上下文经济两层防线接进 codex 腿（pretraining-explainer 实跑教训：
            # 工具结果全量回喂 + resume 链单调累积 → input_tokens 涨到 1.8M、单请求
            # 300s 无响应。此前四层防线只挂在 Kimi runtime——两 runtime 同规）。
            tool_msgs = []
            for r in results:
                log.emit("tool.completed", tool_call_id=r.tool_call_id, ok=r.ok,
                         violations=r.violations or None, evidence=r.evidence or None)
                entry = json.dumps({"tool_call_id": r.tool_call_id, "ok": r.ok, **r.content,
                                    **({"violations": r.violations} if r.violations else {})},
                                   ensure_ascii=False)
                slimmed = ce.slim_tool_content(session.session_dir, r.tool_call_id, entry,
                                               project_dir=session.session_dir.parent)
                if len(slimmed) < len(entry):
                    log.emit("context.tool_result_slimmed", tool_call_id=r.tool_call_id,
                             chars_before=len(entry), chars_after=len(slimmed))
                tool_msgs.append({"tool_call_id": r.tool_call_id, "content": slimmed})
            tool_msgs = ce.cap_round_results(session.session_dir, tool_msgs,
                                             project_dir=session.session_dir.parent)
            cur_prompt = ("工具执行结果（violations 是 validator 原样输出，修订重来，"
                          "不写辩护文）：\n" +
                          "[" + ",".join(m["content"] for m in tool_msgs) + "]" +
                          "\n继续任务。需要再调工具就输出 tool_calls JSON，"
                          "否则输出任务卡要求的最终 JSON。")
        # 触顶 ≠ 空转（同 KimiChatRuntime）：返回 exhausted 让调用方 resume 续跑
        log.emit("turn.completed", usage=usage,
                 finish_reason="tool_rounds_exhausted",
                 detail=f"max_tool_rounds={budget.max_tool_rounds} 触顶")
        return TurnResult(final_text="", usage=usage,
                          finish_reason="tool_rounds_exhausted",
                          tool_rounds=budget.max_tool_rounds,
                          wallclock_s=round(time.time() - t0, 1))

    # ------------------------------------------------------------ codex 子进程泵

    def _codex_turn(self, session: SessionHandle, prompt: str, log: EventLog, *,
                    cwd: Path, turn_timeout_s: int, stall_timeout_s: int) -> tuple[str, dict]:
        # exec resume 的参数面比 exec 窄（无 -C/--sandbox/--color）——沙箱经 -c 传
        if session.thread_id:
            cmd = ["codex", "exec", "resume", session.thread_id, "--json",
                   "--skip-git-repo-check", "-c", 'sandbox_mode="workspace-write"']
        else:
            cmd = ["codex", "exec", "--json", "--skip-git-repo-check",
                   "--sandbox", "workspace-write", "-C", str(cwd), "--color", "never"]
        if self.network:
            cmd += ["-c", "sandbox_workspace_write.network_access=true"]
        cmd += [prompt]

        t0 = time.time()
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, errors="replace",
                                env=_env_allowlist(), cwd=str(cwd))
        sel = selectors.DefaultSelector()
        sel.register(proc.stdout, selectors.EVENT_READ)
        final_text, usage = "", {}
        last_event_at = time.time()
        raw_log = open(session.session_dir / "codex-events.ndjsonl", "a", encoding="utf-8")
        try:
            while True:
                if time.time() - t0 > turn_timeout_s:
                    proc.kill()
                    raise TurnFailed(f"codex turn 超时 {turn_timeout_s}s", kind="timeout")
                if time.time() - last_event_at > stall_timeout_s:
                    proc.kill()
                    raise TurnFailed(f"stall：{stall_timeout_s}s 无新事件", kind="stall")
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
                raw_log.write(line + "\n")
                raw_log.flush()
                et = ev.get("type")
                if et == "thread.started":
                    session.thread_id = ev.get("thread_id")
                elif et == "item.completed":
                    item = ev.get("item", {})
                    if item.get("type") == "agent_message":
                        final_text = item.get("text", final_text)
                elif et == "turn.completed":
                    usage = ev.get("usage", {})
                elif et == "turn.failed":
                    raise TurnFailed(f"turn.failed: {json.dumps(ev)[:300]}",
                                     kind="process_exit")
            rc = proc.wait(timeout=10)
            if rc != 0 and not final_text:
                raise TurnFailed(f"codex 退出 rc={rc}: {proc.stderr.read()[:400]}",
                                 kind="process_exit")
        finally:
            raw_log.close()
            sel.close()
            if proc.poll() is None:
                proc.kill()
        if not final_text.strip():
            raise TurnFailed("codex 空输出（空输出不是成功）", kind="empty_output")
        return final_text, usage


def _extract_tool_calls(text: str) -> list[dict] | None:
    """最终回复是 {"tool_calls": [...]} 即判为工具调用请求，否则 None（=最终答案）。"""
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`\n")
        if t.startswith("json"):
            t = t[4:]
    try:
        obj = json.loads(t)
    except json.JSONDecodeError:
        return None
    if isinstance(obj, dict) and isinstance(obj.get("tool_calls"), list) and obj["tool_calls"]:
        return obj["tool_calls"]
    return None


def _env_allowlist() -> dict[str, str]:
    """env allowlist + key 池轮换（中转站并发闸/坏窗口）——子进程不继承整个进程环境。"""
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
