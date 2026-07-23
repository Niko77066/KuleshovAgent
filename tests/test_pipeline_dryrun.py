"""脚本化 EP 全链路 dry-run（迁移清单 #6 验收的离线形态）：

不用 LLM——一个确定性驱动按 EP 的方式只经 ToolFace 工具面把片子从 brief 推到
review，全部门禁与账本照常。验证：阶段工具化完整、advance_stage 只裁决不驱动、
qc_pass 只由 Post-Hook 产生、review 门套件真实跑。
"""

import json

import pytest

from producer import capabilities as caps_mod
from producer import gates
from producer.ledger import Ledger
from producer.toolface import ToolFace

BRIEF = {
    "film": None,   # 由 fixture 填
    "title": "测试片", "topic": "测试选题", "audience": "测试受众",
    "format": "faceless_explainer", "style_pack": "whiteboard-generalist",
    "duration_s": 16.0, "aspect": "16:9",
    "outcome": "验证 harness", "done_means": "review 全门绿",
    "topic_flags": [], "budget_cap_usd": 30.0,
}

STUB_CAPS = {"capabilities": {
    "film_ir_cli": {"status": "ok"}, "director_llm": {"status": "ok"},
    "style_contract_loadable": {"status": "ok"}}}


@pytest.fixture
def loop(tmp_path, monkeypatch):
    from agent.loop import EPLoop
    brief = dict(BRIEF, film="dryrun-e2e")
    monkeypatch.setattr(caps_mod, "probe",
                        lambda project_dir=None: STUB_CAPS)
    lp = EPLoop(brief, dry_run=True)
    monkeypatch.setattr(lp, "project", tmp_path / brief["film"])
    lp.face = ToolFace(lp.project, film=brief["film"],
                       style_pack=brief["style_pack"], aspect=brief["aspect"],
                       dry_run=True)
    return lp


def ok(res: dict) -> dict:
    assert not res.get("_violations"), res
    return res


def test_scripted_ep_reaches_review(loop):
    loop.setup()
    f = loop.face
    proj = loop.project
    assert gates.read(str(proj), "meta.status") == "research"

    # research：写 5 条编号事实 → blueprint
    ok(f.tool_write_file(path="research.md", content="\n".join(
        f"F0{i} 事实{i}\n  出处: https://example.com/{i}（2026-07-22，[DEBT-unverified]）"
        for i in range(1, 6))))
    ok(f.tool_advance_stage(target="blueprint"))

    # blueprint：剧本 + 旁白 → script
    narration = [
        {"id": "sec01",
         "text": "第一节旁白，用一件具体的事开场，讲清楚它的来龙去脉，给出可核验的因果与细节。"},
        {"id": "sec02",
         "text": "第二节旁白，把论点收束到一个可验证的事实上，并说明它对观众意味着什么。"}]
    ok(f.tool_write_file(path="script.md", content="# 结构\nsec01 钩子 F01\nsec02 收束 F02"))
    ok(f.tool_write_file(path="script/narration.json",
                         content=json.dumps(narration, ensure_ascii=False)))
    ok(f.tool_advance_stage(target="script"))

    # script：hero 锚点入 IR → 生成 → 品味门 → audio
    ok(f.tool_ir_patch(ops=[
        {"op": "set", "path": "audio.voiceover", "value": {
            "text_prompt_file": "script/narration.json",
            "voice_profile": "平实克制", "status": "planned"}},
        *[{"op": "append", "path": "anchors", "value": {
            "id": f"hero0{i}", "type": "style_frame",
            "intent": f"minimal abstract style frame {i}, unified palette",
            "status": "planned"}} for i in (1, 2, 3)],
    ], reason="剧本定稿：旁白声明 + 三个风格锚"))
    for i in (1, 2, 3):
        ok(f.tool_generate_image(anchor_id=f"hero0{i}"))
    ok(f.tool_judge(kind="hero_frames"))
    ok(f.tool_advance_stage(target="audio"))

    # audio：TTS（占位）→ 真实时间线 → storyboard
    tts = ok(f.tool_tts())
    total = tts["duration_s"]
    ok(f.tool_advance_stage(target="storyboard"))

    # storyboard：两镜 footage 铺满时间线 → anchors
    half = round(total / 2, 3)
    ok(f.tool_ir_patch(ops=[
        {"op": "append", "path": "shots", "value": {
            "id": "s01_hook", "t": [0, half], "voice_ref": "sec01",
            "intent": "开场钩子画面", "framing": "wide", "motion": "缓推近，人流穿行",
            "source": {"provider": "footage", "params": {"query": "city time lapse"}},
            "anchor_refs": ["hero01"], "static_class": False, "status": "planned"}},
        {"op": "append", "path": "shots", "value": {
            "id": "s02_close", "t": [half, round(total, 3)], "voice_ref": "sec02",
            "intent": "收束画面", "framing": "close", "motion": "横移扫过桌面细节",
            "source": {"provider": "footage", "params": {"query": "hands writing"}},
            "anchor_refs": ["hero02"], "static_class": False, "status": "planned"}},
        {"op": "set", "path": "edit", "value": {
            "transitions": ["hard_cut"], "lut": None, "grain": None,
            "loudness_lufs": -14}},
        {"op": "set", "path": "meta.style_notes", "value": {
            "visual_handle": "全片米白底 + 手写体标注 + 固定俯拍机位（whiteboard 手柄声明）"}},
    ], reason="分镜定稿（全局屏障三）"))
    ok(f.tool_advance_stage(target="anchors"))

    # anchors：hero 已生成 → motion
    ok(f.tool_advance_stage(target="motion"))

    # motion：批量生成（占位）→ compose
    out = ok(f.tool_generate_shots(shot_ids=["s01_hook", "s02_close"]))
    assert out["failed"] == []
    assert gates.read(str(proj), "shots[s01_hook]")["status"] == "qc_pass"
    ok(f.tool_advance_stage(target="compose"))

    # compose：stub 渲染 → review
    ok(f.tool_render())
    ok(f.tool_advance_stage(target="review"))

    # review：实测层 + 技术门 + 评委门
    ok(f.tool_measure_render())
    ok(f.tool_review_checks())
    ok(f.tool_judge(kind="final"))

    green = Ledger(proj).green_gates()
    assert {"render.metrics", "loudness", "blackframe", "judge.final"} <= green, green
    assert loop._review_done() is not None
    # 预算：预留全部冲销，spent 回写 IR
    assert f.reservations.open_total() == 0
    assert gates.read(str(proj), "meta.budget")["spent_usd"] >= 0
