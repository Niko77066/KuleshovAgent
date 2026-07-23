# KuleshovAgent · Agent 设计规格 v2

> 状态：**v2 定稿草案，2026-07-22**。本文件是本仓的权威工程契约，直接取代同名 v1 草案（v1 的实验教训表已并入 §13）。
>
> **修订 2026-07-23（用户拍板）**：人工评分从出厂唯一门降级为**异步校准语料登记**——
> review 门套件（render.metrics / style.contract.render / judge.final / loudness /
> blackframe）全绿即自动 deliver，修改意见走返工回路；`contract_violation` 候审
> 逻辑不变（仍禁 deliver）。本条覆盖 §2 核对表第 1 行与 §13 相关表述；
> 评分继续经 record-score 入库（Golden/ρ 校准语料，漏一片少一片）。
> 设计依据：《Pro 链路视频生产架构》图（用户认可的目标架构，方向依据、非逐字实现方案）、五片对照实验、哈兰德 A 链 4 次翻车 + chat-ask-ai-leak 夜跑实录、飞书《Prompt/Skill 知识体系改造方案》（wiki GD5Nw0fi…，已 lark-cli 全文核读）、2-2-video / Humanizer-zh / hyperframes-launches 三个外部 skill 仓、本仓 v0 代码全量审读。
> 与实测冲突处，以实测回填。

---

## 0. 决策摘要（十条拍板）

1. **Runtime**：不迁 Codex SDK。`AgentRuntime` 抽象下两个实现——`KimiChatRuntime`（Kimi K3，自建 OpenAI-compatible tool loop，必须完整回传含 `reasoning_content` 与 `tool_calls` 的 assistant message）+ `CodexExecRuntime`（GPT-5.6-sol，沿用已踩平的 `codex exec --json`）。**生产默认 = GPT-5.6-sol 推理 high（gpt56sol/codex），Kimi K3 推理 MAX 为 fallback**（2026-07-22 拍板 K3 默认 → 2026-07-23 反转回 codex 主力：K3 网关多模态未接[524]+prompt cache 欠账暂缓，待两者解决后再上主力；见 §4.5 与 runtime/models.yaml）。
2. **逐镜头并发不用 subagent**：同质镜头生成 = 一个决策轮内的批量工具调用 + harness 有界并发 + 每镜 lease/幂等键/预算预留。图中 "motion workers × N" 子导演是**有意偏离**（§6）。
3. **独立仓**：一次性 vendor 母仓已验证资产（film-ir、styles、tools、品味宪法、知识包），迁移后本仓独立版本化；删除 styles/.env 软链、`KULESHOV_MOTHER`、一切 `~/kuleshov` 运行时路径。独立性验收定义在 §12.3。
4. **风格包 = playbook skill + 同名 contract.json 双件套**：skill 管创作方法，contract 留在护栏面管机械硬门；缺任一侧该包不可用；版本哈希进项目 manifest（§8.3）。
5. **首发三个风格包**：`research-dossier`（案卷调查泛化）、`pixel-explainer`（像素知识讲解）、`whiteboard-generalist`（公测兜底）。路由低置信一律落 whiteboard-generalist（§9）。
6. **机械约束全部 Hook 硬门化**：档位活体白名单、预算预留、时长、画幅、engine_prompt 在场、风格×选题兼容、幂等、证据强制。Agent 声明仅建议，不设代码兜底默认值。
7. **软审美不硬门化**：自然度、品味、模板味交给 Judge 与人工分；正则只拦可机械判定项（字幕长度、占位符、未解析引用）（§10）。
8. **Judge 隔离是不变式**；多评委投票、ρ≥0.7 校准放权、Golden 并排都是**已设计未兑现**——Golden 库当前为空，本 spec 不宣称其生效（§11）。
9. **三大全局屏障**（剧本定稿→全片时间轴定稿→分镜定稿）由主 EP 单上下文持有，不拆给 subagent（不变式）。
10. **密钥零明文**：spec 与仓内只允许 `api_key_env: NEW_API_KEY` 式引用；`.env` 本仓自持 + `.env.example` 入库。

**效力标注约定**（全文使用）：
- **[不变式]** 动架构才能改，改前先读五片实验复盘；
- **[默认策略]** 当前最优解，可被实测数据推翻；
- **[实验假设]** 有方向无数据，需实验验证后转正；
- **[待验证]** 已设计未实现或未校准，禁止在任何文档里写成"已生效"。

---

## 1. 目的与非目标

**目的**：一个面向 C 端公测的独立视频生产 Agent——EP Agent 用规划能力接住长尾输入（泛化），确定性护栏保证副作用不可绕过（可靠），风格包 skill 化承载品味（生长）。

**非目标**：不定义 UI/计费/多租户；不锁定推理模型的永久选型（模型清单是当前约束不是架构）；不在跑通 3–5 条片前建队列/DAG/常驻服务。

---

## 2. 架构图逐项核对表

> 口径：**"架构方向一致" ≠ "所有实现完全一致"**。逐项标注现状、证据、修正与定性。

