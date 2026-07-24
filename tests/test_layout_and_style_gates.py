"""版式门 fail-closed + 生成镜风格锁的评审补洞回归（2026-07-24 PR #21 评审）。

评审发现三洞，均已修，此处钉死：
1. layout_check.collect 纯词表匹配——hyperframes 自评 severity=error 的
   canvas_overflow/escaped_container/sweep_static 等 gating 码不在词表里会被放行；
2. layout_check.check 不看报告级 ok——check 自评 ok=false（lint/runtime 段失败）也放绿；
3. style_consistency 在 pixel 锁下对 collage_broll 逐词纠缠（require pixel + forbid
   collage 与其工艺结构性矛盾），EP 只会空转——应直接给确定性指路。
另钉 pixel_craft 激活泛化：合同 craft.image_first=true（protocol 非
pixel_anchor_assembly）也须执法，否则 research-dossier/whiteboard 的声明是死配置。
"""

from producer.hooks import pre
from tools import layout_check


# ------------------------------------------------------------ layout fail-closed

def _report(findings_by_sect, ok=True):
    rep = {"ok": ok}
    for sect, fs in findings_by_sect.items():
        rep[sect] = {"findings": fs}
    return rep


def test_blocklist_code_escalated_to_error():
    errors, warns = layout_check.collect(_report({"layout": [
        {"code": "text_box_overflow", "severity": "info", "message": "溢出 42px"}]}))
    assert len(errors) == 1 and not warns


def test_unknown_error_severity_finding_is_not_released():
    """词表没命中但 hyperframes 自评 error（canvas_overflow 类）——必须拦。"""
    errors, _ = layout_check.collect(_report({"layout": [
        {"code": "canvas_overflow", "severity": "error", "message": "越出画布"}]}))
    assert len(errors) == 1, "自评 error 的非词表码放行 = fail-open 回归"


def test_contrast_stays_warning_even_if_error_severity():
    errors, warns = layout_check.collect(_report({"contrast": [
        {"code": "low_contrast", "severity": "error", "message": "对比度 2.1"}]}))
    assert not errors and len(warns) == 1


def test_report_level_not_ok_fails_closed(monkeypatch):
    """报告自评 ok=false 且无任何已知升级码（lint/runtime 段失败）——宁拦不漏。"""
    monkeypatch.setattr(layout_check, "run_check",
                        lambda d, **kw: _report({}, ok=False))
    res = layout_check.check("/nonexistent/compose")
    assert not res["ok"]
    assert res["errors"][0]["code"] == "HF_CHECK_NOT_OK"


def test_tool_failure_fails_closed(monkeypatch):
    def boom(d, **kw):
        raise RuntimeError("npx 不在")
    monkeypatch.setattr(layout_check, "run_check", boom)
    res = layout_check.check("/nonexistent/compose")
    assert not res["ok"] and res["errors"][0]["code"] == "LAYOUT_CHECK_FAILED"


# ------------------------------------------------------------ 风格锁

_LOCK_CONTRACT = {"plan": {"style_lock": {"profiles": ["pixel", "collage"]}}}


def test_pixel_lock_bans_collage_broll_with_actionable_message():
    v = pre.style_consistency("collage_broll", {}, _LOCK_CONTRACT,
                              {"generated_style": "pixel"},
                              engine_prompt="halftone paper collage assembling")
    assert len(v) == 1
    assert "禁用 collage_broll" in v[0]["message"]


def test_collage_lock_allows_collage_broll():
    v = pre.style_consistency("collage_broll", {}, _LOCK_CONTRACT,
                              {"generated_style": "collage"},
                              engine_prompt="halftone paper collage assembling from empty")
    assert v == []


def test_unchosen_style_blocks_generation():
    v = pre.style_consistency("seedance", {}, _LOCK_CONTRACT, {},
                              engine_prompt="pixel art scene")
    assert v and "未选定生成风格" in v[0]["message"]


# ------------------------------------------------------------ pixel_craft 激活泛化

_IMAGE_FIRST_CONTRACT = {"plan": {"traits": {"pixel_narrative": {"craft": {
    "protocol": "assemble_from_empty", "image_first": True,
    "requires_anchor_refs": 1, "min_gen_duration_s": 10}}}}}


def test_image_first_contract_enforces_anchor_refs():
    """research-dossier/whiteboard 的 image_first 块此前是死配置——现在必须开火。"""
    v = pre.pixel_craft("seedance", {}, [], 12.0, _IMAGE_FIRST_CONTRACT)
    assert any("锚点" in x["message"] for x in v), "image_first 合同块必须执法锚点下限"


def test_image_first_closes_pixel_narrative_false_bypass():
    v = pre.pixel_craft("seedance", {"pixel_narrative": False}, [], 12.0,
                        _IMAGE_FIRST_CONTRACT)
    assert v, "image_first=true 时翻 pixel_narrative:false 不能豁免（0724 拍板）"


def test_no_craft_declared_stays_inert():
    v = pre.pixel_craft("seedance", {}, [], 12.0, {"plan": {}})
    assert v == []
