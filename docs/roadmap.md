# Roadmap（v0 · 2026-07-21）

## MVP 六件套（验证"薄控制层"收益，不建重基建）

| # | 交付物 | 来源 | 验收 |
|---|---|---|---|
| 1 | `agent-manifest.yaml` 指令优先级与角色声明 | 本仓已有 v0 | Director 无法引用低优先级文本推翻高优先级合同 |
| 2 | 能力预检 `capabilities.json` | 母仓 `tools/preflight.sh` 移植 | storyboard 路由到 missing provider 被拒 |
| 3 | Film IR 强制 patch（禁直写） | 母仓 film-ir + 守卫钩 | 直改 film.json 被拦，历史不可事后改写 |
| 4 | 风格合同 validator 双点校验 | 母仓 `style.contract.*` 三门 | Codex 双翻车片回归全红、Golden 全绿（母仓已过） |
| 5 | 资产注册表 `assets/manifest.json` | 新建 | 素材/生成物/衍生物全 ID 引用 + provenance + selected/rejected 状态 |
| 6 | append-only `events.ndjsonl` + Gate 证据结构 | 新建（ledger 升级） | 每个 pass 挂 tool/checked_at/evidence_files，无证据判无效 |

## MVP 验收实验

用同一 brief（建议：空调片 brief 复刻）跑 KuleshovAgent vs 母仓手工链，对比：
首版墙钟 / 被打断次数 / 风格合同通过率 / 定点返工次数 / D1–D9 人工分 / 成本 / 能否从 IR 完整复现。

## MVP 之后（按 pull-based 触发，不预建）

1. Judge 放权：校准语料扩到全片库（含 2026-07-20 五片），ρ ≥ 0.7 后 hero-frame 门给否决权；
2. 子导演并行区：anchors/motion fan-out（窄任务卡，Producer 固化下发与回收）；
3. IR→composition 编译器：消灭 compose 手写秒数（四份时间真相 → 一份）；
4. C 端可靠性层：任务持久化、扣费幂等、取消/退款、进度事件（做到这层才谈上线）；
5. 合规判定框机器化（企业号红线 = 真实世界后果，与合同同构处理）。

## 未决问题（待作者裁决）

- Director 主模型选型与切换策略（五片实验：Claude 强在人在环迭代、Kimi 强在一次成型深思）；
- 母仓 film-ir 以 pip 路径依赖还是 git submodule 引入；
- grain 集成边界（母仓 memory：CLI JSON stdout 契约）在 Producer 化后是否升级为服务接口。
