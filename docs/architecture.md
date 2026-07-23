# KuleshovAgent 架构（v0 · 2026-07-21）

> 承继三份文献：母仓 `docs/film-ir-context-architecture.md`（EP—子导演—评委席位设计）、
> 2026-07-20 端到端实验后与 Codex 的架构讨论（Director/Producer/Judge 独立收敛于同一结论）、
> 母仓 `docs/upgrade-plan-2026-07-21.md`（五片对照实验根因与 P0 落地）。
> 状态：设计稿。与母仓实测冲突处以实测回填。

## 0. 为什么是这个形状

五片对照实验证明：同一文件包在不同模型上产出质量差异巨大，第一解释变量是**真实评判回路的次数**，第二是**规则的可绕过性**。据此拆出两条正交轴：

- **组织架构轴**（复杂创作怎么分工）：EP 统领子导演——保证全片叙事一致 + 镜头组并行；
- **权力架构轴**（谁能改状态/花钱/放行）：Producer 独占执行权，Judge 独占创意验收权。

原 M0/M1 的失效模式 = EP 四权合一（提案/制作/门禁填写/评委）。产品化的本质就是拆权。

## 1. 角色与权力表

| 事项 | 最终负责人 |
|---|---|
| 选题观点 / 脚本措辞 / 分镜创意 / 来源候选 | EP Director |
| 状态修改 / Provider 调用 / 扣费 / 重试熔断 / 技术 QC | Producer |
| 引擎切换、合同越界 | Producer 触发用户审批（端到端时带 contract_violation 出厂候审） |
| 创意/品味 QC（hero-frame 门、成片门） | Judge |
| 风格合同修改、品味宪法、最终人工评分 | 用户 |
| 子导演任务范围 | EP 提出，Producer 固化下发 |
| 子导演产物入库 | Producer（核验文件/哈希/时长/成本后写入） |

**子导演不能直接修改主 Film IR**——只返回提案与资产，Producer 核验后入库。

## 2. Producer Runtime（确定性控制面）

```
producer/
├── state_machine.py   # brief→research→blueprint→script→audio→storyboard→
│                      # anchors→motion→compose→review→deliver
│                      # （hero_frames/awaiting_human_score 已降级为转换门，非独立阶段）
│                      # 每个转换有前置 Gate 清单，跑不过就不许转
├── gates.py           # 复用母仓 film-ir：G1 套件 + style.contract.{plan,render,amend}
├── adapters/          # TTS / Seedance / GPT-Image / 素材检索 / 渲染机 / Judge API
│                      # 统一留 request_id、成本、产物哈希；幂等键；禁静默降级
└── ledger.py          # events append-only；决策/成本/门禁三账
```

关键机制（全部在母仓验证过）：

1. **Rule Zero 前置授权**：一切生成动作必须对应 IR 已有条目，查无即拒（film-ir execute 已实现）；
2. **风格合同两点校验**：storyboard 按声明预检（花钱前）、review 按成片实测终检（`measure-render` 帧差/`<video>` 计数）；带宽内 amendments 可调且留痕，越界=违约；
3. **能力预检**：开工产出 capabilities.json，storyboard 禁止路由到 missing 的 provider；
4. **状态即门**：`deliver` 前置条件 = review 门套件全绿（合同零违约 + 评委报告在档 + 音画质检达标）；全绿即出厂，修改意见走返工回路——不设"等人工评分"的中间态（spec v2 端到端口径）。

## 3. Director ↔ Producer 接口（本系统的宪法）

不传自然语言长对话，传结构化提案（schema 见 `schemas/proposal.schema.json`）：

```json
{"type": "storyboard_proposal", "shots": [{"id": "s01_hook", "intent": "...",
  "provider": "seedance", "voice": "collage_broll", "duration": 8.4, "reason": "..."}]}
```

Producer 返回机器裁决（`schemas/verdict.schema.json`）：

```json
{"status": "rejected", "violations": [{"code": "STYLE_CONTRACT_VOICE_MISSING",
  "message": "声部 collage_broll 0 镜 < 下限 3"}],
 "allowed_actions": ["revise_storyboard", "amend_within_bounds", "flag_contract_violation"]}
```

Director 的说服（"纸纹已经足够表达像素感，请放行"）对 Producer 无效——它只会重放 validator 输出。

## 4. Judge（隔离评委）

形态照母仓 `tools/judge/` 实测定型：

- 证据包隔离：contact sheet + 逐镜帧 + Golden 并排 + L0 报告 + 无创作理由的 manifest；
- **密集抽帧主评 + 原生视频兜底**：主评腿 gpt-5.6-sol 本地 ffmpeg 密集抽帧（≤2fps/120 帧，运动工艺从帧间差可判），gemini-3.5-flash 原生视频（含音轨，D5 全维可评）兜底；模型链 `gpt-5.6-sol 密集抽帧 → gemini-3.5-flash 原生视频` 可配置（2026-07-23 反转）；
- 引用纪律：无镜头 ID/时间码的判断标 invalid，整报重评；
- **先校准后放权**：与人工分 Spearman ρ ≥ 0.7 且无系统性放水前，只并行记录不拿否决权；
- 首个 live 数据点（2026-07-21，hf 片）：19s 出全 9 维，均分 4.78 vs 人工 4.67。

## 5. 三处全局屏障（不许拆给子导演）

```
剧本定稿 → 音频时间线定稿 → 分镜定稿
```

由 EP 单上下文完成；之后进入并行区（anchor N → motion N），compose 是唯一收敛屏障。
hero-frame 品味门插在剧本定稿后、分镜铺开前——最大方差决策（视觉承诺）在沉没成本前采样，无条件触发。

## 6. C 端呈现

用户只见一个统一助手，后台是 Director 提案 → Producer 拒绝/执行 → Judge 验收 → 统一口径回复：

> "剧本已完成。制片检查发现像素镜头占比 22% 低于风格要求 40%，正在重做 3 个叙事镜头。"

C 端可靠性清单（Producer 职责，MVP 后逐项补）：任务持久化/断点恢复、扣费幂等、取消与退款锚点、进度事件流、供应商熔断、内容安全、多租户。

## 7. 反教训（不做什么）

- 不从头重写视频 Agent——母仓 film-ir + 合同 + 实测层就是 Producer 的种子，包一层不重写；
- 不做精确比例 Schema 压平创意——合同用范围与在场性，比例地板按 Golden 实测立（母仓已踩过"播册比例神话"的坑）；
- 不先建 DAG/队列/数据库——薄壳连续跑通 3–5 条片，再谈常驻服务。
