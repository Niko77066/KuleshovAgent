# KuleshovAgent

视频生产 Agent（spec v2）：**EP Agent 用规划能力接住长尾输入（泛化），确定性护栏保证副作用不可绕过（可靠），风格包 skill 化承载品味（生长）**。目标 C 端公测。

## 一句话架构

> **EP Agent 决定"怎么做"，确定性 Hook 决定"能不能"；Judge 独立于两者。**
> 端到端生成：review 门套件全绿即出厂——**用户拿到的就是 agent 最大诚意的成片**；
> 修改意见走返工回路，不设"等人工评分"的中间态。
> GPT-5.6-sol（codex）是默认推理执行器，Kimi K3 为 fallback（AgentRuntime 双实现，
> 切换落账本）；评委 = gpt-5.6-sol 密集抽帧 subagent → gemini 原生视频兜底。
> 状态、资金、执行权限只走护栏面。

```
用户 / C端 App
   │  brief 访谈（elicitation，花钱前锁定）
   ▼
EP Agent 主循环（agent/loop.py：感知→规划→行动→观察）
   │  一切副作用只经工具调用
   ▼
确定性护栏面（producer/toolface.py + hooks/：Pre-Hook 七门裁决 → 执行 → Post-Hook 实测入账）
   ├── Film IR（ir/ ——唯一事实源，0444 守卫钩）
   ├── Ledger 三账 append-only（pass 必须挂证据）
   ├── Provider adapters（密钥只在这层；generate_shots 批量 + 有界并发 + lease/幂等/预留）
   └── 状态机 can_advance（只裁决不驱动）
Judge（隔离证据包 + 引用纪律；5.6-sol 密集抽帧主评 → gemini 兜底；校准期 veto=false）
```

## 目录

```
agent/          EP 层：loop.py 主循环 + runtime/（KimiChatRuntime / CodexExecRuntime）+ prompts/
producer/       护栏面：toolface.py 工具注册表 + hooks/（pre 七门 / post 实测入账）+ adapters/
ir/             film-ir（含 61 项测试；kuleshov-ir CLI 由本仓 venv 安装）
skills/         stages/ 环节 skill · scenes/ 场景 skill · styles/ 风格包 playbook + registry.json
contracts/      styles/<id>.contract.json（风格包机械硬门，与 skill 同名双件套）+ 全片型底线
constitution/   品味宪法（宪法级停点问人）
golden/         compositions/ 2 部参考合成（入库）；samples/ 2 部人工评分样片 A/B
                （manifest 入库，mp4 本体 gitignored 在本地）——缺口是评委尚未消费其做回归对比
assets/         gsap.min.js（compose 动画唯一合法引擎）· fonts/
tools/          measure_render / lint / render_remote.sh / oss_upload.sh / build_skill_registry.py
schemas/        brief / proposal / verdict
runtime/        bootstrap.sh（引导）· models.yaml（密钥零明文）· run_e2e.py · .venv
tests/          护栏七门 + 批量并发 + runtime 回传纪律的验收用例
```

## 快速开始（干净机器）

```bash
cp .env.example .env   # 填密钥
runtime/bootstrap.sh   # venv + film-ir + registry + 活体预检，一条命令
runtime/.venv/bin/python -m pytest ir/tests/ tests/       # 61 + 46 项测试
bash tools/ci_guards.sh                                   # 静态护栏（PR CI 同款：冲突/母仓/死引用/崩点）
runtime/.venv/bin/python runtime/run_e2e.py produce briefs/<brief>.json            # 真出片（付费媒体真生成）
# 只想验 harness、不花钱出画质时才加 --dry-run（付费媒体走 ffmpeg 占位）：
# runtime/.venv/bin/python runtime/run_e2e.py produce briefs/<brief>.json --dry-run
```

> PR 门（`.github/workflows/ci.yml`，push/PR to main 自动跑）：`ci_guards.sh` 静态护栏
> + film-ir/护栏测试 + 风格包 registry 无漂移。全绿才合。本地推前先跑上面两行自查。

首发三风格包：`research-dossier`（案卷调查泛化）/ `pixel-explainer`（像素知识讲解）/
`whiteboard-generalist`（公测兜底，路由低置信一律落这里）。

生成媒体档位：seedance 三档按镜头价值路由（2026-07-23 恢复）：`quality` 交卷档
（成片上限镜头）/ `fast` 试方案档 / `mini` 产线档，逐档 verify-tier 活体登记后才可
路由——只有决定成片上限的镜头走 seedance，普通过场优先交 hyperframes 动效承担。

## 设计红线（五片对照实验 + 哈兰德 4 翻车 + 夜跑实录，全文见 docs/agent-spec-v2.md §13）

1. **决策自由，执法确定**：改道可以，跳门不行；Hook 只读结构化输入，不读辩护文；
2. **不信自报信实测**：qc_pass 只能由 Post-Hook 实测产生；退出码不是成功标准；
3. **创作者不当评委**：Judge 隔离证据包 + 引用纪律；校准完成前不放权；
4. **机械约束全部硬门化**：档位活体白名单/预算预留/engine_prompt 在场/风格×选题兼容/幂等——声明仅建议，无兜底默认值；
5. **不过度建设**：连续跑通 3–5 条片前不建队列/DAG/常驻服务。
