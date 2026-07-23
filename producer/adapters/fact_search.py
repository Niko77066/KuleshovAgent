"""事实检索 adapter：APIhub MCP 文本/新闻检索——research 阶段唯一实时事实通路。

背景（research-factsearch-gap，2026-07-23 拍板补齐）：EP runtime 禁 browser、
codex 沙箱无网、research 阶段此前只有 write_file——agent 够不到实时事实，
生产模式又禁编造出处，只能靠人往 brief 塞带出处锚点兜底。本 adapter 把检索
接进 Producer 层（密钥只在这层，agent 无 provider 直调权）。

设计要点：
- 上游工具名**运行时发现**（MCP tools/list + 关键词匹配），不写死——上游改名/换供给
  只降级为 GatewayError（retryable），不崩主循环；
- 结果归一 [{title, url, snippet, published_at}]，供 research.md 直接引用出处；
- dry-run 返回占位并显式标 [DEBT-unverified]（dry-run 口径本就允许既有知识 + DEBT 标注）。
"""

from __future__ import annotations

import json
import re

from ..util import env, GatewayError
from .footage import _mcp_initialize, _mcp_call, APIHUB_URL  # 复用 MCP over HTTP 最小客户端

# 文本检索工具名匹配序（按优先级）：新闻检索优先于通用 web 检索
SEARCH_TOOL_PATTERNS = ("news_search", "search_news", "web_search", "search_web",
                        "google_search", "bing_search", "duckduckgo", "serp",
                        "baidu_search", "search")
# 明确排除：非文本检索的 search 工具（youtube_search 是素材位不是事实位）
EXCLUDE_PATTERNS = ("youtube", "video", "image", "music", "podcast")


def _list_tools(token: str, sid: str) -> list[dict]:
    """MCP tools/list（复用 _mcp_call 的 SSE/JSON 双形态解析不适用——list 无 content 包装，
    这里独立解析 result.tools）。"""
    import subprocess
    r = subprocess.run(
        ["curl", "-sS", "-X", "POST", APIHUB_URL,
         "-H", f"Authorization: Bearer {token}",
         "-H", f"Mcp-Session-Id: {sid}",
         "-H", "content-type: application/json",
         "-H", "accept: application/json, text/event-stream",
         "--data-binary", json.dumps({"jsonrpc": "2.0", "id": 2,
                                      "method": "tools/list", "params": {}})],
        capture_output=True, text=True)
    for chunk in r.stdout.split("\n"):
        chunk = chunk.strip()
        if chunk.startswith("data:"):
            chunk = chunk[5:].strip()
        if not chunk.startswith("{"):
            continue
        try:
            msg = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        tools = (msg.get("result") or {}).get("tools")
        if tools:
            return tools
    return []


def _pick_search_tool(tools: list[dict]) -> dict | None:
    names = {t.get("name", ""): t for t in tools}
    for pat in SEARCH_TOOL_PATTERNS:
        for name, tool in names.items():
            low = name.lower()
            if pat in low and not any(x in low for x in EXCLUDE_PATTERNS):
                return tool
    return None


def _query_args(tool: dict, query: str, max_results: int) -> dict:
    """按工具 inputSchema 组参数：query 落进第一个像查询位的 string 参数。"""
    props = ((tool.get("inputSchema") or {}).get("properties") or {})
    args: dict = {}
    for key in ("query", "q", "keyword", "keywords", "text", "search_term"):
        if key in props:
            args[key] = query
            break
    else:
        args["query"] = query          # schema 缺失时按最常见键名尝试
    for key in ("max_results", "limit", "count", "num_results", "page_size"):
        if key in props:
            args[key] = max_results
            break
    return args


def _normalize(payload) -> list[dict]:
    """把上游各种形态归一成 [{title,url,snippet,published_at}]。"""
    if payload is None:
        return []
    items = payload
    if isinstance(payload, dict):
        if "text" in payload and len(payload) == 1:      # 纯文本兜底：整段收一条
            return [{"title": "", "url": "", "snippet": str(payload["text"])[:800],
                     "published_at": None}]
        for key in ("results", "items", "data", "news", "articles", "organic_results"):
            if isinstance(payload.get(key), list):
                items = payload[key]
                break
        else:
            items = [payload]
    if not isinstance(items, list):
        return []
    out = []
    for it in items:
        if not isinstance(it, dict):
            out.append({"title": "", "url": "", "snippet": str(it)[:400],
                        "published_at": None})
            continue
        out.append({
            "title": next((str(it[k]) for k in ("title", "name", "headline")
                           if it.get(k)), "")[:200],
            "url": next((str(it[k]) for k in ("url", "link", "href", "source_url")
                         if it.get(k)), ""),
            "snippet": next((str(it[k]) for k in ("snippet", "description", "summary",
                                                  "content", "abstract", "text")
                             if it.get(k)), "")[:800],
            "published_at": next((str(it[k]) for k in ("published_at", "publishedAt",
                                                       "date", "published", "time",
                                                       "datetime") if it.get(k)), None),
        })
    return out


def search(query: str, *, max_results: int = 8, dry_run: bool = False) -> dict:
    """文本事实检索。返回 {"tool": <上游工具名>, "results": [...]}."""
    if dry_run:
        return {"tool": "dry-run", "results": [{
            "title": f"[dry-run 占位] {query[:60]}",
            "url": "dry-run://fact-search",
            "snippet": "[DEBT-unverified] dry-run 未真实检索——事实允许既有知识 + DEBT 标注，"
                       "生产模式此处返回真实检索结果",
            "published_at": None, "dry_run": True}]}
    token = env("API_HUB_TOKEN")
    if not token:
        raise GatewayError("API_HUB_TOKEN 缺席——research 实时检索不可用", retryable=False)
    sid = _mcp_initialize(token)
    tools = _list_tools(token, sid)
    tool = _pick_search_tool(tools)
    if tool is None:
        raise GatewayError(
            "APIhub 无可用文本检索工具（tools/list 命中 0，youtube 等素材位已排除）——"
            f"在场工具: {sorted(t.get('name','?') for t in tools)[:12]}", retryable=True)
    raw = _mcp_call(token, sid, tool["name"], _query_args(tool, query, max_results))
    results = _normalize(raw)[:max_results]
    if not results:
        raise GatewayError(f"fact_search 空手（tool={tool['name']}, query={query[:60]!r}）"
                           "——按证据不足处理，禁用记忆填数", retryable=True)
    return {"tool": tool["name"], "results": results}


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9一-鿿]+", "-", s.lower())[:48].strip("-") or "query"
