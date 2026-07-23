"""§5.2 七门逐门验证：构造违规用例必须被拒（迁移清单 #5 验收）。"""

import json
from pathlib import Path

from producer.hooks import pre


def codes(v):
    return {x["code"] for x in v}


# 门 1：Rule Zero
def test_rule_zero_rejects_unknown_shot():
    v = pre.rule_zero([{"id": "s01"}], [], "s99", kind="shot")
    assert codes(v) == {"RULE_ZERO"}
    assert pre.rule_zero([{"id": "s01"}], [], "s01", kind="shot") == []


# 门 2：预算预留
def test_budget_reservation_rejects_over_cap(tmp_path):
    r = pre.BudgetReservations(tmp_path)
    assert r.reserve("a", 3.0, cap_usd=10.0, spent_usd=5.0) == []
    v = r.reserve("b", 3.0, cap_usd=10.0, spent_usd=5.0)   # 5+3+3 > 10
    assert codes(v) == {"BUDGET_RESERVATION"}
    r.settle("a")                                           # 冲销后放行
    assert r.reserve("b", 3.0, cap_usd=10.0, spent_usd=5.0) == []
    r.settle("nonexistent")                                 # settle 幂等


# 门 3：档位活体白名单
def test_tier_whitelist_rejects_unverified(tmp_path, monkeypatch):
    monkeypatch.setattr(pre, "TIER_LIVENESS_FILE", tmp_path / "liveness.json")
    v = pre.tier_whitelisted("seedance", "fast", dry_run=False)
    assert codes(v) == {"TIER_NOT_LIVE"}
    assert pre.tier_whitelisted("seedance", "fast", dry_run=True) == []   # dry-run 不花钱
    (tmp_path / "liveness.json").write_text(json.dumps(
        {"seedance:fast": {"verified_at": "2026-07-22T00:00:00+00:00"}}))
    assert pre.tier_whitelisted("seedance", "fast", dry_run=False) == []


# 门 4：时长/画幅
def test_provider_bounds():
    assert codes(pre.provider_bounds("seedance", duration_s=20)) == {"DURATION_BOUNDS"}
    assert codes(pre.provider_bounds("seedance", duration_s=4.5)) == {"DURATION_BOUNDS"}
    assert codes(pre.provider_bounds("seedance", aspect="2:1")) == {"ASPECT_BOUNDS"}
    assert pre.provider_bounds("seedance", duration_s=10, aspect="16:9") == []


# 门 5：engine_prompt 在场
def test_engine_prompt_required():
    assert codes(pre.engine_prompt_present("seedance", None)) == {"ENGINE_PROMPT_MISSING"}
    assert codes(pre.engine_prompt_present("collage_broll", "  ")) == {"ENGINE_PROMPT_MISSING"}
    assert pre.engine_prompt_present("seedance", "slow dolly in") == []
    assert pre.engine_prompt_present("hyperframes", None) == []   # 声明型不需要


# 门 5b：collage 首尾帧纪律（ai-privacy-news 事故：collage_broll 纯 t2v→照相写实）
_COLLAGE_CONTRACT = {"plan": {"voices": {"collage_broll": {"craft": {
    "protocol": "assemble_from_empty",
    "requires_keyframes": ["first_frame", "last_frame"]}}}}}


def test_collage_craft_requires_keyframes():
    # 纯 t2v（无首尾帧）→ 拒
    assert codes(pre.collage_craft("collage_broll", {"engine_prompt": "x"},
                                   _COLLAGE_CONTRACT)) == {"COLLAGE_CRAFT_MISSING"}
    # 缺一帧也拒
    assert codes(pre.collage_craft("collage_broll", {"first_frame": "s03_first"},
                                   _COLLAGE_CONTRACT)) == {"COLLAGE_CRAFT_MISSING"}
    # 首尾帧齐 → 放行
    assert pre.collage_craft("collage_broll",
        {"first_frame": "s03_empty", "last_frame": "s03_collage"}, _COLLAGE_CONTRACT) == []
    # 非 collage 声部不受影响
    assert pre.collage_craft("seedance", {}, _COLLAGE_CONTRACT) == []
    # 合同未声明 craft → 零启用（向后兼容）
    assert pre.collage_craft("collage_broll", {}, {"plan": {"voices": {"collage_broll": {}}}}) == []
    assert pre.collage_craft("collage_broll", {}, {}) == []
    assert pre.collage_craft("collage_broll", None, None) == []


