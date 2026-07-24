"""AgentRuntime 统一接口与统一事件模型（spec v2 §4）。

两个实现：
- KimiChatRuntime —— Kimi K3，OpenAI-compatible Chat Completions 原生 tool loop（生产默认）；
- CodexExecRuntime —— GPT-5.6-sol，codex exec --json 子进程（fallback + 过渡期主力）。

统一约束（[不变式] 见 §4.3/§4.4）：
- 原始事件各自原样落盘，另译成统一事件写 session_dir/agent-events.ndjsonl；
- turn 总时长 1800s + stall 300s 双闸；max_tool_rounds 默认 40，触顶判 needs_input；
- finish_reason=length：全局屏障任务立即 fail，机械任务允许一次续写；
- 空输出不是成功——empty_output/refusal 各限 2 次有界重试后停点问人；
- 工具执行永远经 dispatch 回调（护栏面），runtime 自己不碰副作用。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Protocol

import os as _os
# 降级韧性（操作员补丁，本次 VPN/网关不稳跑）：turn 总时长可经 KULESHOV_TURN_TIMEOUT_S
# 覆写；本次调至 900s——网关偶发拖满 40 轮空转，超时即轮转同 runtime 新 session（见
# loop._maybe_fallback）比死等 1800s 再切 kimi 更快收敛。默认值不变。
DEFAULT_TURN_TIMEOUT_S = int(_os.environ.get("KULESHOV_TURN_TIMEOUT_S", "1800"))
DEFAULT_STALL_TIMEOUT_S = 300     # 无新事件即判 stall
DEFAULT_MAX_TOOL_ROUNDS = 40      # 单 turn 工具往返上限，触顶判 needs_input

# turn.failed.kind 词表（§4.3）
FAILURE_KINDS = (
    "auth", "process_exit", "tool_failure", "timeout", "stall", "refusal",
    "length_truncation", "empty_output", "policy_denied", "needs_input",
)


@dataclass
class ToolSpec:
    """工具声明：参数的类型/默认值/合法范围全部在 schema（治理规则——skill 不复述参数）。"""
    name: str
    description: str
    parameters: dict            # JSON Schema


@dataclass
class ToolCall:
    tool_call_id: str
    name: str
    arguments: dict


@dataclass
class ToolResult:
    tool_call_id: str
    ok: bool
    content: dict = field(default_factory=dict)     # 结构化回喂（含 violations/evidence）
    violations: list = field(default_factory=list)
    evidence: list = field(default_factory=list)


@dataclass
class TaskCard:
    """窄任务卡：身份 + 任务简报 + 输入 + 交付位置 + 完成条件（stage prompt 近空）。"""
    task_id: str
    prompt: str
    system: str = ""                 # EP system prompt（SSOT: agent/prompts/en/ep.system.md）
    barrier: bool = False            # 全局屏障任务：length 截断立即 fail，不接受续写


@dataclass
class TurnBudget:
    turn_timeout_s: int = DEFAULT_TURN_TIMEOUT_S
    stall_timeout_s: int = DEFAULT_STALL_TIMEOUT_S
    max_tool_rounds: int = DEFAULT_MAX_TOOL_ROUNDS


@dataclass
class SessionHandle:
    """session ↔ 任务一一映射；三大全局屏障共用一个 session（resume 串上下文）。"""
    session_id: str
    runtime: str
    session_dir: Path
    thread_id: str | None = None       # CodexExec：codex thread；KimiChat：无（messages 即状态）
    ended: bool = False


@dataclass
class TurnResult:
    final_text: str
    usage: dict = field(default_factory=dict)
    finish_reason: str = "stop"
    tool_rounds: int = 0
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
            raise TurnFailed(f"最终输出非 JSON: {e}: {text[:300]}", kind="empty_output")


class TurnFailed(RuntimeError):
    def __init__(self, message: str, *, kind: str):
        assert kind in FAILURE_KINDS, kind
        super().__init__(message)
        self.kind = kind


# 兼容旧调用点的别名（DirectorError 语义并入 TurnFailed）
RuntimeError_ = TurnFailed

# dispatch 签名：护栏面工具派发（Pre-Hook 裁决 → 执行 → Post-Hook 实测入账 → 结构化回喂）。
# 批量并发（generate_shots / 同 message 多 tool_calls）由 dispatch 的实现处理。
DispatchFn = Callable[[list[ToolCall]], list[ToolResult]]


class AgentRuntime(Protocol):
    """统一接口（§4.2）。消费方式 = run_turn 返回 TurnResult；事件已逐条落盘。"""

    name: str

    def start(self, task: TaskCard, *, tools: list[ToolSpec], dispatch: DispatchFn,
              session_dir: Path, budget: TurnBudget | None = None) -> SessionHandle: ...

    def resume(self, session: SessionHandle, feedback: str, *,
               tools: list[ToolSpec], dispatch: DispatchFn,
               budget: TurnBudget | None = None) -> TurnResult: ...

    def cancel(self, session: SessionHandle, *, reason: str) -> None: ...

    def last_turn(self, session: SessionHandle) -> TurnResult: ...


class EventLog:
    """统一事件流 agent-events.ndjsonl（§4.3 词表）。原始事件由各 runtime 另行落盘。"""

    def __init__(self, session_dir: Path):
        session_dir.mkdir(parents=True, exist_ok=True)
        self.path = session_dir / "agent-events.ndjsonl"

    def emit(self, type_: str, **fields) -> dict:
        rec = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "type": type_, **fields}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec


def load_models_config() -> dict:
    """runtime/models.yaml——只存 env 键名，永不存值（§12.4 密钥零明文）。

    解析器故意只支持本文件用到的两层字典字面量，避免引入 yaml 依赖。
    """
    path = Path(__file__).resolve().parents[2] / "runtime" / "models.yaml"
    if not path.is_file():
        return {}
    out: dict = {}
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].rstrip()
        if not line.strip() or ":" not in line:
            continue
        key, _, rest = line.partition(":")
        rest = rest.strip()
        if rest.startswith("{") and rest.endswith("}"):
            entry = {}
            depth, cur, parts = 0, "", []
            for ch in rest[1:-1]:
                if ch == "[":
                    depth += 1
                elif ch == "]":
                    depth -= 1
                if ch == "," and depth == 0:
                    parts.append(cur)
                    cur = ""
                else:
                    cur += ch
            if cur.strip():
                parts.append(cur)
            for kv in parts:
                k, _, v = kv.partition(":")
                v = v.strip().strip('"').strip("'")
                if v.startswith("[") and v.endswith("]"):
                    v = [x.strip().strip('"').strip("'") for x in v[1:-1].split(",") if x.strip()]
                entry[k.strip()] = v
            out[key.strip()] = entry
    return out