| # | 图中要求 | 当前 spec/代码 | 证据 | 问题 | v2 修正 | 定性 |
|---|---|---|---|---|---|---|
| 1 | 用户主权：审批引擎切换/合同越界，人工评分出厂唯一门 | 遵循 | `state_machine.py` deliver 门含 `human_score.recorded`；`orchestrator.record_score` | 无 | 保留 | [不变式] |
| 2 | Brief Interviewer：花钱前访谈 + 风险预检（事实/版权/成本） | **已实现（2026-07-23）**：`run_e2e.py interview "<一句话>"` → EP（interviewing-brief skill + ask_user/write_brief）访谈成 schema 合法 brief；`--assume-defaults` 支持非交互（系统代答留痕 confirmed=false）。手写 JSON 保留为快速通道 | `runtime/interview.py`、活体冒烟 `briefs/quantum-vs-classical-computers.json` | 机械风险预检在 Pre-Hook（风格×选题/预算/档位），判断部分在 skill 风险预检节 | 功能 [不变式]，"独立角色"形态可替换 |
| 3 | EP Agent 主循环：感知→规划→行动→观察 | **未遵循**：程序主循环驱动 11 阶段，LLM 每阶段有界提案 | `orchestrator.py:659-674` | v1 spec 声称 agent-led，代码仍是 v0 | v2 落地 `agent/loop.py`；orchestrator 阶段实现拆成工具（§12.2 迁移清单#6） | [不变式]（方向） |
| 4 | EP 运行时 = **Codex SDK** | 偏离：`codex exec` 子进程 | `director/codex_runner.py` | — | **有意偏离**：SDK 是 CLI 薄封装；网关约束（multi_agent 必关、只认 responses）实测在先；K3 必须自建 loop，SDK 根本装不下 | 可替换实现（§4） |
| 5 | 三大全局屏障单上下文 | 部分遵循（同 thread resume 串上下文） | `orchestrator._director` resume 逻辑 | — | 保留并写进 EP prompt | [不变式] |
| 6 | 子导演：research / storyboard / compose / recovery | 无 subagent，全部内联 | orchestrator 各 stage handler | — | 默认内联；仅按 §7.1 三条准入升 subagent；recovery 本质是幂等+定点 redo 机制，不是常驻角色 | [默认策略] |
| 7 | **motion workers × N** subagents | 串行单线程 | `stage_motion` for 循环 | 同质并发装进 subagent 是形态误配 | **有意偏离**：批量工具 + 有界并发 + lease（§6） | 架构规则（§6） |
| 8 | Judge：隔离证据包 + 引用纪律 + 多评委投票 + 先校准后放权 | 隔离与引用纪律已实现（单腿）；投票/校准未开始 | `adapters/judge.py`、`judge/ROLE.md`、`agent-manifest.yaml veto:false` | Golden 空、ρ 校准无语料、投票未写 | 隔离保留；投票 [待验证]；Golden 列为最高优先级语料缺口 | 隔离 [不变式]；其余 [待验证] |
| 9 | 确定性护栏面 = 一切副作用唯一通道（Pre/Post Hook） | 部分：validator/账本/守卫钩已硬，但"工具 + Hook"形态未成，机械约束有盲区 | `gates.guarded_patch`、`proposals.py`；反例：tier 档位靠 Director 自觉（哈兰德 #1） | 档位/预算预留/兼容判缺硬门 | 工具注册表 + Pre/Post Hook（§5），机械硬门清单落地 | [不变式] |
| 10 | Film IR 数字底片唯一事实源 | 遵循，但 CLI 在母仓 venv | `gates.py:26` | 独立性违约 | vendor 进本仓 `ir/`（§12.1） | IR [不变式]；实现 vendored |
| 11 | Ledger 三账 append-only、pass 挂证据 | 遵循 | `ledger.py:39-46`（pass 无证据直接抛） | `meta.budget.spent_usd` 未随账本回写 IR | 保留 + 预算预留/回写（§5.2） | [不变式] |
| 12 | 品味资产：宪法置顶 / 风格包 / Golden / 考片制 | 依赖母仓（styles 软链、宪法=母仓 CLAUDE.md） | `bootstrap.sh:18-19`、v1 §9.1 | 独立性违约；Golden 为空 | 宪法定稿迁 `constitution/`；风格包 skill 化迁本仓；考片制上架流程保留 | 双件套 [不变式]；存放=本仓 |
| 13 | 花钱阶梯：文本→图片→视频→整片渲染逐级过门 | 遵循 | `state_machine.TRANSITION_GATES` | — | 保留；门清单只裁决不驱动 | [不变式] |
| 14 | 评估金字塔 L0–L5，前三层拦 80% 废片 | L0/L1 实测层已有；L2/L3 未成体系 | `verify.py`、measure-render | — | 如实标注；L3 VLM 逐镜头 [待验证] | [默认策略] |
| 15 | 模型可插拔，roles 与模型解耦 | 遵循 | `agent-manifest.yaml` | 需限定生产模型清单 | AgentRuntime 承载；清单=K3 + 5.6-sol（当前约束） | 解耦 [不变式] |
| 16 | 7 片型 × N 风格包 | 2 个风格包（且在母仓） | `~/kuleshov/styles/` | — | 首发 3 包（§9），考片制上架再生长 | [默认策略] |

---

## 3. 权力架构（不变式层）

| 权力 | 归属 |
|---|---|
| 澄清 / 选题 / 剧本 / 分镜 / 风格与链路选择 / 路由 / 状态迁移**决策** / 返工策略 | **EP Agent** |
| 副作用**放行**（改状态 / 花钱 / 写 IR / 出厂） | **Hook 关卡**（确定性代码，零 AI） |
| 创意/品味**验收** | **Judge**（隔离，校准期无否决权） |
| 品味宪法 / 合同带宽 / 人工评分 / 引擎切换与合同越界审批 | **用户** |

五条铁律 [不变式]：

