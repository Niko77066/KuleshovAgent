# KuleshovAgent

视频生产 Agent 的产品化仓库：把 [kuleshov 母仓](../kuleshov) 验证过的链路包成 **Producer（确定性控制面）+ EP Director（创意）+ 子导演（并行）+ Judge（隔离评委）** 的多角色系统，目标 C 端。

## 读文档的顺序

1. `README.md` — 定位与红线；
2. `docs/architecture.md` — 权力架构（谁能改状态/花钱/放行），本仓一切设计的依据；
3. `agent-manifest.yaml` — 指令优先级与角色声明（机器可读）；
4. `schemas/proposal.schema.json` + `verdict.schema.json` — Director↔Producer 宪法级接口；
5. `docs/roadmap.md` — MVP 六件套与验收实验。

## 铁律（承继母仓，产品化重述）

1. **Producer 不可被说服**：状态/资金/执行权只走 validator，Director 的散文辩护无效；
2. **不信自报信实测**：pass 必须挂证据文件；成片实测（帧差/`<video>` 计数）压倒一切声明字段；
3. **创作者不当评委**：Judge 隔离证据包 + 引用纪律 + 先校准后放权（ρ≥0.7）；
4. **表达降级 = 工具降级**：删声部/伪运动/跳品味门全部走合同违约流程；
5. **薄壳优先**：母仓 film-ir/styles/tools 是种子，依赖引入不复制；连续跑通 3–5 条片前不建队列/DAG/数据库。

## 与母仓的分工

品味资产（风格包/合同/Golden/片库人工分）永远在母仓进化；本仓消费它们并提供执行壳。母仓五片对照实验复盘（`kuleshov/docs/upgrade-plan-2026-07-21.md`）是本仓的出生证明——动架构前先读它。
