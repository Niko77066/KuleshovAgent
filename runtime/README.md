# Runtime（agent 执行层 · 2026-07-21 v1）

一句话：**Producer（Python 确定性 loop）拥有一切状态与执行权，Director（Codex CLI + gpt-5.6-sol）每阶段被有界调用出提案**。架构依据见 `docs/architecture.md`，调研依据见两份 SDK 调研（Claude Agent SDK / Codex SDK，结论：harness > prompt）。

## 首次/全新 checkout 先引导环境（幂等）

```bash
bash runtime/bootstrap.sh   # venv+依赖、styles/.env 软链、门禁内核与 codex 在场性、活体预检
```

## 跑一条片

```bash
# dry-run：Director 推理真跑，付费媒体生成全用 ffmpeg 占位，门禁与账本照常
runtime/.venv/bin/python runtime/run_e2e.py produce briefs/ac-26-smoke.json --dry-run

# 真跑（需 VPN 东京节点：渲染机出口 IP 白名单）
runtime/.venv/bin/python runtime/run_e2e.py produce briefs/ac-26-live.json

# review 全绿后，人工评分入库才许出厂（唯一出口门）
runtime/.venv/bin/python runtime/run_e2e.py record-score projects/<film> --score 4.5 --note "..."
```

中断/失败后重跑同一命令即续跑——状态活在 `projects/<film>/film.json`（铁律 4），
门禁进度活在 `events.ndjsonl`（账本重放出全绿集合）。

## 部件地图

| 部件 | 文件 | 职责 |
|---|---|---|
| 状态机 | `producer/state_machine.py` | 11 阶段对齐母仓 film-ir 词表；转换门清单 |
| 门禁内核 | `producer/gates.py` | kuleshov-ir CLI 边界 + guarded_patch（film.json 0444 防直写）+ 门词表映射 |
| 提案裁决 | `producer/proposals.py` | schema 校验 + patch 路径按阶段白名单；裁决不读散文 |
| 账本 | `producer/ledger.py` | events.ndjsonl 三账 append-only；pass 无证据即抛 |
| 能力预检 | `producer/capabilities.py` | 活体探针出 capabilities.json；合同门可加载断言 |
| adapters | `producer/adapters/` | tts_minimax / gpt_image / seedance / footage / judge / render_http，全部 real+dry_run 双模式，统一 request_id/成本/ffprobe 实测 |
| Director 边界 | `director/codex_runner.py` | codex exec --json 有界调用：stall/超时/断线 resume/env allowlist |
| 任务卡 | `director/prompts.py` | 四段式（目标/上下文/约束/完成条件），传路径不传全文 |
| 主循环 | `producer/orchestrator.py` | 阶段 handler + 裁决 + 执行 + 证据 + can_advance |

## 权力边界的结构性执法（不靠提示词）

- Director 沙箱 workspace-write 锁项目目录；film.json 常态 0444；
- codex `[features]` 关闭 multi_agent / image_generation / browser / computer_use——Director 无法绕过 Producer 直接生成或花钱；
- 一切 IR 写入走 patch_ir 提案 → 路径白名单 → kuleshov-ir patch（乐观锁+不变量）；
- `qc_pass` 只能由 Producer 实测产生；自报与实测矛盾以实测为准（measure-render 已在 dry-run 中当场抓获占位素材谎标 static_class——门是活的）。

## 已知欠账（出厂前/下一步）

- 词级强制对齐未接（wav2vec2）——audio.timeline 节级估算标 DEBT；
- Seedance 按镜生成而非按组（母仓契约是组为单元）——成本偏高，M2 收编；
- meta.budget.spent_usd 未随 ledger.costs 回写 IR（budget_guard 形同虚设）；
- BGM 通路未接（fal 凭据缺席；网关 minimax/music-2.6 端点未验）；
- kimi 评委腿被网关阻塞（母仓已知），judge 走 gemini-3.5-flash 单腿；
- 子导演并行区（anchors/motion fan-out）未拆——单 Director 线程串行（roadmap 本就 MVP 后）。

## 网关坑清单

见 memory `newapi-gateway-codex-quirks`（multi_agent 必关 / 只能 responses / 并发闸 /
strict schema 不可用 / exec resume 参数面窄 / 代理双头块 / 占位素材要全帧真运动）。
