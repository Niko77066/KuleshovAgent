# KuleshovAgent

视频生产 Agent 的产品化形态——把 [kuleshov 母仓](https://github.com/Niko77066/kuleshov)（M0/M1 手工作坊）验证过的生产链路，包装成**创意开放、执行确定**的多角色 Agent 系统，目标 C 端应用。

## 一句话架构

> **Producer 统领生产系统，EP 统领创意系统，EP 再统领子导演，Judge 独立于两者。**
> Codex/Claude/Kimi 是可替换的推理执行器；状态、资金、执行权限只属于 Producer。

```
用户 / C端 App
   │
   ▼
Producer Runtime（确定性控制面：20% LLM / 80% 状态机+代码）
   ├── 持有项目状态、预算、权限、事件日志
   ├── 风格合同与阶段 Gate（从母仓 film-ir 承继）
   ├── 能力预检、Provider adapters、幂等/重试/熔断
   └── 调度 ↓ 并核验其一切产出
EP Director Agent（LLM：选题/剧本/分镜/来源路由提案/失败归因）
   ├── Anchors 子导演 × N（窄任务卡）
   └── Motion 子导演 × N
Judge Agent（隔离 LLM，仅 hero-frame 门与成片门两点出现）
```

核心边界（Producer 不可被 Director 用提示词说服）：

```
Director 提出结构化提案 → Producer 验证（合同/预算/能力）→ 通过才执行 → 结果自动写回 IR 与事件日志
```

## 与母仓的关系

| 资产 | 归属 |
|---|---|
| Film IR API（read/patch/validate/execute + G1 门 + 风格合同门） | 母仓 `film-ir/`，本仓以依赖引入，**不 fork 不复制** |
| 风格包 + contract.json + Golden 样片 | 母仓 `styles/`（品味资产持续在母仓进化，本仓消费） |
| 成片实测层 / 评委 harness / 能力预检 | 母仓 `tools/`，Producer 化时迁入 `producer/` |
| 生产 SOP（十阶段）与品味宪法 | 母仓 CLAUDE.md + produce skill——编译为本仓状态机与合同 |
| 带人工分的片库（评委校准语料） | 母仓 projects/ + 视频调优工作簿 |

## 沉淀收编状态

母仓全部已验证通路的花名册见 **[producer/adapters/INVENTORY.md](producer/adapters/INVENTORY.md)**（Film IR API / 渲染机 HTTP / APIhub / TTS 双引擎 / Seedance / 拼贴 / 数字人 / BGM / 素材三层 / 评委双模型 / 实测层 / 预检——每行带 env 键、事故硬规、母仓知识包指针）。其中三条已有代码级接入：`producer/gates.py`（film-ir CLI JSON stdout 边界，实测 14 门含合同门全跑通）、`producer/adapters/render_http.py`、`producer/adapters/apihub.py`。

## 起点文档

- [docs/architecture.md](docs/architecture.md) — 权力架构、角色边界、五片对照实验的教训如何变成结构
- [docs/roadmap.md](docs/roadmap.md) — MVP 六件套与验收方式
- [agent-manifest.yaml](agent-manifest.yaml) — 指令优先级 / 角色→模型 / 策略声明
- [schemas/](schemas/) — Director↔Producer 的结构化提案与裁决合同（本系统的宪法级接口）

## 设计红线（继承自 2026-07-20 五片对照实验，全文见母仓 docs/upgrade-plan-2026-07-21.md）

1. **规则不写散文写合同**：可机器判的进 validator，需判断的给隔离评委，真歧义的停点问人——advisory 规则在压力下等于不存在；
2. **不信自报信实测**：一切 `qc_pass` 必须挂 validator 产出的证据文件，自报与实测矛盾以实测为准（Goodhart 解毒剂）；
3. **创作者不当评委**：LLM 自评准确率 ~46%；Judge 与 Director 不同模型家族，只读证据包，扣分必须引用镜头 ID/时间码；
4. **表达降级 = 工具降级**：删声部/真运动改入场动画/跳过品味门都是降级，触发合同违约流程，不允许"技术上没降级"的语义缩窄；
5. **不过度建设**：先做薄控制层（manifest + 合同 + 证据 + 状态机），连续跑通 3–5 条片再谈队列/DAG/多租户。
