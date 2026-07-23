---
name: writing-natural-script
version: 1
description: 剧本环节——But/Therefore 叙事链 + 逐节旁白（narration.json），全片第一处全局屏障。
required_references:
  - stages/humanizing-copy/SKILL.md
---

# 环节 · 写自然剧本

全局屏障第一处：剧本在单一上下文里写定并定稿。

## 结构

- **But/Therefore 叙事链**，禁 And-then 流水账；开头 3 秒必须有钩子；
- 每节旁白标事实引用（F 编号）与重音词；每 8–10 秒一次视觉变化的空间在结构里留出来；
- 字数预算：中文常速 220–260 字/60s，快报体 280–320 字/60s；超预算**砍内容不掺水**。

## 产出

1. `script.md`：结构说明 + 分节剧本（节 id sec01…secNN）；
2. `script/narration.json`：`[{"id":"sec01","text":"<纯文本旁白>"}, …]`——TTS 直接吃它，
   禁 markdown/舞台指示混入 text。

## 文案质量

写作规范整体加载 humanizing-copy（required_references 自动注入）——旁白、字幕、
标题一体适用。机械门只拦行长/未解析引用/占位符；自然度交 Judge，但"实际朗读检验"
是你交稿前的自查义务。
