---
name: conducting-research
version: 1
description: 事实底座环节——5–10 条编号事实，每条带出处与获取日期；素材来源检索纪律见 references。
---

# 环节 · 调研

为影片建立事实底座（research.md，事实编号 F01…F10）。

## fact_search 工具（生产模式的实时事实通路）

research 阶段工具面带 `fact_search(query, max_results)`——APIhub 文本/新闻检索，
结果 title/url/snippet/published_at，证据自动落盘 `research/fact-search-*.json`。

- **每条编号事实先检索**：生产模式禁凭记忆写事实——先 fact_search 核验/补出处，
  出处行填检索返回的 url + 发布时间 + 获取日期；
- **brief 锚点是种子不是终点**：锚点给的数字同样要检索复核，核不实就砍（宁缺）；
- **检索失败/空手 = 证据不足**：降级处理该主张（删掉或改弱），禁用记忆填数、禁编造出处；
  dry-run 可 `[DEBT-unverified]` 标注既有知识；
- query 用关键词短语（中英皆可），一事一查；交叉验证换不同关键词再查一轮。

## 原则

- 每条事实一行结论 + 出处行（URL + 获取日期）；宁可少说一件事，不说一件没根据的事。
- 区分**事实 / 来源说法 / 估算 / 推断**——写清楚是哪一类。
- 新闻片型加时效戳；相对时间词（"上周"）必须能对绝对日期核算。
- 交叉验证：关键主张 ≥2 独立来源；单源主张明确标注。
- 编号事实是下游引用的锚（剧本 F 引用未解析 = 机械门拒）。

## references

- `references/footage-sourcing.md` — 实拍/检索素材三层方案（Pexels 空镜 /
  archive.org 公域档案 / APIhub 新闻）与空镜池五铁律。