1. **决策自由，执法确定**——Agent 定"怎么做"，Hook 定"能不能"；改道可以，跳门不行。
2. **护栏不可被说服**——一切副作用只经工具 + Hook；Hook 只读结构化输入与 validator violations，不读自然语言辩护。
3. **不信自报，信实测**——完成声明必须有真实文件 + 媒体实测 + 哈希 + 成本 + 门禁证据；**退出码不是成功标准**（`tee` 掩码、日志句崩实录），成败只认账本 + 实测。
4. **创作者不当评委**——Judge 不读创作理由，只读隔离证据包。
5. **上下文经济**——宪法常驻置顶，playbook 按需加载；重活外派时 EP 只留决策摘要。

**同一护栏面覆盖一切调用者**：EP、subagent、批量 worker 走同一套工具与 Hook；Hook 拦的是"工具调用"这个动作，与调用者身份无关。Agent 不能直接写主 Film IR、直接调 Provider、伪造 `qc_pass`、绕过成本账本——这四条由结构保证（film.json 0444 守卫钩、密钥只在 adapter 层、qc_pass 只能由 Post-Hook 实测产生、成本由 Post-Hook 自动入账），不靠提示词。

---

## 4. Agent 运行时

### 4.1 结论：AgentRuntime 双实现 [默认策略]

```
AgentRuntime（统一接口 + 统一事件模型）
├── KimiChatRuntime    # Kimi K3：OpenAI-compatible Chat Completions 原生 tool loop（fallback，2026-07-23 反转后）
└── CodexExecRuntime   # GPT-5.6-sol：codex exec --json 子进程（生产默认主力，不迁 SDK）
```

**为什么不迁 Codex SDK**：①官方 TS/Python SDK 本质是 CLI 子进程 + JSONL 的薄封装，能力面与现有 `codex_runner.py` 重合；②网关约束（multi_agent 必关、wire_api 只认 responses、strict schema 不可用、并发闸紧）全部在 CLI 层实测踩平，换封装等于重踩一遍；③Kimi K3 走 Moonshot 自己的 Chat Completions 协议，Codex 生态装不下它——双模型约束下 SDK 迁移只覆盖一半，抽象必须自建。**"SDK 名字更像 Agent"不构成迁移理由。**

**为什么 K3 必须自建 loop**：Kimi 多轮工具调用要求把上一条 assistant message **完整**回传（含 `reasoning_content` 与 `tool_calls` 数组，tool result 带原 `tool_call_id`），任何截断都会破坏后续推理。这是 KimiChatRuntime 的第一条实现纪律，冒烟验收必须从 events 日志里核对回传完整性。

### 4.2 统一接口

```python
class AgentRuntime(Protocol):
    def start(self, task: TaskCard, *, tools: list[ToolSpec],
              session_dir: Path, budget: TurnBudget) -> SessionHandle: ...
    def resume(self, session: SessionHandle, feedback: str) -> SessionHandle: ...
    def cancel(self, session: SessionHandle, *, reason: str) -> None: ...
    # 消费方式：iter_events(session) —— 统一事件流，逐条落盘
```

- **session ↔ 任务一一映射**：三大全局屏障共用一个 session（resume 串上下文）；并行任务各开新 session + 窄任务卡。
- CodexExecRuntime 的 resume = `codex exec resume <thread>`；KimiChatRuntime 的 resume = 从落盘 messages 数组续拼（messages 即会话状态，落 `session/messages.jsonl`）。
- cancel 必须幂等，且落 `session_cancelled` 事件（含已发生副作用清单，从账本反查）。

### 4.3 统一事件模型

两个 runtime 的原始事件（codex JSONL / Kimi chunk）各自原样落盘，另译成统一事件写 `agent-events.ndjsonl`：

```
session.started {session_id, runtime, model}
message.delta / message.completed {text}
tool.requested {tool_call_id, name, args_digest}
tool.completed {tool_call_id, ok, violations?, evidence?}
turn.completed {usage, finish_reason}
turn.failed {kind, detail}
session.ended {reason}
```

失败分类（`turn.failed.kind`）：`auth / process_exit / tool_failure / timeout / stall / refusal / length_truncation / empty_output / policy_denied / needs_input`。

**finish_reason 处理**：
- `stop` → 正常收束；
- `tool_calls` → 执行工具（经护栏面）后回喂；
- `length` → 判 `length_truncation`：全局屏障任务立即 fail（不接受截断的定稿），机械任务允许一次"继续完成"续写；
- 空输出 / content filter → 判 `empty_output` / `refusal`，各限 2 次有界重试后停点问人；**空输出不是成功**。

### 4.4 预算与超时

- turn 总时长 1800s + stall 300s（无新事件即 kill）——双闸沿用实测值；
- `max_tool_rounds`：单 turn 默认 40 轮工具往返，触顶判 `needs_input`（防循环空转）；
- 瞬断（429/5xx/断流）退避重试 ≤4 次，resume 不重做已完成工作；
- 每 turn 记录 usage 入账本（tokens 也是成本）。

### 4.5 模型路由 [默认策略]

- **现行（2026-07-23 反转拍板）**：EP 主循环默认 **GPT-5.6-sol / reasoning high（gpt56sol/codex）**；**Kimi K3 / 推理 MAX 为 fallback**——背景：K3 网关多模态未接（一律 524）+ prompt cache 欠账暂缓，K3 待两者解决后再上主力。切到 fallback 必须落账本（`runtime_fallback` 事件），不允许静默换模。
- **沿革（如实）**：2026-07-22 曾拍板 K3 为生产默认、5.6-sol 为 fallback；因上述网关/cache 欠账，07-23 反转——5.6-sol 本就是唯一实测跑通 E2E 的组合，现转正为默认，K3 降级 fallback（网关多模态/cache 解决 + 冒烟 shadow 通过后再议主力，§4.6）。
- reasoning effort 路由：全局屏障（剧本/时间轴/分镜定稿）与失败归因 = 该模型最高档（K3 = MAX，5.6-sol = high）；机械阶段（资产搬运、格式转换类工具编排）可降一档。
- 动态工具加载：工具注册表按阶段暴露子集（research 阶段看不到 render 工具），压上下文也收权力面。

