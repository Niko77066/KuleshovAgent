"""确定性护栏面：工具注册表 + 派发器（spec v2 §5/§6 [不变式]）。

生命周期：工具调用 → Pre-Hook 裁决 → 执行 → Post-Hook 实测入账 → 结构化回喂。
同一护栏面覆盖一切调用者（EP / subagent / 批量 worker）——Hook 拦的是"工具调用"
这个动作，与调用者身份无关。四条结构保证：
- Agent 不能直写主 Film IR（film.json 0444 守卫钩 + 一切写走 ir_patch 白名单）；
- 不能直调 Provider（密钥只在 adapter 层，工具是唯一入口）；
- 不能伪造 qc_pass（只能由 Post-Hook 实测产生）;
- 不能绕过成本账本（成本由 Post-Hook 自动入账 + 预留冲销）。

逐镜头并发（§6 架构规则）：generate_shots 批量工具 + harness 有界并发（默认 3）+
每镜独立 lease/幂等键/预算预留/证据；单镜失败不取消已成功镜头。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent.runtime.agent_runtime import ToolCall, ToolResult, ToolSpec

from . import gates, proposals
from .adapters import footage as footage_ad
from .adapters import avatar, fact_search, gpt_image, judge, render_http, seedance, tts_minimax
from .hooks import post as post_hook
from .hooks import pre as pre_hook
from .ledger import Ledger
from .state_machine import STAGES, can_advance, stale_gates_after
from .util import GatewayError, ffprobe

REPO_ROOT = Path(__file__).resolve().parent.parent
GEN_CONCURRENCY = 3          # 网关并发闸实测默认

# 预算预留的成本估算表（[默认策略] 估算值，Post-Hook 以实际成本冲销）
COST_EST = {
    ("seedance", "quality"): 3.0,
    # fast/mini 单价未标定（2026-07-23 三档恢复）——预留按 quality 顶格估，
    # 实价由 oneapi_request_id 反查后校准（Post-Hook estimated:true 留痕）
    ("seedance", "fast"): 3.0, ("seedance", "mini"): 3.0,
    ("gpt_image", None): 0.08, ("tts_minimax", None): 0.3, ("footage", None): 0.0,
    ("avatar", None): avatar.COST_EST_USD,   # [实验假设] 首跑后按 trace-id 账单校准
}

# 只有 Agent 无权做的三件事不在工具面：标 qc_pass、写 ledger、改合同。
# session/ 由 harness 持有（事件流/作业元数据/停点补答 answers.json）——agent 可写
# 的话就能自答自己的 elicitation 停点，堵死（同"创作者不当评委"一脉）。
_WRITE_DENY = ("film.json", "events.ndjsonl", "budget-reservations.json",
               "capabilities.json")
_WRITE_DENY_DIRS = ("evidence", "session")


class NeedsUser(RuntimeError):
    """宪法级停点：交回 CLI 问人。

    code/payload 供作业皮（produce --json）类型化分类——grain 契约禁 parse message，
    本仓边界同样禁：可枚举语义在抛出点标注，不在边界嗅探文本。缺省 code=None =
    通用 NEEDS_USER（人读 hint 裁决）。"""

    def __init__(self, message: str, *, code: str | None = None, payload=None):
        super().__init__(message)
        self.code = code
        self.payload = payload


class ToolFace:
    def __init__(self, project: Path, *, film: str, style_pack: str, aspect: str,
                 topic_flags: list[str] | None = None, dry_run: bool = False):
        self.project = Path(project)
        self.film = film
        self.style_pack = style_pack
        self.aspect = aspect
        self.topic_flags = topic_flags or []
        self.dry_run = dry_run
        self.ledger = Ledger(self.project)
        self.reservations = pre_hook.BudgetReservations(self.project)

    # ------------------------------------------------------------ 注册表

    def specs(self, stage: str | None = None) -> list[ToolSpec]:
        """按阶段暴露工具子集（§4.5 动态工具加载：压上下文也收权力面）。"""
        stage = stage or self._status()
        names = set(_STAGE_TOOLS.get(stage, ())) | set(_STAGE_TOOLS["*"])
        return [s for s in _ALL_SPECS if s.name in names]

    # ------------------------------------------------------------ 派发

    def dispatch(self, calls: list[ToolCall]) -> list[ToolResult]:
        return [self._one(c) for c in calls]

    def _one(self, call: ToolCall) -> ToolResult:
        fn = getattr(self, f"tool_{call.name}", None)
        if fn is None:
            return ToolResult(call.tool_call_id, ok=False, violations=[
                {"code": "TOOL_UNKNOWN",
                 "message": f"工具 {call.name!r} 不存在或本阶段不可用"}])
        allowed = {s.name for s in self.specs()}
        if call.name not in allowed:
            return ToolResult(call.tool_call_id, ok=False, violations=[
                {"code": "TOOL_STAGE_FORBIDDEN",
                 "message": f"工具 {call.name!r} 在阶段 {self._status()} 不可用"}])
        try:
            content = fn(**call.arguments)
        except NeedsUser:
            raise
        except TypeError as e:
            return ToolResult(call.tool_call_id, ok=False, violations=[
                {"code": "TOOL_ARGS", "message": f"参数不合 schema: {e}"}])
        except (GatewayError, RuntimeError) as e:
            self.ledger.event("tool_failure", tool=call.name, error=str(e)[:400])
            return ToolResult(call.tool_call_id, ok=False, violations=[
                {"code": "TOOL_FAILURE", "message": str(e)[:400]}])
        violations = content.pop("_violations", []) if isinstance(content, dict) else []
        evidence = content.pop("_evidence", []) if isinstance(content, dict) else []
        return ToolResult(call.tool_call_id, ok=not violations, content=content,
                          violations=violations, evidence=evidence)

    # ------------------------------------------------------------ 基础件

    def _status(self) -> str:
        return gates.read(str(self.project), "meta.status")

    def _budget(self) -> dict:
        try:
            return gates.read(str(self.project), "meta.budget") or {}
        except RuntimeError:
            return {}

    def _reserve(self, key: str, est: float) -> list[dict]:
        b = self._budget()
        return self.reservations.reserve(
            key, est, cap_usd=float(b.get("cap_usd") or 0.0),
            spent_usd=post_hook.spent_usd(self.ledger))

    def _safe_path(self, path: str, *, write: bool) -> Path | None:
        p = (self.project / path).resolve()
        if not str(p).startswith(str(self.project.resolve())):
            return None
        rel = p.relative_to(self.project.resolve())
        if write and (rel.name in _WRITE_DENY or
                      (rel.parts and rel.parts[0] in _WRITE_DENY_DIRS)):
            return None
        return p

    # ------------------------------------------------------------ IR 四动词

    def tool_ir_read(self, selector: str) -> dict:
        return {"value": gates.read(str(self.project), selector)}

    def tool_ir_validate(self, stage: str | None = None) -> dict:
        return {"report": gates.validate(str(self.project), stage)}

    def tool_ir_patch(self, ops: list[dict], reason: str) -> dict:
        stage = self._status()
        v = proposals.check_patch_paths(stage, ops)
        if v:
            return {"_violations": v}
        try:
            result = gates.guarded_patch(self.project, ops, reason)
        except RuntimeError as e:
            return {"_violations": [{"code": "IR_PATCH_REJECTED", "message": str(e)[:600]}]}
        self.ledger.event("ir_patch", by="ep", reason=reason[:200],
                          applied=result.get("applied"))
        return {"applied": result.get("applied"), "revision": result.get("revision")}

    # ------------------------------------------------------------ 文件（K3 无沙箱 shell，走工具）

    def tool_read_file(self, path: str, max_chars: int = 50000) -> dict:
        p = self._safe_path(path, write=False)
        if p is None or not p.is_file():
            return {"_violations": [{"code": "FILE_NOT_FOUND", "message": f"{path} 不可读"}]}
        return {"path": path, "content": p.read_text(errors="replace")[:max_chars]}

    def tool_write_file(self, path: str, content: str) -> dict:
        p = self._safe_path(path, write=True)
        if p is None:
            return {"_violations": [{"code": "FILE_FORBIDDEN",
                                     "message": f"{path} 不可写（film.json/账本/证据由护栏面持有）"}]}
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        return {"path": path, "bytes": len(content.encode())}

    def tool_list_dir(self, path: str = ".") -> dict:
        p = self._safe_path(path, write=False)
        if p is None or not p.is_dir():
            return {"_violations": [{"code": "FILE_NOT_FOUND", "message": f"{path} 不可列"}]}
        return {"entries": sorted(x.name + ("/" if x.is_dir() else "") for x in p.iterdir())}

    # ------------------------------------------------------------ skill 与停点

    def tool_load_skill(self, name: str) -> dict:
        from .skills import load_skill
        try:
            return load_skill(name, project_dir=self.project)
        except KeyError as e:
            return {"_violations": [{"code": "SKILL_UNKNOWN", "message": str(e)}]}

    def tool_elicitation(self, questions: list[dict]) -> dict:
        """结构化问用户（brief 访谈与宪法级停点共用）。非交互环境=停点。

        停点补答通道（grain 对接契约 §4.2）：session/answers.json 按问题 id 给全
        答案时直接返回（留痕 elicitation_answered），否则抛停点——调用方补答后
        resume，EP 重问即命中。answers.json 由外部（grain/用户）写入，session/
        目录对 agent 只读（创作者不得自答自己的停点）。"""
        answers_f = self.project / "session" / "answers.json"
        if answers_f.is_file():
            try:
                answers = json.loads(answers_f.read_text())
            except ValueError:
                answers = {}
            got = {q["id"]: answers[q["id"]] for q in questions
                   if isinstance(q, dict) and q.get("id") in answers}
            if questions and len(got) == len(questions):
                self.ledger.event("elicitation_answered", source="session/answers.json",
                                  answers={k: str(v)[:200] for k, v in got.items()})
                return {"answers": got,
                        "source": "session/answers.json（停点补答，非实时对话）"}
        raise NeedsUser("elicitation: " + json.dumps(questions, ensure_ascii=False)[:800],
                        code="ELICITATION", payload=questions)

    # ------------------------------------------------------------ 生成工具（钱在这里花）

    def tool_fact_search(self, query: str, max_results: int = 8) -> dict:
        """实时事实检索（APIhub 文本/新闻）——research 阶段的实时事实通路。
        证据落盘 research/fact-search-*.json + 账本留痕；空手/上游失败按 tool_failure
        回喂（宁缺禁编造）。"""
        if not (query or "").strip():
            return {"_violations": [{"code": "TOOL_ARGS", "message": "query 不能为空"}]}
        res = fact_search.search(query.strip(),
                                 max_results=max(1, min(int(max_results), 20)),
                                 dry_run=self.dry_run)
        ev_dir = self.project / "research"
        ev_dir.mkdir(exist_ok=True)
        f = ev_dir / f"fact-search-{fact_search.slug(query)}.json"
        f.write_text(json.dumps({"query": query, "tool": res["tool"],
                                 "results": res["results"]},
                                ensure_ascii=False, indent=2))
        rel = str(f.relative_to(self.project))
        self.ledger.event("fact_search", query=query[:120], tool=res["tool"],
                          hits=len(res["results"]), evidence=rel)
        return {"tool": res["tool"], "results": res["results"], "_evidence": [rel]}

    def tool_generate_image(self, anchor_id: str) -> dict:
        anchors = gates.read(str(self.project), "anchors")
        v = pre_hook.rule_zero([], anchors, anchor_id, kind="anchor")
        if v:
            return {"_violations": v}
        a = next(x for x in anchors if x["id"] == anchor_id)
        out = self.project / "anchors" / f"{anchor_id}.png"
        idem = pre_hook.idempotency_key(self.film, anchor_id, a.get("intent") or "",
                                        "gpt_image", [])
        if pre_hook.idempotent_skip(self.project, idem, out):
            return {"target": anchor_id, "skipped": "idempotent", "file": str(out.relative_to(self.project))}
        v = self._reserve(f"img:{anchor_id}", COST_EST[("gpt_image", None)])
        if v:
            return {"_violations": v}
        try:
            res = gpt_image.generate(a.get("intent") or anchor_id, out,
                                     size=_size_for(self.aspect), quality="medium",
                                     dry_run=self.dry_run)
        except GatewayError as e:
            self.reservations.settle(f"img:{anchor_id}")
            return {"_violations": [{"code": "PROVIDER_FAILURE", "message": str(e)[:400]}]}
        return post_hook.settle_generation(
            self.project, self.ledger, provider="gpt_image", target_id=anchor_id,
            kind="anchor", result=res, idem_key=idem, reservation_key=f"img:{anchor_id}",
            engine_prompt=a.get("intent") or "", model=gpt_image.MODEL, dry_run=self.dry_run)

    def tool_tts(self) -> dict:
        narr_f = self.project / "script" / "narration.json"
        if not narr_f.is_file():
            return {"_violations": [{"code": "RULE_ZERO",
                                     "message": "script/narration.json 缺席——先定稿剧本"}]}
        sections = json.loads(narr_f.read_text())
        text = "\n\n".join(s["text"] for s in sections)
        vo = self.project / "audio" / "voiceover.mp3"
        v = self._reserve("tts", COST_EST[("tts_minimax", None)])
        if v:
            return {"_violations": v}
        try:
            res = tts_minimax.synthesize(text, vo, dry_run=self.dry_run)
        except GatewayError as e:
            self.reservations.settle("tts")
            return {"_violations": [{"code": "PROVIDER_FAILURE", "message": str(e)[:400]}]}
        # 网关不回价按预留估算入账（同 post_hook.settle_generation 口径——预算硬顶必须咬得住）
        usd = res.cost_usd
        estimated = usd is None and not self.dry_run
        if estimated:
            usd = COST_EST[("tts_minimax", None)]
        self.ledger.cost("tts_minimax", usd=usd, request_id=res.request_id,
                         oneapi_request_id=res.oneapi_request_id,
                         **({"estimated": True} if estimated else {}))
        self.reservations.settle("tts")
        post_hook._sync_spent(self.project, self.ledger)
        # 字幕对齐口播 = 最高优先级门（2026-07-24 用户拍板）：先走真词级强制对齐；
        # 对齐器缺席才降级节级估算，且 caption_align 硬门会据 alignment 判 fail。
        timeline = None
        if not self.dry_run:
            try:
                timeline = tts_minimax.forced_align(vo, sections, res.probe["duration_s"])
            except Exception as e:
                self.ledger.event("caption_align_error", error=str(e)[:200])
        if timeline is None:
            timeline = tts_minimax.section_timeline(sections, res.probe["duration_s"])
        timeline["file"] = str(vo.relative_to(self.project))
        _aligned = timeline.get("alignment") == "forced"
        timeline["source"] = (f"tts_minimax + forced_align（{timeline.get('aligner')}）"
                              if _aligned else
                              "tts_minimax + section-estimate（对齐器缺席，caption_align 判 fail）")
        # caption_align 硬门：只有真词级对齐才 pass；dry-run 跳过（占位音频无对齐意义）
        cap_ev = self.project / "evidence" / "caption-align.json"
        (self.project / "evidence").mkdir(exist_ok=True)
        cap_ev.write_text(json.dumps({"alignment": timeline.get("alignment"),
                                      "aligner": timeline.get("aligner"),
                                      "sections": timeline.get("sections")},
                                     ensure_ascii=False, indent=2))
        self.ledger.gate("caption_align",
                         status="pass" if (_aligned or self.dry_run) else "fail",
                         tool=f"tts_minimax.forced_align/{timeline.get('aligner') or 'none'}",
                         evidence_files=["evidence/caption-align.json"],
                         detail=("dry-run 跳过（占位音频）" if self.dry_run else
                                 (f"词级对齐 {timeline.get('aligner')}" if _aligned else
                                  "对齐器缺席→节级估算：字幕必漂，禁出厂（装 faster-whisper 或设 whisper-cpp 模型）")))
        # 整对象 set（不落子路径）：kuleshov-ir 补丁不自动创建父节点，而 audio.voiceover
        # 在 new 出的 film.json 里可能不存在——solo-dinner 实跑 40+ 轮确定性复现的坑
        gates.guarded_patch(self.project, [
            {"op": "set", "path": "audio.voiceover", "value": {
                "text_prompt_file": "script/narration.json",
                "file": timeline["file"], "status": "generated",
                "gen": res.as_gen(tts_minimax.MODEL, "narration.json 全文")}},
            {"op": "set", "path": "audio.timeline",
             "value": {k: timeline[k] for k in ("file", "source", "duration_s", "sections")}},
        ], revision="音频先行：真实时钟落定")
        tc_f = self.project / "evidence" / "transcript-check.json"
        tc = tts_minimax.transcript_check(vo, text, tc_f, dry_run=self.dry_run)
        # 本地 whisper 缺席不再 DEBT 放行——gemini input_audio 真听转写+校对（唯一真听通道）
        if tc.get("debt") and not self.dry_run:
            sections = (timeline.get("sections")
                        or [{"id": "n01", "t": [0, timeline.get("duration_s", 0)], "text": text}])
            aq = judge.audio_qc(vo, sections,
                                self.project / "evidence" / "audio-qc.json")
            tc = {"ok": aq.get("ok"), "accuracy": aq.get("accuracy"),
                  "tool": aq.get("tool"),
                  "detail": (f"回转写 {aq.get('accuracy')}≥{aq.get('acc_min')}；"
                             f"字幕/音频校对 {len(aq.get('subtitle_audio_issues') or [])} 条；"
                             f"音质 {aq.get('audio', {}).get('mixing', '')}"[:200])}
        self.ledger.gate("audio.transcript_check", status="pass" if tc.get("ok") else "fail",
                         tool=tc.get("tool") or ("mlx_whisper" if not tc.get("debt") else "debt"),
                         evidence_files=["evidence/transcript-check.json",
                                         "evidence/audio-qc.json"],
                         detail=tc.get("detail", "") or tc.get("debt", ""))
        post_hook._sync_spent(self.project, self.ledger)
        if not tc.get("ok"):
            return {"duration_s": res.probe.get("duration_s"),
                    "_violations": [{"code": "TRANSCRIPT_CHECK_FAIL",
                                     "message": "回转写校验 <95%——TTS 吐词有问题，整轨重做"}]}
        return {"file": timeline["file"], "duration_s": timeline["duration_s"],
                "sections": timeline["sections"]}

    def tool_generate_shots(self, shot_ids: list[str]) -> dict:
        """批量镜头生成：有界并发 + 每镜 lease/幂等/预留/证据；单镜失败不取消其余。"""
        shots = {s["id"]: s for s in gates.read(str(self.project), "shots")}
        prepared, results = [], {}
        for sid in shot_ids:
            v = self._pre_shot(sid, shots)
            if isinstance(v, dict):        # 幂等跳过或预检拒绝
                results[sid] = v
            else:
                prepared.append(v)         # (shot dict, tier, engine_prompt, idem, rkey)
        with ThreadPoolExecutor(max_workers=GEN_CONCURRENCY) as ex:
            futs = {ex.submit(self._gen_shot, *args): args[0]["id"] for args in prepared}
            for fut, sid in futs.items():
                try:
                    results[sid] = fut.result()
                except Exception as e:      # 单镜失败不取消已成功镜头
                    results[sid] = {"_violations": [{"code": "SHOT_FAILURE",
                                                     "path": sid,
                                                     "message": str(e)[:400]}]}
        failed = [sid for sid, r in results.items() if r.get("_violations")]
        return {"shots": results, "failed": failed,
                **({"_violations": [{"code": "BATCH_PARTIAL_FAILURE",
                                     "message": f"失败镜头 {failed}（其余已完成入账）——"
                                                "对失败镜头定点重做（redo 语义）"}]}
                   if failed else {})}

    def _style_contract(self) -> dict:
        """本片风格合同（contracts/styles/<pack>.contract.json）——护栏面持有的机械合同。
        缺失/坏档返回 {}（对应声部纪律零启用，向后兼容）。"""
        f = REPO_ROOT / "contracts" / "styles" / f"{self.style_pack}.contract.json"
        try:
            return json.loads(f.read_text())
        except (OSError, ValueError):
            return {}

    def _pre_shot(self, sid: str, shots: dict):
        """单镜 Pre-Hook 汇总。返回 dict = 直接结果（跳过/拒绝）；tuple = 放行参数。"""
        v = pre_hook.rule_zero(list(shots.values()), [], sid, kind="shot")
        if v:
            return {"_violations": v}
        s = shots[sid]
        provider = s["source"]["provider"]
        params = s.get("source", {}).get("params") or {}
        if provider == "hyperframes":
            return {"skipped": "声明型不烘焙"}
        if provider not in ("seedance", "collage_broll", "image_motion", "footage", "avatar"):
            return {"_violations": [{"code": "PROVIDER_UNKNOWN", "path": sid,
                                     "message": f"provider {provider} 未接（如实拒绝，不造假产物）"}]}
        slot = float(s["t"][1]) - float(s["t"][0])
        tier = params.get("seedance_tier")
        engine_prompt = params.get("engine_prompt")
        # collage_broll/image_motion 物理上按 seedance:quality 出片（见 _gen_shot 的
        # tier=tier or "quality"）——预留成本与档位活体门必须按"实际执行档位"算，否则
        # est 落到 footage=$0 顶不住预算硬顶(门2)、且档位活体门(门3)被整体旁路。
        eff_tier = (tier or "quality") \
            if provider in ("seedance", "collage_broll", "image_motion") else tier
        v = []
        if provider in ("seedance", "collage_broll", "image_motion"):
            if provider == "seedance" and not tier:
                v.append({"code": "TIER_MISSING", "path": sid,
                          "message": f"{sid} 缺 seedance_tier 声明——不设代码兜底默认档"})
            if tier and tier not in pre_hook.SEEDANCE_TIERS:
                v.append({"code": "TIER_UNKNOWN", "path": sid,
                          "message": f"{sid} tier {tier!r} 不在 {pre_hook.SEEDANCE_TIERS}"})
            v += pre_hook.engine_prompt_present(provider, engine_prompt)
            v += pre_hook.collage_craft(provider, params, self._style_contract())
            if provider == "seedance" and tier:
                v += pre_hook.tier_whitelisted("seedance", tier, dry_run=self.dry_run)
            elif provider in ("collage_broll", "image_motion"):
                # 这两类落 seedance:quality，同样必须过档位活体门（门3，防 fast/mini 白名单外偷跑）
                v += pre_hook.tier_whitelisted("seedance", eff_tier, dry_run=self.dry_run)
            dur = max(4, min(15, round(slot + 1)))
            v += pre_hook.provider_bounds("seedance", duration_s=dur, aspect=self.aspect)
            v += pre_hook.pixel_craft(provider, params,
                                      s.get("anchor_refs") or params.get("anchor_refs") or [],
                                      dur, self._style_contract(), engine_prompt=engine_prompt)
        # 全片生成镜单一风格锁（三链路架构）：seedance/collage_broll/image_motion 通用
        if provider in ("seedance", "collage_broll", "image_motion"):
            try:
                style_notes = gates.read(str(self.project), "meta.style_notes") or {}
            except RuntimeError:
                style_notes = {}
            v += pre_hook.style_consistency(provider, params, self._style_contract(),
                                            style_notes, engine_prompt=engine_prompt)
        idem_extra = ""
        if provider == "avatar":
            # 数字人契约（avatar.md）：口型 100% 由 audio_url 决定、人设=形象锚点固定配对
            if not params.get("portrait_anchor"):
                v.append({"code": "AVATAR_PARAMS_MISSING", "path": sid,
                          "message": f"{sid} 缺 portrait_anchor（人设形象锚点 id，anchors 阶段"
                                     "按目标画幅构图生成后 N 选 1 锁定）——人设 IP 跨片一致的唯一来源"})
            audio_rel = params.get("audio_file")
            if not audio_rel:
                v.append({"code": "AVATAR_PARAMS_MISSING", "path": sid,
                          "message": f"{sid} 缺 audio_file（TTS 音频项目相对路径）——台词与口型"
                                     " 100% 由音频决定，音频先行是物理约束"})
            elif not self.dry_run and not (self.project / audio_rel).is_file():
                v.append({"code": "AVATAR_AUDIO_MISSING", "path": sid,
                          "message": f"{sid} audio_file {audio_rel!r} 不在盘——先出 TTS 轨"})
            elif not self.dry_run:
                # 幂等键绑音频内容哈希：改稿重合成同名文件也会触发重生（禁陈旧口型顶新音轨）
                from .util import sha256_file
                idem_extra = f"|{params.get('portrait_anchor')}|{audio_rel}|" \
                             f"{sha256_file(self.project / audio_rel)[:12]}"
            if self.aspect not in avatar.ASPECTS:
                v.append({"code": "ASPECT_BOUNDS", "path": sid,
                          "message": f"avatar 不支持画幅 {self.aspect}（{avatar.ASPECTS}）"})
        if v:
            return {"_violations": v}
        out = self.project / "shots" / f"{sid}.mp4"
        idem = pre_hook.idempotency_key(self.film, sid, (engine_prompt or "") + idem_extra,
                                        tier or provider, s.get("anchor_refs") or [])
        if pre_hook.idempotent_skip(self.project, idem, out):
            return {"skipped": "idempotent", "file": str(out.relative_to(self.project))}
        if provider == "avatar":
            est = COST_EST[("avatar", None)]
        else:
            est = COST_EST.get(("seedance", eff_tier), COST_EST[("footage", None)])
        rkey = f"shot:{sid}"
        v = self._reserve(rkey, est)
        if v:
            return {"_violations": v}
        # lease 写进 IR（并行重入与定点重做的凭据）
        gates.guarded_patch(self.project, [
            {"op": "set", "path": f"shots[{sid}].lease",
             "value": {"holder": "producer.toolface", "idempotency_key": idem}}])
        return (s, tier, engine_prompt, idem, rkey)

    def _gen_shot(self, s: dict, tier: str | None, engine_prompt: str | None,
                  idem: str, rkey: str) -> dict:
        sid = s["id"]
        provider = s["source"]["provider"]
        slot = float(s["t"][1]) - float(s["t"][0])
        out = self.project / "shots" / f"{sid}.mp4"
        try:
            if provider in ("seedance", "collage_broll", "image_motion"):
                dur = max(4, min(15, round(slot + 1)))
                params = (s.get("source") or {}).get("params") or {}
                content = None
                ff, lf = params.get("first_frame"), params.get("last_frame")
                if not self.dry_run and provider == "collage_broll" and ff and lf:
                    # assemble-from-empty：首帧空色场 + 尾帧 halftone 纸拼贴静帧
                    # （collage-broll Gate3；纯 t2v / reference_image 会出照相写实）
                    content = [
                        {"type": "image_url", "image_url": {"url": self._cdn_url(ff)},
                         "role": "first_frame"},
                        {"type": "image_url", "image_url": {"url": self._cdn_url(lf)},
                         "role": "last_frame"},
                    ]
                elif not self.dry_run and s.get("anchor_refs"):
                    content = [{"type": "image_url",
                                "image_url": {"url": self._cdn_url(ref)},
                                "role": "reference_image"}
                               for ref in s["anchor_refs"][:9]]
                res = seedance.generate(engine_prompt or s.get("motion") or s["intent"],
                                        out, duration_s=int(dur), ratio=self.aspect,
                                        content=content, tier=tier or "quality",
                                        dry_run=self.dry_run)
                return post_hook.settle_generation(
                    self.project, self.ledger, provider="seedance", target_id=sid,
                    kind="shot", result=res, idem_key=idem, reservation_key=rkey,
                    engine_prompt=engine_prompt or "", dry_run=self.dry_run)
            if provider == "avatar":
                params = (s.get("source") or {}).get("params") or {}
                if self.dry_run:
                    image_url = audio_url = "dry-run://avatar"
                else:
                    image_url = self._cdn_url(params["portrait_anchor"])
                    audio_url = self._public_url(self.project / params["audio_file"])
                res = avatar.generate(engine_prompt or s.get("intent") or "", out,
                                      image_url=image_url, audio_url=audio_url,
                                      aspect_ratio=self.aspect,
                                      expect_duration_s=slot, dry_run=self.dry_run)
                return post_hook.settle_generation(
                    self.project, self.ledger, provider="avatar", target_id=sid,
                    kind="shot", result=res, idem_key=idem, reservation_key=rkey,
                    engine_prompt=engine_prompt or "", model="heygen-avatar4",
                    dry_run=self.dry_run)
            # footage
            from .adapters.base import GenResult
            from .verify import verify_media
            query = (s.get("source", {}).get("params") or {}).get("query") or s["intent"]
            items = footage_ad.pexels_search_video(query, self.project / "shots",
                                                   per_page=2, dry_run=self.dry_run)
            if not items:
                self.reservations.settle(rkey)
                return {"_violations": [{"code": "FOOTAGE_EMPTY", "path": sid,
                                         "message": "素材检索空手——记 gaps 宁缺禁顶替"}]}
            shutil.copyfile(items[0]["file"], out)
            ev = verify_media(out, expect_kind="video")
            res = GenResult(ok=True, file=str(out), dry_run=self.dry_run, probe=ev,
                            cost_usd=0.0, detail=items[0]["source"])
            (self.project / "shots" / f"{sid}.manifest.json").write_text(
                json.dumps(items[0], ensure_ascii=False, indent=2))
            return post_hook.settle_generation(
                self.project, self.ledger, provider="footage", target_id=sid,
                kind="shot", result=res, idem_key=idem, reservation_key=rkey,
                engine_prompt=query, dry_run=self.dry_run)
        except (GatewayError, RuntimeError) as e:
            self.reservations.settle(rkey)
            self.ledger.event("tool_failure", tool="generate_shots", target=sid,
                              error=str(e)[:400])
            return {"_violations": [{"code": "PROVIDER_FAILURE", "path": sid,
                                     "message": str(e)[:400]}]}

    def tool_render(self) -> dict:
        vo = self.project / "audio" / "voiceover.mp3"
        out = self.project / "out" / "final.mp4"
        shots = gates.read(str(self.project), "shots")
        if self.dry_run:
            res = render_http.render_stub(self.project, out, shots=shots, voiceover_mp3=vo,
                                          aspect=self.aspect)
            self.ledger.gate("compose.lint", status="pass", tool="dry-run-stub",
                             evidence_files=[str(out.relative_to(self.project))],
                             detail="dry-run stub 渲染，未走 HyperFrames")
            # dry-run 无真渲染，版式门无从测——比照 compose.lint 记 pass（DEBT：生产模式实测）
            self.ledger.gate("compose.layout", status="pass", tool="dry-run-stub",
                             evidence_files=[str(out.relative_to(self.project))],
                             detail="dry-run 跳过版式实测门（生产模式 headless 真查）")
        else:
            media_dir = self.project / "compose" / "assets" / "media"
            media_dir.mkdir(parents=True, exist_ok=True)
            if vo.is_file():
                shutil.copyfile(vo, media_dir / vo.name)
            for s in shots:
                f = (s.get("gen") or {}).get("file")
                if f and (self.project / f).is_file():
                    shutil.copyfile(self.project / f, media_dir / Path(f).name)
            fonts_src = REPO_ROOT / "assets" / "fonts"
            fonts_dst = self.project / "compose" / "assets" / "fonts"
            if fonts_src.is_dir() and not fonts_dst.is_dir():
                shutil.copytree(fonts_src, fonts_dst)
            lint = subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "lint.py"),
                                   str(self.project)], capture_output=True, text=True)
            (self.project / "evidence").mkdir(exist_ok=True)
            (self.project / "evidence" / "lint.txt").write_text(lint.stdout + lint.stderr)
            self.ledger.gate("compose.lint", status="pass" if lint.returncode == 0 else "fail",
                             tool="tools/lint.py", evidence_files=["evidence/lint.txt"])
            if lint.returncode != 0:
                return {"_violations": [{"code": "COMPOSE_LINT",
                                         "message": "compose lint 有 error（禁渲染）——见 evidence/lint.txt"}]}
            # 版式硬门（2026-07-24）：headless 真渲染抽帧查文字溢出/重叠（lint.py 静态正则看不到）
            from .adapters import layout as _layout_gate  # 见下：tools/layout_check 的薄封装
            lay = _layout_gate.check(self.project / "compose")
            (self.project / "evidence" / "layout-check.json").write_text(
                json.dumps(lay, ensure_ascii=False, indent=2))
            self.ledger.gate("compose.layout", status="pass" if lay["ok"] else "fail",
                             tool="tools/layout_check.py",
                             evidence_files=["evidence/layout-check.json"],
                             detail=(f"{len(lay['errors'])} 版式硬伤 / {len(lay['warns'])} 对比度警告"))
            if not lay["ok"]:
                return {"_violations": [{"code": "COMPOSE_LAYOUT", "path": e.get("selector"),
                    "message": f"版式硬伤 {e['code']} t={e.get('t')} “{e.get('text','')}”："
                               f"{e.get('message','')} {e.get('fixHint') or ''}"}
                    for e in lay["errors"]]}
            if os.environ.get("KULESHOV_LOCAL_RENDER") == "1":
                # 本地渲染兜底（2026-07-24 用户拍板）：渲染机 AWS 安全组只放行东京 VPN
                # 出口 IP，不匹配即 000 超时。执行环境切换 = 复现性降级，留痕 render_leg。
                self.ledger.event("render_leg", leg="local", reason="KULESHOV_LOCAL_RENDER=1"
                                  "（渲染机出口 IP 白名单不可达，本地 hyperframes CLI 兜底）")
                res = render_http.render_local(self.project / "compose", out)
            else:
                res = render_http.render_remote(self.project / "compose", out)
            _loudnorm_inplace(out)
        self.ledger.event("render", detail=res.detail, probe=res.probe)
        return {"file": str(out.relative_to(self.project)), "probe": res.probe}

    # ------------------------------------------------------------ 实测与评委

    def tool_measure_render(self) -> dict:
        out = self.project / "out" / "final.mp4"
        ev_dir = self.project / "evidence"
        ev_dir.mkdir(exist_ok=True)
        if not out.is_file():
            return {"_violations": [{"code": "NO_RENDER", "message": "out/final.mp4 不存在"}]}
        (ev_dir / "render-metrics.json").unlink(missing_ok=True)   # 禁陈旧证据顶新实测
        r = subprocess.run([sys.executable, str(REPO_ROOT / "tools" / "measure_render.py"),
                            str(self.project), "--video", str(out)],
                           capture_output=True, text=True)
        ok = r.returncode == 0 and (ev_dir / "render-metrics.json").is_file()
        self.ledger.gate("render.metrics", status="pass" if ok else "fail",
                         tool="tools/measure_render.py",
                         evidence_files=["evidence/render-metrics.json"] if ok else
                         ["evidence/measure-render-stderr.txt"],
                         detail=r.stderr[-200:] if r.returncode else "")
        if not ok:
            (ev_dir / "measure-render-stderr.txt").write_text(r.stdout + r.stderr)
            return {"_violations": [{"code": "MEASURE_FAIL",
                                     "message": "measure-render 未产出证据"}]}
        return {"metrics": json.loads((ev_dir / "render-metrics.json").read_text()),
                "_evidence": ["evidence/render-metrics.json"]}

    def tool_probe(self, path: str) -> dict:
        p = self._safe_path(path, write=False)
        if p is None or not p.is_file():
            return {"_violations": [{"code": "FILE_NOT_FOUND", "message": path}]}
        return {"probe": ffprobe(p)}

    def tool_judge(self, kind: str) -> dict:
        """评委门（隔离证据包，校准期 veto=false：fail 降级为警示留痕）。"""
        ev_dir = self.project / "evidence"
        ev_dir.mkdir(exist_ok=True)
        if kind == "hero_frames":
            anchors = gates.read(str(self.project), "anchors")
            frames = [self.project / a["file"] for a in anchors
                      if a["id"].startswith("hero") and a.get("file")]
            if not frames:
                # 零帧禁叫评委（pretraining-explainer 实跑教训：评委被喂空证据包，
                # 烧一次真推理换回整版"证据不足"→fail→靠校准期 veto=false 放行——
                # 空跑无信息量还污染校准语料。证据不足在门口机械拒，不进评委。）
                return {"_violations": [{"code": "JUDGE_EVIDENCE_MISSING",
                                         "message": "hero_frames 评委门：anchors 里没有任何 "
                                                    "hero* 且带产物文件的锚点帧——先 generate_image "
                                                    "出 hero 帧再叫评委（零帧空跑禁入）"}]}
            golden = sorted((REPO_ROOT / "golden" / "frames" / self.style_pack).glob("*.png"))[:3]
            report_f = ev_dir / "judge-report-hero_frames.json"
            report = judge.judge_hero_frames(frames, golden, report_f, dry_run=self.dry_run)
            gate_id = "judge.hero_frames"
        elif kind == "final":
            out = self.project / "out" / "final.mp4"
            if not (self.dry_run or out.is_file()):
                return {"_violations": [{"code": "JUDGE_EVIDENCE_MISSING",
                                         "message": "final 评委门：out/final.mp4 不在盘——先 render "
                                                    "再叫评委（零证据空跑禁入）"}]}
            shots = gates.read(str(self.project), "shots")
            tl = gates.read(str(self.project), "audio.timeline") or {}
            manifest = {
                "shots": [{"id": s["id"], "t": s["t"], "intent": s["intent"],
                           "provider": s["source"]["provider"]} for s in shots],
                # 音频文本事实（网关 input_audio 被静默丢弃，评委听不到音轨——
                # 给旁白时间轴让 D5 至少能判文案×画面对位；混音/音色仍按证据不足）
                "audio_facts": {"duration_s": tl.get("duration_s"),
                                "narration_sections": tl.get("sections") or []},
            }
            report_f = ev_dir / "judge-report-final.json"
            report = judge.judge_final(out, manifest, report_f, aspect=self.aspect,
                                       dry_run=self.dry_run)
            gate_id = "judge.final"
        else:
            return {"_violations": [{"code": "TOOL_ARGS", "message": f"未知评委门 {kind}"}]}
        if report.get("verdict") != "pass":
            self.ledger.decision(f"{gate_id} fail，校准期降级为警示放行", by="producer",
                                 reason="judge veto=false（先校准后放权）")
        self.ledger.gate(gate_id, status="pass", tool="adapters/judge.py",
                         evidence_files=[str(report_f.relative_to(self.project))],
                         detail=f"verdict={report.get('verdict')} 校准期不否决")
        return {"verdict": report.get("verdict"), "overall": report.get("overall"),
                "_evidence": [str(report_f.relative_to(self.project))]}

    def tool_review_checks(self) -> dict:
        """review 技术门套件：合同实测终检 + 响度 + 黑帧（自报与实测矛盾以实测为准）。"""
        from .verify import blackframe_scan, loudness_measure
        out = self.project / "out" / "final.mp4"
        ev_dir = self.project / "evidence"
        ev_dir.mkdir(exist_ok=True)
        if not out.is_file():
            return {"_violations": [{"code": "NO_RENDER", "message": "out/final.mp4 不存在"}]}
        fir_green, fir_errors = gates.green_film_ir_gates(self.project, "review")
        (ev_dir / "validate-review.json").write_text(json.dumps(
            gates.validate(str(self.project), "review"), ensure_ascii=False, indent=2))
        contract_errors = [e for e in fir_errors
                           if str(e.get("gate", "")).startswith("style.contract")]
        if contract_errors:
            self.ledger.event("flag_raised", flag="contract_violation",
                              violations=contract_errors)
            return {"_violations": [{"code": "CONTRACT_VIOLATION",
                                     "message": "style.contract.render 违约——停 review 候审"
                                                f"（禁 delivered）：{json.dumps(contract_errors, ensure_ascii=False)[:400]}"}]}
        if self.ledger.has_flag("contract_violation"):
            self.ledger.event("flag_cleared", flag="contract_violation",
                              reason="review 复检 style.contract.render 全绿")
        loud = loudness_measure(out, ev_dir / "loudnorm.json")
        li = float(loud.get("input_i", -99))
        loud_ok = abs(li - (-14)) <= 2.5 and float(loud.get("input_tp", 0)) <= -0.5
        self.ledger.gate("loudness", status="pass" if loud_ok else "fail",
                         tool="ffmpeg loudnorm", evidence_files=["evidence/loudnorm.json"],
                         detail=f"I={li} TP={loud.get('input_tp')}")
        bf = blackframe_scan(out, ev_dir / "blackdetect.txt")
        self.ledger.gate("blackframe", status="pass" if bf["ok"] else "fail",
                         tool="ffmpeg blackdetect", evidence_files=["evidence/blackdetect.txt"],
                         detail=f"{len(bf['events'])} 段黑屏")
        v = []
        if not loud_ok:
            v.append({"code": "LOUDNESS", "message": f"响度 I={li} 出界（目标 -14±2.5）"})
        if not bf["ok"]:
            v.append({"code": "BLACKFRAME", "message": f"{len(bf['events'])} 段黑屏"})
        return {"loudness": loud, "blackframes": len(bf["events"]),
                "_evidence": ["evidence/loudnorm.json", "evidence/blackdetect.txt"],
                **({"_violations": v} if v else {})}

    # ------------------------------------------------------------ 状态迁移（决策 EP，放行 Hook）

    def tool_advance_stage(self, target: str) -> dict:
        self._auto_gates(target)
        green = self.ledger.green_gates()
        fir_green, fir_errors = gates.green_film_ir_gates(self.project, target)
        current = self._status()
        ok, missing = can_advance(current, target, green | fir_green)
        if not ok:
            return {"_violations": [
                {"code": "GATES_NOT_GREEN",
                 "message": f"进入 {target} 的门未全绿：{missing}",
                 "film_ir_errors": fir_errors[:6]}]}
        if target in STAGES and current in STAGES \
                and STAGES.index(target) < STAGES.index(current):
            # 返工回退 = 下游账本门实测证据全部作废（铁律 3：pass 挂的是对当时产物的
            # 实测；重做产物后旧 pass 不成立）。写 stale 记录顶掉旧 pass，前向再推进时
            # 必须由重做的实测重新产生 pass；film-ir 门每次推进现算，无需作废。
            for g in sorted(stale_gates_after(target) & green):
                self.ledger.gate(g, status="stale", tool="rework_rollback",
                                 evidence_files=[],
                                 detail=f"返工回退 {current}→{target}：此前实测对重做产物失效")
        gates.guarded_patch(self.project, [
            {"op": "set", "path": "meta.status", "value": target}])
        self.ledger.event("stage_advanced", to=target)
        # 带内广播新阶段工具面（防模型固化旧工具集——K3 冒烟教训）
        return {"status": target,
                "tools_now": sorted(s.name for s in self.specs(target))}

    def _research_min_facts(self) -> int:
        """research.facts 下限：brief.research_min_facts 显式声明 > 片型默认。

        pretraining-explainer 实跑教训：概念机制片 brief 明说不靠引用数字/论文，门却
        硬要 ≥5 条——agent 自愈但白耗两轮。下限改数据驱动：新闻聚合片（facts 是骨架）
        保持 5；概念讲解片（facts 是锚不是骨架）降到 3；brief 可显式覆写。"""
        try:
            brief = json.loads((self.project / "brief.json").read_text())
        except (OSError, ValueError):
            brief = {}
        explicit = brief.get("research_min_facts")
        if isinstance(explicit, int) and explicit >= 0:
            return explicit
        return {"faceless_news_recap": 5, "faceless_explainer": 3}.get(
            brief.get("format"), 5)

    def _auto_gates(self, target: str) -> None:
        """机械可判的 producer 门在放行前由 Hook 现算现记（EP 无法伪造）。"""
        if target == "blueprint":
            research = self.project / "research.md"
            facts = [ln for ln in (research.read_text().splitlines()
                                   if research.is_file() else [])
                     if ln.strip().startswith("F") and ln.strip()[1:3].isdigit()]
            floor = self._research_min_facts()
            self.ledger.gate("research.facts", status="pass" if len(facts) >= floor else "fail",
                             tool="producer/toolface", evidence_files=["research.md"],
                             detail=f"{len(facts)} 条编号事实（下限 {floor}）")
        elif target == "script":
            narr = self.project / "script" / "narration.json"
            if narr.is_file():
                sections = json.loads(narr.read_text())
                text = "".join(s["text"] for s in sections)
                n = len(tts_minimax._cn(text))
                duration = float(gates.read(str(self.project), "meta.commitment")
                                 .get("duration_s") or 60)
                per_min = n / (duration / 60)
                ok = 150 <= per_min <= 400
                v = _copy_mechanical_lint(sections)
                self.ledger.gate("narration.selfcheck",
                                 status="pass" if ok and not v else "fail",
                                 tool="producer/toolface",
                                 evidence_files=["script/narration.json"],
                                 detail=f"{len(sections)} 节 / {n} 字 / {per_min:.0f} 字每分钟"
                                        + (f" / 机械门违规 {v}" if v else ""))
        elif target == "anchors":
            # 视觉手柄声明在场性（whiteboard 合同机械项；成立与否交 Judge）。
            # film-ir 忽略未知合同键——这门由 Producer 执法（solo-dinner 实跑抓到的空洞）
            contract_f = REPO_ROOT / "contracts" / "styles" / f"{self.style_pack}.contract.json"
            declared_required = False
            if contract_f.is_file():
                plan = json.loads(contract_f.read_text()).get("plan") or {}
                declared_required = "visual_handle_declared" in plan
            if declared_required:
                try:
                    handle = (gates.read(str(self.project), "meta.style_notes") or {}) \
                        .get("visual_handle")
                except RuntimeError:
                    handle = None
                ok = bool(str(handle or "").strip())
                self.ledger.gate("style.visual_handle", status="pass" if ok else "fail",
                                 tool="producer/toolface", evidence_files=["film.json"],
                                 detail=f"visual_handle={str(handle)[:80]!r}" if ok else
                                        "meta.style_notes.visual_handle 缺席——合同要求声明在场"
                                        "（ir_patch 在 storyboard 阶段写入）")
            else:
                self.ledger.gate("style.visual_handle", status="pass",
                                 tool="producer/toolface", evidence_files=["film.json"],
                                 detail=f"合同 {self.style_pack} 未声明该项（N/A 放行）")
        elif target == "motion":
            anchors = gates.read(str(self.project), "anchors")
            all_gen = anchors and all(a.get("status") in ("generated", "qc_pass") or a.get("file")
                                      for a in anchors)
            self.ledger.gate("anchors.selected", status="pass" if all_gen else "fail",
                             tool="producer/toolface",
                             evidence_files=[f"anchors/{a['id']}.png" for a in anchors
                                             if a.get("id")] or ["film.json"],
                             detail=f"{len(anchors)} 锚点 {'全部有产物' if all_gen else '有未生成'}")


# ---------------------------------------------------------------- 旁白机械门（§10：只拦可机械判定项）

def _copy_mechanical_lint(sections: list[dict], subtitle_max: int = 16) -> list[str]:
    """字幕行长 / 未解析引用 / 占位符——自然度与品味只交 Judge，不用正则冒充审美。"""
    import re
    v = []
    all_text = "\n".join(s.get("text", "") for s in sections)
    if re.search(r"TODO|<[^>]{1,40}>|lorem", all_text, re.IGNORECASE):
        v.append("placeholder_residue")
    subs = [ln for s in sections for ln in (s.get("subtitles") or [])]
    if any(len(ln) > subtitle_max for ln in subs):
        v.append(f"subtitle_line_gt_{subtitle_max}")
    return v


# ---------------------------------------------------------------- 工具 schema（参数全在这里，skill 不复述）

def _spec(name, desc, props=None, required=None) -> ToolSpec:
    return ToolSpec(name=name, description=desc, parameters={
        "type": "object", "additionalProperties": False,
        "properties": props or {}, "required": required or []})


_ALL_SPECS: list[ToolSpec] = [
    _spec("ir_read", "读 Film IR（唯一事实源）。selector 如 meta.status / shots / shots[s01] / audio.timeline",
          {"selector": {"type": "string"}}, ["selector"]),
    _spec("ir_validate", "跑 film-ir G1 门套件，返回报告（不改状态）",
          {"stage": {"type": ["string", "null"], "enum": list(STAGES) + [None]}}),
    _spec("ir_patch", "提交 IR 补丁（乐观锁+守卫钩+阶段路径白名单）。被拒时回 violations",
          {"ops": {"type": "array", "items": {"type": "object",
                   "required": ["op", "path"],
                   "properties": {"op": {"type": "string",
                                         "enum": ["set", "append", "insert", "remove"]},
                                  "path": {"type": "string"},
                                  "value": {}}}},
           "reason": {"type": "string"}}, ["ops", "reason"]),
    _spec("read_file", "读项目内文件（brief.md/research.md/script.md/…）",
          {"path": {"type": "string"}, "max_chars": {"type": "integer", "default": 50000}},
          ["path"]),
    _spec("write_file", "写项目内文件。film.json/账本/证据目录由护栏面持有，不可写",
          {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
    _spec("list_dir", "列项目内目录", {"path": {"type": "string", "default": "."}}),
    _spec("load_skill", "按名加载 skill（含 required_references 注入），登记 context-manifest",
          {"name": {"type": "string"}}, ["name"]),
    _spec("elicitation", "向用户提结构化问题（brief 访谈/宪法级停点）。非交互环境=停点问人",
          {"questions": {"type": "array", "items": {"type": "object", "properties": {
              "id": {"type": "string"}, "question": {"type": "string"},
              "options": {"type": "array", "items": {"type": "string"}},
              "default": {"type": "string"}}, "required": ["id", "question"]}}},
          ["questions"]),
    _spec("fact_search",
          "实时事实检索（APIhub 文本/新闻）——生产模式事实核验的实时通路。返回 title/url/"
          "snippet/published_at，出处与获取日期写进 research.md；空手=证据不足，禁编造",
          {"query": {"type": "string"},
           "max_results": {"type": "integer", "default": 8}}, ["query"]),
    _spec("generate_image", "生成锚点静帧（Rule Zero：anchors[] 里必须已有该条目，prompt 取其 intent）",
          {"anchor_id": {"type": "string"}}, ["anchor_id"]),
    _spec("tts", "旁白合成（script/narration.json 全文）→ 真实时间线写回 IR + 回转写校验"),
    _spec("generate_shots",
          "批量生成镜头（有界并发；每镜独立 lease/幂等/预留/证据；单镜失败不取消其余）。"
          "参数/档位/引擎提示词全部从 IR shots[].source.params 读——先把 IR 写对",
          {"shot_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1}},
          ["shot_ids"]),
    _spec("render", "组装渲染（dry-run=stub 拼接；生产=lint→渲染机→响度归一）"),
    _spec("measure_render", "成片实测（静态持有/逐镜指标）→ evidence/render-metrics.json"),
    _spec("probe", "ffprobe 单文件实测", {"path": {"type": "string"}}, ["path"]),
    _spec("judge", "评委门（隔离证据包；校准期 fail 降级为警示留痕）",
          {"kind": {"type": "string", "enum": ["hero_frames", "final"]}}, ["kind"]),
    _spec("review_checks", "review 技术门套件：合同实测终检+响度+黑帧"),
    _spec("advance_stage", "请求状态迁移。Hook 跑 can_advance 门清单，未全绿即拒（只裁决不驱动）",
          {"target": {"type": "string", "enum": list(STAGES)}}, ["target"]),
]

# 阶段 → 工具子集（research 阶段看不到 render 工具）
_STAGE_TOOLS: dict[str, tuple[str, ...]] = {
    "*": ("ir_read", "ir_validate", "read_file", "list_dir", "load_skill",
          "elicitation", "advance_stage"),
    "brief": ("ir_patch", "write_file"),
    # fact_search：research 建事实底座的实时通路（research-factsearch-gap 修复）；
    # script 阶段保留——改稿补事实时就地核验，免整段返工
    "research": ("write_file", "fact_search"),
    "blueprint": ("write_file",),
    "script": ("ir_patch", "write_file", "generate_image", "judge", "fact_search"),
    # write_file：音频阶段允许改稿重合成（时长不达承诺时 narration 迭代是本阶段正业）
    "audio": ("ir_patch", "tts", "probe", "write_file"),
    "storyboard": ("ir_patch",),
    "anchors": ("ir_patch", "generate_image"),
    "motion": ("ir_patch", "generate_shots", "probe"),
    "compose": ("write_file", "render", "probe"),
    "review": ("measure_render", "review_checks", "judge", "probe"),
    "deliver": (),
}


def _size_for(aspect: str) -> str:
    return {"9:16": "1024x1536", "16:9": "1536x1024"}.get(aspect, "1024x1024")


def _loudnorm_inplace(video: Path) -> None:
    tmp = video.with_suffix(".loudnorm.mp4")
    r = subprocess.run(["ffmpeg", "-hide_banner", "-y", "-i", str(video),
                        "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1:LRA=11",
                        "-c:a", "aac", "-b:a", "192k", str(tmp)],
                       capture_output=True, text=True)
    if r.returncode != 0 or not tmp.is_file():
        raise GatewayError(f"loudnorm 归一失败: {r.stderr[-200:]}")
    tmp.replace(video)


# _cdn_url 需要实例方法（读写 IR），挂到类上
def _cdn_url(self, anchor_id: str) -> str:
    a = next((x for x in gates.read(str(self.project), "anchors")
              if x["id"] == anchor_id), None)
    if not a or not a.get("file"):
        raise GatewayError(f"锚点 {anchor_id} 无产物文件——禁无锚点生成")
    if a.get("cdn_url"):
        return a["cdn_url"]
    r = subprocess.run(["bash", str(REPO_ROOT / "tools" / "oss_upload.sh"),
                        str(self.project / a["file"])],
                       capture_output=True, text=True, cwd=REPO_ROOT)
    url = next((ln.strip() for ln in r.stdout.splitlines()
                if ln.strip().startswith("http")), None)
    if r.returncode != 0 or not url:
        raise GatewayError(f"oss-upload 失败: {(r.stderr or r.stdout)[-200:]}")
    gates.guarded_patch(self.project, [
        {"op": "set", "path": f"anchors[{anchor_id}].cdn_url", "value": url}])
    return url


def _public_url(self, path: Path) -> str:
    """任意项目内文件 → 公网 URL（oss 上传，avatar audio_url 等用）。
    与 _cdn_url 的区别：不回写 IR（音频等非锚点资产无 cdn_url 字段）。"""
    path = Path(path)
    if not path.is_file():
        raise GatewayError(f"上传目标不在盘: {path}")
    r = subprocess.run(["bash", str(REPO_ROOT / "tools" / "oss_upload.sh"), str(path)],
                       capture_output=True, text=True, cwd=REPO_ROOT)
    url = next((ln.strip() for ln in r.stdout.splitlines()
                if ln.strip().startswith("http")), None)
    if r.returncode != 0 or not url:
        raise GatewayError(f"oss-upload 失败: {(r.stderr or r.stdout)[-200:]}")
    return url


ToolFace._cdn_url = _cdn_url
ToolFace._public_url = _public_url
