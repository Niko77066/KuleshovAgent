"""Pre-Hook 机械硬门清单（spec v2 §5.2 [不变式]）。

Hook 只读结构化输入与 validator violations，不读自然语言辩护。
Agent 声明仅建议，不设代码兜底默认值——缺参数 = 拒，不代填档位。
每门返回 violations 列表（空 = 放行）；拒绝时调用方原样回喂，Agent 修订重来
（≤3 轮后停点问人）。

| 门 | 教训来源 |
|---|---|
| Rule Zero | 母仓实证：先写 IR 再花钱 |
| 预算预留 | v0 欠账（budget_guard 形同虚设） |
| 档位活体白名单 | 哈兰德 #1/#2（fast/mini 网关 404，默认 fast 兜底炸片） |
| 时长/画幅 | provider 边界本地先拦 |
| engine_prompt 在场 | 3.5 分片根因（中文意图直喂引擎） |
| 风格×选题兼容 | 哈兰德 #3（写实真人×版权墙） |
| 幂等 | 网关 #9（重跑白烧 $2.7/镜 + 非法状态转移） |
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TIER_LIVENESS_FILE = REPO_ROOT / "runtime" / "tier_liveness.json"

# provider 本地边界（时长/画幅），网关前先拦
PROVIDER_BOUNDS = {
    "seedance": {"duration_s": (4, 15), "duration_int": True,
                 "aspects": ("16:9", "9:16", "1:1", "4:3", "21:9")},
}
SEEDANCE_TIERS = ("quality",)   # 仅 quality（2026-07-23 拍板：fast/mini 网关不通，从工具面删除）


def _v(code: str, message: str, path: str | None = None) -> dict:
    out = {"code": code, "message": message}
    if path:
        out["path"] = path
    return out


# ---------------------------------------------------------------- 门 1：Rule Zero

def rule_zero(ir_shots: list[dict], ir_anchors: list[dict], target_id: str,
              kind: str = "shot") -> list[dict]:
    """生成动作必须对应 IR 已有条目，查无即拒（先写 IR，再花钱）。"""
    pool = ir_shots if kind == "shot" else ir_anchors
    if not any(x.get("id") == target_id for x in pool):
        return [_v("RULE_ZERO", f"{kind} {target_id!r} 不在 film.json——先写 IR 再花钱", target_id)]
    return []


# ---------------------------------------------------------------- 门 2：预算预留

class BudgetReservations:
    """预留台账：花钱前 reserve(cost_est)，预留+已花>cap 即拒；Post-Hook 以实际成本冲销。

    状态活在文件里（<project>/budget-reservations.json）——中断恢复后预留不蒸发。
    """

    def __init__(self, project: Path):
        self.path = Path(project) / "budget-reservations.json"

    def _load(self) -> dict:
        if self.path.is_file():
            return json.loads(self.path.read_text())
        return {"open": {}}

    def _save(self, data: dict) -> None:
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=1))

    def open_total(self) -> float:
        return sum(self._load()["open"].values())

    def reserve(self, key: str, cost_est: float, *, cap_usd: float,
                spent_usd: float) -> list[dict]:
        data = self._load()
        projected = spent_usd + sum(data["open"].values()) + cost_est
        if projected > cap_usd:
            return [_v("BUDGET_RESERVATION",
                       f"预留被拒：已花 ${spent_usd:.2f} + 在途预留 "
                       f"${sum(data['open'].values()):.2f} + 本次估算 ${cost_est:.2f} "
                       f"= ${projected:.2f} > 上限 ${cap_usd:.2f}", key)]
        data["open"][key] = cost_est
        self._save(data)
        return []

    def settle(self, key: str) -> None:
        """冲销：实际成本由 Post-Hook 入账（ledger.cost），这里只释放预留。幂等。"""
        data = self._load()
        data["open"].pop(key, None)
        self._save(data)


# ---------------------------------------------------------------- 门 3：档位活体白名单

def load_tier_liveness() -> dict:
    if TIER_LIVENESS_FILE.is_file():
        return json.loads(TIER_LIVENESS_FILE.read_text())
    return {}


def tier_whitelisted(provider: str, tier_or_model: str, *, dry_run: bool) -> list[dict]:
    """路由到未活体验证的档位即拒，不设兜底默认档（哈兰德 #1/#2）。

    白名单 = runtime/tier_liveness.json：{"seedance:fast": {"verified_at":…, "evidence":…}}
    由活体预检真出片后登记（capabilities.verify_tier）。dry-run 用占位产物不花钱，放行。
    """
    if dry_run:
        return []
    key = f"{provider}:{tier_or_model}"
    entry = load_tier_liveness().get(key)
    if not entry or not entry.get("verified_at"):
        return [_v("TIER_NOT_LIVE",
                   f"档位 {key} 未经活体验证（tier_liveness.json 无记录）——"
                   "开工前跑活体预检真出一片，或改路由已验证档位；不设兜底默认档", key)]
    return []


# ---------------------------------------------------------------- 门 4：时长/画幅

def provider_bounds(provider: str, *, duration_s: float | None = None,
                    aspect: str | None = None) -> list[dict]:
    b = PROVIDER_BOUNDS.get(provider)
    if not b:
        return []
    v = []
    if duration_s is not None:
        lo, hi = b["duration_s"]
        if b.get("duration_int") and float(duration_s) != int(duration_s):
            v.append(_v("DURATION_BOUNDS", f"{provider} duration 必须整数，收到 {duration_s}"))
        if not (lo <= duration_s <= hi):
            v.append(_v("DURATION_BOUNDS", f"{provider} duration {duration_s} 出界 [{lo},{hi}]"))
    if aspect is not None and aspect not in b["aspects"]:
        v.append(_v("ASPECT_BOUNDS", f"{provider} 不支持画幅 {aspect}（{b['aspects']}）"))
    return v


# ---------------------------------------------------------------- 门 5：engine_prompt 在场

def engine_prompt_present(provider: str, engine_prompt: str | None) -> list[dict]:
    """生成镜头缺引擎提示词即拒——禁中文意图直喂引擎（3.5 分片根因）。"""
    if provider in ("seedance", "collage_broll", "image_motion") and not (engine_prompt or "").strip():
        return [_v("ENGINE_PROMPT_MISSING",
                   f"{provider} 镜头缺 engine_prompt（seedance.md 提示词纪律）——"
                   "禁拿中文意图直喂引擎")]
    return []


# ---------------------------------------------------------------- 门 6：风格×选题兼容

def style_topic_compat(style_pack: str, topic_flags: list[str]) -> list[dict]:
    """brief 定稿前跑合同声明的 incompatible_topics 硬判，冲突即拒并给改道选项（哈兰德 #3）。"""
    contract_f = REPO_ROOT / "contracts" / "styles" / f"{style_pack}.contract.json"
    if not contract_f.is_file():
        return [_v("STYLE_PACK_UNUSABLE",
                   f"风格包 {style_pack} 无合同（contracts/styles/{style_pack}.contract.json）"
                   "——双件套缺任一侧该包不可用")]
    contract = json.loads(contract_f.read_text())
    bad = sorted(set(contract.get("incompatible_topics") or []) & set(topic_flags or []))
    if bad:
        return [_v("STYLE_TOPIC_INCOMPATIBLE",
                   f"风格包 {style_pack} 与选题标记冲突：{bad}——改道其他风格包或改写选题"
                   "（真人题材只允许符号化角色/叙事替身）")]
    return []