def test_collage_craft_active_in_research_dossier_contract():
    """回归护栏：shipped 的 research-dossier 合同必须真的把该纪律打开
    （防止有人日后删掉 craft 块又让纯 t2v 拼贴溜过去）。"""
    c = json.loads((Path(pre.REPO_ROOT) / "contracts" / "styles"
                    / "research-dossier.contract.json").read_text())
    assert codes(pre.collage_craft("collage_broll", {"engine_prompt": "x"}, c)) \
        == {"COLLAGE_CRAFT_MISSING"}
    assert pre.collage_craft("collage_broll",
        {"first_frame": "a", "last_frame": "b"}, c) == []


# 门 5d：pixel 锚点+慢组装（像素"套皮"两家共栽 + 无锚点照相写实漂移）
_PIXEL_CONTRACT = {"plan": {"traits": {"pixel_narrative": {"craft": {
    "protocol": "pixel_anchor_assembly",
    "requires_anchor_refs": 1, "min_gen_duration_s": 10}}}}}


def test_pixel_craft_requires_anchor_and_slow_assembly():
    # seedance 镜未声明 pixel_narrative → 默认计入：缺锚点 + 5s 快组装 → 双拒
    v = pre.pixel_craft("seedance", {}, [], 5, _PIXEL_CONTRACT)
    assert codes(v) == {"PIXEL_CRAFT_MISSING"} and len(v) == 2
    # 显式声明 true 同判
    assert len(pre.pixel_craft("seedance", {"pixel_narrative": True}, [], 5,
                               _PIXEL_CONTRACT)) == 2
    # 锚点齐 + 10s 慢组装 → 放行
    assert pre.pixel_craft("seedance", {"pixel_narrative": True}, ["px_hero01"], 10,
                           _PIXEL_CONTRACT) == []
    # 显式 false = 非像素叙事镜，豁免
    assert pre.pixel_craft("seedance", {"pixel_narrative": False}, [], 5,
                           _PIXEL_CONTRACT) == []
    # 非 seedance provider 不受影响
    assert pre.pixel_craft("collage_broll", {}, [], 5, _PIXEL_CONTRACT) == []
    # 合同未声明 craft → 零启用（research-dossier/whiteboard 不受影响）
    assert pre.pixel_craft("seedance", {}, [], 5, {}) == []
    assert pre.pixel_craft("seedance", {}, [], 5,
                           {"plan": {"traits": {"pixel_narrative": {}}}}) == []


def test_pixel_craft_active_in_pixel_explainer_contract():
    """回归护栏：shipped 的 pixel-explainer 合同必须真把该门打开。"""
    c = json.loads((Path(pre.REPO_ROOT) / "contracts" / "styles"
                    / "pixel-explainer.contract.json").read_text())
    v = pre.pixel_craft("seedance", {}, [], 5, c)
    assert codes(v) == {"PIXEL_CRAFT_MISSING"} and len(v) == 2
    assert pre.pixel_craft("seedance", {}, ["px01"], 10, c) == []


# 门 5c：document 文件精读 chrome（ai-privacy-news 事故：voice=document 退化成纯文字卡）
_DOC_CONTRACT = {"plan": {"voices": {"document": {"craft": {
    "form": "document_chrome", "requires_markers": ["docbody"]}}}}}
