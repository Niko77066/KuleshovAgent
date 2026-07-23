---
name: synthesizing-audio
version: 1
description: 音频环节——音频先行链：single-pass TTS → 对齐 → 真实时间线定稿（全局屏障第二处）。
---

# 环节 · 合成音频

全局屏障第二处：`audio.timeline` 定稿后，一切视觉时长以真实音频时间戳为准，
禁按剧本字数估时（品味宪法铁律 3：音频先行）。

**执行契约**：本阶段的全部工作 = 调一次 `tts` 工具。它自动读
`script/narration.json` 全文合成、把真实时间线写回 IR（audio.voiceover +
audio.timeline）、跑回转写校验并记门——**不需要**先 ir_patch 铺
audio.voiceover 字段（solo-dinner 实跑教训：EP 在这里绕了 40 轮）。
tts 过了直接 advance_stage(storyboard)。

## 原则

- 长片（>120s）single-pass 整条合成——分段拼接的呼吸不连贯；
- 音色平实克制零表演腔；旁白恒平，BGM 垫底不抬升（比旁白低 ~20 LU）；
- 回转写校验（whisper ≥95%）不过 = TTS 吐词有问题，整轨重做；
- 词级对齐（forced-alignment）是字幕/画面 cue 的派生源——compose 零手写秒数。

## references

- `references/tts-audio.md` — TTS 链路与混音契约（-14 LUFS / TP≤-1）；
- `references/minimax-voices.md` / `references/narration-voice.md` — 音色选择；
- `references/forced-alignment.md` — 词级对齐；
- `references/bgm.md` — BGM 生成与挂入。
