"""EP Agent 主循环（spec v2 §3/§6 [不变式]方向）：感知→规划→行动→观察。

- 决策自由，执法确定：EP 决定怎么做（下一步调哪个工具），Hook 决定能不能
  （一切副作用经 producer.toolface 派发）；
- 三大全局屏障（剧本/时间轴/分镜定稿）由主 EP 单 session 持有（resume 串上下文）；
- runtime 可插拔：Kimi K3（生产默认）↔ GPT-5.6-sol（fallback）——切换必须落账本
  （runtime_fallback 事件），不允许静默换模；
- 上下文压缩后从 film.json 与账本恢复状态，不靠记忆。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from producer import capabilities as caps_mod
from producer import gates
from producer.hooks import pre as pre_hook
from producer.ledger import Ledger
from producer.toolface import NeedsUser, ToolFace

from .runtime import (
    CodexExecRuntime, KimiChatRuntime, TaskCard, TurnBudget, TurnFailed,
    load_models_config,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
EP_SYSTEM = (REPO_ROOT / "agent" / "prompts" / "en" / "ep.system.md").read_text()
MAX_EP_TURNS = 24               # 主循环 resume 轮上限（防漂移空转，不是工具轮）
# 会话上下文熔断：单请求 input_tokens 触顶即轮转新会话（状态活在 IR/账本，铁律 4——
# 换会话与中断续跑同一恢复路径）。pretraining-explainer 实跑：涨到 1.8M 后单请求
# 300s 无响应 → fallback K3 又装不下，双 runtime 齐瘫。宁可轮转丢对话缓存，不可陪跑到死。
SESSION_ROTATE_INPUT_TOKENS = int(os.environ.get("EP_SESSION_ROTATE_INPUT_TOKENS", "400000"))
FALLBACK_TRIGGER_KINDS = ("auth", "process_exit", "timeout", "stall")
SOFT_RETRY_KINDS = ("refusal", "empty_output")


def make_runtime(name: str):
    cfg = load_models_config()
    if name == "kimi_k3":
        c = cfg.get("kimi_k3", {})
        return KimiChatRuntime(model=c.get("model") or "kimi-k3",
                               reasoning_effort=c.get("reasoning") or "max",
                               api_key_env=c.get("api_key_env") or "KIMI_API_KEY",
                               base_url_env=c.get("base_url_env") or "KIMI_BASE_URL")
    if name == "gpt56sol":
        return CodexExecRuntime(reasoning=(cfg.get("gpt56sol", {}).get("reasoning") or "high"))
    raise ValueError(f"未知 runtime {name!r}（runtime/models.yaml）")


class EPLoop:
    def __init__(self, brief: dict, *, dry_run: bool, runtime_name: str = "gpt56sol",
                 fallback_name: str | None = None):
        """runtime_name 默认 gpt56sol/codex（2026-07-23 拍板：K3 网关多模态未接 +
        cache 欠账暂缓，反转回 codex 主力），kimi_k3 为 fallback（切换落账本）。"""
        self.brief = brief
        self.dry_run = dry_run
        self.runtime_name = runtime_name
        self.fallback_name = fallback_name or ("kimi_k3" if runtime_name == "gpt56sol"
                                               else "gpt56sol")
        self.project = REPO_ROOT / "projects" / brief["film"]
        self.face = ToolFace(self.project, film=brief["film"],
                             style_pack=brief.get("style_pack", ""),
                             aspect=brief["aspect"],
                             topic_flags=brief.get("topic_flags") or [],
                             dry_run=dry_run)
        self.session = None
        self.runtime = make_runtime(runtime_name)

    # ------------------------------------------------------------ 确定性开工（花钱前的地基）

    def setup(self) -> None:
        b = self.brief
        if (self.project / "film.json").exists():
            print(f"  续跑既有项目：{gates.read(str(self.project), 'meta.status')}")
            return
        # 开工前硬门：风格包双件套 + 风格×选题兼容（哈兰德 #3——brief 定稿前拦）
        v = pre_hook.style_pack_usable(b["style_pack"])
        v += pre_hook.style_topic_compat(b["style_pack"], b.get("topic_flags") or [])
        if v:
            raise NeedsUser(f"开工被 Pre-Hook 拒绝：{json.dumps(v, ensure_ascii=False)}")
        self.project.mkdir(parents=True, exist_ok=True)
        r = subprocess.run([str(caps_mod.FILM_IR_CLI), "new", str(self.project),
                            "--title", b["title"], "--format", b["format"],
                            "--style-pack", b["style_pack"],
                            "--duration", str(b["duration_s"]),
                            "--tolerance", "20", "--aspect", b["aspect"]],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"kuleshov-ir new 失败: {r.stderr[:300]}")
        gates.guarded_patch(self.project, [
            {"op": "set", "path": "meta.budget", "value":
                {"cap_usd": b.get("budget_cap_usd", 30.0), "spent_usd": 0}}],
            revision=f"开工设定预算上限 ${b.get('budget_cap_usd', 30.0)}（brief 指定）")
        gates.lock_film(self.project)
        (self.project / "brief.md").write_text(
            f"# {b['title']}\n\n- 选题：{b['topic']}\n- 受众：{b['audience']}\n"
            f"- 片型：{b['format']}\n- 风格包：{b['style_pack']}\n"
            f"- 时长目标：~{b['duration_s']:.0f}s（非硬锁）\n- 画幅：{b['aspect']}\n"
            f"- 预算上限：${b.get('budget_cap_usd', 30.0)}\n"
            f"- 要什么结果：{b.get('outcome', '')}\n- 什么叫完成：{b.get('done_means', '')}\n"
            f"- topic_flags：{b.get('topic_flags') or []}\n\n{b.get('notes', '')}\n")
        (self.project / "brief.json").write_text(json.dumps(b, ensure_ascii=False, indent=2))
        caps = caps_mod.probe(self.project)
        caps_mod.assert_ready(caps, ["film_ir_cli", "director_llm",
                                     "style_contract_loadable"])
        led = self.face.ledger
        led.decision("项目初始化", by="producer",
                     reason=f"brief 落盘并锁定；dry_run={self.dry_run}",
                     approval_policy={"mode": "delegated", "delegate": "ep",
                                      "ask_on": ["taste_constitution",
                                                 "contract_out_of_bounds"]})
        led.gate("capability.preflight", status="pass", tool="producer/capabilities.py",
                 evidence_files=["capabilities.json"])
        led.gate("style.compat.precheck", status="pass", tool="producer/hooks/pre.py",
                 evidence_files=["brief.json"],
                 detail=f"topic_flags={b.get('topic_flags') or []} × {b['style_pack']} 无冲突")
        # brief 落盘即离开 brief 阶段（研究前不花钱）
        gates.guarded_patch(self.project, [
            {"op": "set", "path": "meta.status", "value": "research"}])
        led.event("stage_advanced", to="research")

    # ------------------------------------------------------------ 感知

    def _perceive(self) -> str:
        status = gates.read(str(self.project), "meta.status")
        budget = gates.read(str(self.project), "meta.budget")
        recent = []
        led_f = self.project / "events.ndjsonl"
        if led_f.is_file():
            recent = led_f.read_text(encoding="utf-8").splitlines()[-12:]
        return (f"## 当前状态（从文件读，不靠记忆）\n"
                f"- meta.status: {status}\n"
                f"- meta.budget: {json.dumps(budget, ensure_ascii=False)}\n"
                f"- 账本最近事件:\n" + "\n".join(f"  {ln[:200]}" for ln in recent))

    def _task_prompt(self) -> str:
        b = self.brief
        return f"""{self._perceive()}