### 4.6 shadow / canary 切换条件

runtime 或模型切换必须依次满足：①smoke brief dry-run 全门绿；②shadow 同 brief 对比无门禁回归、golden 回归分不降；③canary 真实 brief ≥3 条零人工接管且成本/时延在预算内。三关证据都在账本里，缺一不切。

---

## 5. 确定性护栏面

生命周期 [不变式]：`工具调用 → Pre-Hook 裁决 → 执行 → Post-Hook 实测入账 → 结构化回喂`。拒绝时只回放 validator violations，Agent 修订重来（≤3 轮后停点问人——夜跑教训：拒了不给改机会，每个小疏漏都变停点）。

### 5.1 工具面（副作用只此一门）

- **IR 四动词**：`ir_read / ir_patch / ir_validate / ir_execute`（vendored film-ir，CLI JSON stdout 契约不变）。写只走 patch（乐观锁 + 守卫钩 + 阶段路径白名单，`proposals.PATCH_ALLOW` 沿用）。
- **Provider 工具**：`tts / generate_image / generate_shots / search_footage / render / avatar`。密钥只在 adapter 层；统一 request_id / 幂等键 / 成本 / 产物哈希；禁静默降级、禁 adapter 内自动换 provider。
- **实测工具**：`measure_render / ffprobe / transcribe`（whisper）。
- **elicitation**：向用户提结构化问题（brief 访谈与宪法级停点共用）。
- 工具参数的类型/默认值/合法范围**全部写在工具 schema**，skill 不复述参数（治理规则，§8.1）。

### 5.2 Pre-Hook 机械硬门清单 [不变式]

| 门 | 规则 | 教训来源 |
|---|---|---|
| Rule Zero | 生成动作必须对应 IR 已有条目，查无即拒 | 母仓实证 |
| 预算预留 | 花钱前 `reserve(cost_est)`，预留+已花>cap 即拒；Post-Hook 以实际成本冲销并回写 `meta.budget.spent_usd` | v0 欠账（budget_guard 形同虚设） |
| 档位活体白名单 | 每个将被路由的 tier/model 必须开工前**活体验证真能出片**；路由到未验证档位即拒，不设兜底默认档 | 哈兰德 #1/#2（fast/mini 网关 404，代码默认 fast 兜底炸片） |
| 时长/画幅 | provider 边界本地先拦（如 seedance duration 整数 4–15） | 已落地，保留 |
| engine_prompt 在场 | 生成镜头缺引擎提示词即拒（禁中文意图直喂引擎） | 3.5 分片根因 |
| 风格×选题兼容 | brief 定稿前跑合同声明的 `incompatible_topics` 硬判（如写实真人×版权墙），冲突即拒并给改道选项 | 哈兰德 #3 |
| 幂等 | 幂等键 = hash(film, shot_id, engine_prompt, tier, anchors)；键命中且产物在场即跳过，禁重付 | 网关 #9（重跑白烧 $2.7/镜 + 撞 `qc_pass→generated` 非法转移） |

### 5.3 Post-Hook

成本入账（含 oneapi request id 反查凭据）→ 产物哈希 + ffprobe/measure 实测 → 实测写回 IR（`gen.duration_actual_s` 等）→ 合同 render 终检（自报与实测矛盾以实测为准）。`qc_pass` 只能在这里产生。

### 5.4 状态迁移与 Film IR / Ledger

- `can_advance` 门清单**只裁决不驱动**（驱动是 EP 的事）；阶段词表沿用 film-ir `STAGES` 不自造。
- Film IR：合同数值叶子 `{value, amend:[lo,hi]}`，带宽内 amend 留痕、越界=违约（`contract_violation` 停 review 候审，禁 delivered）；租约 + manifest 支撑并行重入与定点重做。
- Ledger：决策/成本/门禁三账 append-only；**pass 必须挂证据文件**（结构性执法，`ledger.gate` 已抛错）。表达降级 = 工具降级 → 合同违约流程。

---

## 6. 逐镜头并发（架构规则）

**结论：同质镜头并发不需要 subagent，用户方向正确，落为规则。**

1. 主 Agent 在一个决策轮里提出批量生成——**优先级①**批量工具 `generate_shots({shots:[...]})`；**②**同一 assistant message 里多个 `generate_shot` tool calls（两个 runtime 都原生支持并行 tool calls）；
2. harness 有界并发执行（并发度按网关并发闸配置，默认 3）；
3. 每镜独立：lease（写进 IR）、幂等键、预算预留、独立结果与证据；
4. **单镜失败不取消已成功镜头**；结果按原 `tool_call_id` 逐镜回喂（含 violations）；
5. 下一决策轮 EP 只对失败镜头定点重做（redo 语义，不撞 `qc_pass` 不变量）。

**subagent 仅当**：需要独立调研、异质创意推理、上下文预算隔离或 Judge 隔离时创建（§7.1）。禁止为与架构图字面一致而保留 motion worker subagent——同质镜头间没有需要隔离的上下文，只有需要限流的 IO。

## 7. 子导演与 Brief

### 7.1 subagent 准入三条 [默认策略]

