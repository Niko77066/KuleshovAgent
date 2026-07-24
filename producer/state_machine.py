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


def can_advance(current: str, target: str, green_gates: set[str]) -> tuple[bool, list[str]]:
    """纯函数：目标阶段的前置门是否全绿。Producer 唯一的状态推进入口。"""
    if current not in STAGES or target not in STAGES:
        return False, [f"未知阶段 {current!r} → {target!r}"]
    if STAGES.index(target) != STAGES.index(current) + 1:
        return False, [f"非法跳转 {current} → {target}（只许逐阶段推进）"]
    missing = [g for g in TRANSITION_GATES.get(target, []) if g not in green_gates]
    return not missing, missing