## 锁定的 brief
{json.dumps({k: b[k] for k in b if k != 'notes'}, ensure_ascii=False, indent=1)}

## 任务
把这条片从当前阶段推进到 review（阶段词表：brief→research→blueprint→script→audio→
storyboard→anchors→motion→compose→review→deliver；deliver 只等人工评分，不归你）。
每个阶段：先 load_skill 对应环节 skill（interviewing-brief / conducting-research /
writing-natural-script / synthesizing-audio / designing-storyboard /
building-reference-assets / generating-shot-motion / composing-video）与风格包
skill（{b.get('style_pack')}），干活（write_file / ir_patch / 生成工具），然后
advance_stage——门未全绿会被拒并回 violations，修完重交。
{"当前 dry-run：付费媒体走占位产物，事实允许 [DEBT-unverified] 标注既有知识，门禁照跑。" if self.dry_run else "生产模式：事实必须真实检索核验，禁编造出处。"}
到 review 阶段：依次 measure_render、review_checks、judge(final)，全绿后输出
最终 JSON {{"done": true, "status": "review", "summary": "<两三句>"}} 收束。
review 期发现动效/合同/媒体缺口（如 style.contract.render 静态持有超标、min_video_elements
不足、判静镜过多）时——**走返工回路**：advance_stage 回退到 compose（改动效/补真素材声部）
或 storyboard（改素材配比/provider 路由），修完再逐阶段推回 review→deliver；别在 review 干等。
遇到 3 轮返工仍修不过的门/预算耗尽/宪法冲突：输出 {{"done": false, "needs_user": "<问题>"}}。"""

    # ------------------------------------------------------------ 主循环

    def run(self) -> dict:
        self.setup()
        session_dir = self.project / "session"
        exhausted_streak, last_exhausted_stage = 0, None
        for turn in range(MAX_EP_TURNS):
            stage = gates.read(str(self.project), "meta.status")
            if stage in ("review", "deliver"):
                done = self._review_done()
                if done is not None:
                    return done
            # 工具面跟随实时阶段（轮内刷新）：传 provider 不传快照——
            # K3 冒烟教训：turn 起点冻结工具集，跨阶段推进后模型固化旧工具面卡死
            tools = self.face.specs
            try:
                if self.session is None:
                    task = TaskCard(task_id=f"ep:{self.brief['film']}",
                                    prompt=self._task_prompt(), system=EP_SYSTEM,
                                    barrier=False)
                    self.session = self.runtime.start(
                        task, tools=tools, dispatch=self.face.dispatch,
                        session_dir=session_dir, budget=TurnBudget())
                    result = self.runtime.last_turn(self.session)
                else:
                    result = self.runtime.resume(
                        self.session, self._continue_prompt(), tools=tools,
                        dispatch=self.face.dispatch, budget=TurnBudget())
            except NeedsUser:
                raise
            except TurnFailed as e:
                if not self._maybe_fallback(e):
                    raise NeedsUser(f"runtime 失败（{e.kind}）且无 fallback 可用：{e}",
                                    code=f"RUNTIME_{e.kind.upper()}")
                continue
            out = _safe_json(result.final_text)
            self._gpt_rotations = 0     # turn 成功即清零——轮转闸门是"连续"超时，不是累计
            self.face.ledger.event("ep_turn", turn=turn, runtime=self.runtime.name,
                                   usage=result.usage, tool_rounds=result.tool_rounds,
                                   finish_reason=result.finish_reason,
                                   wallclock_s=result.wallclock_s)
            in_tok = (result.usage or {}).get("input_tokens") or 0
            if in_tok >= SESSION_ROTATE_INPUT_TOKENS:
                # 上下文熔断轮转：丢对话缓存换稳定性；下一轮 start() 会用 _task_prompt
                # 重建任务卡 + _perceive 读回 IR 实况——与中断续跑同一恢复语义
                self.face.ledger.event("session_rotated", runtime=self.runtime.name,
                                       input_tokens=in_tok,
                                       ceiling=SESSION_ROTATE_INPUT_TOKENS,
                                       reason="上下文触顶熔断（宁轮转不陪跑）")
                try:
                    self.runtime.cancel(self.session, reason="context ceiling rotation")
                except Exception:
                    pass
                self.session = None
            if result.finish_reason == "tool_rounds_exhausted":
                # 触顶续跑；触顶且阶段无进展连续 2 次 = 真空转，停点问人
                if stage == last_exhausted_stage:
                    exhausted_streak += 1
                else:
                    exhausted_streak, last_exhausted_stage = 1, stage
                if exhausted_streak >= 2:
                    raise NeedsUser(f"阶段 {stage} 连续 {exhausted_streak} 个 turn 触顶"
                                    "且无进展——空转停点问人", code="EP_NO_CONVERGENCE")
                continue
            exhausted_streak, last_exhausted_stage = 0, None
            if isinstance(out, dict) and out.get("needs_user"):
                raise NeedsUser(str(out["needs_user"]))
            if isinstance(out, dict) and out.get("done"):
                final = self._review_done()
                if final is not None:
                    return final
                # EP 自报 done 但实测未到 review——不信自报，回喂继续
        raise NeedsUser(f"EP 主循环 {MAX_EP_TURNS} 轮未收束——停点问人",
                        code="EP_NO_CONVERGENCE")

    def _continue_prompt(self) -> str:
        return (self._perceive() +
                "\n\n继续任务：从当前阶段推进（信息足够就行动；被拒读 violations 修订重交；"
                "不重做已完成的活）。收束条件与最终 JSON 格式同前。")

    def _review_done(self) -> dict | None:
        """review 收束实测：不信自报——门禁账本说了算。全绿即自动 deliver
        （2026-07-23 拍板：人工评分转异步语料，成片直接发出，修改意见走返工回路）。"""
        led = Ledger(self.project)
        green = led.green_gates()
        needed = {"render.metrics", "loudness", "blackframe", "judge.final"}
        if not needed <= green:
            return None
        if led.has_flag("contract_violation"):
            # 违约候审通道不变：禁 deliver，等用户裁决清标
            return {"status": "review", "contract_violation_hold": True,
                    "green_gates": sorted(green)}
        status = gates.read(str(self.project), "meta.status")
        if status == "review":
            fir_green, fir_errors = gates.green_film_ir_gates(self.project, "deliver")
            from producer.state_machine import can_advance
            ok, missing = can_advance("review", "deliver", green | fir_green)
            if not ok:
                return {"status": "review", "deliver_blocked": missing,
                        "green_gates": sorted(green)}
            gates.guarded_patch(self.project, [
                {"op": "set", "path": "meta.status", "value": "deliver"}])
            led.event("stage_advanced", to="deliver",
                      note="人工评分为异步语料（2026-07-23 拍板），出厂不等待")
        return {"status": "deliver", "green_gates": sorted(green),
                "final": "out/final.mp4"}

    def _maybe_fallback(self, e: TurnFailed) -> bool:
        """K3 通道故障/连续拒答 → 5.6-sol fallback。切换落账本，不静默换模。"""
        if self.fallback_name is None:
            return False
        if e.kind not in FALLBACK_TRIGGER_KINDS + SOFT_RETRY_KINDS:
            return False
        # 降级韧性（操作员补丁，本次 VPN/网关不稳跑）：codex turn 超时/停摆先轮转同 runtime
        # 新 session——实测 fresh session 常能续上 IR 状态并快速推进（15:58→16:12 四阶段），
        # 直切 kimi 本次同样挂。仅 gpt56sol 连续 6 次超时后才走既有 kimi fallback。
        if e.kind in ("timeout", "stall") and self.runtime_name == "gpt56sol":
            self._gpt_rotations = getattr(self, "_gpt_rotations", 0) + 1
            if self._gpt_rotations <= 6:
                self.face.ledger.event("session_rotated", runtime=self.runtime_name,
                                       reason=f"{e.kind} 轮转同 runtime 新 session"
                                              f"（降级韧性补丁 #{self._gpt_rotations}）")
                if self.session is not None:
                    try:    # 与上下文熔断轮转同口径：session 日志留 session.ended 记录
                        self.runtime.cancel(self.session, reason=f"{e.kind} rotation")
                    except Exception:
                        pass
                self.session = None
                return True
        self.face.ledger.event("runtime_fallback",
                               from_runtime=self.runtime_name,
                               to_runtime=self.fallback_name,
                               reason=f"{e.kind}: {str(e)[:200]}")
        self.runtime_name, self.fallback_name = self.fallback_name, None
        self.runtime = make_runtime(self.runtime_name)
        self.session = None      # 新 runtime 新 session：从 film.json/账本恢复状态
        return True


def _safe_json(text: str):
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.strip("`\n")
        if t.startswith("json"):
            t = t[4:]
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        return None
