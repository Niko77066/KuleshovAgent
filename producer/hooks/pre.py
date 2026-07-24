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
| collage 首尾帧纪律 | ai-privacy-news 事故（collage_broll 纯 t2v→照相写实） |
| document 文件精读 chrome | ai-privacy-news 事故（voice=document 退化成纯文字卡；compose 阶段判） |
| pixel 锚点+慢组装 | 像素"套皮"两家共栽（空调 DEBT / ac-26c）+ 无锚点照相写实漂移（与 collage 同源） |
| 风格×选题兼容 | 哈兰德 #3（写实真人×版权墙） |
| 幂等 | 网关 #9（重跑白烧 $2.7/镜 + 非法状态转移） |
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TIER_LIVENESS_FILE = REPO_ROOT / "runtime" / "tier_liveness.json"

# provider 本地边界（时长/画幅），网关前先拦
PROVIDER_BOUNDS = {
    "seedance": {"duration_s": (4, 15), "duration_int": True,
                 "aspects": ("16:9", "9:16", "1:1", "4:3", "21:9")},
}
# 三档恢复（2026-07-23 二次拍板：grain 凭据下三档全可见，"网关不通"实为 key 分组问题）。
# 白名单仍逐档活体验证（tier_whitelisted），无兜底默认档。
SEEDANCE_TIERS = ("quality", "fast", "mini")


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


# ------------------------------------------------ 门 5b：collage 首尾帧纪律

def collage_craft(provider: str, params: dict | None,
                  style_contract: dict | None) -> list[dict]:
    """collage_broll 声部必须走 assemble-from-empty 首尾帧协议——空色场首帧 +
    GPT-Image-2 halftone 纸拼贴静帧尾帧，Seedance 首尾帧插值组装（collage-broll Gate3）。

    ai-privacy-news 事故根因：s03/s06/s09 路由 collage_broll，却直喂 seedance t2v
    （content 只挂弱条件 reference_image），出成照相写实文件柜、anchors 零拼贴静帧；
    而 render.min_video_elements 只数 <video> 个数照样全绿——**数存在 ≠ 数工艺**。
    风格包的招牌声部就这样静默退化成通用画面，且烧了真钱才被看见。

    数据驱动：仅当风格合同为该声部声明 craft.protocol=assemble_from_empty 才启用，
    未声明的包/声部零影响（向后兼容）。花钱前拦——错静帧重生一张图 ≪ 重跑一条 $2.7 视频。
    """
    if provider != "collage_broll":
        return []
    voices = ((style_contract or {}).get("plan") or {}).get("voices") or {}
    craft = (voices.get("collage_broll") or {}).get("craft") or {}
    if craft.get("protocol") != "assemble_from_empty":
        return []
    need = craft.get("requires_keyframes") or ["first_frame", "last_frame"]
    missing = [k for k in need if not (params or {}).get(k)]
    if missing:
        return [_v("COLLAGE_CRAFT_MISSING",
                   f"collage_broll 镜缺关键帧 {missing}——必须走 assemble-from-empty："
                   "generate_image 出 halftone 纸拼贴静帧作 last_frame + 空色场作 first_frame"
                   "（写进 shots[].source.params），再首尾帧生成；纯 t2v 出照相写实即风格合同"
                   "违约（collage-broll Gate3）。或把该镜改路由到能执行的声部 / 停点问人")]
    return []


# ------------------------------------------------ 门 5d：pixel 锚点 + 慢组装

