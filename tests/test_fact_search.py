"""fact_search 验收（research-factsearch-gap 修复）：
上游工具名运行时发现 + 结果归一 + research 阶段工具面暴露 + 证据/账本留痕。"""

import json
import subprocess

import pytest

from producer import capabilities as caps_mod
from producer import gates
from producer.adapters import fact_search
from producer.toolface import ToolFace


# ---------------------------------------------------------------- adapter 纯函数

def test_pick_search_tool_prefers_news_and_excludes_media():
    tools = [{"name": "youtube_search"}, {"name": "image_search"},
             {"name": "web_search"}, {"name": "news_search"}]
    assert fact_search._pick_search_tool(tools)["name"] == "news_search"
    # 只有 youtube/image 这类素材位 → 不当文本检索用
    assert fact_search._pick_search_tool(
        [{"name": "youtube_search"}, {"name": "image_search"}]) is None


def test_query_args_follow_input_schema():
    tool = {"inputSchema": {"properties": {"q": {"type": "string"},
                                           "limit": {"type": "integer"}}}}
    assert fact_search._query_args(tool, "拜登 AI 行政令", 5) == {"q": "拜登 AI 行政令",
                                                                  "limit": 5}
    # schema 缺失 → 按最常见键名
    assert fact_search._query_args({}, "x", 3)["query"] == "x"


def test_normalize_various_shapes():
    # dict.results 形态
    r = fact_search._normalize({"results": [
        {"title": "T", "link": "https://a", "description": "D", "publishedAt": "2026-07-01"}]})
    assert r == [{"title": "T", "url": "https://a", "snippet": "D",
                  "published_at": "2026-07-01"}]
    # 裸 list + text 兜底
    assert fact_search._normalize([{"headline": "H", "href": "https://b"}])[0]["title"] == "H"
    assert fact_search._normalize({"text": "纯文本结果"})[0]["snippet"] == "纯文本结果"
    assert fact_search._normalize(None) == []


def test_search_dry_run_marks_debt():
    res = fact_search.search("anything", dry_run=True)
    assert res["tool"] == "dry-run"
    assert "[DEBT-unverified]" in res["results"][0]["snippet"]


# ---------------------------------------------------------------- 工具面暴露

@pytest.fixture
def project(tmp_path):
    proj = tmp_path / "fact-film"
    r = subprocess.run([str(caps_mod.FILM_IR_CLI), "new", str(proj),
                        "--title", "事实检索测试", "--format", "faceless_explainer",
                        "--style-pack", "whiteboard-generalist",
                        "--duration", "20", "--tolerance", "20", "--aspect", "16:9"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    gates.guarded_patch(proj, [
        {"op": "set", "path": "meta.budget", "value": {"cap_usd": 30, "spent_usd": 0}},
        {"op": "set", "path": "meta.status", "value": "research"},
    ], revision="测试夹具")
    return proj


def face(proj):
    return ToolFace(proj, film=proj.name, style_pack="whiteboard-generalist",
                    aspect="16:9", dry_run=True)


def test_fact_search_exposed_in_research_stage(project):
    names = {s.name for s in face(project).specs()}
    assert "fact_search" in names
    # render 等后段工具不可见（上下文经济不变）
    assert "render" not in names


def test_tool_fact_search_writes_evidence_and_ledger(project):
    f = face(project)
    out = f.tool_fact_search(query="Chat Ask AI 泄露")
    assert out["results"] and out["_evidence"]
    ev = project / out["_evidence"][0]
    assert ev.is_file() and "fact-search-" in ev.name
    data = json.loads(ev.read_text())
    assert data["query"] == "Chat Ask AI 泄露"
    # 账本留痕
    events = [json.loads(l) for l in (project / "events.ndjsonl").read_text().splitlines()]
    assert any(e.get("kind") == "fact_search" for e in events)
    # 空 query 拒
    assert f.tool_fact_search(query="  ")["_violations"][0]["code"] == "TOOL_ARGS"
