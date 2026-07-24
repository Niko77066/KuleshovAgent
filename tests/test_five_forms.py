"""五源平权组装验收（母仓 CLAUDE.md 规则 7）：
MG 动画（hyperframes）/ 数字人（avatar）/ AI 视频（seedance）/ 图片动效（image_motion）/
实拍（footage）五种形式同片全过门禁——dry-run 全链（占位产物真文件，门禁照跑）。

背景：avatar 此前未接（PROVIDER_UNKNOWN），五形式在本仓断了一条腿；2026-07-23 补齐。"""

import json
import subprocess

import pytest

from producer import capabilities as caps_mod
from producer import gates
from producer.toolface import ToolFace


@pytest.fixture
def project(tmp_path):
    proj = tmp_path / "five-forms"
    r = subprocess.run([str(caps_mod.FILM_IR_CLI), "new", str(proj),
                        "--title", "五形式组装测试", "--format", "faceless_explainer",
                        "--style-pack", "whiteboard-generalist",
                        "--duration", "40", "--tolerance", "20", "--aspect", "9:16"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    gates.guarded_patch(proj, [
        {"op": "set", "path": "meta.budget", "value": {"cap_usd": 30, "spent_usd": 0}},
        {"op": "set", "path": "meta.status", "value": "motion"},
        # 空白包须选定单一生成风格（本夹具选 pixel）——否则 style_consistency 拦生成镜
        {"op": "set", "path": "meta.style_notes", "value": {"generated_style": "pixel"}},
    ], revision="测试夹具：五形式 + 选定生成风格 pixel")
    shots = [
        {"id": "s01_mg", "t": [0, 8], "intent": "MG 版式开场", "status": "planned",
         "source": {"provider": "hyperframes", "params": {"voice": "typography"}}},
        {"id": "s02_ai", "t": [8, 18], "intent": "AI 生成叙事镜", "status": "planned",
         "source": {"provider": "seedance",
                    "params": {"seedance_tier": "quality",
                               "engine_prompt": "slow assembly of abstract pixel-art paper shapes",
                               "anchor_refs": ["anchors/s02_pixel_anchor.png"]}}},
        {"id": "s03_avatar", "t": [18, 24], "intent": "数字人主持段", "status": "planned",
         "source": {"provider": "avatar",
                    "params": {"portrait_anchor": "host01",
                               "audio_file": "audio/sections/s03.mp3",
                               "engine_prompt": "calm studio ambience"}}},
        {"id": "s04_img", "t": [24, 32], "intent": "图片动效（静帧驱动）", "status": "planned",
         "source": {"provider": "image_motion",
                    "params": {"engine_prompt": "gentle parallax over pixel-art archival still"}}},
        {"id": "s05_footage", "t": [32, 40], "intent": "实拍空镜收尾", "status": "planned",
         "source": {"provider": "footage", "params": {"query": "city night rain"}}},
    ]
    gates.guarded_patch(proj, [{"op": "append", "path": "shots", "value": s} for s in shots])
    return proj


def test_five_forms_assemble_in_one_film(project):
    f = ToolFace(project, film=project.name, style_pack="whiteboard-generalist",
                 aspect="9:16", dry_run=True)
    out = f.tool_generate_shots(
        shot_ids=["s01_mg", "s02_ai", "s03_avatar", "s04_img", "s05_footage"])
    # 五形式一个都不许 PROVIDER_UNKNOWN / 失败
    assert out["failed"] == [], json.dumps(out, ensure_ascii=False)[:600]
    # MG（声明型）跳过烘焙，其余四种真出占位产物
    assert out["shots"]["s01_mg"]["skipped"] == "声明型不烘焙"
    for sid in ("s02_ai", "s03_avatar", "s04_img", "s05_footage"):
        assert (project / "shots" / f"{sid}.mp4").is_file(), sid
    # 烘焙型三种（seedance/avatar/image_motion）qc_pass 由 Post-Hook 实测产生
    for sid in ("s02_ai", "s03_avatar", "s04_img"):
        assert gates.read(str(project), f"shots[{sid}]")["status"] == "qc_pass", sid
    # 账本：每个烘焙镜恰一条成本（avatar 也入账）
    costs = [json.loads(l) for l in (project / "events.ndjsonl").read_text().splitlines()
             if '"kind": "cost"' in l]
    assert len([c for c in costs if c.get("target") == "s03_avatar"]) == 1
    # 预留全部冲销
    assert f.reservations.open_total() == 0


def test_seedance_backed_providers_gated_and_costed_as_quality(project):
    """回归（临交付体检 Finding 2）：collage_broll / image_motion 物理上落 seedance:quality，
    档位活体门(门3)与预算预留(门2)必须按"实际执行档位"算——此前二者的 tier=None 让
    tier_whitelisted 被 provider=='seedance' 挡门外（白名单外偷跑）、且成本预留落到 footage=$0
    （预算硬顶咬不住）。s04_img（仅 engine_prompt）过其余所有门，用它孤立档位门：
    dry-run 不花钱放行、非 dry-run 未活体登记即 TIER_NOT_LIVE。"""
    def codes(mode: bool):
        f = ToolFace(project, film=project.name, style_pack="whiteboard-generalist",
                     aspect="9:16", dry_run=mode)
        out = f.tool_generate_shots(shot_ids=["s04_img"])
        return {v["code"] for v in out["shots"]["s04_img"].get("_violations", [])}
    assert "TIER_NOT_LIVE" not in codes(True)      # dry-run 占位产物不花钱，放行
    assert "TIER_NOT_LIVE" in codes(False)         # 未登记 seedance:quality → 门3 拦住


def test_avatar_params_gates(project):
    """avatar 契约的机械前检：缺人设锚点/缺音频即拒（不设代码兜底）。"""
    gates.guarded_patch(project, [
        {"op": "append", "path": "shots", "value": {
            "id": "s06_bad_avatar", "t": [40, 44], "intent": "缺参数数字人",
            "status": "planned", "source": {"provider": "avatar", "params": {}}}}])
    f = ToolFace(project, film=project.name, style_pack="whiteboard-generalist",
                 aspect="9:16", dry_run=True)
    out = f.tool_generate_shots(shot_ids=["s06_bad_avatar"])
    codes = {v["code"] for v in out["shots"]["s06_bad_avatar"]["_violations"]}
    assert codes == {"AVATAR_PARAMS_MISSING"}
