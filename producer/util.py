"""Producer 公共件：env 加载、网关 HTTP（curl 边界）、ffprobe、哈希。

网关调用一律 curl 子进程 + 文件负载——母仓踩过的坑固化为代码：
CF 拦 python-urllib/requests 的 UA（tools/judge/README.md），大负载走临时文件。
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = REPO_ROOT / ".env"          # 软链母仓 .env（公开仓不落凭据）

_env_cache: dict[str, str] | None = None


def load_env() -> dict[str, str]:
    """读 .env（KEY=VALUE 行），叠加进程环境。找不到 .env 不炸——capabilities 预检负责报缺。"""
    global _env_cache
    if _env_cache is None:
        vals: dict[str, str] = {}
        if ENV_FILE.is_file():
            for line in ENV_FILE.read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, _, v = line.partition("=")
                    vals[k.strip()] = v.strip().strip('"').strip("'")
        vals.update({k: v for k, v in os.environ.items() if k in vals or k.startswith(
            ("NEW_API", "MINIMAX", "KIMI", "MOONSHOT", "GEMINI", "PEXELS", "PIXABAY",
             "API_HUB", "FFMPEG_RENDER", "RENDER_", "ARK_VIDEO", "FAL_", "AWS_"))})
        _env_cache = vals
    return _env_cache


def env(key: str, *fallbacks: str, default: str | None = None) -> str | None:
    e = load_env()
    for k in (key, *fallbacks):
        if e.get(k):
            return e[k]
    return default


def key_pool(*names: str) -> list[str]:
    """按命名约定收集同分组 key 池：NAME、NAME_2、NAME_3…（中转站不稳，坏窗口轮换用）。

    返回去重有序列表；一个都没有返回空列表，调用方自己决定报缺。
    """
    e = load_env()
    pool: list[str] = []
    for name in names:
        for k in (name, *(f"{name}_{i}" for i in range(2, 10))):
            v = e.get(k)
            if v and v not in pool:
                pool.append(v)
    return pool


def gateway_root() -> str:
    """网关根（无 /v1）。"""
    base = env("NEW_API_BASE_URL", "MINIMAX_MUSIC_BASE_URL", default="https://new-api.neodrop.ai/v1")
    return base.rstrip("/").removesuffix("/v1")


def request_id() -> str:
    return uuid.uuid4().hex[:12]


class GatewayError(RuntimeError):
    """结构化工具失败：Agent/调用方拿它判断可否重试、有无副作用。"""

    def __init__(self, message: str, *, retryable: bool = False, side_effects: bool = False,
                 status: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.side_effects = side_effects
        self.status = status


def curl_json(url: str, *, method: str = "POST", token: str | None = None,
              payload: dict | None = None, timeout: int = 300,
              extra_headers: list[str] | None = None) -> tuple[dict, dict]:
    """curl 边界的 JSON 调用。返回 (body, meta)，meta 含 http_code 与 x-oneapi-request-id（成本反查凭据）。"""
    cmd = ["curl", "-sS", "--max-time", str(timeout), "-X", method, url,
           "-H", "content-type: application/json", "-D", "-"]
    if token:
        cmd += ["-H", f"Authorization: Bearer {token}"]
    for h in extra_headers or []:
        cmd += ["-H", h]
    tmp = None
    if payload is not None:
        tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump(payload, tmp, ensure_ascii=False)
        tmp.close()
        cmd += ["--data-binary", f"@{tmp.name}"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
    finally:
        if tmp:
            os.unlink(tmp.name)
    if r.returncode != 0:
        raise GatewayError(f"curl 失败: {r.stderr[:300]}", retryable=True)
    # 代理环境会有多个头块（CONNECT 的 "Connection established" + 真响应头）——迭代剥离
    text = r.stdout
    head = ""
    while text.lstrip().startswith("HTTP/"):
        for sep in ("\r\n\r\n", "\n\n"):
            h, s, rest = text.partition(sep)
            if s:
                head, text = h, rest
                break
        else:
            break
    body = text
    meta = {"http_code": None, "oneapi_request_id": None}
    for ln in head.splitlines():
        if ln.startswith("HTTP/"):
            try:
                meta["http_code"] = int(ln.split()[1])
            except (IndexError, ValueError):
                pass
        elif ln.lower().startswith("x-oneapi-request-id:"):
            meta["oneapi_request_id"] = ln.split(":", 1)[1].strip()
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        raise GatewayError(f"非 JSON 响应 http={meta['http_code']}: {body[:300]}",
                           retryable=(meta["http_code"] or 0) >= 500, status=meta["http_code"])
    code = meta["http_code"] or 0
    if code >= 400 or (isinstance(data, dict) and data.get("error")):
        err = (data.get("error") or {}) if isinstance(data, dict) else {}
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise GatewayError(f"网关 {code}: {str(msg)[:300]}",
                           retryable=code in (429, 500, 502, 503, 524), status=code)
    return data, meta


def curl_download(url: str, dest: Path, *, token: str | None = None, timeout: int = 600) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["curl", "-sS", "-L", "--max-time", str(timeout), "-o", str(dest), url]
    if token:
        cmd += ["-H", f"Authorization: Bearer {token}"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not dest.is_file() or dest.stat().st_size == 0:
        raise GatewayError(f"下载失败 {url[:120]}: {r.stderr[:200]}", retryable=True)
    return dest


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ffprobe(p: Path) -> dict:
    """时长/分辨率/编码实测——自报与实测矛盾以实测为准的证据源。"""
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json",
         "-show_format", "-show_streams", str(p)],
        capture_output=True, text=True)
    if r.returncode != 0:
        raise GatewayError(f"ffprobe 失败 {p}: {r.stderr[:200]}")
    d = json.loads(r.stdout)
    out = {"duration_s": float(d.get("format", {}).get("duration") or 0)}
    for s in d.get("streams", []):
        if s.get("codec_type") == "video":
            out.update(width=s.get("width"), height=s.get("height"),
                       vcodec=s.get("codec_name"),
                       fps=eval_fraction(s.get("avg_frame_rate", "0/1")))
        elif s.get("codec_type") == "audio":
            out.update(acodec=s.get("codec_name"), sample_rate=s.get("sample_rate"))
    return out


def eval_fraction(fr: str) -> float:
    try:
        num, _, den = fr.partition("/")
        return round(float(num) / float(den or 1), 3) if float(den or 1) else 0.0
    except (ValueError, ZeroDivisionError):
        return 0.0
