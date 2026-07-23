"""KimiChatRuntime：Kimi K3 的 OpenAI-compatible Chat Completions 原生 tool loop（生产默认）。

第一条实现纪律（§4.1）：多轮工具调用必须把上一条 assistant message **完整**回传——
含 reasoning_content 与 tool_calls 数组，tool result 带原 tool_call_id，任何截断
都会破坏后续推理。冒烟验收从 messages.jsonl 里核对回传完整性。

会话状态 = messages 数组本身，落 session_dir/messages.jsonl（逐条 append）；
resume = 读回全量 messages 续拼。网关调用走 curl 边界（producer.util.curl_json，
CF 拦 python UA 的坑固化在那里）。
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from producer.util import GatewayError, curl_json, env

from . import context_economy as ce
from .agent_runtime import (
    DispatchFn, EventLog, SessionHandle, TaskCard, ToolCall, ToolSpec,
    TurnBudget, TurnFailed, TurnResult,
)

MAX_TRANSIENT_RETRIES = 4      # 429/5xx/断流退避重试
MAX_EMPTY_RETRIES = 2          # 空输出/refusal 有界重试（空输出不是成功）
HARD_CONTEXT_HEADROOM = 8_000  # 估算逼近窗口且熔断器已开 → 停点，不硬撞 400


class KimiChatRuntime:
    name = "kimi_chat"

    def __init__(self, *, model: str | None = None, reasoning_effort: str | None = None,
                 api_key_env: str = "MOONSHOT_API_KEY",
                 base_url_env: str = "MOONSHOT_BASE_URL",
                 context_policy: ce.ContextPolicy | None = None):
        self.model = model or env("KIMI_MODEL", default="kimi-k3")
        self.reasoning_effort = reasoning_effort or "max"   # 生产默认 = 推理 MAX（用户拍板）
        self.api_key_env = api_key_env
        self.base_url_env = base_url_env
        self.policy = context_policy or ce.ContextPolicy(
            context_window=int(env("KIMI_CONTEXT_WINDOW", default="200000")))
        self._trackers: dict[str, ce.ContextTracker] = {}

    # ------------------------------------------------------------ 接口

    def start(self, task: TaskCard, *, tools: list[ToolSpec], dispatch: DispatchFn,
              session_dir: Path, budget: TurnBudget | None = None) -> SessionHandle:
        session = SessionHandle(session_id=uuid.uuid4().hex[:12], runtime=self.name,
                                session_dir=session_dir)
        session_dir.mkdir(parents=True, exist_ok=True)
        log = EventLog(session_dir)
        log.emit("session.started", session_id=session.session_id,
                 runtime=self.name, model=self.model)
        messages = []
        if task.system:
            messages.append({"role": "system", "content": task.system})
        messages.append({"role": "user", "content": task.prompt})
        self._persist(session, messages, fresh=True)
        self._last = self._turn(session, messages, task, tools, dispatch,
                                budget or TurnBudget(), log)
        return session

    def resume(self, session: SessionHandle, feedback: str, *,
               tools: list[ToolSpec], dispatch: DispatchFn,
               budget: TurnBudget | None = None,
               task: TaskCard | None = None) -> TurnResult:
        if session.ended:
            raise TurnFailed("session 已结束，不可 resume", kind="process_exit")
        messages = self._load(session)
        messages.append({"role": "user", "content": feedback})
        self._append(session, messages[-1])
        log = EventLog(session.session_dir)
        self._last = self._turn(session, messages, task or TaskCard("resume", feedback),
                                tools, dispatch, budget or TurnBudget(), log)
        return self._last

    def cancel(self, session: SessionHandle, *, reason: str) -> None:
        """幂等：无常驻进程可杀（HTTP 往返间无子进程），只落事件。"""
        if not session.ended:
            session.ended = True
            EventLog(session.session_dir).emit(
                "session.ended", reason=f"cancelled: {reason}",
                note="副作用清单从项目账本 events.ndjsonl 反查")

    def last_turn(self, session: SessionHandle) -> TurnResult:
        return self._last

    # ------------------------------------------------------------ 内核

    def _turn(self, session: SessionHandle, messages: list[dict], task: TaskCard,
              tools, dispatch: DispatchFn, budget: TurnBudget,
              log: EventLog) -> TurnResult:
        """tools 可以是 list[ToolSpec] 或零参可调用（每轮求值）——工具面随阶段推进
        在**轮内**刷新（K3 冒烟教训：turn 起点冻结工具集 + 模型上下文固化 = 卡死）。"""
        t0 = time.time()
        usage_total: dict = {}
        continued_once = False
        empty_retries = 0
        prev_names: set[str] | None = None
        for round_ in range(budget.max_tool_rounds):
            if time.time() - t0 > budget.turn_timeout_s:
                log.emit("turn.failed", kind="timeout", detail=f"{budget.turn_timeout_s}s")
                raise TurnFailed(f"turn 超时 {budget.turn_timeout_s}s", kind="timeout")
            tools_now = tools() if callable(tools) else tools
            names = {t.name for t in tools_now}
            if prev_names is not None and names != prev_names:
                # 工具面变了必须在带内显式广播——不赌模型重读 tools 字段（固化实测）
                notice = {"role": "user", "content":
                          "（系统通知）工具面已随阶段更新，当前可用工具以本条之后的 tools 字段为准："
                          + json.dumps(sorted(names), ensure_ascii=False)}
                messages.append(notice)
                self._append(session, notice)
            prev_names = names
            self._manage_context(session, messages, log)
            data = self._chat(messages, tools_now, stall_timeout_s=budget.stall_timeout_s,
                              session_dir=session.session_dir)
            self._tracker(session).set_anchor(data.get("usage") or {}, len(messages) + 1)
            choice = (data.get("choices") or [{}])[0]
            msg = choice.get("message") or {}
            finish = choice.get("finish_reason") or ""
            if data.get("usage"):
                usage_total = _merge_usage(usage_total, data["usage"])
            # 完整回传纪律：assistant message 原样入 messages（含 reasoning_content/tool_calls）
            messages.append(msg)
            self._append(session, msg)

            tool_calls = msg.get("tool_calls") or []
            content = (msg.get("content") or "").strip()
            if tool_calls:
                calls = [ToolCall(tool_call_id=tc["id"], name=tc["function"]["name"],
                                  arguments=_parse_args(tc["function"].get("arguments")))
                         for tc in tool_calls]
                for c in calls:
                    log.emit("tool.requested", tool_call_id=c.tool_call_id, name=c.name,
                             args_digest=json.dumps(c.arguments, ensure_ascii=False)[:200])
                try:
                    results = dispatch(calls)
                except BaseException:
                    # 停点/异常也要回填 tool 应答——否则 messages 不平衡，会话永不可续
                    for c in calls:
                        stub = {"role": "tool", "tool_call_id": c.tool_call_id,
                                "content": json.dumps(
                                    {"ok": False, "note": "执行中断：停点已转交用户"},
                                    ensure_ascii=False)}
                        messages.append(stub)
                        self._append(session, stub)
                    raise
                project_dir = session.session_dir.parent
                tool_msgs = []
                for r in results:
                    log.emit("tool.completed", tool_call_id=r.tool_call_id, ok=r.ok,
                             violations=r.violations or None, evidence=r.evidence or None)
                    raw = json.dumps(
                        {"ok": r.ok, **r.content,
                         **({"violations": r.violations} if r.violations else {})},
                        ensure_ascii=False)
                    # P0 单结果瘦身：超限落盘转引用（幂等，replay 字节一致保缓存前缀）
                    slim = ce.slim_tool_content(session.session_dir, r.tool_call_id, raw,
                                                project_dir=project_dir)
                    tool_msgs.append({"role": "tool", "tool_call_id": r.tool_call_id,
                                      "content": slim})
                # P0 聚合上限：单轮批量总量超限时把最大的落盘（防并行工具单 turn 爆炸）
                tool_msgs = ce.cap_round_results(session.session_dir, tool_msgs,
                                                 project_dir=project_dir)
                for tm in tool_msgs:
                    messages.append(tm)
                    self._append(session, tm)
                continue
            if finish == "length":
                log.emit("turn.failed", kind="length_truncation", barrier=task.barrier)
                if task.barrier or continued_once:
                    raise TurnFailed("length 截断（全局屏障不接受截断的定稿）",
                                     kind="length_truncation")
                continued_once = True     # 机械任务允许一次"继续完成"续写
                cont = {"role": "user", "content": "输出被截断。从断点继续完成，不要重复已输出内容。"}
                messages.append(cont)
                self._append(session, cont)
                continue
            if finish == "content_filter" or (not content and not tool_calls):
                kind = "refusal" if finish == "content_filter" else "empty_output"
                empty_retries += 1
                if empty_retries > MAX_EMPTY_RETRIES:
                    log.emit("turn.failed", kind=kind, detail="有界重试用尽——停点问人")
                    raise TurnFailed(f"{kind} 重试 {MAX_EMPTY_RETRIES} 次仍无产出", kind=kind)
                retry = {"role": "user", "content": "上一条回复为空。按任务卡要求输出实际内容。"}
                messages.append(retry)
                self._append(session, retry)
                continue
            # stop → 正常收束
            log.emit("message.completed", text=content[:2000])
            log.emit("turn.completed", usage=usage_total, finish_reason=finish or "stop")
            return TurnResult(final_text=content, usage=usage_total,
                              finish_reason=finish or "stop", tool_rounds=round_,
                              wallclock_s=round(time.time() - t0, 1))
        # 触顶 ≠ 空转：正常长工作也会用满轮数。返回 exhausted 让调用方 resume 续跑；
        # "触顶且无进展"的空转判定在 EPLoop（有 meta.status 可比对）
        log.emit("turn.completed", usage=usage_total,
                 finish_reason="tool_rounds_exhausted",
                 detail=f"max_tool_rounds={budget.max_tool_rounds} 触顶")
        return TurnResult(final_text="", usage=usage_total,
                          finish_reason="tool_rounds_exhausted",
                          tool_rounds=budget.max_tool_rounds,
                          wallclock_s=round(time.time() - t0, 1))

    def _chat(self, messages: list[dict], tools: list[ToolSpec], *,
              stall_timeout_s: int, session_dir: Path) -> dict:
        token = env(self.api_key_env)
        if not token:
            raise TurnFailed(f"{self.api_key_env} 缺席（密钥零明文：只认 env）", kind="auth")
        base = (env(self.base_url_env) or "https://api.moonshot.cn/v1").rstrip("/")
        payload: dict = {"model": self.model, "messages": messages}
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        if tools:
            payload["tools"] = [{"type": "function", "function": {
                "name": t.name, "description": t.description, "parameters": t.parameters}}
                for t in tools]
            payload["tool_choice"] = "auto"
        attempts = 0
        while True:
            try:
                data, meta = curl_json(base + "/chat/completions", token=token,
                                       payload=payload, timeout=stall_timeout_s)
                # 原始响应原样落盘（raw 事件），统一事件另译
                with open(session_dir / "kimi-raw.ndjsonl", "a", encoding="utf-8") as f:
                    f.write(json.dumps(data, ensure_ascii=False) + "\n")
                return data
            except GatewayError as e:
                attempts += 1
                if e.status in (401, 403):
                    raise TurnFailed(f"认证失败: {e}", kind="auth")
                if not e.retryable or attempts > MAX_TRANSIENT_RETRIES:
                    raise TurnFailed(f"网关失败: {e}", kind="process_exit")
                time.sleep(min(15 * attempts, 60))     # 瞬断退避，resume 不重做已完成工作

    # ------------------------------------------------------------ 上下文经济（P1–P3）

    def _tracker(self, session: SessionHandle) -> ce.ContextTracker:
        return self._trackers.setdefault(session.session_id, ce.ContextTracker())

    def _manage_context(self, session: SessionHandle, messages: list[dict],
                        log: EventLog) -> None:
        """每次请求前跑：P1 估算 → P2 microcompact → P3 autocompact → 熔断兜底。"""
        tr = self._tracker(session)
        pol = self.policy
        est = tr.estimate(messages)
        if est <= pol.micro_trigger:
            return
        if est <= pol.auto_trigger or tr.breaker_open:
            new_msgs, cleared, cleared_chars = ce.microcompact(
                messages, keep_recent=pol.keep_recent_tool_results)
            if cleared:
                messages[:] = new_msgs
                tr.anchor_tokens = max(0, tr.anchor_tokens - cleared_chars // 2)
                self._rewrite(session, messages)
                log.emit("context.microcompact", cleared=cleared,
                         est_before=est, est_after=tr.estimate(messages))
            if tr.breaker_open and tr.estimate(messages) > \
                    pol.context_window - HARD_CONTEXT_HEADROOM:
                log.emit("turn.failed", kind="needs_input",
                         detail="上下文逼近窗口且压缩熔断器已开——停点问人")
                raise TurnFailed("上下文逼近窗口且压缩已熔断（连续失败 3 次）——停点问人",
                                 kind="needs_input")
            return
        # P3 autocompact：LLM 结构化摘要（压缩前归档原始 transcript）
        try:
            data = self._chat(messages + [{"role": "user", "content": ce.SUMMARY_PROMPT}],
                              [], stall_timeout_s=300, session_dir=session.session_dir)
            summary = ((data.get("choices") or [{}])[0].get("message") or {}) \
                .get("content", "").strip()
            if not summary:
                raise TurnFailed("摘要为空", kind="empty_output")
            archive = ce.archive_transcript(session.session_dir)
            project_dir = session.session_dir.parent
            ref = str(archive.relative_to(project_dir)) \
                if archive.is_relative_to(project_dir) else str(archive)
            messages[:] = ce.build_compacted_messages(messages, summary, ref)
            tr.reset_after_compact(messages)
            tr.record_success()
            self._rewrite(session, messages)
            log.emit("context.autocompact", est_before=est,
                     est_after=tr.estimate(messages), archive=ref)
        except (TurnFailed, GatewayError) as e:
            tr.record_failure(pol)
            log.emit("context.autocompact_failed", error=str(e)[:200],
                     failures=tr.compact_failures, breaker_open=tr.breaker_open)
            # 失败降级：至少把旧工具结果清了（免费），下一轮再看
            new_msgs, cleared, cleared_chars = ce.microcompact(
                messages, keep_recent=pol.keep_recent_tool_results)
            if cleared:
                messages[:] = new_msgs
                tr.anchor_tokens = max(0, tr.anchor_tokens - cleared_chars // 2)
                self._rewrite(session, messages)

    def _rewrite(self, session: SessionHandle, messages: list[dict]) -> None:
        """压缩改写会话状态：messages.jsonl = 当前有效上下文（原始已归档）。"""
        p = self._messages_path(session)
        with open(p, "w", encoding="utf-8") as f:
            for m in messages:
                f.write(json.dumps(m, ensure_ascii=False) + "\n")

    # ------------------------------------------------------------ messages 落盘

    def _messages_path(self, session: SessionHandle) -> Path:
        return session.session_dir / "messages.jsonl"

    def _persist(self, session: SessionHandle, messages: list[dict], *, fresh: bool) -> None:
        p = self._messages_path(session)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w" if fresh else "a", encoding="utf-8") as f:
            for m in messages:
                f.write(json.dumps(m, ensure_ascii=False) + "\n")

    def _append(self, session: SessionHandle, message: dict) -> None:
        with open(self._messages_path(session), "a", encoding="utf-8") as f:
            f.write(json.dumps(message, ensure_ascii=False) + "\n")

    def _load(self, session: SessionHandle) -> list[dict]:
        p = self._messages_path(session)
        if not p.is_file():
            raise TurnFailed(f"messages.jsonl 缺席，无法 resume：{p}", kind="process_exit")
        return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines()
                if ln.strip()]


def _parse_args(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {"_unparsed": str(raw)[:500]}


def _merge_usage(a: dict, b: dict) -> dict:
    out = dict(a)
    for k, v in b.items():
        if isinstance(v, (int, float)):
            out[k] = out.get(k, 0) + v
        else:
            out[k] = v
    return out
