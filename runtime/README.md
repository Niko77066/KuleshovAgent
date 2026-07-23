# Runtime（agent 执行层 · 2026-07-22 v2）

一句话：**EP Agent 主循环（`agent/loop.py`）决定怎么做；确定性护栏面
（`producer/toolface.py` + Pre/Post Hook）决定能不能**。一切副作用只经工具调用；
runtime 可插拔（Kimi K3 生产默认 / GPT-5.6-sol fallback，切换落账本）。
架构契约见 `docs/agent-spec-v2.md`。

## 首次/全新 checkout 先引导环境（幂等，无母仓依赖）

```bash
cp .env.example .env        # 填密钥（本仓自持，不再软链母仓）
bash runtime/bootstrap.sh   # venv + vendored film-ir + registry + 母仓路径零命中自检 + 活体预检
```

## 跑一条片

```bash
# dry-run：EP 推理真跑，付费媒体生成全用 ffmpeg 占位，门禁与账本照常
runtime/.venv/bin/python runtime/run_e2e.py produce briefs/ac-26-smoke.json --dry-run

# 真跑（需 VPN 对应节点：渲染机出口 IP 白名单；档位先过活体验证）
runtime/.venv/bin/python runtime/run_e2e.py verify-tier seedance quality
runtime/.venv/bin/python runtime/run_e2e.py produce briefs/ac-26-live.json

# v0 程序主循环对照/应急通道
runtime/.venv/bin/python runtime/run_e2e.py produce briefs/<b>.json --legacy

# review 门套件全绿自动 deliver（2026-07-23 拍板：人工评分转异步语料，不挡出厂）
# 评分随时登记（评委校准语料，漏一片少一片）：
runtime/.venv/bin/python runtime/run_e2e.py record-score projects/<film> --score 4.5 --note "..."

# shadow A/B（同 brief 双 runtime 对比，切默认模型的三关证据之一）
runtime/.venv/bin/python evals/shadow_compare.py briefs/<b>.json --dry-run
```

中断/失败后重跑同一命令即续跑——状态活在 `projects/<film>/film.json`（铁律 4），
门禁进度活在 `events.ndjsonl`（账本重放出全绿集合），幂等键保证零重复扣费。

## 部件地图

| 部件 | 文件 | 职责 |
|---|---|---|
| EP 主循环 | `agent/loop.py` | 感知→规划→行动→观察；fallback 换模落账本；review 收束只认实测 |
| AgentRuntime | `agent/runtime/` | KimiChatRuntime（K3 原生 tool loop，assistant 完整回传）/ CodexExecRuntime（codex exec --json + JSON 工具协议）；统一事件 agent-events.ndjsonl |
| 上下文经济 | `agent/runtime/context_economy.py` | 四层防线（vendor 自 Claude Code 拆解）：工具结果落盘转引用（50K/单条、200K/轮）→ usage 锚点计数（永不全量累加）→ microcompact 清旧工具结果 → LLM 9 段摘要 + transcript 归档；压缩连续失败 3 次熔断 |
| 护栏面 | `producer/toolface.py` | 工具注册表（按阶段暴露子集）+ 派发；generate_shots 批量 + 有界并发 + lease/幂等/预留 |
| Pre-Hook 七门 | `producer/hooks/pre.py` | Rule Zero / 预算预留 / 档位活体白名单 / 时长画幅 / engine_prompt / 风格×选题 / 幂等 |
| Post-Hook | `producer/hooks/post.py` | 成本入账 + 哈希 + ffprobe 实测写回 IR + 预留冲销 + spent_usd 回写；`qc_pass` 只能在这里产生 |
| 状态机 | `producer/state_machine.py` | 11 阶段词表；`can_advance` 只裁决不驱动（只被 Hook 调用） |
| 门禁内核 | `producer/gates.py` | vendored kuleshov-ir CLI 边界 + guarded_patch（0444 守卫钩 + 进程内串行） |
| Skill 面 | `producer/skills.py` + `skills/registry.json` | load_skill 唯一入口；required_references 确实注入；context-manifest 留痕 |
| 账本 | `producer/ledger.py` | 三账 append-only；pass 无证据即抛 |
| adapters | `producer/adapters/` | 密钥只在这层；real+dry_run 双模式；统一 request_id/成本/实测 |
| v0 对照 | `producer/orchestrator.py` + `director/` | --legacy 程序主循环（应急与 shadow 对照） |

## 权力边界的结构性执法（不靠提示词）

- film.json 常态 0444；一切 IR 写走 ir_patch → 阶段路径白名单 → 乐观锁+不变量；
- Agent 无 provider 直调权（密钥只在 adapter 层）；`qc_pass` 只能由 Post-Hook 实测产生；
- 花钱前必须预留、预留+已花>cap 即拒；档位未活体验证即拒，**无兜底默认档**；
- write_file 工具拒写 film.json/账本/证据目录；evidence 只能由 Hook 产出。

## 已知欠账（如实）

- KimiChatRuntime 真网关冒烟已跑通 research→script（2026-07-22，工具面固化 bug 已修）；
  完整 smoke → shadow → canary 三关（§4.6）未完成，K3 转正前 gpt56sol 仍是默认；
- 词级强制对齐未接（wav2vec2）——audio.timeline 节级估算标 DEBT；
- Golden 样片库为空（最高优先级语料缺口）；多评委投票/ρ 校准 [待验证]；
- BGM 通路未接；Seedance 按镜生成而非按组（成本偏高，M2 收编）。

## 网关坑清单

见 memory `newapi-gateway-codex-quirks`（multi_agent 必关 / 只能 responses / 并发闸 /
strict schema 不可用 / exec resume 参数面窄 / 代理双头块 / 占位素材要全帧真运动）。
