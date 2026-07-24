# KuleshovAgent

视频生产 Agent（spec v2）：**EP Agent 主循环（创意与规划）+ 确定性护栏面
（Pre/Post Hook，一切副作用唯一通道）+ Judge（隔离评委）**。目标 C 端公测。

**端到端口径**：review 门套件全绿即出厂，用户拿到的就是 agent 最大诚意的成片；
修改意见走返工回路（不设"等人工评分"的中间态）。

## 读文档的顺序

1. `docs/agent-spec-v2.md` — **本仓权威工程契约**（十条拍板/护栏七门/验收标准）；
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

## 模型与档位（2026-07-23 拍板）

- **EP 默认 gpt56sol/codex**（`NEW_API_KEY`）；kimi_k3（`KIMI_API_KEY`/`KIMI_BASE_URL`）
  为 fallback，切换必须落账本。背景：网关 kimi 多模态未接（一律 524）+ K3 prompt cache
  欠账暂缓（runtime/README.md），K3 待两者解决后再上主力。
- **评委 = gpt-5.6-sol 密集抽帧 subagent**（本地 ffmpeg ≤2fps/120 帧 + 时间标尺，
  运动工艺从帧间差可判）→ gemini-3.5-flash 原生视频兜底（内部稀疏抽帧、运动半盲，
  仅兜底）；降级自动留痕 `judge_leg_fallback`。gemini 教训：rubric 越细幻觉越多
  （编造 stagger/音效/金句），RUBRIC 已带【感知诚实】条款。verdict 由规则推导
  （`overall<3.5 或命中任一反模式 → fail`），模型自报仅存 `verdict_model`。
- **音频质检 = gemini-3.5-flash + input_audio**（`judge.py::audio_qc`）：全网关唯一真听
  通道（GPT-5.x 音频部件静默丢弃、kimi 不认、无 whisper 端点）。做转写+音质+字幕/音频
  校对；准确率由 Python 字符重合率算（≥0.95）。接 storyboard audio.transcript_check 门，
  本地 mlx_whisper 缺席时真听、不再 DEBT 放行。
- seedance 三档按镜头价值路由（2026-07-23 恢复：grain 凭据下三档全可见，"fast/mini
  网关不通"实为 key 分组问题）：`quality`=交卷档（成片上限镜头）/ `fast`=试方案档 /
  `mini`=产线档；无兜底默认档，逐档 verify-tier 活体登记后才可路由。普通过场仍优先
  hyperframes 动效承担。
- compose 动画必须用真 GSAP（`assets/gsap.min.js`），禁手搓 shim / 逐帧手算
  transform（硬规则见 skills/stages/composing-video）。

## 产物安置约定（保持仓库轻量，别把测试中间产物塞进 git）

按"能不能重新生成 / 是不是环境特定"分三层放置——**仓库默认安全**靠 .gitignore 兜底，
不靠人记得手动跳过；提交只用有意的 `git add <具体路径>`，禁 `git add -A/.` 一把梭：

1. **临时/一次性**（探针脚本、抽帧、日志、proxy、临时分析）→ 会话 **scratchpad 目录**
   （系统提示里给的那个，在仓外），**永不进仓**；
2. **跑片产物与生成态**（`projects/*/{out,shots,compose,anchors,session,evidence}`、
   `runtime/tier_liveness.json`、`codex-home/*`）→ **已 gitignore**，可重生成/环境特定/体积大；
3. **精选输入与参考**（`briefs/*.json`、`golden/`、有意保留的样例合成）→ 小而经审阅，
   刻意提交；落在被忽略路径下时用 `git add -f <路径>` 显式纳入，不搞批量。

## 常用命令

```bash
runtime/bootstrap.sh                                        # 环境引导（幂等）
runtime/.venv/bin/python -m pytest ir/tests/ tests/         # film-ir 61 项 + 护栏套件
runtime/.venv/bin/python tools/build_skill_registry.py      # 改 skill 后重建 registry
runtime/.venv/bin/python runtime/run_e2e.py interview "<一句话诉求>"             # 访谈成 brief（正门）
runtime/.venv/bin/python runtime/run_e2e.py produce briefs/<b>.json             # EP 主循环（真出片：付费媒体真生成）
runtime/.venv/bin/python runtime/run_e2e.py produce briefs/<b>.json --dry-run   # 只测 harness：付费媒体走 ffmpeg 占位，不出画质
runtime/.venv/bin/python runtime/run_e2e.py produce briefs/<b>.json --legacy    # v0 对照
runtime/.venv/bin/python runtime/run_e2e.py verify-tier seedance quality        # 档位活体登记
```
