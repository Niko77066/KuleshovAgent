---
name: composing-video
version: 1
description: 组装环节——HyperFrames composition 契约与 golden 样例路由。
---

# 环节 · 组装成片

写 HyperFrames composition（compose/index.html），把已烘焙 clip、旁白、字幕组装成片。

## 硬约束

- **先读框架契约** `references/hyperframes.md`（组成结构、data-* 时序属性、确定性渲染）；
- **GSAP 只用自带真 `assets/gsap.min.js`**（`cp` 进 `compose/assets/` 并以 classic
  `<script src>` 引入），禁手搓 `window.gsap` shim / MiniTimeline / onUpdate 里逐帧手算
  transform（渲染机 seek 驱动会调 `timeScale()` 等生命周期方法，手搓漏一个即 capture
  rc=1；逐帧手算 = 单一缓动的机械动效，工艺下限）；万不得已自包含时整块抄
  `references/gsap-fallback-shim.md`——见该文件；
- **要做具体动效 / 用户说"更炫酷/更有动效/像发布片" → 先读 `references/hyperframes-recipes.md`**
  （F01–F16 few-shot）：先定叙事动作（出现/替换/完成/比较/交互/世界切换/并行规模），再选 1 个主配方、
  最多叠 1 个辅助，套用后写清用了哪些配方 + 关键时间点 + lint/snapshot 结果（可审计，防模板味）；
- **动效工艺下限**（judge 反模式「动效工艺缺失」的镜像，出厂前自查）：
  - 缓动有设计：入场/强调/退场用不同 ease（`power2.out`/`back.out`/`expo.inOut`…），
    禁全片一个 ease 走天下；感受词→参数对照表见 hyperframes.md；
  - 组元素入场用 `stagger`，禁同帧齐动；
  - 关键镜头要有次级运动（主体动作外的呼吸感：轻微 scale/rotate/漂移）与**收尾定帧**；
  - 动与静要有对比设计——一切都在动 = 什么都没动；
- 一切挂载时间从 audio.timeline 派生，禁手写魔法秒数；
- @font-face 只用 assets/fonts 的 woff2，禁 local() 系统字体承担正文/标题
  （渲染机字宽漂移）；素材一律相对路径（渲染机 tar 只带 compose 目录）；
- `<video>` 必须 muted；转场词汇 ≤4；字幕 ≤16 字/行、按句读切分挂 timeline 节区间；
- 引用的每个资产文件真实存在（落盘后逐一自查）。

## golden 样例（抄结构不抄内容，锁母仓 commit 1e13d5d）

- `golden/compositions/openai-78m-logs/index.html` — 9:16 竖屏（案卷风首考片）；
- `golden/compositions/hf-ai-agent-breach/index.html` — 拼贴声部完整样例。

## references

- `references/hyperframes.md` — 框架契约（属性/子 composition/媒体/变量/color grading/动画白名单/运行时/能力地图）；
- `references/hyperframes-recipes.md` — F01–F16 动效配方库（按叙事动作选 motion grammar，抄结构不抄内容）；
- `references/gsap-fallback-shim.md` — GSAP 供给纪律（自带真 GSAP 首选）+ 完整 fallback shim（seek 驱动生命周期全表）；
- `references/server-render.md` — 渲染机约束（字体自带/相对路径/tar 边界）。
