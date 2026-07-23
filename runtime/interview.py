"""Brief 访谈入口（spec §2 核对表第 2 行落地，2026-07-23）。

用户与 agent 的第一次交互从这里开始："一句话诉求" → EP（codex runtime +
interviewing-brief skill）经 ask_user 访谈补齐关键缺口 → write_brief 过
schema 校验落盘 briefs/<film>.json。此前 brief 靠手写 JSON 是过渡态；
手写通道保留（快速通道），访谈通道是长尾用户的正门。

设计约束：
- 花任何钱之前完成（§7.2）——本入口只花推理 token，不碰媒体生成；
- 长尾用户体验：一轮 ≤3 问、每问带合理默认值、回车即接受，不搞拷问式长问卷；
- schema 是唯一裁判：write_brief 校验不过原样回喂 violations，agent 修订重交；
- 非交互环境 --assume-defaults 自动采用默认值（决策留痕为系统代答，逐条印出）。
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from agent.runtime.agent_runtime import (  # noqa: E402
    TaskCard, ToolCall, ToolResult, ToolSpec, TurnBudget,
)

MAX_RESUME_ROUNDS = 3


def _tool_specs() -> list[ToolSpec]:
    return [
        ToolSpec(
            name="ask_user",
            description="向用户提问补齐 brief 缺口。一次 ≤3 问；每问必须带 assumed（你"
                        "建议的默认值）——用户回车即接受默认。不许问 schema 不需要的闲问题。",
            parameters={"type": "object", "properties": {
                "questions": {"type": "array", "minItems": 1, "maxItems": 3,
                              "items": {"type": "object", "properties": {
                                  "question": {"type": "string"},
                                  "assumed": {"type": "string"}},
                                  "required": ["question", "assumed"]}}},
                "required": ["questions"]},
        ),
        ToolSpec(
            name="write_brief",
            description="落盘最终 brief（briefs/<film>.json）。会跑 schema 校验，"
                        "不过则回喂 violations 修订重交。通过即访谈完成。",
            parameters={"type": "object", "properties": {
                "brief": {"type": "object", "description": "完整 brief 对象"
                          "（schemas/brief.schema.json）"}},
                "required": ["brief"]},
        ),
    ]


def _validate_brief(brief: dict, schema: dict) -> list[str]:
    import jsonschema
    errors = []
    for e in jsonschema.Draft202012Validator(schema).iter_errors(brief):
        path = ".".join(str(p) for p in e.absolute_path) or "<root>"
        errors.append(f"{path}: {e.message[:160]}")
    return errors[:8]


def _slug(s: str) -> str:
    out = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return out[:48] or f"film-{int(time.time())}"


def _make_dispatch(state: dict, schema: dict, *, assume_defaults: bool):
    def dispatch(calls: list[ToolCall]) -> list[ToolResult]:
        results = []
        for c in calls:
            if c.name == "ask_user":
                answers = []
                for q in (c.arguments.get("questions") or [])[:3]:
                    question = str(q.get("question", "")).strip()
                    assumed = str(q.get("assumed", "")).strip()
                    print(f"\n❓ {question}")
                    print(f"   默认：{assumed}")
                    if assume_defaults:
                        ans = assumed
                        print("   →（--assume-defaults：采用默认，系统代答留痕）")
                    else:
                        raw = input("   你的回答（回车=接受默认）> ").strip()
                        ans = raw or assumed
                    answers.append({"question": question, "answer": ans,
                                    "assumed_used": ans == assumed,
                                    "confirmed_by_user": not assume_defaults})
                state["qa"].extend(answers)
                results.append(ToolResult(c.tool_call_id, ok=True, content={
                    "answers": answers,
                    **({"note": "本轮为系统代答（--assume-defaults），未经真人确认——"
                                "open_questions 里对应条目 confirmed 必须填 false"}
                       if assume_defaults else {})}))
            elif c.name == "write_brief":
                brief = c.arguments.get("brief")
                if not isinstance(brief, dict):
                    results.append(ToolResult(c.tool_call_id, ok=False, violations=[
                        {"code": "TOOL_ARGS", "message": "brief 必须是对象"}]))
                    continue
                errors = _validate_brief(brief, schema)
                if errors:
                    results.append(ToolResult(c.tool_call_id, ok=False, violations=[
                        {"code": "BRIEF_SCHEMA", "message": m} for m in errors]))
                    continue
                film = brief["film"] = _slug(brief.get("film") or brief.get("title", ""))
                out = REPO_ROOT / "briefs" / f"{film}.json"
                if out.exists():
                    results.append(ToolResult(c.tool_call_id, ok=False, violations=[
                        {"code": "BRIEF_EXISTS",
                         "message": f"briefs/{film}.json 已存在——换 film 名（不许覆盖既有 brief）"}]))
                    continue
                out.write_text(json.dumps(brief, ensure_ascii=False, indent=2) + "\n")
                state["written"] = out
                results.append(ToolResult(c.tool_call_id, ok=True,
                                          content={"path": str(out.relative_to(REPO_ROOT)),
                                                   "note": "brief 落盘并通过 schema 校验——访谈完成"}))
            else:
                results.append(ToolResult(c.tool_call_id, ok=False, violations=[
                    {"code": "TOOL_UNKNOWN", "message": f"工具 {c.name!r} 不存在"}]))
        return results
    return dispatch


def _task_prompt(ask: str, schema: dict, skill_text: str) -> str:
    return f"""# 任务卡 · Brief 访谈官

