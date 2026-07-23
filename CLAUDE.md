# KuleshovAgent

视频生产 Agent 的**独立仓**（spec v2）：**EP Agent 主循环（创意与规划）+ 确定性护栏面
（Pre/Post Hook，一切副作用唯一通道）+ Judge（隔离评委）**。目标 C 端公测。

## 读文档的顺序

1. `docs/agent-spec-v2.md` — **本仓权威工程契约**（十条拍板/护栏七门/迁移清单/验收标准）；
2. `docs/architecture.md` — 权力架构（谁能改状态/花钱/放行）；
3. `constitution/constitution.md` — 品味宪法（草案，宪法级停点问人）；
4. `agent-manifest.yaml` — 指令优先级与角色声明（机器可读）；
5. `schemas/` + `contracts/` — brief/提案/裁决接口与风格包机械合同。

## 铁律（spec v2 §3，[不变式]）

1. **决策自由，执法确定**：EP 定"怎么做"，Hook 定"能不能"；改道可以，跳门不行；
2. **护栏不可被说服**：一切副作用只经 `producer/toolface.py`；Hook 只读结构化输入与
   validator violations，不读自然语言辩护；
3. **不信自报信实测**：pass 必须挂证据文件；`qc_pass` 只能由 Post-Hook 实测产生；
   退出码不是成功标准，成败只认账本 + 实测；
4. **创作者不当评委**：Judge 隔离证据包 + 引用纪律 + 先校准后放权（校准期 veto=false）；
5. **上下文经济**：宪法常驻置顶，skill 按需经 `load_skill` 注入（registry + context-manifest）。

## 独立仓口径（2026-07-22 拍板，取代旧"依赖引入不复制/品味资产永远在母仓"）

母仓已验证资产一次性 vendor 进本仓（`ir/`、`skills/`、`contracts/`、`constitution/`、
`tools/`、`golden/`），此后本仓独立版本化；母仓是创作实验室，**运行时零读取**——
`grep -rn '~/kuleshov\|KULESHOV_MOTHER'` 全仓零命中是 bootstrap 前置自检。
动架构前先读母仓五片对照实验复盘（spec §13 已并入其教训表）。

## 常用命令

```bash
runtime/bootstrap.sh                                        # 环境引导（幂等）
runtime/.venv/bin/python -m pytest ir/tests/ tests/         # film-ir 61 项 + 护栏 18 项
runtime/.venv/bin/python tools/build_skill_registry.py      # 改 skill 后重建 registry
runtime/.venv/bin/python runtime/run_e2e.py produce briefs/<b>.json --dry-run   # EP 主循环
runtime/.venv/bin/python runtime/run_e2e.py produce briefs/<b>.json --legacy    # v0 对照
runtime/.venv/bin/python runtime/run_e2e.py verify-tier seedance quality        # 档位活体登记
```

生产默认模型 = Kimi K3 推理 MAX（`MOONSHOT_API_KEY`）；K3 冒烟 + shadow 通过前
`--runtime gpt56sol` 承担过渡（spec §4.5/§4.6，切换必须落账本）。