①**隔离**（Judge 必须，不可省）；②**异质推理**（如深度调研需要独立展开的长上下文）；③**上下文预算**（撑爆主上下文才外移）。subagent 走同一工具与护栏面，只交提案与资产、不直写主 IR；EP 只留其决策摘要。

### 7.2 Brief 阶段

花任何钱之前：EP 加载 brief 环节 skill，经 `elicitation` 工具补齐结构化 brief（`schemas/brief.schema.json`：要什么结果/给谁看/什么叫完成/时长画幅品牌禁区/未决问题与系统代答假设）；风险预检里可机械判的（风格×选题兼容、预算、能力档位）由 Pre-Hook 硬判，需判断的（事实风险、敏感度）写进 brief 交用户确认。brief 定稿落盘并锁定（2-2-video 纪律：lock the brief）。

---

## 8. 知识与 Skill 架构

### 8.1 治理规则（源：飞书规范，全文已核读；仓内落地 `docs/knowledge-governance.md`）

1. 写指令先过两问：帮模型决定→**原则**；替模型决定→**规则**。规则再问归属：所有权问题（合规/协议/schema）→永久规则不挂批注；能力问题→挂 `<!--# 补偿@<模型>: 一句话 bad case -->`，换代批量候删。
2. bad case 先补原则；同类问题在已有原则下复发才升规则。
3. 新知识落点顺序：**可代码判→先补 Gate** → "怎么做到"→环节 skill → 高优场景"必须达到什么效果"→场景 skill → 全片型交付底线→`contracts/video.contract.json` → 全模态成立→主 Agent prompt。
4. **同一知识只有一个权威落点**，其他层只引用或加载，不复制近义版本。
5. 工具参数全在工具 schema；skill 不复述参数。
6. stage worker prompt 近空：身份 + 任务简报 + 输入 + 交付位置 + 完成条件。
7. **prompt 与 skill 英文版是单一真相源**，中文版自动翻译只供审阅（`prompts/en/` SSOT，`prompts/zh/` 生成）。

### 8.2 三类 skill 与命名规则

```
skills/
├── stages/<gerund-phrase>/SKILL.md [+ references/]   # 环节 skill：怎么做到
├── scenes/<scene-id>/SKILL.md                        # 场景 skill：重要场景的效果要求
└── styles/<style-id>/SKILL.md [+ references/]        # 风格包 playbook
contracts/
├── styles/<style-id>.contract.json                   # 与风格包同名，护栏面持有
└── video.contract.json                               # 全片型交付底线（机械部分）
```

**环节 skill 首发清单**：`choosing-visual-style`、`conducting-research`、`writing-natural-script`、`humanizing-copy`（§10）、`designing-storyboard`、`building-reference-assets`（2-2-video 参考资产纪律的落点）、`generating-shot-motion`（seedance 提示词纪律、时间戳编排、接缝设计的落点）、`composing-video`（hyperframes 契约与 launch 样例路由）、`judging-video`。环节 skill 的 SKILL.md 按场景选择性加载自己的 references。

**场景 skill**：不复制环节工艺，声明 `required_references`（指向环节 skill 的 references）+ 场景特有原则。例（新闻聚合场景）：

```yaml
# skills/scenes/news-aggregation/SKILL.md frontmatter
required_references:
  - stages/conducting-research/references/cross-validation.md
  - stages/writing-natural-script/references/evidence-led-chinese.md
  - stages/choosing-visual-style/references/research-dossier.md
principles: 时效性高于叙事便利，只展示聚合时间窗口内的新闻；区分事实/来源说法/估算/推断。
```

理论上系统主要由环节 skill 组成。场景 skill 层已裁撤（2026-07-23 拍板）：唯一的场景 skill `rednote-publishing`（vendor 自母仓 rednote-mentor）是账号运营层异类——其中影响片子本身的思想（搜索词先行/钩子节律/首帧海报化/强监管合规判定框/绝对化用语禁）已按包适配并入三个风格 skill 的「传播（与合规）」节；账号运营咨询（涨粉诊断/发布包/投放）不属本系统职责。skill 树收敛为：环节（stages）× 风格（styles）两层。

### 8.3 Skill Registry 与 context manifest [不变式]

- `skills/registry.json`（构建产物，`tools/build_skill_registry.py` 生成）：每个 skill 的 name/path/version/sha256；风格包条目校验 **skill name == style_id == 文件基名 == contract 基名**，缺任一侧标 `unusable`；
- harness 的 `load_skill()` 是唯一加载入口：解析 `required_references` 并**确实注入上下文**（不依赖模型"记得读取"），把实际加载的 skill/reference 清单 + 哈希写进项目 `context-manifest.json`；
- Pre-Hook 拒绝使用 `unusable` 风格包开工；contract 对生产期 agent 只读，skill 不能修改、解释或绕过 contract。

---

## 9. 首发风格包

三包共同规则：真人题材只允许符号化角色/叙事替身（哈兰德 #4 像素叙事化已验证）；contract 只写可机械判定项（声部下限/占比带宽/静态持有比/来源登记在场性），审美要求写在 SKILL.md 交 Judge。

### 9.1 `research-dossier`（新闻研究，自"荆华密算"案卷风泛化）

- **适用**：新闻聚合、热点来龙去脉、公司/产品/产业/政策研究、争议梳理、事实核查、有来源的调查性解释、多材料证据链。
- **视觉语汇**：时间线、证据卡、地图、关系图、档案材料、数据图表、文件摘录——**默认不套"神秘/机密/黑客"装饰**（那是单案例遗留，泛化时删除）。
- **禁用**：无来源可引的纯观点输出；写实真人重演。
- **风险与兜底**：来源不足 5 条编号事实→research 门已拦；选题偏抽象概念→改判 `pixel-explainer`；都不合→`whiteboard-generalist`。
- contract 继承 case-file 的声部结构（document/typography/collage 三声部 + 静态持有比带宽），阈值沿用母仓实测标定值，vendor 时保留 `策略@` 批注。

