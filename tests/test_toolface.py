"""护栏面与批量并发验收（迁移清单 #5/#8）：
注入单镜失败 → 其余镜头完成、账本每镜恰一条成本、重跑仅重做失败镜（幂等跳过）。"""

import json
import subprocess

import pytest

from agent.runtime.agent_runtime import ToolCall
from producer import capabilities as caps_mod
from producer import gates
from producer.ledger import Ledger
from producer.toolface import ToolFace


@pytest.fixture
def project(tmp_path):
    proj = tmp_path / "test-film"
    r = subprocess.run([str(caps_mod.FILM_IR_CLI), "new", str(proj),
                        "--title", "测试片", "--format", "faceless_explainer",
                        "--style-pack", "whiteboard-generalist",
                        "--duration", "20", "--tolerance", "20", "--aspect", "16:9"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    gates.guarded_patch(proj, [
        {"op": "set", "path": "meta.budget", "value": {"cap_usd": 30, "spent_usd": 0}},
        {"op": "set", "path": "meta.status", "value": "motion"},
        # 空白包三链路架构：生成镜须先选定单一风格（本夹具选 pixel），否则 style_consistency 拦
        {"op": "set", "path": "meta.style_notes", "value": {"generated_style": "pixel"}},
    ], revision="测试夹具：预算与阶段直设 + 选定生成风格 pixel")
    gates.guarded_patch(proj, [
        {"op": "append", "path": "shots", "value": {
            "id": "s01_ok", "t": [0, 10], "intent": "测试镜A", "status": "planned",
            "source": {"provider": "seedance",
                       "params": {"seedance_tier": "quality",
                                  "engine_prompt": "slow dolly in on abstract pixel-art shapes",
                                  "anchor_refs": ["anchors/s01_style_frame.png"]}}}},
        {"op": "append", "path": "shots", "value": {
            "id": "s02_bad", "t": [10, 20], "intent": "测试镜B（缺 engine_prompt）",
            "status": "planned",
            "source": {"provider": "seedance", "params": {"seedance_tier": "quality"}}}},
    ])
    return proj


def face(proj, **kw):
    return ToolFace(proj, film=proj.name, style_pack="whiteboard-generalist",
                    aspect="16:9", dry_run=True, **kw)


def _cost_events(proj):
    out = []
    for ln in (proj / "events.ndjsonl").read_text().splitlines():
        rec = json.loads(ln)
        if rec.get("kind") == "cost":
            out.append(rec)
    return out


def test_batch_partial_failure_and_idempotent_redo(project):
    f = face(project)
    out = f.tool_generate_shots(shot_ids=["s01_ok", "s02_bad"])
    # 单镜失败不取消已成功镜头
    assert out["failed"] == ["s02_bad"]
    assert out["shots"]["s01_ok"].get("file")
    assert (project / "shots" / "s01_ok.mp4").is_file()
    # 缺 engine_prompt 必在；whiteboard 图先行 craft（0724 拍板）下缺锚点也正当追加
    assert "ENGINE_PROMPT_MISSING" in {v["code"] for v in out["shots"]["s02_bad"]["_violations"]}
    # 账本：成功镜恰一条成本
    assert len([c for c in _cost_events(project) if c.get("target") == "s01_ok"]) == 1
    # qc_pass 只能由 Post-Hook 产生——实测已写回
    s01 = gates.read(str(project), "shots[s01_ok]")
    assert s01["status"] == "qc_pass"
    assert s01["gen"]["duration_actual_s"] > 0
    # spent_usd 回写 IR + 预留清零
    assert gates.read(str(project), "meta.budget")["spent_usd"] >= 0
    assert f.reservations.open_total() == 0
    # 定点重做：补上 engine_prompt 后重跑，s01 幂等跳过（零重复扣费）
    gates.guarded_patch(project, [
        {"op": "set", "path": "shots[s02_bad].source.params.engine_prompt",
         "value": "slow pan across pixel-art paper texture"},
        {"op": "set", "path": "shots[s02_bad].source.params.anchor_refs",
         "value": ["anchors/s02_style_frame.png"]}])
    out2 = face(project).tool_generate_shots(shot_ids=["s01_ok", "s02_bad"])
    assert out2["shots"]["s01_ok"].get("skipped") == "idempotent"
    assert out2["failed"] == []
    assert len([c for c in _cost_events(project) if c.get("target") == "s01_ok"]) == 1


def test_budget_reservation_blocks_over_cap(project):
    gates.guarded_patch(project, [
        {"op": "set", "path": "meta.budget", "value": {"cap_usd": 0.5, "spent_usd": 0}}],
        revision="测试：压低预算上限")
    out = face(project).tool_generate_shots(shot_ids=["s01_ok"])
    assert {v["code"] for v in out["shots"]["s01_ok"]["_violations"]} == {"BUDGET_RESERVATION"}
    assert not (project / "shots" / "s01_ok.mp4").exists()


def test_tier_declaration_required(project):
    gates.guarded_patch(project, [
        {"op": "remove", "path": "shots[s01_ok].source.params.seedance_tier"}])
    out = face(project).tool_generate_shots(shot_ids=["s01_ok"])
    assert "TIER_MISSING" in {v["code"] for v in out["shots"]["s01_ok"]["_violations"]}


def test_write_file_denies_guarded_paths(project):
    f = face(project)
    r = f.tool_write_file(path="film.json", content="{}")
    assert r["_violations"][0]["code"] == "FILE_FORBIDDEN"
    r = f.tool_write_file(path="evidence/fake.json", content="{}")
    assert r["_violations"][0]["code"] == "FILE_FORBIDDEN"
    r = f.tool_write_file(path="../escape.txt", content="x")
    assert r["_violations"][0]["code"] == "FILE_FORBIDDEN"
    assert f.tool_write_file(path="research.md", content="F01 ...")["bytes"] > 0


def test_advance_stage_rejects_when_gates_not_green(project):
    gates.guarded_patch(project, [
        {"op": "set", "path": "meta.status", "value": "research"}])
    f = face(project)
    out = f.tool_advance_stage(target="blueprint")   # 无 research.md → research.facts fail
    assert out["_violations"][0]["code"] == "GATES_NOT_GREEN"
    # 补齐 5 条编号事实后放行
    f.tool_write_file(path="research.md", content="\n".join(
        f"F0{i} 事实{i}\n  出处: https://example.com/{i} 2026-07-22" for i in range(1, 6)))
    out = f.tool_advance_stage(target="blueprint")
    assert out.get("status") == "blueprint"


def test_visual_handle_gate_for_whiteboard(project):
    """whiteboard 合同的 visual_handle_declared：声明缺席 → anchors 门拒（执法空洞回归）。"""
    gates.guarded_patch(project, [
        {"op": "set", "path": "meta.status", "value": "storyboard"}])
    f = face(project)
    out = f.tool_advance_stage(target="anchors")
    assert out.get("_violations"), out
    assert "style.visual_handle" in out["_violations"][0]["message"]
    gates.guarded_patch(project, [
        {"op": "set", "path": "meta.style_notes",
         "value": {"visual_handle": "暖黄厨房光 + 木质台面固定构图 + 章节间蒸汽转场"
                                    "（手柄由选题内容生成，不是白板画风）"}}])
    f.tool_advance_stage(target="anchors")   # 声明在场后该门转绿（其余 film-ir 门另算）
    assert "style.visual_handle" in Ledger(project).green_gates()


def test_stage_scoped_tools(project):
    gates.guarded_patch(project, [
        {"op": "set", "path": "meta.status", "value": "research"}])
    f = face(project)
    names = {s.name for s in f.specs()}
    assert "render" not in names and "generate_shots" not in names   # research 看不到 render
    res = f.dispatch([ToolCall("c1", "render", {})])[0]
    assert not res.ok and res.violations[0]["code"] == "TOOL_STAGE_FORBIDDEN"
