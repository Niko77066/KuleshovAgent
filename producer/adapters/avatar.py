"""数字人 adapter（HeyGen Avatar 4，烘焙型）——五源平权的第五声部。

契约源：skills/stages/generating-shot-motion/references/avatar.md
（2026-07-14 冒烟定版，源自 grain fal-client.ts + 实测）：
- fal queue 经灵鲸网关：POST {FAL_PROXY_BASE}/queue.fal.run/fal-ai/heygen/avatar4/
  image-to-video，鉴权 Bearer FAL_KEY（与 Seedance 的 neodrop 网关不是同一个）；
- 返回 status_url/response_url 指向 queue.fal.run 原始域，轮询前必须把 origin
  重写为 FAL_PROXY_BASE；
- 台词与口型 100% 由 audio_url 决定（音频先行是物理约束）；时长=音频时长，无 duration 参数；
- aspect_ratio 必填（缺省=横屏特写，竖屏栏目会被 compose 加大黑边——grain 实测教训）；
- audio 2–60s ≤5MB；image/audio 都要公网 URL（本地文件先 oss 上传）。
"""

from __future__ import annotations

import time
from pathlib import Path

from ..util import curl_json, curl_download, env, GatewayError
from ..verify import verify_media
from .base import GenResult, placeholder_video

MODEL_PATH = "fal-ai/heygen/avatar4/image-to-video"
ASPECTS = ("16:9", "9:16", "1:1")
# [实验假设] fal avatar4 单价未标定——按保守估计入账保护预算上限，
# 首跑后按 submit 响应 trace-id 反查账单校准（写回此常量并留痕）。
COST_EST_USD = 3.0


def _rewrite(url: str, base: str) -> str:
    """status_url/response_url 指向 queue.fal.run 原始域——轮询前重写 origin 走网关。"""
    if "queue.fal.run" not in url:
        return url
    return base.rstrip("/") + "/queue.fal.run" + url.split("queue.fal.run", 1)[1]


def generate(prompt: str, out_mp4: Path, *, image_url: str, audio_url: str,
             aspect_ratio: str, resolution: str = "720p",
             expect_duration_s: float | None = None, dry_run: bool = False,
             poll_interval_s: int = 15, timeout_s: int = 1800) -> GenResult:
    out_mp4 = Path(out_mp4)
    if aspect_ratio not in ASPECTS:
        raise GatewayError(f"avatar aspect_ratio 必填且 ∈ {ASPECTS}，收到 {aspect_ratio!r}"
                           "（缺省=横屏特写，compose 救不回——本地先拦）", retryable=False)
    if dry_run:
        w, h = (720, 1280) if aspect_ratio == "9:16" else \
               ((720, 720) if aspect_ratio == "1:1" else (1280, 720))
        placeholder_video(out_mp4, duration_s=float(expect_duration_s or 5.0), w=w, h=h,
                          label=f"avatar {out_mp4.stem}")
        ev = verify_media(out_mp4, expect_kind="video")
        return GenResult(ok=True, file=str(out_mp4), dry_run=True, probe=ev,
                         cost_usd=0.0, detail="dry-run 占位数字人 clip")

    base, key = env("FAL_PROXY_BASE"), env("FAL_KEY")
    if not (base and key):
        raise GatewayError("avatar 凭据缺席（FAL_PROXY_BASE / FAL_KEY，见飞书 env 表）"
                           "——能力预检应已把 avatar 标 missing，storyboard 禁路由",
                           retryable=False)
    payload = {"prompt": prompt or "", "image_url": image_url, "audio_url": audio_url,
               "aspect_ratio": aspect_ratio, "resolution": resolution}
    data, meta = curl_json(f"{base.rstrip('/')}/queue.fal.run/{MODEL_PATH}",
                           token=key, payload=payload, timeout=120)
    status_url = data.get("status_url")
    response_url = data.get("response_url")
    req_id = data.get("request_id")
    if not (status_url and response_url):
        raise GatewayError(f"avatar submit 无队列 URL: {str(data)[:200]}", side_effects=True)

    deadline = time.time() + timeout_s
    while True:
        if time.time() > deadline:
            raise GatewayError(f"avatar 轮询超时（request={req_id}，已计费风险）",
                               side_effects=True, retryable=False)
        time.sleep(poll_interval_s)
        st, _ = curl_json(_rewrite(status_url, base), method="GET", token=key, timeout=60)
        status = (st.get("status") or "").upper()
        if status in ("FAILED", "ERROR", "CANCELLED"):
            raise GatewayError(f"avatar 生成失败: {str(st)[:300]}"
                               "（禁自动改参重试——重试与降级带人的裁决做）",
                               side_effects=True, retryable=False)
        if status == "COMPLETED":
            break
        # 其余状态（IN_QUEUE/IN_PROGRESS/…）一律继续等——禁枚举中间态（seedance 同教训）
    res, _ = curl_json(_rewrite(response_url, base), method="GET", token=key, timeout=60)
    url = (res.get("video") or {}).get("url")
    if not url:
        raise GatewayError(f"avatar COMPLETED 但无 video.url: {str(res)[:200]}",
                           side_effects=True)
    curl_download(url, out_mp4)          # 签名 URL，拿到立即下载
    ev = verify_media(out_mp4, expect_kind="video", min_duration_s=1.0)
    return GenResult(ok=True, file=str(out_mp4),
                     oneapi_request_id=meta.get("oneapi_request_id"),
                     cost_usd=COST_EST_USD, probe=ev,
                     detail=f"heygen-avatar4 {resolution} {aspect_ratio} "
                            f"实测{ev['duration_s']:.2f}s（时长=音频时长）",
                     extra={"fal_request_id": req_id,
                            "trace_id": meta.get("trace_id")})