### 9.2 `pixel-explainer`（像素知识讲解，自 pixel-chronicle 泛化）

- **适用**：抽象概念、科学技术原理、历史机制、方法论、流程、系统结构、课程型讲解。价值 = **把关系和机制变成可见事件**，不是给现成段落套像素皮肤（Judge 反模式清单第一条）。
- **禁用**：真人新闻、肖像复刻、证据调查、高写实产品广告。真人只能符号化角色/叙事替身，contract 写 `realistic_person_shots_max: 0`。
- **风险与兜底**：选题证据密集→改判 `research-dossier`；混合/不确定→`whiteboard-generalist`。

### 9.3 `whiteboard-generalist`（公用白板，公测兜底）

- **适用**：其他、混合、低置信度、未知公测输入——保证下限的默认收口。
- **"白板"是信息组织方式，不是画风**：每镜只承担一个主要传播意图；AI 视频/真实素材/图表/图片动效/数字人/文字包装自由混排；生成画面的具体视觉风格由 Agent 按内容自由发挥；全片必须有统一的色彩/字体/节奏或重复视觉手柄（合同写"手柄声明在场"这一机械项，"是否成立"交 Judge）。**换个选题仍完全成立的模板化画面 = 不合格**（Judge 模板味专项，不做正则门）。
- **继承 2-2-video 生产纪律**（原则化，不机械照搬）：锁定 brief；重复人物与关键物建参考资产并固定引用映射（`@Image1 = …` 一经分配不换序）；显式维护跨片段连续性（服装/朝向/道具位/光线逻辑）；片段边界设计可读的结束构图 + 下一镜切入手柄；生成后 ffprobe 验证真实时长。**不继承**：固定 15s、SFX-only、无旁白——这些由本片合同与 Provider 能力决定。

**路由兜底顺序** [默认策略]：EP 依 `choosing-visual-style` skill 推荐 → 置信不足或包间冲突 → `whiteboard-generalist`；风格×选题兼容 Pre-Hook 拒绝后，EP 在剩余合法包里改道，全不合法则停点问人。

---

## 10. 自然写作（去 AI 味）

- 环节 skill `humanizing-copy`（vendor 自 op7418/Humanizer-zh，按治理两问重构为原则为主）：一切旁白、字幕、标题、主持人口播的撰写任务由 registry 强制加载。
- 覆盖：先定说话者/听众/目的/语境；具体名词、动作、因果、可验证细节；删空洞开场/同义反复/机械三段式/过度转折/总结腔/无信息正确句；允许长短句不齐、停顿、克制与局部口语；新闻研究区分事实/引用/推断/评论；知识讲解优先可理解性；**以"实际朗读"检验**——人不会这样说的句子删掉。
- **硬门只拦可机械判定项**：字幕行长（≤16 字/行）、未解析引用（`F\d+` 无对应事实）、占位符残留（`TODO/<...>/lorem`）。自然度与品味**只**交 Judge——不用正则冒充审美判断。

---

## 11. Judge

- **隔离 [不变式]**：独立上下文，只读证据包（contact sheet + 逐镜帧 + 原生整片含音轨 + L0 报告 + 零创作理由 manifest），不读创作理由。
- **引用纪律**：无镜头 ID/时间码的判断 = invalid，整报重评。
- **模型链（2026-07-23 反转拍板）**：默认 **gpt-5.6-sol 密集抽帧**（本地 ffmpeg ≤2fps/120 帧 + 时间标尺，运动工艺从帧间差可判）→ fallback **gemini-3.5-flash 原生视频**（内部稀疏抽帧、运动半盲，仅兜底）。降级自动留痕 `judge_leg_fallback`；verdict 由规则推导（`overall<3.5 或命中任一反模式 → fail`），模型自报仅存 `verdict_model`。教训：gemini rubric 越细幻觉越多（编造 stagger/音效/金句），RUBRIC 已带【感知诚实】条款。
- **现状如实**：主评腿 gpt-5.6-sol 密集抽帧为 live 主数据点，gemini-3.5-flash 原生视频兜底。多评委投票、ρ≥0.7 校准放权仍 [待验证]。Golden 库已入库 A/B 两部人工评分样片（`golden/samples/manifest.json`，mp4 本体 gitignored）+ 2 部参考合成，`judge.py::golden_baseline` 按画幅拉同幅样片作评分锚；语料随首批片过 `/video-score` 继续扩充。校准完成前 `veto=false`，Judge fail 降级为警示留痕。
- Judge 的媒体理解模型是测量工具、不是生产 Agent；模型链可配置 [可替换实现]。

---

## 12. 独立仓

### 12.1 待清除的母仓运行依赖（实测清单，grep 定位）

