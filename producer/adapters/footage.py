"""实拍/检索素材 adapter：Pexels / Pixabay（纯空镜位）+ APIhub（时事新闻位）。

契约源：母仓 references/footage-sourcing.md（英阿片三轮返工沉淀）：
- 来源分层禁顶替：Pexels/Pixabay 只做空镜；新闻位走 APIhub；检索不到记 gaps 宁缺；
- Pexels 检索必带 UA、下载带 -A UA -e referer；
- APIhub 是 MCP over HTTP（initialize 拿 Mcp-Session-Id，SSE 响应）；
- 每条素材登记 manifest：file/source/license/desc（写实）/dur_s + sha256（资产注册表雏形）。
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from ..util import curl_download, env, GatewayError
from ..verify import verify_media
from .base import GenResult, placeholder_video

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Kuleshov/1.0"
APIHUB_URL = "https://apihub.tsanghi.com/mcp"   # MCP over HTTP（≠ new-api 网关）


def pexels_search_video(query: str, out_dir: Path, *, per_page: int = 5,
                        orientation: str = "portrait",
                        dry_run: bool = False) -> list[dict]:
    """空镜检索。返回 manifest 条目列表（已下载 + 实测）。"""
    out_dir = Path(out_dir)
    if dry_run:
        f = out_dir / f"pexels_{_slug(query)}.mp4"
        placeholder_video(f, duration_s=6.0, color="0x24455E", label=f"footage {query[:20]}")
        ev = verify_media(f, expect_kind="video")
        return [{"file": str(f), "source": f"dry-run://pexels/{query}", "license": "pexels",
                 "desc": f"[dry-run 占位] {query}", "dur_s": ev["duration_s"],
                 "sha256": ev["sha256"], "dry_run": True}]

    key = env("PEXELS_API_KEY")
    if not key:
        raise GatewayError("PEXELS_API_KEY 缺席", retryable=False)
    r = subprocess.run(
        ["curl", "-sS", "-A", UA, "-H", f"Authorization: {key}",
         f"https://api.pexels.com/videos/search?query={_q(query)}&per_page={per_page}"
         f"&orientation={orientation}"],
        capture_output=True, text=True)
    if r.returncode != 0:
        raise GatewayError(f"pexels 检索失败: {r.stderr[:200]}", retryable=True)
    data = json.loads(r.stdout)
    out = []
    for v in data.get("videos", []):
        files = sorted((f for f in v.get("video_files", []) if f.get("height")),
                       key=lambda f: abs((f.get("height") or 0) - 1280))
        if not files:
            continue
        url = files[0]["link"]
        dest = out_dir / f"pexels_{v['id']}.mp4"
        subprocess.run(["curl", "-sS", "-L", "-A", UA, "-e", "https://www.pexels.com/",
                        "-o", str(dest), url], capture_output=True, text=True)
        try:
            ev = verify_media(dest, expect_kind="video", min_duration_s=2.0)
        except ValueError:
            dest.unlink(missing_ok=True)
            continue
        out.append({"file": str(dest), "source": v.get("url", url), "license": "pexels",
                    "desc": query, "dur_s": ev["duration_s"], "sha256": ev["sha256"]})
    return out


def apihub_news_search(query: str, out_dir: Path, *, dry_run: bool = False,
                       max_results: int = 3) -> list[dict]:
    """时事新闻位（youtube_search → video_download）。broadcast-risk 素材 ≤3s 闪切纪律由 compose 执行。"""
    out_dir = Path(out_dir)
    if dry_run:
        f = out_dir / f"apihub_{_slug(query)}.mp4"
        placeholder_video(f, duration_s=8.0, color="0x5E2430", label=f"news {query[:20]}")
        ev = verify_media(f, expect_kind="video")
        return [{"file": str(f), "source": f"dry-run://apihub/{query}",
                 "license": "broadcast-risk", "desc": f"[dry-run 占位] {query}",
                 "dur_s": ev["duration_s"], "sha256": ev["sha256"], "dry_run": True}]

    token = env("API_HUB_TOKEN")
    if not token:
        raise GatewayError("API_HUB_TOKEN 缺席", retryable=False)
    sid = _mcp_initialize(token)
    hits = _mcp_call(token, sid, "youtube_search",
                     {"query": query, "max_results": max_results})
    out = []
    for h in (hits or [])[:max_results]:
        vid = h.get("video_id") or h.get("id")
        if not vid:
            continue
        dl = _mcp_call(token, sid, "video_download", {"video_id": vid})
        url = (dl or {}).get("url") if isinstance(dl, dict) else None
        if not url:
            continue
        dest = out_dir / f"apihub_{vid}.mp4"
        try:
            curl_download(url, dest)
            ev = verify_media(dest, expect_kind="video", min_duration_s=2.0)
        except (GatewayError, ValueError):
            dest.unlink(missing_ok=True)
            continue
        out.append({"file": str(dest), "source": f"https://youtube.com/watch?v={vid}",
                    "license": "broadcast-risk", "desc": h.get("title", query),
                    "dur_s": ev["duration_s"], "sha256": ev["sha256"]})
    return out


# ---------------------------------------------------------------- MCP over HTTP 最小客户端

def _mcp_initialize(token: str) -> str:
    r = subprocess.run(
        ["curl", "-sS", "-D", "-", "-X", "POST", APIHUB_URL,
         "-H", f"Authorization: Bearer {token}",
         "-H", "content-type: application/json",
         "-H", "accept: application/json, text/event-stream",
         "--data-binary", json.dumps({
             "jsonrpc": "2.0", "id": 0, "method": "initialize",
             "params": {"protocolVersion": "2025-03-26",
                        "capabilities": {}, "clientInfo": {"name": "kuleshov-agent",
                                                           "version": "0.1"}}})],
        capture_output=True, text=True)
    sid = next((ln.split(":", 1)[1].strip() for ln in r.stdout.splitlines()
                if ln.lower().startswith("mcp-session-id:")), None)
    if not sid:
        raise GatewayError(f"APIhub initialize 无 session id: {r.stdout[:300]}", retryable=True)
    return sid


def _mcp_call(token: str, sid: str, tool: str, arguments: dict):
    r = subprocess.run(
        ["curl", "-sS", "-X", "POST", APIHUB_URL,
         "-H", f"Authorization: Bearer {token}",
         "-H", f"Mcp-Session-Id: {sid}",
         "-H", "content-type: application/json",
         "-H", "accept: application/json, text/event-stream",
         "--data-binary", json.dumps({
             "jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": tool, "arguments": arguments}})],
        capture_output=True, text=True)
    # SSE 或纯 JSON 双形态
    body = r.stdout
    for chunk in body.split("\n"):
        chunk = chunk.strip()
        if chunk.startswith("data:"):
            chunk = chunk[5:].strip()
        if not chunk.startswith("{"):
            continue
        try:
            msg = json.loads(chunk)
        except json.JSONDecodeError:
            continue
        content = (msg.get("result") or {}).get("content")
        if content:
            text = next((c.get("text") for c in content if c.get("type") == "text"), None)
            if text:
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    return {"text": text}
    return None


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower())[:32].strip("-")


def _q(s: str) -> str:
    from urllib.parse import quote
    return quote(s)