def pixel_craft(provider: str, params: dict | None, anchor_refs: list[str],
                gen_duration_s: float, style_contract: dict | None,
                engine_prompt: str | None = None) -> list[dict]:
    """Seedance 镜工艺门：图先行（image→video）+ 全片单一风格 + 慢组装（花钱前拦）。

    2026-07-24 用户拍板收紧（dvorak 片实测三症）：
    1. **图先行不可豁免**：生成方式固定"先 image2 生图（gpt_image 锚点）→ 再 seedance2
       生视频"。此前 `pixel_narrative:false` 可豁免锚点门，EP 借此翻标记绕过（dvorak
       s02/s04/s06 翻 false、s07/s10 挂 True 却零锚也放行）。现改为：合同声明
       image_first=true 时，**任何** seedance 镜都必须挂锚点，与 pixel_narrative 标记无关。
    2. **全片单一风格**：合同 style_lock.require/forbid 逐镜执法——engine_prompt 必须含
       require 词、禁含 forbid 词（cinematic/photoreal/paper-cut/collage 混用是 dvorak
       "拼贴风+像素风+写实手混搭"的根因；评委反模式"AI光泽不缝合"）。
    3. **慢组装**：min_gen_duration_s 下限不变。

    数据驱动：合同声明 plan.traits.pixel_narrative.craft.protocol=pixel_anchor_assembly
    **或** craft.image_first=true 即启用（评审补洞：research-dossier/whiteboard 的
    assemble_from_empty / image_first_assembly 块此前无门消费=死配置，声明了却不执法）。
    """
    if provider != "seedance":
        return []
    traits = ((style_contract or {}).get("plan") or {}).get("traits") or {}
    craft = (traits.get("pixel_narrative") or {}).get("craft") or {}
    image_first = bool(craft.get("image_first"))
    if craft.get("protocol") != "pixel_anchor_assembly" and not image_first:
        return []
    p = params or {}
    pn = p.get("pixel_narrative")
    # 图先行开启时：豁免通道关闭（翻 false 也拦）；未开启时沿用旧口径（显式 false 豁免）
    if not image_first and pn is not True and "pixel_narrative" in p:
        return []
    v = []
    need_refs = int(craft.get("requires_anchor_refs") or 1)
    if len(anchor_refs or []) < need_refs:
        v.append(_v("PIXEL_CRAFT_MISSING",
                    f"seedance 镜缺锚点参照（anchor_refs {len(anchor_refs or [])} < {need_refs}）"
                    "——生成方式固定图先行：先 generate_image 出像素静帧锚（零文字）挂进"
                    " shots[].anchor_refs，再 seedance 生视频；无锚点=照相写实漂移（用户 0724 拍板不可豁免）"))
    min_dur = float(craft.get("min_gen_duration_s") or 10)
    if gen_duration_s < min_dur:
        v.append(_v("PIXEL_CRAFT_MISSING",
                    f"seedance 镜生成时长 {gen_duration_s:g}s < {min_dur:g}s——慢组装是工艺下限"
                    "（母仓实测 5s 会被打回『太快』）；拉长 storyboard 槽位或改判非像素声部"))
    return v


# 生成镜可选风格档（三链路架构，2026-07-24 用户拍板）：新闻=collage / 知识讲解=pixel /
# 空白包二选一。词表内建，合同 plan.style_lock 只需声明 profiles 名单 + default（可省=须选）。
STYLE_PROFILES: dict[str, dict] = {
    "pixel": {
        "require": ["pixel"],
        "forbid": ["cinematic", "photoreal", "photo-real", "photorealistic", "collage",
                   "cut-out", "cutout", "halftone", "paper-cut", "papercut",
                   "3d render", "octane", "realistic", "live-action", "live action"],
    },
    "collage": {
        "require": ["collage"],
        "forbid": ["pixel-art", "pixel art", "voxel", "8-bit", "8 bit",
                   "cinematic", "photoreal", "photo-real", "photorealistic",
                   "3d render", "octane", "realistic", "live-action", "live action"],
    },
}