用户带着一句话诉求来做一条视频。你的唯一职责：按 interviewing-brief 环节 skill
把它访谈成一份过 schema 校验的结构化 brief，用 write_brief 落盘。你不做研究、
不写剧本、不生成任何媒体——那是 produce 主循环的事。

## 用户的一句话诉求
{ask}

## 环节 skill（全文）
{skill_text}

## brief schema（write_brief 的裁判，逐字段读）
{json.dumps(schema, ensure_ascii=False, indent=1)}

## 访谈纪律
- 先自己从诉求里榨干信息、填上合理默认，**只问真正的关键缺口**（结果/受众/完成标准/
  时长画幅/红线预算）；一轮 ≤3 问、每问带默认值——用户是长尾用户，不是被审讯的。
- topic_flags 按 skill 风险预检**如实填写**；新闻/时事选题在 notes 里注明
  "事实锚点待 research 阶段 fact_search 核验"；style_pack 留空走路由，除非用户点名。
- open_questions 里列出你替用户代答的假设（confirmed=false）。
- film 用 kebab-case 英文短名；budget_cap_usd 用户没说就 25。
- write_brief 被拒（violations）就修订重交，不写辩护文。
- 成功落盘后，最终回复输出 {{"done": true, "brief": "<路径>", "summary": "<一句话>"}}。
"""


def run_interview(ask: str, *, assume_defaults: bool = False,
                  runtime_name: str = "gpt56sol") -> int:
    if not sys.stdin.isatty() and not assume_defaults:
        print("⏸ 非交互环境需 --assume-defaults（系统代答默认值并留痕）")
        return 2
    schema = json.loads((REPO_ROOT / "schemas" / "brief.schema.json").read_text())
    skill_text = (REPO_ROOT / "skills" / "stages" / "interviewing-brief"
                  / "SKILL.md").read_text()
    if runtime_name == "kimi_k3":
        from agent.runtime.kimi_chat_runtime import KimiChatRuntime
        runtime = KimiChatRuntime()
    else:
        from agent.runtime.codex_exec_runtime import CodexExecRuntime
        runtime = CodexExecRuntime(reasoning="medium")   # 访谈不需要 high 档推理

    state: dict = {"written": None, "qa": []}
    dispatch = _make_dispatch(state, schema, assume_defaults=assume_defaults)
    session_dir = REPO_ROOT / "projects" / "_interviews" / f"{int(time.time())}" / "session"
    task = TaskCard(task_id="interview-brief",
                    prompt=_task_prompt(ask, schema, skill_text),
                    system="你是 KuleshovAgent 的 Brief 访谈官。语言：中文。",
                    barrier=False)
    budget = TurnBudget(max_tool_rounds=12)
    session = runtime.start(task, tools=_tool_specs(), dispatch=dispatch,
                            session_dir=session_dir, budget=budget)
    for _ in range(MAX_RESUME_ROUNDS):
        if state["written"]:
            break
        runtime.resume(session, "还没有合法 brief 落盘——继续访谈或修订 write_brief。",
                       tools=_tool_specs(), dispatch=dispatch, budget=budget)
    if not state["written"]:
        print("\n⏸ 访谈未收束（无合法 brief 落盘）——可重跑或手写 briefs/<film>.json")
        return 2
    rel = state["written"].relative_to(REPO_ROOT)
    assumed_n = sum(1 for a in state["qa"] if a.get("assumed_used"))
    print(f"\n✔ brief 已落盘：{rel}（访谈 {len(state['qa'])} 问，其中 {assumed_n} 问采用默认）")
    print(f"  下一步：runtime/.venv/bin/python runtime/run_e2e.py produce {rel} "
          f"[--dry-run] [--accept-style]")
    return 0
