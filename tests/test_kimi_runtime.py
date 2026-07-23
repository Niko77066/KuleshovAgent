"""KimiChatRuntime 回传完整性验收（迁移清单 #7 的离线部分）：
assistant message 完整回传（reasoning_content + tool_calls + 原 tool_call_id）。
真网关冒烟另跑（需 MOONSHOT_API_KEY）。"""

import json

from agent.runtime.agent_runtime import TaskCard, ToolResult, ToolSpec
from agent.runtime.kimi_chat_runtime import KimiChatRuntime


def fake_responses(seq):
    it = iter(seq)

    def _chat(self, messages, tools, *, stall_timeout_s, session_dir):
        return next(it)
    return _chat


TOOL = ToolSpec(name="echo", description="回声", parameters={
    "type": "object", "properties": {"x": {"type": "string"}}, "required": ["x"]})


def test_full_assistant_message_echo(tmp_path, monkeypatch):
    resp1 = {"choices": [{"finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": "",
        "reasoning_content": "让我调用 echo 工具",
        "tool_calls": [{"id": "call_abc", "type": "function",
                        "function": {"name": "echo", "arguments": '{"x": "hi"}'}}]}}],
        "usage": {"total_tokens": 10}}
    resp2 = {"choices": [{"finish_reason": "stop", "message": {
        "role": "assistant", "content": '{"done": true}'}}],
        "usage": {"total_tokens": 5}}
    monkeypatch.setattr(KimiChatRuntime, "_chat", fake_responses([resp1, resp2]))

    seen = []

    def dispatch(calls):
        seen.extend(calls)
        return [ToolResult(c.tool_call_id, ok=True, content={"echo": c.arguments["x"]})
                for c in calls]

    rt = KimiChatRuntime(model="kimi-k3")
    session = rt.start(TaskCard("t1", "干活", system="你是测试"), tools=[TOOL],
                       dispatch=dispatch, session_dir=tmp_path / "s")
    result = rt.last_turn(session)
    assert result.final_json() == {"done": True}
    assert [c.tool_call_id for c in seen] == ["call_abc"]

    msgs = [json.loads(ln) for ln in
            (tmp_path / "s" / "messages.jsonl").read_text().splitlines()]
    roles = [m["role"] for m in msgs]
    assert roles == ["system", "user", "assistant", "tool", "assistant"]
    # 完整回传纪律：reasoning_content 与 tool_calls 原样在 messages 里
    a = msgs[2]
    assert a["reasoning_content"] == "让我调用 echo 工具"
    assert a["tool_calls"][0]["id"] == "call_abc"
    # tool result 带原 tool_call_id
    assert msgs[3]["tool_call_id"] == "call_abc"
    assert json.loads(msgs[3]["content"])["ok"] is True
    # usage 跨轮累计
    assert result.usage["total_tokens"] == 15


def test_length_truncation_fails_barrier(tmp_path, monkeypatch):
    resp = {"choices": [{"finish_reason": "length", "message": {
        "role": "assistant", "content": "截断的定稿…"}}], "usage": {}}
    monkeypatch.setattr(KimiChatRuntime, "_chat", fake_responses([resp]))
    rt = KimiChatRuntime()
    import pytest

    from agent.runtime.agent_runtime import TurnFailed
    with pytest.raises(TurnFailed) as e:
        rt.start(TaskCard("t2", "定稿剧本", barrier=True), tools=[],
                 dispatch=lambda c: [], session_dir=tmp_path / "s2")
    assert e.value.kind == "length_truncation"


def test_empty_output_bounded_retry(tmp_path, monkeypatch):
    empty = {"choices": [{"finish_reason": "stop",
                          "message": {"role": "assistant", "content": ""}}], "usage": {}}
    monkeypatch.setattr(KimiChatRuntime, "_chat",
                        fake_responses([empty, empty, empty, empty]))
    import pytest

    from agent.runtime.agent_runtime import TurnFailed
    rt = KimiChatRuntime()
    with pytest.raises(TurnFailed) as e:      # 空输出不是成功：2 次重试后停
        rt.start(TaskCard("t3", "干活"), tools=[], dispatch=lambda c: [],
                 session_dir=tmp_path / "s3")
    assert e.value.kind == "empty_output"


