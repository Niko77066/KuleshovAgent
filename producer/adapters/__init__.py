"""Provider adapter 接口（v0 骨架）。

所有外部调用（TTS / Seedance / GPT-Image / 素材检索 / 渲染机 / Judge API）唯一入口。
契约（母仓实证沉淀）：
- 每次调用留 request_id / cost / wallclock / 产物 sha256，写 events 账；
- 幂等键 = (film, target, gen_params_hash)——重试不得重复扣费；
- 失败如实抛出，禁静默降级（换引擎/换执行环境 = 合同违约流程）；
- 网关工程坑（已踩过，别重踩）：Cloudflare 拦 python-urllib UA → 走 curl/带 UA；
  推理模型 content 可能为空（thinking 吃满额度）→ 给足 max_tokens 且空 content 判错重试；
  OpenAI 兼容层 video_url 部件会被静默丢弃 → 视频走 image_url + data:video/mp4。
"""
