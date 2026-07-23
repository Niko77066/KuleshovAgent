# Provider 能力清单（母仓沉淀全量收编 · 2026-07-21）

Producer 的 adapter 花名册：每行 = 一条验证过的通路。**知识本体在母仓知识包**（随生产持续进化），本表固化"env 键 + 硬规 + 验证状态"，开工预检（capabilities.json）按本表生成。

| 通路 | 状态 | env 键 | 硬规（违者出过事故） | 母仓知识包 |
|---|---|---|---|---|
| **Film IR API** | ✅ 61 测试 + 六片回归 | — | 一切写走 patch（守卫钩拦直写）；Rule Zero 查无条目即拒；合同门双点校验 | `film-ir/`（`producer/gates.py` 已接） |
| **渲染机 HTTP**（默认渲染） | ✅ 2026-07-21 token 活体验证 | `FFMPEG_RENDER_HTTP_TOKEN` | 出口 IP 白名单（值见母仓运维配置）；compose 自带 woff2 禁 local()；503 退避/422 看 logTail；切本地 docker=复现性降级走违约流程 | `references/server-render.md` + `tools/render-remote.sh`（`render_http.py` 已固化契约） |
| **APIhub 新闻素材** | ✅ 英阿片实测闭环 | `API_HUB_TOKEN` | 只做时事新闻位；broadcast-risk ≤3s；provenance/license 必登记；≠ new-api 网关 | `references/footage-sourcing.md`（`apihub.py` 已固化契约） |
| Pexels / Pixabay | ✅ | `PEXELS_API_KEY` `PIXABAY_API_KEY` | **只做纯空镜**；空镜池五铁律（一素材一次/RESERVE/时代过滤/防暗尾/零缝隙） | `references/footage-sourcing.md` |
| archive.org / Commons 公域 | ✅ | —（公域） | 叙事/证据位专用；license 层级登记 | `references/footage-sourcing.md` |
| TTS · MiniMax speech-2.8-hd | ✅ | `MINIMAX_MUSIC_API_KEY` `MINIMAX_MUSIC_BASE_URL` | >120s 必官方音色 single-pass + 声纹 gate（seed-audio 分节音色漂移根治案）；改一词整轨重做 | `references/tts-audio.md` |
| TTS · seed-audio | ✅ | （火山凭据，见飞书 env 表） | 仅 ≤120s 整片；对齐禁 whisper 比例映射，必走 wav2vec2 强制对齐 | `references/tts-audio.md` `references/forced-alignment.md` |
| Seedance 2.0 生成视频 | ✅ | （凭据见飞书 env 表） | 单次 4–15s；角色/产品必挂锚点；像素叙事 10s 慢组装（5s 会被打回）；@ref 走 `tools/oss-upload.sh` CDN | `references/seedance.md` |
| GPT-Image-2 + 拼贴 b-roll | ✅ 三闸门冒烟过 | （同网关） | 锚点静帧零文字零数字（文字走 HyperFrames 叠层）；强制三闸门 | `references/collage-broll.md` `references/image-motion.md` |
| HeyGen Avatar 4 数字人 | ✅（`avatar.py` 已接，2026-07-23） | `FAL_PROXY_BASE` `FAL_KEY`（值见飞书 env 表） | 时长=音频时长；aspect_ratio 必填；音频 2–60s；口型 100% 由 audio_url 决定；faceless 片型不用 | `references/avatar.md`（`avatar.py` 已固化契约） |
| **APIhub 事实检索** | ✅（`fact_search.py`，2026-07-23 补 research-factsearch-gap） | `API_HUB_TOKEN` | 上游工具名运行时发现（tools/list）；空手=证据不足禁编造；证据落 research/fact-search-*.json | `fact_search.py` |
| BGM · fal minimax-music v2.6 | ✅ | （fal 凭据） | 床要纹理不要旋律；压旁白下 18–22 LU；`is_instrumental`；科普片走轻律动非 pad | `references/bgm.md` |
| 成片实测层 | ✅ 四片标定 0.0015 | — | 自报与实测矛盾以实测为准；改采样参数须重标 | `tools/measure-render.py` |
| **Judge · Kimi K3** | ⚠️ 网关多图长推理超时（三坑记 README） | `KIMI_API_KEY`（分组仅 kimi） | curl 走文件负载（CF 拦 urllib UA）；推理模型 content 空判错重试 | `tools/judge/README.md` |
| **Judge · Gemini fallback** | ✅ 原生视频 live 上岗（19s 全 9 维） | `GEMINI_API_KEY`（回退 `MINIMAX_MUSIC_API_KEY`，default 分组） | **禁抽帧**：整条 mp4 经 image_url+`data:video/mp4`（video_url 会被网关静默丢）；3.1-pro 待网关开渠道 | `tools/judge/` |
| 能力预检 | ✅ | —（读 .env） | storyboard 禁路由 missing provider；.env 经 post-checkout 钩子软链进 worktree | `tools/preflight.sh` |
