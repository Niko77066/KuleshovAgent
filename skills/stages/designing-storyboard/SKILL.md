---
name: designing-storyboard
version: 1
description: 分镜环节——全局屏障第三处，逐镜来源路由；视觉自查硬清单见 references。
---

# 环节 · 设计分镜

全局屏障第三处：全片分镜在单一上下文里定稿。音频时间线是真实时钟，视觉对齐它。

## 原则

- 镜头 id 语义命名（s01_hook 式）；每镜 duration_s 之和 = 音频总时长（±0.5s 硬校验）；
- 来源平权：哪种来源最能表达这个镜头的意图（成本只记账不进路由权重）；
- seedance 镜头三档按镜头价值路由（2026-07-23 恢复三档）：`quality` 交卷档（决定成片
  上限的镜头）/ `fast` 试方案档 / `mini` 产线档；每档须先 verify-tier 活体登记，未登记
  即 Pre-Hook 门3 拒（TIER_NOT_LIVE），不设兜底默认档；**镜头价值判断前移**——只有真正
  决定成片上限的镜头才走 seedance 高档，普通过场交 hyperframes 动效/图片动效承担；
- seedance/collage 镜头必须写 traits.engine_prompt（英文引擎指令）——intent/motion
  是给人读的中文意图，两者都要有、职责不同（提示词纪律见 generating-shot-motion）；
- seedance 镜头必须归组（≤15s、≤5 镜/组）并声明 seam_out
  （词表：tail_relay / hard_cut / transition / none——机器词表，别写散文词）；
- static_class 如实标注（成片实测会反查，谎标是五片实验翻车根因）；
- 连续静态镜 ≤2；transitions 词汇 ≤4 种；每 8–10s 一次视觉变化。

## references

- `references/visual-selfcheck.md` — 出厂视觉自查硬清单 1–15。
