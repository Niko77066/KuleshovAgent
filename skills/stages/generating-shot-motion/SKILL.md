---
name: generating-shot-motion
version: 1
description: 镜头生成环节——seedance 提示词纪律/时间戳编排/接缝设计的落点。
---

# 环节 · 生成镜头运动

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
