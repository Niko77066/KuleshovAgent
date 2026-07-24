"""Producer 状态机（v1）：阶段词表对齐母仓 film-ir，转换 = 前置 Gate 清单。

v0→v1 的修正（2026-07-21）：film.json 的 meta.status 是唯一真相源（铁律 4），
其合法值由 film-ir models.STAGES 定义——本仓不再自造阶段词表。
v0 里的 hero_frames / awaiting_human_score 两个"阶段"降级为**转换门**：
- hero-frame 品味门 = 进入 audio 的前置门 judge.hero_frames（剧本定稿后、铺开生产前）；
- 人工分入库 = 进入 deliver 的前置门 human_score.recorded（唯一出口不变）。

门分两类，orchestrator 汇总成 green_gates 集合：
- film-ir 门：kuleshov-ir validate 输出的 gate id（refs / timeline.* / groups.arithmetic /
  slides.risk / baked.evidence / edit.transitions / style.contract.* ...），报告无 error 即绿；
- producer 门：本仓自实现（research.facts / narration.selfcheck / judge.* /
  capability.preflight / render.metrics / loudness / blackframe / human_score.recorded），
  每个 pass 必须挂证据文件，无证据判无效（roadmap #6）。
"""

from __future__ import annotations

# 与母仓 film-ir/src/film_ir/models.py STAGES 逐字一致
STAGES = (
    "brief", "research", "blueprint", "script", "audio", "storyboard",
    "anchors", "motion", "compose", "review", "deliver",
)

# 进入目标阶段前必须全绿的门
TRANSITION_GATES: dict[str, list[str]] = {
    "research": [],                                      # brief 落盘即可开工
    "blueprint": ["research.facts"],                     # 事实底座（带出处编号）在场
    "script": ["narration.selfcheck"],                   # 旁白人话自查过（linter+五维分）
    "audio": ["judge.hero_frames"],                      # 品味门 fail = 禁止铺开生产
    "storyboard": ["timeline.commitment", "audio.transcript_check", "caption_align"],
    "anchors": ["refs", "timeline.coverage", "groups.arithmetic", "slides.risk",
                "style.contract.plan", "capability.preflight", "style.visual_handle"],
    "motion": ["anchors.selected"],
    "compose": ["baked.evidence"],
    "review": ["edit.transitions", "compose.lint", "compose.layout"],
    # 2026-07-23 用户拍板：人工评分从出厂门降级为异步校准语料登记——成片直接发出，
    # 修改意见走返工回路；contract_violation 候审逻辑不变（仍禁 deliver）
    "deliver": ["render.metrics", "style.contract.render", "judge.final",
                "loudness", "blackframe"],
}

# 违约出厂通道：style.contract.* 有未清 error 时可停在 review 带标记候审，
# 但 review→deliver 被 contract_violation 阻断（用户裁决后清标）。
CONTRACT_VIOLATION_HALT_AT = "review"

# 返工回退入口（2026-07-24 用户拍板补缺口）：review/deliver 期发现动效/合同/媒体缺口时，
# 允许回退到这些生产阶段重做——账本里 review→compose 返工本就是设计预期（见 fixtures），
# 此前 can_advance 只许 +1 前进把这条路堵死了。回退不设前置门（返工是"重做"，前向门在
# 再次推进时照常复检）；只放行受控入口，不许乱跳。
REWORK_TARGETS = frozenset({"storyboard", "motion", "compose"})


def stale_gates_after(target: str) -> set[str]:
    """返工回退到 target 后必须重新实测的下游门（target 之后所有阶段的前置门并集）。

    铁律 3：pass 挂的是对**当时产物**的实测证据——返工重做产物后，旧 pass 对新产物
    不成立。film-ir 门每次推进都由 validate 现算（无陈旧问题）；本集合供调用方作废
    账本门（写 stale 记录），确保前向再推进时由重做的实测重新产生 pass。"""
    idx = STAGES.index(target)
    out: set[str] = set()
    for s in STAGES[idx + 1:]:
        out.update(TRANSITION_GATES.get(s, []))
    return out


def can_advance(current: str, target: str, green_gates: set[str]) -> tuple[bool, list[str]]:
    """纯函数：状态推进/返工回退的唯一入口。前进=目标阶段前置门全绿；回退=受控返工。"""
    if current not in STAGES or target not in STAGES:
        return False, [f"未知阶段 {current!r} → {target!r}"]
    ci, ti = STAGES.index(current), STAGES.index(target)
    if ti < ci:
        # 返工回退：只放行受控生产阶段（防乱跳/thrash）；回退无前置门
        if target in REWORK_TARGETS:
            return True, []
        return False, [f"非法回退 {current} → {target}"
                       f"（返工只回 {sorted(REWORK_TARGETS)}）"]
    if ti != ci + 1:
        return False, [f"非法跳转 {current} → {target}（只许逐阶段推进或受控返工）"]
    missing = [g for g in TRANSITION_GATES.get(target, []) if g not in green_gates]
    return not missing, missing
