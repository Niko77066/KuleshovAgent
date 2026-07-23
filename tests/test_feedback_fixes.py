"""pretraining-explainer 实跑四反馈的机械化验收（2026-07-23）：
① 评委零证据空跑禁入 ② 网关不回价按预留估算入账（预算硬顶必须咬得住）
③ codex 腿工具结果限幅（见 test_context_economy + codex 接线，此处不重复）
④ research.facts 下限数据驱动（brief 覆写 > 片型默认）。"""

import json
import subprocess

import pytest

from producer import capabilities as caps_mod
from producer import gates
from producer.adapters.base import GenResult
from producer.hooks import post as post_hook
from producer.hooks.pre import BudgetReservations
from producer.ledger import Ledger
from producer.toolface import ToolFace


@pytest.fixture
def project(tmp_path):
    proj = tmp_path / "fixes-film"
    r = subprocess.run([str(caps_mod.FILM_IR_CLI), "new", str(proj),
                        "--title", "反馈修复测试", "--format", "faceless_explainer",
                        "--style-pack", "whiteboard-generalist",
                        "--duration", "20", "--tolerance", "20", "--aspect", "16:9"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    gates.guarded_patch(proj, [
        {"op": "set", "path": "meta.budget", "value": {"cap_usd": 30, "spent_usd": 0}},
    ], revision="测试夹具")
    return proj


def face(proj, dry_run=True):
    return ToolFace(proj, film=proj.name, style_pack="whiteboard-generalist",
                    aspect="16:9", dry_run=dry_run)


# ① 评委零证据空跑禁入
def test_judge_hero_frames_refuses_without_frames(project):
    out = face(project).tool_judge(kind="hero_frames")
    assert {v["code"] for v in out["_violations"]} == {"JUDGE_EVIDENCE_MISSING"}
    # 没有评委报告落盘、没有 gate 事件——空跑禁入是机械拒，不是 fail 放行
    assert not (project / "evidence" / "judge-report-hero_frames.json").exists()
    ledger_f = project / "events.ndjsonl"
    assert (not ledger_f.exists()) or '"gate": "judge.hero_frames"' not in ledger_f.read_text()


def test_judge_final_refuses_without_video(project):
    out = face(project, dry_run=False).tool_judge(kind="final")
    assert {v["code"] for v in out["_violations"]} == {"JUDGE_EVIDENCE_MISSING"}


# ② 网关不回价按预留估算入账
def test_settle_generation_estimates_null_cost(project):
    ledger = Ledger(project)
    res_ = BudgetReservations(project)
    assert res_.reserve("shot:x", 2.5, cap_usd=30, spent_usd=0) == []
    post_hook.settle_generation(
        project, ledger, provider="tts_minimax", target_id="x", kind="audio",
        result=GenResult(ok=True, cost_usd=None), idem_key="k1",
        reservation_key="shot:x", dry_run=False)
    costs = [json.loads(l) for l in (project / "events.ndjsonl").read_text().splitlines()
             if '"kind": "cost"' in l]
    assert costs[-1]["usd"] == 2.5 and costs[-1]["estimated"] is True
    # spent_usd 回写 IR——预算硬顶从此咬得住
    assert gates.read(str(project), "meta.budget")["spent_usd"] == 2.5
    # dry-run 的 0.0 不受影响（真 0 不是 None）
    assert res_.reserve("shot:y", 1.0, cap_usd=30, spent_usd=2.5) == []
    post_hook.settle_generation(
        project, ledger, provider="seedance", target_id="y", kind="audio",
        result=GenResult(ok=True, cost_usd=0.0, dry_run=True), idem_key="k2",
        reservation_key="shot:y", dry_run=True)
    costs = [json.loads(l) for l in (project / "events.ndjsonl").read_text().splitlines()
             if '"kind": "cost"' in l]
    assert costs[-1]["usd"] == 0.0 and "estimated" not in costs[-1]


# ④ research.facts 下限数据驱动
def test_research_min_facts_floor(project):
    f = face(project)
    # 无 brief.json → 默认 5
    assert f._research_min_facts() == 5
    # 片型默认：概念讲解 3
    (project / "brief.json").write_text(json.dumps({"format": "faceless_explainer"}))
    assert f._research_min_facts() == 3
    # 新闻聚合 5
    (project / "brief.json").write_text(json.dumps({"format": "faceless_news_recap"}))
    assert f._research_min_facts() == 5
    # brief 显式覆写最优先
    (project / "brief.json").write_text(json.dumps(
        {"format": "faceless_news_recap", "research_min_facts": 2}))
    assert f._research_min_facts() == 2
