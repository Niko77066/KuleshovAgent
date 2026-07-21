"""Producer 状态机骨架（v0）：阶段转换 = 前置 Gate 清单，跑不过不许转。

MVP 阶段这只是母仓 film-ir 门套件的调度表——真正的校验逻辑在
kuleshov-film-ir（依赖引入，不复制）。此文件的价值是把"哪个转换要过哪些门"
写成数据，让状态转换本身不可被推理执行器绕过。
"""

from __future__ import annotations

# 十阶段 + 评委/人工分两道出口闸（较母仓 M0 新增 hero_frames 与 awaiting_human_score）
STAGES = (
    "brief", "research", "script", "hero_frames", "audio", "storyboard",
    "anchors", "motion", "compose", "review", "awaiting_human_score", "delivered",
)

# 阶段 → 进入该阶段前必须全绿的门（gate id 对应母仓 film-ir gates + judge/评分登记）
TRANSITION_GATES: dict[str, list[str]] = {
    "hero_frames": ["refs", "narration.selfcheck"],
    "audio": ["judge.hero_frames"],                    # 品味门 fail = 禁止铺开生产
    "storyboard": ["timeline.commitment"],
    "anchors": ["timeline.coverage", "groups.arithmetic", "slides.risk",
                "style.contract.plan", "capability.preflight"],
    "motion": ["anchors.selected"],
    "compose": ["baked.evidence"],
    "review": ["edit.transitions"],
    "awaiting_human_score": ["render.metrics", "style.contract.render",
                             "judge.final", "loudness", "blackframe"],
    "delivered": ["human_score.recorded"],             # 人工分入库是 delivered 的唯一门
}

# 违约出厂通道：style.contract.* 有未清 error 时可停在 review 带标记候审，
# 但 awaiting_human_score→delivered 被 contract_violation 阻断（用户裁决后清标）。
CONTRACT_VIOLATION_HALT_AT = "review"


def can_advance(current: str, target: str, green_gates: set[str]) -> tuple[bool, list[str]]:
    """纯函数：目标阶段的前置门是否全绿。Producer 唯一的状态推进入口。"""
    if STAGES.index(target) != STAGES.index(current) + 1:
        return False, [f"非法跳转 {current} → {target}（只许逐阶段推进）"]
    missing = [g for g in TRANSITION_GATES.get(target, []) if g not in green_gates]
    return not missing, missing
