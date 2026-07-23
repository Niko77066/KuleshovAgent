# KuleshovAgent

视频生产 Agent 的产品化形态——**独立仓**（spec v2，2026-07-22 拍板）：EP Agent 用规划能力接住长尾输入（泛化），确定性护栏保证副作用不可绕过（可靠），风格包 skill 化承载品味（生长）。目标 C 端公测。

## 一句话架构

> **EP Agent 决定"怎么做"，确定性 Hook 决定"能不能"；Judge 独立于两者；review 门套件全绿即出厂（人工评分为异步校准语料，2026-07-23 拍板）。**
> Kimi K3 / GPT-5.6-sol 是可替换的推理执行器（AgentRuntime 双实现）；状态、资金、执行权限只走护栏面。

```
用户 / C端 App
   │  brief 访谈（elicitation，花钱前锁定）
   ▼
EP Agent 主循环（agent/loop.py：感知→规划→行动→观察）
   │  一切副作用只经工具调用
   ▼
确定性护栏面（producer/toolface.py + hooks/：Pre-Hook 七门裁决 → 执行 → Post-Hook 实测入账）
   ├── Film IR（ir/，vendored film-ir——唯一事实源，0444 守卫钩）
   ├── Ledger 三账 append-only（pass 必须挂证据）
   ├── Provider adapters（密钥只在这层；generate_shots 批量 + 有界并发 + lease/幂等/预留）
   └── 状态机 can_advance（只裁决不驱动）
Judge（隔离证据包 + 引用纪律；校准期 veto=false）
```

## 目录

```
agent/          EP 层：loop.py 主循环 + runtime/（KimiChatRuntime / CodexExecRuntime）+ prompts/
producer/       护栏面：toolface.py 工具注册表 + hooks/（pre 七门 / post 实测入账）+ adapters/
ir/             vendored film-ir（含 61 项测试；kuleshov-ir CLI 由本仓 venv 安装）
skills/         stages/ 环节 skill · scenes/ 场景 skill · styles/ 风格包 playbook + registry.json
contracts/      styles/<id>.contract.json（风格包机械硬门，与 skill 同名双件套）+ 全片型底线
constitution/   品味宪法（vendored 草案，宪法级停点问人）
golden/         Golden compositions（锁母仓 commit）；Golden 样片库当前为空（最高优先级语料缺口）
tools/          measure_render / lint / render_remote.sh / oss_upload.sh / build_skill_registry.py
schemas/        brief / proposal / verdict
runtime/        bootstrap.sh（独立引导）· models.yaml（密钥零明文）· run_e2e.py · .venv
tests/          护栏七门 + 批量并发 + runtime 回传纪律的验收用例
```

## 快速开始（无母仓的干净机器）

```bash
cp .env.example .env   # 填密钥
runtime/bootstrap.sh   # venv + vendored film-ir + registry + 活体预检，一条命令
runtime/.venv/bin/python -m pytest ir/tests/ tests/       # 61 + 18 项测试
runtime/.venv/bin/python runtime/run_e2e.py produce briefs/<brief>.json --dry-run
```

首发三风格包：`research-dossier`（案卷调查泛化）/ `pixel-explainer`（像素知识讲解）/
`whiteboard-generalist`（公测兜底，路由低置信一律落这里）。

## 与母仓的关系（2026-07-22 独立仓拍板，取代旧"依赖引入不复制"口径）

已验证资产（film-ir、风格包、工具、宪法、知识包、golden compositions）**一次性 vendor
进本仓**，此后由本仓独立版本化、测试、启动、恢复；母仓是创作实验室，**运行时零读取**
（`grep -rn '~/kuleshov'` 零命中是 bootstrap 的前置自检）。带人工分的片库与考片制
仍在母仓积累，按 vendor 流程增量收编。

## 设计红线（五片对照实验 + 哈兰德 4 翻车 + 夜跑实录，全文见 docs/agent-spec-v2.md §13）

1. **决策自由，执法确定**：改道可以，跳门不行；Hook 只读结构化输入，不读辩护文；
2. **不信自报信实测**：qc_pass 只能由 Post-Hook 实测产生；退出码不是成功标准；
3. **创作者不当评委**：Judge 隔离证据包 + 引用纪律；校准完成前不放权；
4. **机械约束全部硬门化**：档位活体白名单/预算预留/engine_prompt 在场/风格×选题兼容/幂等——声明仅建议，无兜底默认值；
5. **不过度建设**：连续跑通 3–5 条片前不建队列/DAG/常驻服务。