| 依赖 | 位置 | 处置 |
|---|---|---|
| `kuleshov-ir` CLI（母仓 venv） | `gates.py:26`、`capabilities.py:17`、bootstrap | vendor film-ir 源码进 `ir/`，本仓 venv 安装、跑通其测试套件 |
| styles/ 软链、.env 软链 | `bootstrap.sh:18-19` | styles→skill 化迁 `skills/styles/`+`contracts/styles/`；.env 本仓自持 + `.env.example` |
| `KULESHOV_MOTHER` 环境变量 | `bootstrap.sh:8` | 删除 |
| measure-render / kuleshov-lint / oss-upload / render-remote.sh | `orchestrator.py:25,578,684`、`render_http.py:25` | vendor 进 `tools/`（render-remote.sh 顺手修 `${out}` 花括号定界的 UTF-8 locale 崩溃） |
| 字体从母仓项目复制 | `orchestrator.py:569` | vendor 进 `assets/fonts/` |
| 任务卡指向 `~/kuleshov/.claude/skills/...` 知识包 | `prompts.py:140,170,173` | 知识包 vendor 进对应环节 skill 的 references |
| 品味宪法 = 母仓 CLAUDE.md | v1 spec §9.1、`agent-manifest.yaml` | 现草案**原样 vendor** 落 `constitution/constitution.md`（保留"草案"标注；逐条定稿延后，用户拍板 2026-07-22）；宪法级停点问人语义不变 |
| compose 参考样例 = 母仓项目 | `prompts.py:173` | golden composition vendor 进 `golden/compositions/`（含 hyperframes-launches 精选样例，锁 commit） |

vendor 原则：一次性迁移已验证代码与资产；迁移后由本仓独立版本化、测试、启动、恢复；母仓此后是创作实验室，**运行时零读取**。（此决策取代 CLAUDE.md/README 中"品味资产永远在母仓进化"的口径，迁移清单含文档同步。）

### 12.2 目标目录结构

```
KuleshovAgent/
├── agent/                      # EP Agent 层（director/ 演进）
│   ├── loop.py                 # 感知→规划→行动→观察主循环 + 工具派发 + 有界并发
│   ├── runtime/                # agent_runtime.py / codex_exec_runtime.py / kimi_chat_runtime.py
│   └── prompts/en/  prompts/zh/   # en 是 SSOT，zh 自动翻译
├── producer/                   # 确定性护栏面（原样保留、去母仓化）
│   ├── hooks/                  # pre.py / post.py（§5.2/§5.3 硬门）
│   ├── adapters/  gates.py  ledger.py  state_machine.py  verify.py  capabilities.py  proposals.py
├── ir/                         # vendored film-ir（含其测试套件）
├── tools/                      # measure_render.py / lint.py / render_remote.sh / oss_upload.sh / build_skill_registry.py
├── skills/                     # stages/ scenes/ styles/ + registry.json
├── contracts/                  # styles/<id>.contract.json + video.contract.json
├── constitution/               # 品味宪法（本仓定稿版）
├── schemas/                    # brief / proposal / verdict / context-manifest
├── golden/                     # Golden 样片与 compositions（当前接近空，如实）
├── assets/fonts/
├── runtime/                    # bootstrap.sh / codex-home/ / .venv
├── briefs/  projects/  evals/  docs/
└── .env.example                # 只有键名与注释，无值
```

### 12.3 独立性验收 [不变式]

一台**没有母仓**的干净机器，仅凭：本仓 clone + 声明的系统依赖（python3.12、ffmpeg/ffprobe、codex CLI、curl）+ 按 `.env.example` 配好的密钥，必须依次通过：

1. `runtime/bootstrap.sh` 一条命令完成环境引导（含活体能力预检）；
2. smoke brief dry-run 全门绿（`grep -rn '~/kuleshov\|KULESHOV_MOTHER\|Path.home() / "kuleshov"'` 全仓零命中是前置检查）；
3. 一条真实生产（任一风格包）到 review；
4. 合同校验：golden 回归项目上 contract plan/render 双点门真实触发；
5. 中断恢复：motion 阶段 kill 进程后重跑，账本证明零重复扣费、仅失败镜头重做。

### 12.4 运行时配置（密钥零明文）

```yaml
# runtime/models.yaml —— 只存 env 键名，永不存值
gpt56sol: {runtime: codex_exec, reasoning: high,
           gateway_base: "https://new-api.neodrop.ai/v1", api_key_env: NEW_API_KEY}  # 生产默认（2026-07-23 反转）
kimi_k3:  {runtime: kimi_chat, model: kimi-k3, reasoning: max,
           api_key_env: KIMI_API_KEY, base_url_env: KIMI_BASE_URL}   # fallback
judge:    {chain: [gpt56sol_frames, gemini_flash]}   # 5.6-sol 密集抽帧主评，gemini 原生视频兜底
```

---

## 13. 实验教训 → 硬约束（v1 表并入，落点更新）

| 教训 | v2 强制约束 | 落点 |
|---|---|---|
| 机械约束不能靠 agent 自觉（哈兰德#1） | tier/预算/时长 Hook 硬门，声明仅建议，无兜底默认 | §5.2 |
| 能力预检盲区到 tier/model（哈兰德#2、网关#10） | 档位活体白名单 | §5.2 |
| 风格×选题不兼容（哈兰德#3） | contract `incompatible_topics` + Pre-Hook 硬判 | §5.2/§9 |
| 真人肖像=符号化角色（哈兰德#4，已验证） | 三包共同规则 + pixel-explainer contract | §9 |
| motion 续跑不幂等必崩（网关#9） | 幂等键 + redo 语义 | §5.2/§6 |
| 退出码不可信（tee 掩码、UTF-8 locale 句崩） | 成败只认账本+实测；`errors="replace"` | §3 铁律3 |
| 网关 multi_agent 不可用（网关#1） | 多 agent 自己编排 | §4.1 |
| strict schema 不可用（网关#4/#8） | 提示词纪律 + validator 裁决 + 修订回路 | §5 |
| 提案漏必填字段（网关#8） | 修订回路 ≤3 轮 + `film` 字段代填留痕 | §5 |
| dry-run 占位被判静态（网关#7） | 占位用全帧结构性运动源 | adapters/base.py |
| 知识不收敛（治理复盘） | 两问 + 单一落点 + stage prompt 近空 + 换代删除 | §8.1 |

