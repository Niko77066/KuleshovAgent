---
name: charting-data
version: 1
description: 数据图表环节——把真实数据做成诚实、可读、能组页的单色图表（Lupi/Basics 手写 SVG 优先，Glance 快读兜底）；镜头需要编码真实数据时按需 load，不是风格包外观。
required_references:
  - stages/charting-data/references/charts-codex.md
  - stages/charting-data/references/catalog.md
  - stages/charting-data/references/mono-tokens.js
---

# 环节 · 做数据图表（charting-data）

一套单色数据可视化能力：48 个图型、模板驱动、诚实编码。**完整《图表品味法典》见
`references/charts-codex.md`（load 时自动注入）**——下面只写它在本仓怎么用、和 compose
怎么接。图型索引 `references/catalog.md`、视觉 token `references/mono-tokens.js` 同样自动注入；
gallery 真实实现在 `references/templates/`（按需打开），示例 `references/examples/`。

## 定位（先读，防误用）

- **这是镜头级能力，不是风格包外观。** 任意风格包（whiteboard / pixel-explainer /
  research-dossier）在某个镜头要**编码真实数据**时 `load_skill('charting-data')` 调用它，
  用完即走。它自己不是一种"风格"。
- **绝不能变成"白板的默认画皮"。** 白板包铁律是"白板是信息组织方式不是画风、画面外观由
  选题决定"（见 [`whiteboard-generalist/SKILL.md`](../../styles/whiteboard-generalist/SKILL.md)）。
  把每个镜头都套成单色 charts 版式 = 正好撞上 Judge 模板味专项。只在"这一镜确实在讲数据"
  时用它，别拿它当兜底外观。
- **诚实编码是它和"随手画个图"的唯一区别**：数据契约优先→再选图型、一图一结论、
  柱不断轴、数值∝视觉、`sqrt` 换面积、演示数据用 `rnd` 确定性伪随机。细则在法典第零/二节。

## 与 compose 的接缝（出厂前必翻译，别直搬）

上游模板是**给网页/静态 HTML 交付**写的，我们要的是**视频出厂**。三处必须翻译：

1. **依赖内联，禁 CDN。** Glance / Interactive 模板从 jsDelivr 加 ECharts/Chart.js、
   从 Google Fonts 加 Inter。我们 compose 要**确定性渲染**——出厂前把库与字体**内联/本地化**，
   不留网络依赖。**Lupi / Basics 是纯 SVG、离线可跑，移植最干净，优先选它俩。**
2. **reveal 模型要换。** 上游动效是 `obsReveal`（IntersectionObserver 滚入播 + 点击重播），
   那是网页交互模型。视频是"单条暂停时间线、seek-safe"，得把入场动画翻译成时间线关键帧
   （见 [`composing-video/SKILL.md`](../composing-video/SKILL.md) 与其 `references/`）。
   ECharts/Chart.js 自带缓动 ≠ 我们要求的真 GSAP——**compose 动画硬规则仍是真 GSAP，
   不许手搓 shim**，charts 的缓动参数只作节奏参考。
3. **确定性数据天然对味。** 法典禁 `Math.random`、用 `rnd(i,k)` 保证刷新长一样——
   这正好合我们确定性渲染要求，直接沿用。

## 用法（法典六步的本仓落法）

按 `references/charts-codex.md` 第一节六步走：判数据形状 → 审计 Lupi/Basics 候选（catalog
L1–L15 / F1–F12）→ 必要时才看 Glance → 锁真实模板 → 按图数规则组批 → 渲染+第八节自检。
交付进 compose 前，过一遍上面"与 compose 的接缝"三条翻译。库外图型走法典第六节翻译流程。
