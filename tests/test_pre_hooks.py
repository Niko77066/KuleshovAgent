"""§5.2 七门逐门验证：构造违规用例必须被拒（迁移清单 #5 验收）。"""

import json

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