def test_tools_refresh_within_turn(tmp_path, monkeypatch):
    """工具面随阶段在轮内刷新 + 带内广播（K3 冒烟教训：turn 起点冻结工具集卡死）。"""
    seen_tools = []
    seq = [
        {"choices": [{"finish_reason": "tool_calls", "message": {
            "role": "assistant", "content": "",
            "tool_calls": [{"id": "c1", "type": "function",
                            "function": {"name": "echo", "arguments": '{"x":"1"}'}}]}}],
         "usage": {}},
        {"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": "done"}}], "usage": {}},
    ]
    it = iter(seq)

    def _chat(self, messages, tools, *, stall_timeout_s, session_dir):
        seen_tools.append(sorted(t.name for t in tools))
        return next(it)

    monkeypatch.setattr(KimiChatRuntime, "_chat", _chat)
    toolsets = [[TOOL], [TOOL, ToolSpec("extra", "新阶段工具", {"type": "object",
                                                                "properties": {}})]]
    calls = {"n": 0}

    def provider():
        return toolsets[min(calls["n"], 1)]

    def dispatch(cs):
        calls["n"] += 1     # 工具执行后"阶段推进"，下一轮工具面变化
        return [ToolResult(c.tool_call_id, ok=True) for c in cs]

    rt = KimiChatRuntime()
    s = rt.start(TaskCard("t5", "干活"), tools=provider, dispatch=dispatch,
                 session_dir=tmp_path / "s5")
    assert seen_tools == [["echo"], ["echo", "extra"]]   # 第二轮拿到新工具面
    msgs = [json.loads(ln) for ln in
            (tmp_path / "s5" / "messages.jsonl").read_text().splitlines()]
    notices = [m for m in msgs if m["role"] == "user" and "工具面已随阶段更新" in m["content"]]
    assert len(notices) == 1 and "extra" in notices[0]["content"]   # 带内广播


def test_dispatch_exception_backfills_tool_responses(tmp_path, monkeypatch):
    """停点异常也要回填 tool 应答——否则 messages 不平衡，会话永不可续。"""
    seq = [{"choices": [{"finish_reason": "tool_calls", "message": {
        "role": "assistant", "content": "",
        "tool_calls": [{"id": "c9", "type": "function",
                        "function": {"name": "echo", "arguments": '{"x":"1"}'}}]}}],
        "usage": {}}]
    monkeypatch.setattr(KimiChatRuntime, "_chat", fake_responses(seq))

    def dispatch(cs):
        raise RuntimeError("elicitation 停点")

    import pytest
    rt = KimiChatRuntime()
    with pytest.raises(RuntimeError):
        rt.start(TaskCard("t6", "干活"), tools=[TOOL], dispatch=dispatch,
                 session_dir=tmp_path / "s6")
    msgs = [json.loads(ln) for ln in
            (tmp_path / "s6" / "messages.jsonl").read_text().splitlines()]
    assert msgs[-1]["role"] == "tool" and msgs[-1]["tool_call_id"] == "c9"


def test_resume_appends_to_messages(tmp_path, monkeypatch):
    r1 = {"choices": [{"finish_reason": "stop", "message": {
        "role": "assistant", "content": "第一轮"}}], "usage": {}}
    r2 = {"choices": [{"finish_reason": "stop", "message": {
        "role": "assistant", "content": "第二轮"}}], "usage": {}}
    monkeypatch.setattr(KimiChatRuntime, "_chat", fake_responses([r1, r2]))
    rt = KimiChatRuntime()
    s = rt.start(TaskCard("t4", "开始"), tools=[], dispatch=lambda c: [],
                 session_dir=tmp_path / "s4")
    out = rt.resume(s, "继续", tools=[], dispatch=lambda c: [])
    assert out.final_text == "第二轮"
    msgs = [json.loads(ln) for ln in
            (tmp_path / "s4" / "messages.jsonl").read_text().splitlines()]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
