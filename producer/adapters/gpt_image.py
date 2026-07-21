"""图像 adapter · GPT-Image-2（锚点/hero frame/拼贴静帧）。

契约源：母仓 references/image-motion.md（2026-07-14 冒烟定版）：
- POST {v1}/images/generations；output_format 禁 webp；size = 宽x高（16 倍数）或省略；
- 响应 data[0].b64_json 为主形态，部分渠道回 data[0].url——两种都处理；
- 429/5xx 指数退避 ≤3；x-oneapi-request-id 留痕。
"""

from __future__ import annotations

import base64
import time
from pathlib import Path

from ..util import curl_json, curl_download, env, gateway_root, key_pool, GatewayError
from ..verify import verify_media
from .base import GenResult, placeholder_image

MODEL = "gpt-image-2"


def generate(prompt: str, out_png: Path, *, size: str = "1024x1536",
             quality: str = "medium", dry_run: bool = False) -> GenResult:
    out_png = Path(out_png)
    if dry_run:
        w, h = (int(x) for x in size.split("x"))
        placeholder_image(out_png, w=w, h=h, label=out_png.stem)
        ev = verify_media(out_png, expect_kind="image")
        return GenResult(ok=True, file=str(out_png), dry_run=True, probe=ev,
                         cost_usd=0.0, detail="dry-run 占位静帧")

    pool = key_pool("NEW_API_KEY", "MINIMAX_MUSIC_API_KEY")
    if not pool:
        raise GatewayError("gpt-image-2 凭据缺席", retryable=False)
    payload = {"model": MODEL, "prompt": prompt, "quality": quality,
               "output_format": "png", "size": size, "n": 1}
    last = None
    for attempt in range(6):        # 网关 524 负载性偶发且会连片——退避 + 轮换 key 池熬过坏窗口
        try:
            data, meta = curl_json(gateway_root() + "/v1/images/generations",
                                   token=pool[attempt % len(pool)],
                                   payload=payload, timeout=300)
            break
        except GatewayError as e:
            last = e
            if not e.retryable or attempt == 5:
                raise
            time.sleep(min(30 * (attempt + 1), 90))
    else:
        raise last  # pragma: no cover
    item = (data.get("data") or [{}])[0]
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if item.get("b64_json"):
        out_png.write_bytes(base64.b64decode(item["b64_json"]))
    elif item.get("url"):
        curl_download(item["url"], out_png)
    else:
        raise GatewayError(f"响应无 b64_json 也无 url: {str(data)[:200]}")
    ev = verify_media(out_png, expect_kind="image")
    return GenResult(ok=True, file=str(out_png),
                     oneapi_request_id=meta.get("oneapi_request_id"), probe=ev,
                     detail=f"gpt-image-2 {quality} {size}")
