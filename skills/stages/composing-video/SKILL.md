---
name: composing-video
version: 1
description: 组装环节——HyperFrames composition 契约与 golden 样例路由。
---

# 环节 · 组装成片

写 HyperFrames composition（compose/index.html），把已烘焙 clip、旁白、字幕组装成片。

## 硬约束

- **先读框架契约** `references/hyperframes.md`（组成结构、data-* 时序属性、确定性渲染）；
- **GSAP 只用自带真 `assets/gsap.min.js`**，禁手搓 `window.gsap` shim（渲染机 seek 驱动
  会调 `timeScale()` 等生命周期方法，手搓漏一个即 capture rc=1）；万不得已自包含时整块抄
  `references/gsap-fallback-shim.md`——见该文件；
- 一切挂载时间从 audio.timeline 派生，禁手写魔法秒数；
- @font-face 只用 assets/fonts 的 woff2，禁 local() 系统字体承担正文/标题
  （渲染机字宽漂移）；素材一律相对路径（渲染机 tar 只带 compose 目录）；
- `<video>` 必须 muted；转场词汇 ≤4；字幕 ≤16 字/行、按句读切分挂 timeline 节区间；
- 引用的每个资产文件真实存在（落盘后逐一自查）。

## golden 样例（抄结构不抄内容，锁母仓 commit 1e13d5d）

- `golden/compositions/openai-78m-logs/index.html` — 9:16 竖屏（案卷风首考片）；
- `golden/compositions/hf-ai-agent-breach/index.html` — 拼贴声部完整样例。

## references

- `references/hyperframes.md` — 框架契约；
- `references/gsap-fallback-shim.md` — GSAP 供给纪律（自带真 GSAP 首选）+ 完整 fallback shim（seek 驱动生命周期全表）；
- `references/server-render.md` — 渲染机约束（字体自带/相对路径/tar 边界）。
