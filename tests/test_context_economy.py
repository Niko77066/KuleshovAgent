"""上下文经济 P0–P3 验收（vendor 自 Claude Code 拆解的四层防线）。"""

import json

import pytest

from agent.runtime import context_economy as ce
from agent.runtime.agent_runtime import TaskCard, ToolResult, ToolSpec, TurnFailed
from agent.runtime.kimi_chat_runtime import KimiChatRuntime


# ---------------------------------------------------------------- P0 瘦身

def test_slim_passthrough_and_persist(tmp_path):
    small = "x" * 100
    assert ce.slim_tool_content(tmp_path, "c1", small) == small
    big = "长" * 60_000
    out = ce.slim_tool_content(tmp_path, "c2", big, project_dir=tmp_path.parent)
    ref = json.loads(out)
    assert ref["preview"] == big[:ce.PREVIEW_CHARS]
    p = tmp_path / "tool-results" / "c2.json"
    assert p.read_text() == big
    # 幂等：再瘦身同 id 不改文件（replay 字节一致保缓存前缀）
    ce.slim_tool_content(tmp_path, "c2", "另一份内容" * 20_000)
    assert p.read_text() == big


def test_cap_round_results(tmp_path):
    msgs = [{"role": "tool", "tool_call_id": f"c{i}", "content": "y" * 45_000}
            for i in range(6)]                       # 270K > 200K 聚合上限
    out = ce.cap_round_results(tmp_path, msgs)
    total = sum(len(m["content"]) for m in out)
    assert total <= ce.MAX_TOOL_RESULTS_PER_ROUND_CHARS
    persisted = [m for m in out if "persisted" in m["content"]]
    assert persisted and len(persisted) < 6          # 只落盘最大的几个，不全灭


# ---------------------------------------------------------------- P1 计数

def test_tracker_anchor_plus_incremental():
    tr = ce.ContextTracker()
    msgs = [{"role": "user", "content": "a" * 100}]
    tr.set_anchor({"total_tokens": 5000}, len(msgs))
    assert tr.estimate(msgs) == 5000                 # 锚点即全量，无重复累加
    msgs.append({"role": "tool", "content": "b" * 1000})
    assert tr.estimate(msgs) == 5000 + 500           # 仅增量按 chars/2 粗估


# ---------------------------------------------------------------- P2 microcompact

def test_microcompact_keeps_recent_and_text():
    msgs = [{"role": "user", "content": "任务"}]
    for i in range(8):
        msgs.append({"role": "assistant", "content": f"想法{i}"})
        msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": "r" * 500})
    out, cleared, chars = ce.microcompact(msgs, keep_recent=5)
    assert cleared == 3 and chars > 0
    tool_msgs = [m for m in out if m["role"] == "tool"]
    assert sum("旧工具结果已清理" in m["content"] for m in tool_msgs) == 3
    assert all(m["content"].startswith("想法") for m in out if m["role"] == "assistant")


# ---------------------------------------------------------------- P3 autocompact（集成）

TOOL = ToolSpec("echo", "回声", {"type": "object", "properties": {}, "required": []})


def test_autocompact_in_turn(tmp_path, monkeypatch):
    """est 超 auto 阈值 → LLM 摘要压缩：归档 transcript、messages 重建、事件留痕。"""
    session_dir = tmp_path / "proj" / "session"

    def _chat(self, messages, tools, *, stall_timeout_s, session_dir):
        if messages[-1].get("content") == ce.SUMMARY_PROMPT:
            return {"choices": [{"finish_reason": "stop", "message": {
                "role": "assistant", "content": "1. 主要任务：测试片…（结构化摘要）"}}],
                "usage": {"total_tokens": 100}}
        if any("上下文已压缩" in str(m.get("content") or "") for m in messages):
            return {"choices": [{"finish_reason": "stop", "message": {
                "role": "assistant", "content": '{"done": true}'}}],
                "usage": {"total_tokens": 150}}
        if not any(m.get("tool_calls") for m in messages):
            # 首轮：发起一个工具调用，报一个逼近窗口的真实 usage
            return {"choices": [{"finish_reason": "tool_calls", "message": {
                "role": "assistant", "content": "",
                "tool_calls": [{"id": "c1", "type": "function",
                                "function": {"name": "echo", "arguments": "{}"}}]}}],
                "usage": {"total_tokens": 900}}
        return {"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": '{"done": true}'}}],
            "usage": {"total_tokens": 150}}

    monkeypatch.setattr(KimiChatRuntime, "_chat", _chat)
    rt = KimiChatRuntime(context_policy=ce.ContextPolicy(context_window=1000))
    s = rt.start(TaskCard("t", "干活"), tools=[TOOL],
                 dispatch=lambda cs: [ToolResult(c.tool_call_id, ok=True) for c in cs],
                 session_dir=session_dir)
    assert rt.last_turn(s).final_json() == {"done": True}
    assert (session_dir / "transcript-archive-1.jsonl").is_file()
    msgs = [json.loads(ln) for ln in
            (session_dir / "messages.jsonl").read_text().splitlines()]
    joined = json.dumps(msgs, ensure_ascii=False)
    assert "结构化摘要" in joined and "transcript-archive-1" in joined
    events = (session_dir / "agent-events.ndjsonl").read_text()
    assert "context.autocompact" in events


def test_compact_breaker_stops_at_hard_limit(tmp_path, monkeypatch):
    """摘要连续失败 3 次熔断；逼近窗口时判 needs_input 停点，不硬撞 400。"""
    from producer.util import GatewayError
    session_dir = tmp_path / "p" / "session"
    session_dir.mkdir(parents=True)

    def _chat(self, messages, tools, *, stall_timeout_s, session_dir):
        raise GatewayError("摘要通道 500", retryable=False)

    monkeypatch.setattr(KimiChatRuntime, "_chat", _chat)
    rt = KimiChatRuntime(context_policy=ce.ContextPolicy(context_window=1000))
    from agent.runtime.agent_runtime import EventLog, SessionHandle
    sess = SessionHandle("sid", "kimi_chat", session_dir)
    log = EventLog(session_dir)
    msgs = [{"role": "user", "content": "x"}]
    tr = rt._tracker(sess)
    tr.set_anchor({"total_tokens": 995}, 1)          # 超 auto 阈值且逼近窗口
    for _ in range(3):
        rt._manage_context(sess, list(msgs), log)    # 摘要失败 → 记失败
    assert tr.breaker_open
    with pytest.raises(TurnFailed) as e:
        rt._manage_context(sess, list(msgs), log)    # 熔断后逼近窗口 → 停点
    assert e.value.kind == "needs_input"
