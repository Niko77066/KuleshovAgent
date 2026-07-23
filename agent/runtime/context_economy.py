"""上下文经济（vendor 自 Claude Code 拆解，2026-07-22）：单一权威模块。

四层防线（按代价从零到贵）：
- P0 工具结果瘦身：单结果超限落盘转引用（幂等写，多轮 replay 字节一致保缓存前缀）；
  单轮批量聚合超限时把最大的几个落盘（防并行工具单 turn 爆炸——79.6 万 tokens 实锤）；
- P1 权威计数：**永不全量累加**——以最后一条真实 usage 为锚点 + 仅对其后新增消息粗估；
- P2 microcompact：清旧工具结果（保最近 N 条 + 全部对话文本），不花钱；
- P3 autocompact：LLM 结构化摘要（固定分节，含全部用户消息），压缩前归档原始
  transcript 可回读；状态恢复靠 film.json + 账本（比 Claude Code 便宜的本仓优势）。

熔断器：压缩连续失败 3 次即停（Claude Code 事故：单 session 失败 3272 次/天烧
25 万次 API 调用）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

# P0 阈值（对齐 Claude Code toolLimits，字符数）
MAX_TOOL_RESULT_CHARS = 50_000
PREVIEW_CHARS = 2_000
MAX_TOOL_RESULTS_PER_ROUND_CHARS = 200_000


@dataclass
class ContextPolicy:
    context_window: int = 200_000        # kimi-k3 保守值，env KIMI_CONTEXT_WINDOW 可覆写
    micro_trigger_ratio: float = 0.55    # 超过即清旧工具结果（免费）
    auto_trigger_ratio: float = 0.80     # 超过即 LLM 摘要压缩
    keep_recent_tool_results: int = 5
    max_compact_failures: int = 3        # 熔断器

    @property
    def micro_trigger(self) -> int:
        return int(self.context_window * self.micro_trigger_ratio)

    @property
    def auto_trigger(self) -> int:
        return int(self.context_window * self.auto_trigger_ratio)


@dataclass
class ContextTracker:
    """P1：真实 usage 锚点 + 增量粗估。锚点 = 最后一条 API 响应的 total_tokens，
    其后新增消息按 chars/2 粗估（中文密度保守值）。"""
    anchor_tokens: int = 0
    anchor_msg_count: int = 0
    compact_failures: int = 0
    breaker_open: bool = False

    def set_anchor(self, usage: dict, msg_count: int) -> None:
        total = usage.get("total_tokens") or (
            (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0))
        if total:
            self.anchor_tokens = int(total)
            self.anchor_msg_count = msg_count

    def estimate(self, messages: list[dict]) -> int:
        extra = sum(_msg_chars(m) for m in messages[self.anchor_msg_count:])
        return self.anchor_tokens + extra // 2

    def record_failure(self, policy: ContextPolicy) -> None:
        self.compact_failures += 1
        if self.compact_failures >= policy.max_compact_failures:
            self.breaker_open = True

    def record_success(self) -> None:
        self.compact_failures = 0

    def reset_after_compact(self, messages: list[dict]) -> None:
        """压缩改写了历史，旧锚点作废——退回纯粗估直到下一条真实 usage。"""
        self.anchor_tokens = 0
        self.anchor_msg_count = 0


def _msg_chars(m: dict) -> int:
    n = len(str(m.get("content") or ""))
    n += len(str(m.get("reasoning_content") or ""))
    for tc in m.get("tool_calls") or []:
        n += len(json.dumps(tc, ensure_ascii=False))
    return n


# ---------------------------------------------------------------- P0 工具结果瘦身

def persist_tool_result(session_dir: Path, tool_call_id: str, content: str) -> Path:
    """幂等落盘（同 id 只写一次）——多轮 replay 字节一致，前缀缓存持续命中。"""
    d = session_dir / "tool-results"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{_safe_id(tool_call_id)}.json"
    if not p.exists():
        p.write_text(content)
    return p


def _safe_id(s: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in s)[:80]


def slim_tool_content(session_dir: Path, tool_call_id: str, content: str,
                      *, project_dir: Path | None = None) -> str:
    """单工具结果超限 → 落盘 + 预览引用。回喂里给 read_file 可用的项目相对路径。"""
    if len(content) <= MAX_TOOL_RESULT_CHARS:
        return content
    p = persist_tool_result(session_dir, tool_call_id, content)
    ref = str(p.relative_to(project_dir)) if project_dir and p.is_relative_to(project_dir) \
        else str(p)
    return json.dumps({
        "persisted": ref,
        "note": f"结果 {len(content):,} 字符超限已落盘——需要细节时用 read_file 按需回读，"
                "不要整文件读回（读回即重新占上下文）",
        "preview": content[:PREVIEW_CHARS],
    }, ensure_ascii=False)


def cap_round_results(session_dir: Path, tool_msgs: list[dict],
                      *, project_dir: Path | None = None) -> list[dict]:
    """P0 聚合上限：单轮全部工具结果总量超限时，把最大的逐个落盘直到达标。"""
    total = sum(len(m["content"]) for m in tool_msgs)
    if total <= MAX_TOOL_RESULTS_PER_ROUND_CHARS:
        return tool_msgs
    by_size = sorted(range(len(tool_msgs)), key=lambda i: -len(tool_msgs[i]["content"]))
    for i in by_size:
        if total <= MAX_TOOL_RESULTS_PER_ROUND_CHARS:
            break
        m = tool_msgs[i]
        before = len(m["content"])
        p = persist_tool_result(session_dir, m["tool_call_id"] + "-agg", m["content"])
        ref = str(p.relative_to(project_dir)) if project_dir and p.is_relative_to(project_dir) \
            else str(p)
        m["content"] = json.dumps({
            "persisted": ref,
            "note": "本轮工具结果总量超限，此条已落盘（read_file 按需回读）",
            "preview": m["content"][:PREVIEW_CHARS],
        }, ensure_ascii=False)
        total -= before - len(m["content"])
    return tool_msgs


# ---------------------------------------------------------------- P2 microcompact

CLEARED_STUB = json.dumps({"note": "旧工具结果已清理（microcompact）——原文在 "
                                   "session/messages 归档或 tool-results/ 落盘，"
                                   "需要时 read_file 回读"}, ensure_ascii=False)


def microcompact(messages: list[dict], *, keep_recent: int) -> tuple[list[dict], int, int]:
    """清旧工具结果：保最近 keep_recent 条 tool 消息 + 全部对话文本。
    返回 (新列表, 清理条数, 清理字符数)——字符数用于锚点扣减（压缩后不重算全量）。"""
    tool_idx = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    to_clear = set(tool_idx[:-keep_recent] if keep_recent else tool_idx)
    cleared, cleared_chars = 0, 0
    out = []
    for i, m in enumerate(messages):
        content = str(m.get("content") or "")
        if i in to_clear and len(content) > len(CLEARED_STUB):
            cleared_chars += len(content) - len(CLEARED_STUB)
            m = {**m, "content": CLEARED_STUB}
            cleared += 1
        out.append(m)
    return out, cleared, cleared_chars


# ---------------------------------------------------------------- P3 autocompact

SUMMARY_PROMPT = """把到目前为止的全部对话压缩成一份接续工作用的结构化摘要。只输出摘要文本，
不调用工具。固定分节（每节都要有，没有就写"无"）：

