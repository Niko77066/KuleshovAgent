# ac-26-live（精简版参考）

2026-07-23 首条 E2E 验证通过的出片链路（A 链 16:9 科普，实测成本 $5.4），
作为**结构参考**保留：完整账本（`events.ndjsonl`）、状态（`film.json`）、
实测证据包（`evidence/`）、合成入口（`compose/index.html`）与各阶段产物文档。

**二进制运行产物已清理**（素材 mp4 / voiceover / 字体副本 / contact jpg /
director-events 调试日志），因此本目录**不可直接渲染**——重跑请走
`runtime/run_e2e.py produce briefs/ac-26-live.json`。

`compose/index.html` 引用的 `assets/gsap.min.js` 规范来源在仓根 `assets/`，
见 `skills/stages/composing-video/references/gsap-fallback-shim.md`。
