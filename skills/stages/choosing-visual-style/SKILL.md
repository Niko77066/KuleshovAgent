---
name: choosing-visual-style
version: 1
description: 风格包路由环节——按选题气质/受众语境/片型节奏推荐风格包，低置信落 whiteboard-generalist。
---

# 环节 · 选择视觉风格

从三个轴给判断：**选题的气质、受众的语境、片型的节奏**。你只推荐——确认权在用户。

## 路由规则 [默认策略]

1. 证据密集、有来源、新闻/调查/政策/公司研究 → `research-dossier`；
2. 抽象概念、机制、原理、流程、课程型讲解 → `pixel-explainer`；
3. 其他 / 混合 / 置信不足 / 包间冲突 → `whiteboard-generalist`（公测兜底，不丢人）。

## 硬约束

- 只能推荐 registry 里 usable 的包（双件套齐全）；
- 风格×选题兼容由 Pre-Hook 按合同 incompatible_topics 硬判——被拒后在剩余合法包里
  改道，全不合法停点问人；
- 错配风格包的返工成本远高于兜底——**宁 whiteboard 毋硬套**；
- 推荐理由两三句、给用户看，说人话。