def style_consistency(provider: str, params: dict | None, style_contract: dict | None,
                      style_notes: dict | None, engine_prompt: str | None = None) -> list[dict]:
    """全片生成镜**单一风格**锁（seedance/collage_broll/image_motion 通用；花钱前拦）。

    三链路（2026-07-24 用户拍板）：
    - 新闻片 research-dossier：default=collage（固定）；
    - 知识讲解 pixel-explainer：default=pixel（固定）；
    - 空白 whiteboard-generalist：profiles=[pixel,collage] 无 default——**同片单一**，须先写
      meta.style_notes.generated_style 选定，再生成。
    实拍视频/HTML 不受此锁（真素材 + 排版本就不是生成风格）；本锁只管**生成画面**别串味
    （dvorak 片 cinematic+paper-cut+collage+pixel 混搭 = 评委『AI光泽不缝合』根因）。
    """
    if provider not in ("seedance", "collage_broll", "image_motion"):
        return []
    lock = ((style_contract or {}).get("plan") or {}).get("style_lock") or {}
    allowed = lock.get("profiles") or []
    if not allowed:
        return []                                   # 该包未声明生成风格锁（向后兼容）
    chosen = (style_notes or {}).get("generated_style") or lock.get("default")
    if not chosen:
        return [_v("STYLE_LOCK",
                   f"本片未选定生成风格（可选 {list(allowed)}，同片单一）——先写"
                   " meta.style_notes.generated_style 再生成（空白包必须显式选一种）")]
    if chosen not in allowed or chosen not in STYLE_PROFILES:
        return [_v("STYLE_LOCK",
                   f"generated_style={chosen!r} 不在本包可选 {list(allowed)}")]
    if chosen == "pixel" and provider == "collage_broll":
        # 结构性矛盾（评审补洞）：collage_broll 的工艺就是拼贴首尾帧插值，其 prompt
        # 必含 collage 词——pixel 风格下按词表逐词纠缠只会让 EP 空转。直接给确定性指路。
        return [_v("STYLE_LOCK",
                   "pixel 风格下禁用 collage_broll 声部（其工艺即拼贴）——"
                   "该镜改走 seedance（像素锚点组装）或 image_motion，"
                   "或全片改选 collage 风格（meta.style_notes.generated_style）")]
    prof = STYLE_PROFILES[chosen]
    ep = (engine_prompt or (params or {}).get("engine_prompt") or "").lower()
    if not ep:
        return []
    v = []
    miss = [w for w in prof["require"] if w.lower() not in ep]
    if miss:
        v.append(_v("STYLE_LOCK",
                    f"engine_prompt 缺 {chosen} 风格必含词 {miss}——全片生成镜须统一 {chosen} 风"))
    hit = [w for w in prof["forbid"] if w.lower() in ep]
    if hit:
        v.append(_v("STYLE_LOCK",
                    f"engine_prompt 含 {chosen} 风格禁用词 {hit}——与全片 {chosen} 风串味"
                    "（混风=评委『AI光泽不缝合』根因）"))
    return v


# ------------------------------------------------ 门 5c：document 文件精读 chrome

def _shot_section(html: str, shot_id: str) -> str | None:
    """把某镜的 compose 片段切出来。compose section id 用短前缀（s02），IR shot id 用长名
    （s02_case_doc）——按 s\\d+ 前缀对齐：取 id="<prefix>[">-_] 起点到下一个 id="s\\d 边界。"""
    m = re.match(r"(s\d+)", shot_id or "")
    if not m:
        return None
    start = re.search(r'id="' + m.group(1) + r'["\-_]', html or "")
    if not start:
        return None
    nxt = re.search(r'id="s\d', html[start.end():])
    return html[start.start(): start.end() + nxt.start()] if nxt else html[start.start():]


def document_craft(shots: list[dict], compose_html: str,
                   style_contract: dict | None) -> list[dict]:
    """document 声部镜必须走文件精读 chrome（.docbody 复现来源：浏览器/公文框 + 逐字文本 +
    source_url），不能退化成纯文字版式卡（§5「本包核心」+ §6 头号反模式「该读文件却在摆字」）。

    ai-privacy-news 事故：s02/s04/s07/s08 IR 声明 voice=document 且带真 source_url，却在
    compose 里全渲成 .card（0 处 .docbody）——IR 数据对、compose 工艺退化，无门交叉核验。
    与 collage 同源漏洞（数存在≠数工艺）。声明型无付费生成，故在 compose 阶段判（compose.lint
    门，退出码 1 禁出厂）——全自动，不插人工确认。

    数据驱动：仅当风格合同为 document 声部声明 craft.form=document_chrome 才启用。
    """
    voices = ((style_contract or {}).get("plan") or {}).get("voices") or {}
    craft = (voices.get("document") or {}).get("craft") or {}
    if craft.get("form") != "document_chrome":
        return []
    markers = craft.get("requires_markers") or ["docbody"]
    out = []
    for s in shots or []:
        params = (s.get("source") or {}).get("params") or {}
        if params.get("voice") != "document":
            continue
        sid = s.get("id", "?")
        section = _shot_section(compose_html or "", sid)
        if section is None:
            out.append(_v("DOCUMENT_CRAFT_MISSING",
                          f"{sid} 声明 voice=document，compose 里找不到对应 section", sid))
        elif not any(m in section for m in markers):
            out.append(_v("DOCUMENT_CRAFT_MISSING",
                          f"{sid} 是 document 声部却退化成纯文字卡：compose section 无 {markers}"
                          "（文件精读 chrome）——§5 本包核心/§6 头号反模式「该读文件却在摆字」。"
                          "用 .docbody 复现来源（浏览器/公文框 + 逐字文本 + source_url），或改 voice 声明", sid))
    return out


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
