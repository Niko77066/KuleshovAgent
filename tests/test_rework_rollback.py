"""返工回退语义（2026-07-24 评审补洞）：回退本身受控放行，且必须作废下游账本门。

评审发现的窟窿：green_gates 是 latest-status-wins 重放，回退若不作废下游门，
返工改完 compose 不重新渲染/实测也能凭陈旧 pass 一路推回 deliver——违反铁律 3
（不信自报信实测）。修法 = 回退时对下游账本门写 stale 记录顶掉旧 pass。
"""

import subprocess

import pytest

from producer import capabilities as caps_mod
from producer import gates
from producer.ledger import Ledger
from producer.state_machine import (REWORK_TARGETS, STAGES, TRANSITION_GATES,
                                    can_advance, stale_gates_after)
from producer.toolface import ToolFace


# ------------------------------------------------------------ 纯函数层

def test_can_advance_allows_controlled_rework():
    for target in REWORK_TARGETS:
        ok, missing = can_advance("review", target, set())
        assert ok and not missing, f"review→{target} 返工应放行"


def test_can_advance_rejects_uncontrolled_rollback():
    for target in ("brief", "research", "blueprint", "script", "audio"):
        ok, missing = can_advance("review", target, set())
        assert not ok, f"review→{target} 不在受控返工清单，应拒"


def test_can_advance_still_rejects_forward_skip():
    ok, _ = can_advance("compose", "deliver", set(TRANSITION_GATES["deliver"]))
    assert not ok, "跳阶段前进仍应拒（门全绿也不行）"


def test_stale_gates_after_compose_covers_review_and_deliver():
    stale = stale_gates_after("compose")
    assert set(TRANSITION_GATES["review"]) <= stale
    assert set(TRANSITION_GATES["deliver"]) <= stale
    # compose 自身的前置门（motion 产物证据）不作废——返工回 compose 不重做 motion
    assert "baked.evidence" not in stale


def test_stale_gates_after_storyboard_covers_all_downstream():
    stale = stale_gates_after("storyboard")
    for s in STAGES[STAGES.index("storyboard") + 1:]:
        assert set(TRANSITION_GATES.get(s, [])) <= stale


# ------------------------------------------------------------ 账本作废层（真 ToolFace）

@pytest.fixture
def project(tmp_path):
    proj = tmp_path / "rework-film"
    r = subprocess.run([str(caps_mod.FILM_IR_CLI), "new", str(proj),
                        "--title", "返工测试", "--format", "faceless_explainer",
                        "--style-pack", "whiteboard-generalist",
                        "--duration", "20", "--tolerance", "20", "--aspect", "16:9"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    gates.guarded_patch(proj, [
        {"op": "set", "path": "meta.budget", "value": {"cap_usd": 30, "spent_usd": 0}},
        {"op": "set", "path": "meta.status", "value": "review"},
    ], revision="测试夹具：直设 review 阶段")
    return proj


def _face(proj):
    return ToolFace(proj, film=proj.name, style_pack="whiteboard-generalist",
                    aspect="16:9", dry_run=True)


def test_rollback_invalidates_downstream_ledger_gates(project):
    face = _face(project)
    # 伪造"上一轮实测"的下游 pass（挂占位证据——gate() 要求 pass 必有证据文件）
    (project / "evidence").mkdir(exist_ok=True)
    (project / "evidence" / "stub.txt").write_text("上一轮实测占位")
    for g in ("compose.lint", "render.metrics", "judge.final", "loudness", "blackframe"):
        face.ledger.gate(g, status="pass", tool="test-stub",
                         evidence_files=["evidence/stub.txt"], detail="上一轮实测")
    assert {"compose.lint", "render.metrics", "judge.final"} <= face.ledger.green_gates()

    out = face.tool_advance_stage("compose")
    assert out.get("status") == "compose", out

    green_after = Ledger(project).green_gates()
    for g in ("compose.lint", "render.metrics", "judge.final", "loudness", "blackframe"):
        assert g not in green_after, f"回退后 {g} 的陈旧 pass 必须失效"


def test_rollback_then_forward_blocked_until_retested(project):
    face = _face(project)
    (project / "evidence").mkdir(exist_ok=True)
    (project / "evidence" / "stub.txt").write_text("上一轮实测占位")
    face.ledger.gate("compose.lint", status="pass", tool="test-stub",
                     evidence_files=["evidence/stub.txt"], detail="上一轮实测")
    assert face.tool_advance_stage("compose").get("status") == "compose"
    # 不重跑 render（即不重新产生 compose.lint pass）直接推回 review → 必须被门拒
    out = face.tool_advance_stage("review")
    v = out.get("_violations") or []
    assert v and v[0]["code"] == "GATES_NOT_GREEN", out
    assert "compose.lint" in v[0]["message"]
