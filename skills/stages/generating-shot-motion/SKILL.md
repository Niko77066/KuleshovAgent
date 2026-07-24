---
name: generating-shot-motion
version: 1
description: 镜头生成环节——seedance 提示词纪律/时间戳编排/接缝设计的落点。
---

# 环节 · 生成镜头运动

## 硬规（Hook 执法，2026-07-24 用户拍板；违反 = 花钱前拦）

- **图先行不可豁免**：生成方式固定"先 image2 生图（gpt_image 出像素静帧锚）→ 再
  seedance2 生视频"。**每个** seedance 镜都必须挂 `anchor_refs`（≥1），与 pixel_narrative
  标记无关——禁翻 `pixel_narrative:false` 绕过锚点门（dvorak 实测被 EP 钻过）。
- **全片单一风格**：一个视频里所有 seedance 镜共用**同一种**手工像素风。engine_prompt
  必须含 `pixel-art`，**禁**出现 `cinematic / photoreal / paper-cut / collage / 3d render /
  realistic` 等串味词（合同 `style_lock` 逐镜执法）。锚点的 gpt_image 提示词同样锁死同一
  像素风，别让锚点写实、视频拼贴——两头对齐才不"AI光泽不缝合"。
- **风格包↔skill 不串**：本环节风格词只从当前 style_pack 的合同/skill 取，不混别的包。

## 提示词纪律（seedance.md 精要，全文见 references）

- 英文、摄影术语（dolly/tracking/rack focus…）；每镜**一个主动作 + 一个运镜**；
- 写"什么在动、镜头怎么动"，禁静态场景描述；
- 组装类配 "PACED EVENLY ACROSS THE ENTIRE CLIP" 且 duration 用 10s 慢组装
  （5s 会被打回"太快"）；
- 锚点用 @Image1 引用（顺序 = anchor_refs 顺序）；禁文字数字 logo 入画；
- 挂载尾对齐：payoff 帧落在文案字上。

## 接缝设计

组内接缝 seam_out 词表：`tail_relay`（尾帧接力续动作）/ `hard_cut` / `transition` /
`none`。尾帧接力 = 前镜结束构图就是后镜起始构图——在分镜时设计，不靠转场遮丑。

## 执行契约（Hook 执法）

生成走 generate_shots 批量工具：参数全部从 IR shots[].source.params 读——
**先把 IR 写对**（engine_prompt / seedance_tier / anchor_refs）。失败镜头定点重做
（redo 语义），幂等键保证不重付。

## references

- `references/seedance.md` — 提示词纪律全文 + 引擎参数边界；
- `references/image-motion.md` / `references/collage-broll.md` / `references/avatar.md`。