def style_pack_usable(style_pack: str) -> list[dict]:
    """双件套在场性：skills/styles/<id>/SKILL.md + contracts/styles/<id>.contract.json。"""
    skill = REPO_ROOT / "skills" / "styles" / style_pack / "SKILL.md"
    contract = REPO_ROOT / "contracts" / "styles" / f"{style_pack}.contract.json"
    missing = [str(p.relative_to(REPO_ROOT)) for p in (skill, contract) if not p.is_file()]
    if missing:
        return [_v("STYLE_PACK_UNUSABLE",
                   f"风格包 {style_pack} 双件套缺失 {missing}——unusable，禁止开工")]
    return []


# ---------------------------------------------------------------- 门 7：幂等

def idempotency_key(film: str, shot_id: str, engine_prompt: str, tier: str,
                    anchors: list[str]) -> str:
    blob = json.dumps([film, shot_id, engine_prompt, tier, sorted(anchors or [])],
                      ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def idempotent_skip(project: Path, key: str, artifact: Path) -> bool:
    """键命中且产物在场即跳过，禁重付。键的登记由 Post-Hook 写 gen_completed 事件。"""
    ledger_f = Path(project) / "events.ndjsonl"
    if not artifact.is_file() or not ledger_f.is_file():
        return False
    for line in ledger_f.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("kind") == "gen_completed" and rec.get("idempotency_key") == key:
            return True
    return False
