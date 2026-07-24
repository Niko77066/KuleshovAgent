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
- **APIhub 上游离线（fact_search 抛 GatewayError / 连续 000）不等于 research 死路**：改用
  你自己的联网检索能力（operator / codex 原生 web 搜索）核验事实，按同一格式写 `research.md`
  （每条 F0N + 真实 url + 获取日期），research.md 头注明"APIhub 离线，研究腿改 agent 侧真实
  检索，走同一证据通道"——这是既定兜底（见 dvorak-office 实跑）。生产模式仍禁凭记忆编造出处：
  兜底通道也必须是**真检索到的真 url**，不是记忆填数；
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