_DOC_SHOTS = [
    {"id": "s02_case_doc", "source": {"params": {"voice": "document"}}},
    {"id": "s05_line", "source": {"params": {"voice": "typography"}}},
]


def test_document_craft_requires_chrome():
    # 纯文字卡（无 .docbody）→ 拒；typography 镜(s05)不受影响
    plain = '<section id="s02" class="clip"><div class="card">x</div></section>' \
            '<section id="s05" class="clip"><div class="content">y</div></section>'
    v = pre.document_craft(_DOC_SHOTS, plain, _DOC_CONTRACT)
    assert codes(v) == {"DOCUMENT_CRAFT_MISSING"}
    assert [x["path"] for x in v] == ["s02_case_doc"]     # 只判 document 镜
    # 走了 .docbody 文件精读 → 放行
    good = '<section id="s02" class="clip"><div class="docbody">逐字来源文本</div></section>' \
           '<section id="s05" class="clip"><div class="content">y</div></section>'
    assert pre.document_craft(_DOC_SHOTS, good, _DOC_CONTRACT) == []
    # compose 缺该镜 section → 拒
    assert codes(pre.document_craft(_DOC_SHOTS, '<section id="s05"></section>', _DOC_CONTRACT)) \
        == {"DOCUMENT_CRAFT_MISSING"}
    # 合同未声明 craft → 零启用（向后兼容）
    assert pre.document_craft(_DOC_SHOTS, plain, {}) == []
    assert pre.document_craft(_DOC_SHOTS, plain, {"plan": {"voices": {"document": {}}}}) == []


def test_document_craft_active_in_research_dossier_contract():
    """回归护栏：shipped 合同必须真把该门打开（防日后删 craft 块又让纯文字卡溜过去）。"""
    c = json.loads((Path(pre.REPO_ROOT) / "contracts" / "styles"
                    / "research-dossier.contract.json").read_text())
    shots = [{"id": "s02_case_doc", "source": {"params": {"voice": "document"}}}]
    assert codes(pre.document_craft(shots, '<section id="s02"><div class="card">x</div></section>', c)) \
        == {"DOCUMENT_CRAFT_MISSING"}
    assert pre.document_craft(shots, '<section id="s02"><div class="docbody">t</div></section>', c) == []


# 门 6：风格×选题兼容
def test_style_topic_incompatible():
    v = pre.style_topic_compat("research-dossier", ["realistic_person_reenactment"])
    assert codes(v) == {"STYLE_TOPIC_INCOMPATIBLE"}
    assert pre.style_topic_compat("research-dossier", ["evidence_investigation"]) == []
    v = pre.style_topic_compat("pixel-explainer", ["portrait_replication"])
    assert codes(v) == {"STYLE_TOPIC_INCOMPATIBLE"}


def test_style_pack_unusable():
    assert codes(pre.style_pack_usable("no-such-pack")) == {"STYLE_PACK_UNUSABLE"}
    assert pre.style_pack_usable("whiteboard-generalist") == []


# 门 7：幂等
def test_idempotency(tmp_path):
    k1 = pre.idempotency_key("f", "s01", "dolly in", "fast", ["hero01"])
    k2 = pre.idempotency_key("f", "s01", "dolly in", "fast", ["hero01"])
    k3 = pre.idempotency_key("f", "s01", "dolly OUT", "fast", ["hero01"])
    assert k1 == k2 != k3
    art = tmp_path / "s01.mp4"
    assert not pre.idempotent_skip(tmp_path, k1, art)         # 无产物不跳
    art.write_bytes(b"x")
    assert not pre.idempotent_skip(tmp_path, k1, art)         # 无账不跳
    (tmp_path / "events.ndjsonl").write_text(json.dumps(
        {"kind": "gen_completed", "idempotency_key": k1}) + "\n")
    assert pre.idempotent_skip(tmp_path, k1, art)             # 键命中+产物在场=跳过
    assert not pre.idempotent_skip(tmp_path, k3, art)
