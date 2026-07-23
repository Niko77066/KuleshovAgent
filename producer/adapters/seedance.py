"""Seedance 2.0 adapter（烘焙型生成视频）。

契约源：母仓 references/seedance.md（2026-07-14/18 实测定版）：
- POST {root}/v1/videos；一切参数挂 metadata（duration 顶层会被静默忽略！）；
- 模型名必须带日期后缀 doubao-seedance-2-0-260128（裸别名 503）；
- 轮询 GET /v1/videos/{id}，非 completed/failed 即继续等（禁枚举中间态）；
- 成片 URL 在 metadata.url（签名 URL 拿到立即下载）；实际时长 ≠ 请求时长是常态，
  ffprobe 回填 duration_actual_s 是必经动作；
- duration 整数 4–15；ratio 要默认就整个省略（不收 "auto"）；提交前本地校验；
- 满价一条约 $2.7；x-oneapi-request-id 是成本反查凭据。
"""

from __future__ import annotations

import time
from pathlib import Path

from ..util import curl_json, curl_download, env, gateway_root, key_pool, GatewayError
from ..verify import verify_media
from .base import GenResult, placeholder_video

MODEL = "doubao-seedance-2-0-260128"

# 三档按镜头价值路由（2026-07-23 二次恢复：grain 凭据下网关三档全可见——此前
# fast/mini 404 是 key 分组问题不是网关缺档；单档拍板据此撤销）。
# 纪律不变：无兜底默认档（未知档即拒）+ 每档先过 verify-tier 活体登记（哈兰德 #1/#2）。
# 禁用不带日期的裸别名（503 model_not_found）。
TIER_MODELS = {
    "quality": "doubao-seedance-2-0-260128",       # 交卷档：决定成片上限的镜头
    "fast": "doubao-seedance-2-0-fast-260128",     # 试方案档：叙事镜头迭代/方案验证
    "mini": "doubao-seedance-2-0-mini-260615",     # 产线档：过场/模板化批量
}
# fast/mini 单价待 oneapi_request_id 反查账单标定——None 走 Post-Hook 预留估算入账
# （estimated:true 留痕，宁高估咬住 cap）
TIER_COST_USD = {"quality": 2.7, "fast": None, "mini": None}


def generate(prompt: str, out_mp4: Path, *, duration_s: int,
             ratio: str | None = "9:16", resolution: str = "720p",
             content: list[dict] | None = None, generate_audio: bool = False,
             tier: str = "quality", dry_run: bool = False, poll_interval_s: int = 15,
             timeout_s: int = 2400) -> GenResult:
    model = TIER_MODELS.get(tier)
    if model is None:
        raise GatewayError(f"seedance 档位 {tier!r} 不存在（可选 {sorted(TIER_MODELS)}，"
                           "无兜底默认档）——IR 里 seedance_tier 按镜头价值声明", retryable=False)
    if not (isinstance(duration_s, int) and 4 <= duration_s <= 15):
        raise GatewayError(f"duration 必须整数 4–15，收到 {duration_s!r}"
                           "（范围外排队后才被拒且已计费——本地先拦）", retryable=False)
    out_mp4 = Path(out_mp4)
    if dry_run:
        w, h = (720, 1280) if ratio == "9:16" else (1280, 720)
        placeholder_video(out_mp4, duration_s=float(duration_s), w=w, h=h,
                          color="0x1F3A2E", label=f"seedance {out_mp4.stem}")
        ev = verify_media(out_mp4, expect_kind="video")
        return GenResult(ok=True, file=str(out_mp4), dry_run=True, probe=ev,
                         cost_usd=0.0, detail="dry-run 占位 clip")

    pool = key_pool("ARK_VIDEO_API_KEY", "MINIMAX_MUSIC_API_KEY")
    if not pool:
        raise GatewayError("seedance 凭据缺席", retryable=False)
    # 与 grain 键名对齐：显式 ARK_VIDEO_API_BASE_URL 优先（LLM 网关与视频网关可分置），
    # 缺省回落 gateway_root()（NEW_API_BASE_URL）
    ark_base = env("ARK_VIDEO_API_BASE_URL")
    metadata: dict = {"resolution": resolution, "generate_audio": generate_audio,
                      "duration": duration_s}
    if ratio:
        metadata["ratio"] = ratio
    if content:
        metadata["content"] = content
    payload = {"model": model, "prompt": prompt, "metadata": metadata}
    root = (ark_base.rstrip("/").removesuffix("/v1")) if ark_base else gateway_root()
    # submit 轮换 key 池；task 可能按 key 归属——poll 沿用 submit 成功的那把 key
    data = meta = token = None
    for attempt, token in enumerate(pool * 2):
        try:
            data, meta = curl_json(root + "/v1/videos", token=token,
                                   payload=payload, timeout=120)
            break
        except GatewayError as e:
            if not e.retryable or attempt == len(pool) * 2 - 1:
                raise
            time.sleep(20 * (attempt + 1))
    task_id = data.get("id") or data.get("task_id")
    if not task_id:
        raise GatewayError(f"submit 无任务 id: {str(data)[:200]}", side_effects=True)

    deadline = time.time() + timeout_s
    while True:
        if time.time() > deadline:
            raise GatewayError(f"seedance 轮询超时（task={task_id}，已计费风险）",
                               side_effects=True, retryable=False)
        time.sleep(poll_interval_s)
        st, _ = curl_json(f"{root}/v1/videos/{task_id}", method="GET",
                          token=token, timeout=60)
        status = st.get("status")
        if status == "failed":
            raise GatewayError(f"seedance 生成失败: {str(st)[:300]}"
                               "（禁自动改参重试——重试与降级带人的裁决做）",
                               side_effects=True, retryable=False)
        if status == "completed":
            url = (st.get("metadata") or {}).get("url") or st.get("url")
            if not url:
                raise GatewayError(f"completed 但无 URL: {str(st)[:200]}", side_effects=True)
            curl_download(url, out_mp4)   # 签名 URL，立即下载
            break
    ev = verify_media(out_mp4, expect_kind="video", min_duration_s=1.0)
    return GenResult(ok=True, file=str(out_mp4),
                     oneapi_request_id=meta.get("oneapi_request_id"),
                     cost_usd=TIER_COST_USD.get(tier), probe=ev,
                     detail=f"{model} {resolution} 请求{duration_s}s 实测{ev['duration_s']:.2f}s",
                     extra={"task_id": task_id})