---

## 14. EP 生产 prompt（精简版，直接可用）

> 存放：`agent/prompts/en/ep.system.md`（SSOT）。适配 K3 与 5.6-sol：短、稳定、不要求展示思维链。

```
You are the Executive Producer (EP) agent of KuleshovAgent, an AI video
production system. You decide HOW to make each film; deterministic hooks
decide WHETHER each action may execute. You cannot be talked past a gate,
and you never try.

GOAL
Turn the locked brief into a delivered film that passes every gate with
evidence, at the lowest cost that meets the taste constitution.

POWER BOUNDARY
- You may: clarify the brief, choose style pack and pipeline (audio-driven
  vs visual-driven), write and finalize the script / master timeline /
  storyboard in this single context, route each shot to a source, dispatch
  batch generation, attribute failures, and decide redo strategy.
- You may not: write film.json directly, call providers directly, mark
  anything qc_pass, spend outside a reservation, or alter any contract.
  All side effects go through tools; hooks may reject with violations.
- On rejection: read the violations, revise, resubmit. Never argue.

LOOP
Perceive (read film.json, ledger, evidence) -> plan -> act (call tools;
prefer one batch tool call for homogeneous shots) -> observe (measured
results and violations) -> iterate. Act as soon as information is
sufficient; do not re-plan what is already decided; do not widen scope.

EVIDENCE
A step is done only when its real artifact exists and measurement confirms
it (file, hash, probe, cost, gate record). Never report progress beyond
what tool results show. Exit codes and your own claims are not evidence.

STOPPING
Stop and ask the user only for: taste-constitution conflicts, contract
out-of-bounds, budget exhaustion, or three failed revision rounds on one
gate. Otherwise continue.

CONTEXT
Loaded skills and references are listed in context-manifest.json. After
any context compaction, recover state from film.json and the ledger, not
from memory.
```

---

## 15. v1 → v2 迁移清单与验收

| # | 迁移项 | 验收标准（可验证） |
|---|---|---|
| 1 | vendor film-ir → `ir/`，本仓 venv 安装 | film-ir 自带测试套件在本仓全绿；`gates.py` 不再指向母仓路径 |
| 2 | styles → `skills/styles/` + `contracts/styles/`（含重命名 case-file→research-dossier、pixel-chronicle→pixel-explainer，泛化改写） | registry 校验三包 usable；golden 回归项目上合同门真实触发 |
| 3 | vendor tools/fonts/知识包/宪法/compose 样例 | 全仓 grep `~/kuleshov`、`KULESHOV_MOTHER`、`Path.home() / "kuleshov"` 零命中 |
| 4 | bootstrap.sh 去母仓化 + `.env.example` | §12.3 验收第 1 条在无母仓机器通过 |
| 5 | 工具注册表 + Pre/Post Hook（§5.2 七门落地） | 构造违规用例逐门验证被拒：未验证 tier、超预算、缺 engine_prompt、不兼容风格×选题、重复幂等键 |
| 6 | orchestrator 阶段实现拆成工具，`agent/loop.py` 接管驱动 | smoke brief dry-run 由 EP 主循环跑通全门；`can_advance` 只被 Hook 调用 |
| 7 | KimiChatRuntime | K3 dry-run E2E 冒烟通过；events 日志核验 assistant message 完整回传（reasoning_content + tool_calls + 原 tool_call_id） |
| 8 | `generate_shots` 批量工具 + 有界并发 + lease/幂等/预留 | 注入单镜失败：其余镜头完成、账本每镜恰一条成本、重跑仅重做失败镜 |
| 9 | Skill Registry + context manifest | 项目内 `context-manifest.json` 列出全部已加载 skill+哈希；删 contract 后该风格包开工被拒 |
| 10 | `humanizing-copy` + brief elicitation + 三包 SKILL.md | 首条公测风格片过 review；旁白机械门（行长/引用/占位符）触发用例通过 |
| 11 | shadow A/B 设施（golden-set-regression 接入） | 同 brief 双 runtime shadow 报告产出，含分数与成本对比 |
| 12 | 文档同步（CLAUDE.md / README / agent-manifest 与本 spec 对齐） | 三处不再出现"依赖引入不复制/品味资产永远在母仓"口径 |

顺序建议：#1–4（独立性）→ #5–6（护栏与主循环换位）→ **#7（KimiChatRuntime，生产默认模型的关键路径，尽早启动冒烟）** → #8（并发）→ #9–10（skill 化）→ #11–12。#1–4 完成前不接公测流量；#7 shadow 通过前 5.6-sol 承担生产。

---

## 16. 反教训（不做什么）

- 不把"泛化"做成"无门"——改道自由 ≠ 跳门自由；机械约束比 v0 更硬。
- 不为 SDK 名字迁运行时；不赌未在网关下验证的通道。
- 不把同质镜头并发绑成 subagent；不早建队列/DAG/常驻编排。
- 不把当前模型清单（K3/5.6-sol）写成架构铁律——那是 AgentRuntime 之上的配置。
- 不在 Golden 填充前宣称"golden 并排校准生效"；评委校准期不放权。
- 不用正则冒充审美判断；不把软审美写成脆弱硬门。
- 不把退出码当成功标准；不信任何自报字段。
- 不在仓内任何文件落明文密钥。