1. 主要任务：这个会话在生产什么、锁定的 brief 要点；
2. 关键决策与理由：已拍板的创作/路由/返工决策（含被 Hook 拒绝后的修订结论）；
3. 已完成工作：已产出的文件与产物路径、已通过的门；
4. 错误与修复：踩过的 violations 和最终解法（避免重犯）;
5. 全部用户消息：逐条保留用户说过的每一句话（不许省略）；
6. 未决事项：还没过的门、待做的镜头/阶段；
7. 当前工作：压缩发生时正在做什么、做到哪一步；
8. 下一步：紧接着该干什么（一句话）。

注意：项目状态的唯一事实源是 film.json 与账本 events.ndjsonl——摘要不必复述可以从
文件读回的状态，把篇幅留给"为什么"（决策理由）而不是"是什么"。"""


def build_compacted_messages(messages: list[dict], summary: str,
                             archive_ref: str) -> list[dict]:
    """压缩后的会话 = system（若有）+ 摘要接续消息。"""
    out = [m for m in messages[:1] if m.get("role") == "system"]
    out.append({"role": "user", "content":
                "（上下文已压缩。以下是此前工作的结构化摘要；原始 transcript 已归档于 "
                f"{archive_ref}，需要逐字细节时用 read_file 回读。当前项目状态一律从 "
                "film.json 与账本恢复，不靠记忆。）\n\n" + summary +
                "\n\n继续任务。"})
    return out


def archive_transcript(session_dir: Path) -> Path:
    """压缩前把 messages.jsonl 原样归档（编号递增），供按需回读。"""
    n = 1
    while (session_dir / f"transcript-archive-{n}.jsonl").exists():
        n += 1
    dst = session_dir / f"transcript-archive-{n}.jsonl"
    src = session_dir / "messages.jsonl"
    if src.exists():
        dst.write_bytes(src.read_bytes())
    return dst
