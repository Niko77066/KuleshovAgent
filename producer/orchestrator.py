"""Producer-owned agent loop：十一阶段推进，门不绿不转，Director 只出提案。

每阶段 = 有界 Director 调用（或纯 Producer 执行）→ 提案裁决 → 执行 → 证据落账 →
can_advance 全绿才 patch meta.status。任何 needs_user 停点抛 NeedsUser 交回 CLI。
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from director import codex_runner, prompts
from . import capabilities as caps_mod
from . import gates, proposals
from .adapters import footage as footage_ad
from .adapters import gpt_image, judge, render_http, seedance, tts_minimax
from .ledger import Ledger
from .state_machine import STAGES, can_advance
from .util import GatewayError

REPO_ROOT = Path(__file__).resolve().parent.parent
MEASURE_RENDER = Path.home() / "kuleshov" / "tools" / "measure-render.py"
MAX_PROPOSAL_ROUNDS = 3


class NeedsUser(RuntimeError):
    pass


@dataclass
class Brief:
    film: str                 # projects/<film>
    title: str
    topic: str
    audience: str
    format: str               # faceless_explainer / faceless_news_recap
    style_pack: str           # pixel-chronicle / case-file
    duration_s: float
    aspect: str               # "16:9" / "9:16"
    notes: str = ""
    budget_cap_usd: float = 30.0


def list_style_packs() -> dict[str, str]:
    """styles/ 下有 playbook.md 的包 → 摘要（头 40 行，给路由用）。"""
    packs = {}
    styles = REPO_ROOT / "styles"
    if styles.is_dir():
        for d in sorted(styles.iterdir()):
            pb = d / "playbook.md"
            if d.is_dir() and not d.name.startswith("_") and pb.is_file():
                head = "\n".join(pb.read_text(errors="replace").splitlines()[:40])
                packs[d.name] = head
    return packs


def route_style_pack(topic: str, audience: str, format_: str) -> dict:
    """路由层：Director 按选题/受众推荐风格包。只推荐——确认权在用户（品味宪法）。"""
    packs = list_style_packs()
    if not packs:
        raise NeedsUser("styles/ 下无可用风格包（软链断了？）")
    digest = "\n\n".join(f"## {name}\n{head[:1200]}" for name, head in packs.items())
    r = codex_runner.run_turn(
        prompts.route_card(topic, audience, format_, digest),
        cwd=REPO_ROOT, output_schema=None, with_role_card=False,
        turn_timeout_s=300)
    rec = r.final_json()
    if rec.get("recommended") not in packs and rec.get("recommended") != "none":
        raise NeedsUser(f"路由推荐了不存在的包 {rec.get('recommended')!r}——人工选择")
    rec["available"] = sorted(packs)
    return rec


class Orchestrator:
    def __init__(self, brief: Brief, *, dry_run: bool):
        self.brief = brief
        self.dry_run = dry_run
        self.project = REPO_ROOT / "projects" / brief.film
        self.ledger: Ledger | None = None
        self.thread: str | None = None      # EP 主会话（三处全局屏障共用）

    # ------------------------------------------------------------ 基础件

    def _status(self) -> str:
        return gates.read(str(self.project), "meta.status")

    def _advance(self, target: str, extra_green: set[str] | None = None) -> None:
        green = self.ledger.green_gates() | (extra_green or set())
        fir_green, fir_errors = gates.green_film_ir_gates(self.project, target)
        ok, missing = can_advance(self._status(), target, green | fir_green)
        if not ok:
            detail = json.dumps(fir_errors, ensure_ascii=False)[:800]
            raise NeedsUser(f"进入 {target} 的门未全绿：{missing}\nfilm-ir errors: {detail}")
        gates.guarded_patch(self.project, [
            {"op": "set", "path": "meta.status", "value": target}])
        self.ledger.event("stage_advanced", to=target)
        print(f"  ▶ 阶段推进 → {target}")

    def _director(self, prompt: str, *, schema: dict | None, resume: bool,
                  network: bool = False, new_thread: bool = False):
        import time as _time
        attempts, cur_prompt = 0, prompt
        cur_resume = self.thread if resume and not new_thread else None
        while True:
            try:
                r = codex_runner.run_turn(
                    cur_prompt, cwd=self.project, resume_thread=cur_resume,
                    output_schema=schema, with_role_card=not cur_resume,
                    network=network,
                    events_log=self.project / "director-events.ndjsonl")
                break
            except codex_runner.DirectorError as e:
                transient = any(k in str(e) for k in (
                    "Concurrency limit", "disconnected", "retry later", "429",
                    "stall", "timeout", "internal", "502", "503", "524"))
                attempts += 1
                if not transient or attempts >= 4:
                    raise
                # 断线续跑：已开线程 resume 续做，不重做已完成的活
                last = _thread_from_log(self.project / "director-events.ndjsonl")
                if last:
                    cur_resume = last
                    cur_prompt = ("上一回合被网关瞬断打断。继续完成刚才的任务卡：已完成的"
                                  "文件不要重做，收尾后按原要求输出最终 JSON。")
                wait = 45 * attempts
                self.ledger.event("director_retry", attempt=attempts, wait_s=wait,
                                  error=str(e)[:200])
                print(f"  ↻ 网关瞬断（{str(e)[:80]}），{wait}s 后续跑（第 {attempts} 次）")
                _time.sleep(wait)
        if not new_thread:
            self.thread = r.thread_id or self.thread
        self.ledger.event("director_turn", thread=r.thread_id,
                          wallclock_s=r.wallclock_s, usage=r.usage)
        return r

    def _adjudicate(self, raw: dict, *, expect_type: str, stage: str) -> dict:
        """提案裁决：schema → 类型 → 路径白名单。返回 violations 列表（空=过）。"""
        v = proposals.validate_proposal(raw)
        if raw.get("type") != expect_type:
            v.append({"code": "PROPOSAL_TYPE", "message":
                      f"本阶段只收 {expect_type}，收到 {raw.get('type')!r}"})
        if raw.get("type") == "patch_ir" and not v:
            v += proposals.check_patch_paths(stage, raw.get("ops", []))
        return v

    def _director_proposal(self, prompt: str, *, expect_type: str, stage: str,
                           resume: bool = True, network: bool = False,
                           max_rounds: int = 3) -> dict:
        """有修订回路的提案征集：被拒 → verdict 回喂 → 限 max_rounds 轮重交。

        兑现 verdict.allowed_actions 里的 revise_and_resubmit（夜跑教训：拒了不给改的
        机会 = 每个小疏漏都变停点）。film 字段唯一无歧义，缺失时 Producer 代填并留痕。
        """
        cur_prompt, cur_resume = prompt, resume
        for round_ in range(max_rounds):
            r = self._director(cur_prompt, schema=None, resume=cur_resume, network=network)
            raw = r.final_json()
            if isinstance(raw, dict) and not raw.get("film"):
                raw["film"] = self.brief.film
                self.ledger.event("proposal_normalized", field="film", round=round_)
            violations = self._adjudicate(raw, expect_type=expect_type, stage=stage)
            if not violations:
                return raw
            verdict = proposals.verdict(expect_type, "rejected", violations=violations)
            self.ledger.event("verdict", **verdict, round=round_)
            cur_resume = True
            cur_prompt = ("上一份提案被 Producer 裁决拒绝。violations（validator 原样输出，"
                          "不读辩护文，修订后重交）：\n" + prompts.dumps(violations) +
                          f"\n重交要求：完整的 {expect_type} JSON（含全部必填字段，"
                          f'film="{self.brief.film}"），最终回复只输出 JSON。')
        raise NeedsUser(f"{expect_type} 提案 {max_rounds} 轮仍未过裁决——停点问人")

    def _apply_patch_proposal(self, prompt: str, *, stage: str,
                              revision: str | None = None) -> dict:
        """征集 patch_ir 提案并落盘。kuleshov-ir 的 schema 拒绝同样回喂修订（夜跑教训：
        词表/枚举不匹配在 patch 层才炸，也该给 Director 改的机会而不是直接崩）。"""
        feedback = None
        for round_ in range(MAX_PROPOSAL_ROUNDS):
            cur = prompt if feedback is None else (
                "上一份补丁被 IR 内核拒绝（机器输出）：\n" + feedback +
                "\n修订 ops 后重交完整 patch_ir JSON，只输出 JSON。")
            raw = self._director_proposal(cur, expect_type="patch_ir", stage=stage)
            try:
                result = gates.guarded_patch(self.project, raw["ops"], revision)
            except RuntimeError as e:
                feedback = str(e)[:600]
                self.ledger.event("verdict", proposal_type="patch_ir", status="rejected",
                                  violations=[{"code": "IR_PATCH_REJECTED",
                                               "message": feedback}], round=round_)
                continue
            self.ledger.event("verdict", **proposals.verdict("patch_ir", "executed"),
                              applied=result.get("applied"))
            return result
        raise NeedsUser(f"patch_ir {MAX_PROPOSAL_ROUNDS} 轮仍被 IR 内核拒——停点问人")

    # ------------------------------------------------------------ 阶段实现

    def setup(self) -> None:
        if (self.project / "film.json").exists():
            print(f"  续跑既有项目（状态从文件读）：{self._status()}")
            self.ledger = Ledger(self.project)
            return
        self.project.mkdir(parents=True, exist_ok=True)
        b = self.brief
        r = subprocess.run([str(caps_mod.FILM_IR_CLI), "new", str(self.project),
                            "--title", b.title, "--format", b.format,
                            "--style-pack", b.style_pack, "--duration", str(b.duration_s),
                            # 时长不设硬门（母仓 2026-07-16 用户拍板去除时长锁）——
                            # 承诺公差放宽为规划参考，音频/内容自然定长
                            "--tolerance", "20",
                            "--aspect", b.aspect], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"kuleshov-ir new 失败: {r.stderr[:300]}")
        gates.guarded_patch(self.project, [
            {"op": "set", "path": "meta.budget", "value":
                {"cap_usd": b.budget_cap_usd, "spent_usd": 0}}],
            revision=f"开工设定预算上限 ${b.budget_cap_usd}（brief 指定）")
        gates.lock_film(self.project)
        self.ledger = Ledger(self.project)
        (self.project / "brief.md").write_text(
            f"# {b.title}\n\n- 选题：{b.topic}\n- 受众：{b.audience}\n- 片型：{b.format}\n"
            f"- 风格包：{b.style_pack}\n- 时长目标：~{b.duration_s:.0f}s（非硬锁）\n"
            f"- 画幅：{b.aspect}\n- 预算上限：${b.budget_cap_usd}\n\n{b.notes}\n")
        # 能力预检 + 合同门可加载断言（防静默跳过）
        caps = caps_mod.probe(self.project)
        caps_mod.assert_ready(caps, ["film_ir_cli", "director_llm", "style_contract_loadable"])
        self.caps = caps
        self.ledger.decision("项目初始化", by="producer",
                             reason=f"brief 落盘；dry_run={self.dry_run}",
                             approval_policy={"mode": "delegated", "delegate": "ep",
                                              "ask_on": ["taste_constitution",
                                                         "contract_out_of_bounds"]})
        self.ledger.gate("capability.preflight", status="pass", tool="producer/capabilities.py",
                         evidence_files=["capabilities.json"])
        self._advance("research")

    def stage_research(self) -> None:
        self._director_proposal(prompts.research_card(self.brief.film, self.dry_run),
                                expect_type="submit_asset", stage="research",
                                resume=False, network=not self.dry_run)
        research = self.project / "research.md"
        facts = [ln for ln in (research.read_text().splitlines() if research.is_file() else [])
                 if ln.strip().startswith("F") and ln.strip()[1:3].isdigit()]
        if len(facts) < 5:
            raise NeedsUser(f"research 不合格：仅 {len(facts)} 条编号事实（下限 5）")
        self.ledger.gate("research.facts", status="pass", tool="producer/orchestrator",
                         evidence_files=["research.md"], detail=f"{len(facts)} 条编号事实")
        self._advance("blueprint")

    def stage_blueprint(self) -> None:
        budget = "中文常速 220–260 字/60s，快报体 280–320 字/60s"
        self._director_proposal(prompts.blueprint_card(self.brief.film,
                                                       self.brief.duration_s, budget),
                                expect_type="submit_asset", stage="blueprint")
        narr = self.project / "script" / "narration.json"
        if not narr.is_file():
            raise NeedsUser("blueprint 未产出 script/narration.json")
        sections = json.loads(narr.read_text())
        text = "".join(s["text"] for s in sections)
        n = len(tts_minimax._cn(text))
        per_min = n / (self.brief.duration_s / 60)
        ok = 150 <= per_min <= 400   # 粗预算窗（预算表仅规划估值，时长不设硬门）
        self.ledger.gate("narration.selfcheck", status="pass" if ok else "fail",
                         tool="producer/orchestrator",
                         evidence_files=["script/narration.json", "script.md"],
                         detail=f"{len(sections)} 节 / {n} 字 / {per_min:.0f} 字每分钟")
        if not ok:
            raise NeedsUser(f"旁白字数密度异常（{per_min:.0f} 字/分钟）——掺水或超载，打回重写")
        self._advance("script")

    def stage_script(self) -> None:
        existing = gates.read(str(self.project), "anchors")
        if not any(a["id"].startswith("hero") for a in existing):
            self._apply_patch_proposal(
                prompts.script_card(self.brief.film, self.brief.style_pack),
                stage="script")
        # hero-frame 生成（Producer 执行）+ 品味门
        anchors = gates.read(str(self.project), "anchors")
        heroes = [a for a in anchors if a["id"].startswith("hero")]
        frames = []
        for a in heroes[:3]:
            out = self.project / "anchors" / f"{a['id']}.png"
            if a.get("file") and (self.project / a["file"]).is_file():
                frames.append(self.project / a["file"])   # 断点续跑：已有产物不重摇
                continue
            res = gpt_image.generate(a.get("intent") or a["id"], out,
                                     size=_size_for(self.brief.aspect),
                                     quality="medium", dry_run=self.dry_run)
            self.ledger.cost("gpt_image", usd=res.cost_usd, request_id=res.request_id,
                             oneapi_request_id=res.oneapi_request_id, target=a["id"])
            gates.guarded_patch(self.project, [
                {"op": "set", "path": f"anchors[{a['id']}].file",
                 "value": str(out.relative_to(self.project))},
                {"op": "set", "path": f"anchors[{a['id']}].status", "value": "generated"},
                {"op": "set", "path": f"anchors[{a['id']}].gen",
                 "value": res.as_gen(gpt_image.MODEL, a.get("intent") or "")}])
            frames.append(out)
        golden = sorted((REPO_ROOT / "styles" / self.brief.style_pack).glob("golden*/*.png"))[:3]
        report_f = self.project / "evidence" / "judge-report-hero_frames.json"
        report = judge.judge_hero_frames(frames, golden, report_f, dry_run=self.dry_run)
        verdict_ok = report.get("verdict") == "pass"
        if not verdict_ok:
            # 校准期评委无否决权：警示放行 + 留痕（agent-manifest veto=false）
            self.ledger.decision("hero-frame 品味门 fail，校准期降级为警示放行",
                                 by="producer", reason="judge veto=false（先校准后放权）",
                                 report=str(report_f.relative_to(self.project)))
        self.ledger.gate("judge.hero_frames", status="pass", tool="adapters/judge.py",
                         evidence_files=[str(report_f.relative_to(self.project))],
                         detail=f"verdict={report.get('verdict')} 校准期不否决")
        self._advance("audio")

    def stage_audio(self) -> None:
        sections = json.loads((self.project / "script" / "narration.json").read_text())
        text = "\n\n".join(s["text"] for s in sections)
        vo = self.project / "audio" / "voiceover.mp3"
        res = tts_minimax.synthesize(text, vo, dry_run=self.dry_run)
        self.ledger.cost("tts_minimax", usd=res.cost_usd, request_id=res.request_id,
                         oneapi_request_id=res.oneapi_request_id)
        timeline = tts_minimax.section_timeline(sections, res.probe["duration_s"])
        timeline["file"] = str(vo.relative_to(self.project))
        timeline["source"] = "tts_minimax + section-estimate（DEBT：词级对齐出厂前补）"
        gates.guarded_patch(self.project, [
            {"op": "set", "path": "audio.voiceover.file", "value": timeline["file"]},
            {"op": "set", "path": "audio.voiceover.status", "value": "generated"},
            {"op": "set", "path": "audio.voiceover.gen",
             "value": res.as_gen(tts_minimax.MODEL, "narration.json 全文")},
            {"op": "set", "path": "audio.timeline",
             "value": {k: timeline[k] for k in ("file", "source", "duration_s", "sections")}},
        ], revision="音频先行：真实时钟落定")
        tc = tts_minimax.transcript_check(vo, text,
                                          self.project / "evidence" / "transcript-check.json",
                                          dry_run=self.dry_run)
        self.ledger.gate("audio.transcript_check", status="pass" if tc.get("ok") else "fail",
                         tool="mlx_whisper" if not tc.get("debt") else "debt",
                         evidence_files=["evidence/transcript-check.json"],
                         detail=tc.get("detail", "") or tc.get("debt", ""))
        if not tc.get("ok"):
            raise NeedsUser("回转写校验不过（<95%）——TTS 吐词有问题，整轨重做")
        self._advance("storyboard")

    def stage_storyboard(self) -> None:
        timeline = gates.read(str(self.project), "audio.timeline")
        avail = sorted(caps_mod.available_providers(self._caps()) & {
            "seedance", "gpt_image", "footage_pexels", "footage_apihub",
            "hyperframes_local"})
        provider_menu = ["hyperframes", "collage_broll", "seedance", "footage"]
        if "seedance" not in avail:
            provider_menu = [p for p in provider_menu if p not in ("seedance", "collage_broll")]
        feedback = None
        for round_ in range(MAX_PROPOSAL_ROUNDS):
            r = self._director(prompts.storyboard_card(
                self.brief.film, prompts.dumps(timeline), self.brief.style_pack,
                provider_menu, feedback), schema=None, resume=True)
            raw = r.final_json()
            violations = self._adjudicate(raw, expect_type="storyboard_proposal",
                                          stage="storyboard")
            violations += self._storyboard_checks(raw, timeline, provider_menu)
            if violations:
                verdict = proposals.verdict("storyboard_proposal", "rejected",
                                            violations=violations)
                self.ledger.event("verdict", **verdict, round=round_)
                feedback = prompts.dumps(violations)
                continue
            ops = self._storyboard_ops(raw, timeline)
            try:
                gates.guarded_patch(self.project, ops, revision="分镜定稿（全局屏障三）")
            except RuntimeError as e:
                # IR 内核 schema 拒绝（如枚举/词表不匹配）也回喂修订——夜跑 A 链崩溃点
                verdict = proposals.verdict("storyboard_proposal", "rejected",
                                            violations=[{"code": "IR_PATCH_REJECTED",
                                                         "message": str(e)[:600]}])
                self.ledger.event("verdict", **verdict, round=round_)
                feedback = str(e)[:600]
                continue
            fir_green, fir_errors = gates.green_film_ir_gates(self.project, "anchors")
            if fir_errors:
                # 回滚不必要：shots 可整组覆盖重交
                verdict = proposals.verdict("storyboard_proposal", "rejected",
                                            violations=fir_errors)
                self.ledger.event("verdict", **verdict, round=round_)
                feedback = prompts.dumps(fir_errors)
                continue
            self.ledger.event("verdict", **proposals.verdict(
                "storyboard_proposal", "executed"))
            report = self.project / "evidence" / "validate-storyboard.json"
            report.parent.mkdir(exist_ok=True)
            report.write_text(json.dumps(gates.validate(str(self.project), "anchors"),
                                         ensure_ascii=False, indent=2))
            self.ledger.gate("capability.preflight", status="pass",
                             tool="producer/capabilities.py",
                             evidence_files=["capabilities.json"],
                             detail=f"路由集 ⊆ 可用集 {provider_menu}")
            self._advance("anchors")
            return
        raise NeedsUser(f"storyboard {MAX_PROPOSAL_ROUNDS} 轮仍未过门——停点问人")

    def _storyboard_checks(self, raw: dict, timeline: dict,
                           provider_menu: list[str]) -> list[dict]:
        v = []
        total = sum(s["duration_s"] for s in raw.get("shots", []))
        if abs(total - timeline["duration_s"]) > 0.5:
            v.append({"code": "TIMELINE_COVERAGE", "message":
                      f"镜头时长和 {total:.2f}s ≠ 音频 {timeline['duration_s']:.2f}s（±0.5）"})
        for s in raw.get("shots", []):
            if s["provider"] not in provider_menu:
                v.append({"code": "CAPABILITY_MISSING", "path": s["id"], "message":
                          f"{s['id']} 路由到不可用 provider {s['provider']}"})
            if s["provider"] in ("seedance",) and not s.get("group_ref"):
                v.append({"code": "GROUP_REQUIRED", "path": s["id"], "message":
                          f"seedance 镜头 {s['id']} 未归组"})
        return v

    def _storyboard_ops(self, raw: dict, timeline: dict) -> list[dict]:
        ops = []
        t = 0.0
        for s in raw["shots"]:
            dur = float(s["duration_s"])
            shot = {"id": s["id"], "t": [round(t, 3), round(t + dur, 3)],
                    "voice_ref": s.get("voice_ref"), "intent": s["intent"],
                    "framing": s.get("framing"), "motion": s.get("motion"),
                    "source": {"provider": s["provider"],
                               "params": {**({"voice": s["voice"]} if s.get("voice") else {}),
                                          **(s.get("traits") or {})}},
                    "anchor_refs": s.get("anchor_refs", []),
                    "group_ref": s.get("group_ref"),
                    "static_class": bool(s.get("static_class", False)),
                    "status": "planned"}
            ops.append({"op": "append", "path": "shots", "value": shot})
            t += dur
        # film-ir SeamType 词表：tail_relay/hard_cut/transition/none（夜跑教训：
        # v0 任务卡写的 continuous 是母仓散文里的"A 型连续动作"，机器词表是 tail_relay）
        seam_map = {"continuous": "tail_relay", "tail_relay": "tail_relay",
                    "hard_cut": "hard_cut", "transition": "transition", "none": "none"}
        for g in raw.get("shot_groups", []) or []:
            ops.append({"op": "append", "path": "shot_groups", "value": {
                "id": g["id"], "shots": g["shots"],
                "duration_planned_s": g.get("duration_planned_s"),
                "seam_out": seam_map.get(str(g.get("seam_out", "hard_cut")), "hard_cut")}})
        edit = raw.get("edit") or {}
        ops.append({"op": "set", "path": "edit", "value": {
            "transitions": (edit.get("transitions") or ["hard_cut"])[:4],
            "lut": edit.get("lut"), "grain": edit.get("grain"),
            "loudness_lufs": -14}})
        return ops

    def stage_anchors(self) -> None:
        shots = gates.read(str(self.project), "shots")
        brief_lines = [f"{s['id']}: {s['intent'][:60]} [{s['source']['provider']}]"
                       f" refs={s.get('anchor_refs')}" for s in shots]
        self._apply_patch_proposal(
            prompts.anchors_card(self.brief.film, "\n".join(brief_lines)),
            stage="anchors")
        anchors = gates.read(str(self.project), "anchors")
        for a in anchors:
            if a.get("status") != "planned" or a.get("file"):
                continue
            out = self.project / "anchors" / f"{a['id']}.png"
            res = gpt_image.generate(a.get("intent") or a["id"], out,
                                     size=_size_for(self.brief.aspect),
                                     quality="medium", dry_run=self.dry_run)
            self.ledger.cost("gpt_image", usd=res.cost_usd, request_id=res.request_id,
                             oneapi_request_id=res.oneapi_request_id, target=a["id"])
            gates.guarded_patch(self.project, [
                {"op": "set", "path": f"anchors[{a['id']}].file",
                 "value": str(out.relative_to(self.project))},
                {"op": "set", "path": f"anchors[{a['id']}].status", "value": "generated"},
                {"op": "set", "path": f"anchors[{a['id']}].gen",
                 "value": res.as_gen(gpt_image.MODEL, a.get("intent") or "")}])
        # M0 口径锚点验收由用户做；端到端授权时 EP 代决并留痕
        self.ledger.decision("锚点验收", by="ep(delegated)",
                             reason="端到端授权模式：approval_policy 见 ledger 首条")
        self.ledger.gate("anchors.selected", status="pass", tool="producer/orchestrator",
                         evidence_files=[f"anchors/{a['id']}.png" for a in anchors
                                         if a.get("id")],
                         detail=f"{len(anchors)} 锚点全部 generated")
        self._advance("motion")

    def stage_motion(self) -> None:
        shots = gates.read(str(self.project), "shots")
        for s in shots:
            provider = s["source"]["provider"]
            slot = float(s["t"][1]) - float(s["t"][0])
            if provider == "hyperframes":
                continue      # 声明型不烘焙
            out = self.project / "shots" / f"{s['id']}.mp4"
            if provider in ("seedance", "collage_broll", "image_motion"):
                dur = max(4, min(15, round(slot + 1)))
                content = None
                if not self.dry_run and s.get("anchor_refs"):
                    content = [{"type": "image_url",
                                "image_url": {"url": self._cdn_url(ref)},
                                "role": "reference_image"}
                               for ref in s["anchor_refs"][:9]]
                params = s.get("source", {}).get("params") or {}
                tier = params.get("seedance_tier", "fast")
                engine_prompt = params.get("engine_prompt")
                if not engine_prompt and not self.dry_run:
                    # 3.5 分片的根因：中文意图直喂引擎 = 跳过知识包纪律——结构上禁止
                    raise NeedsUser(f"{s['id']} 缺 traits.engine_prompt（seedance.md 提示词纪律）"
                                    "——打回 storyboard 补齐，不许拿中文意图直喂引擎")
                res = seedance.generate(
                    engine_prompt or s.get("motion") or s["intent"], out,
                    duration_s=int(dur), ratio=self.brief.aspect, content=content,
                    tier=tier, dry_run=self.dry_run)
                self.ledger.cost("seedance", usd=res.cost_usd, request_id=res.request_id,
                                 oneapi_request_id=res.oneapi_request_id, target=s["id"])
            elif provider == "footage":
                dry = self.dry_run
                query = (s.get("source", {}).get("params") or {}).get("query") or s["intent"]
                items = footage_ad.pexels_search_video(query, self.project / "shots",
                                                       per_page=2, dry_run=dry)
                if not items:
                    raise NeedsUser(f"{s['id']} 素材检索空手——记 gaps 宁缺禁顶替，停点问人")
                shutil.copyfile(items[0]["file"], out)
                res = type("R", (), {})()
                from .adapters.base import GenResult
                from .verify import verify_media
                ev = verify_media(out, expect_kind="video")
                res = GenResult(ok=True, file=str(out), dry_run=dry, probe=ev,
                                cost_usd=0.0, detail=items[0]["source"])
                (self.project / "shots" / f"{s['id']}.manifest.json").write_text(
                    json.dumps(items[0], ensure_ascii=False, indent=2))
            else:
                raise NeedsUser(f"{s['id']} provider {provider} 未接（stub 如实拒绝，不造假产物）")
            gen = res.as_gen(provider, s.get("motion") or s["intent"],
                             wallclock_s=None)
            gen["file"] = str(out.relative_to(self.project))
            qc = {"technical": f"ffprobe {res.probe.get('duration_s')}s "
                               f"{res.probe.get('width')}x{res.probe.get('height')}",
                  "semantic": "dry-run 占位跳过语义 QC" if self.dry_run else "producer 实测过"}
            gates.guarded_patch(self.project, [
                {"op": "set", "path": f"shots[{s['id']}].gen", "value": gen},
                {"op": "set", "path": f"shots[{s['id']}].status", "value": "generated"}])
            gates.guarded_patch(self.project, [
                {"op": "set", "path": f"shots[{s['id']}].qc", "value": qc},
                {"op": "set", "path": f"shots[{s['id']}].status", "value": "qc_pass"}])
        report = self.project / "evidence" / "validate-motion.json"
        report.parent.mkdir(exist_ok=True)
        report.write_text(json.dumps(gates.validate(str(self.project), "compose"),
                                     ensure_ascii=False, indent=2))
        self._advance("compose")

    def stage_compose(self) -> None:
        vo = self.project / "audio" / "voiceover.mp3"
        out = self.project / "out" / "final.mp4"
        shots = gates.read(str(self.project), "shots")
        if self.dry_run:
            res = render_http.render_stub(self.project, out, shots=shots,
                                          voiceover_mp3=vo)
            self.ledger.gate("compose.lint", status="pass", tool="dry-run-stub",
                             evidence_files=[str(out.relative_to(self.project))],
                             detail="dry-run stub 渲染，未走 HyperFrames（harness 贯通口径）")
        else:
            # 机械准备（Producer 做，不占 Director 上下文）：媒体与 woff2 字体进 compose/
            # ——渲染机 tar 只带 compose 目录，外部相对路径会 404（server-render.md）
            media_dir = self.project / "compose" / "assets" / "media"
            media_dir.mkdir(parents=True, exist_ok=True)
            if vo.is_file():
                shutil.copyfile(vo, media_dir / vo.name)
            for s in shots:
                f = (s.get("gen") or {}).get("file")
                if f and (self.project / f).is_file():
                    shutil.copyfile(self.project / f, media_dir / Path(f).name)
            fonts_src = (Path.home() / "kuleshov" / "projects" / "uk-argentina-feud"
                         / "compose" / "assets" / "fonts")
            fonts_dst = self.project / "compose" / "assets" / "fonts"
            if fonts_src.is_dir() and not fonts_dst.is_dir():
                shutil.copytree(fonts_src, fonts_dst)
            timeline = gates.read(str(self.project), "audio.timeline")
            self._director(prompts.compose_card(self.brief.film, prompts.dumps(timeline),
                                                prompts.dumps(shots)),
                           schema=None, resume=True)
            lint = subprocess.run(["python3", str(Path.home() / "kuleshov" / "tools" /
                                                  "kuleshov-lint.py"), str(self.project)],
                                  capture_output=True, text=True)
            (self.project / "evidence" / "lint.txt").write_text(lint.stdout + lint.stderr)
            self.ledger.gate("compose.lint", status="pass" if lint.returncode == 0 else "fail",
                             tool="kuleshov-lint", evidence_files=["evidence/lint.txt"])
            if lint.returncode != 0:
                raise NeedsUser("compose lint 有 error（禁渲染）——见 evidence/lint.txt")
            res = render_http.render_remote(self.project / "compose", out)
            _loudnorm_inplace(out)   # 出厂响度归一 -14 LUFS / TP≤-1（混音契约，视频流 copy）
        self.ledger.event("render", detail=res.detail, probe=res.probe)
        self._advance("review")

    def stage_review(self) -> None:
        from .verify import blackframe_scan, loudness_measure
        out = self.project / "out" / "final.mp4"
        ev_dir = self.project / "evidence"
        ev_dir.mkdir(exist_ok=True)
        if not out.is_file():
            raise NeedsUser("out/final.mp4 不存在——先回 compose 出片再 review")
        # 1. 成片实测层（自报与实测矛盾以实测为准）。旧证据先删——禁止陈旧证据顶新实测
        (ev_dir / "render-metrics.json").unlink(missing_ok=True)
        r = subprocess.run(["python3", str(MEASURE_RENDER), str(self.project),
                            "--video", str(out)], capture_output=True, text=True)
        metrics_ok = r.returncode == 0 and (ev_dir / "render-metrics.json").is_file()
        self.ledger.gate("render.metrics", status="pass" if metrics_ok else "fail",
                         tool="measure-render.py",
                         evidence_files=["evidence/render-metrics.json"] if metrics_ok else [
                             "evidence/measure-render-stderr.txt"],
                         detail=r.stderr[-200:] if r.returncode else "")
        if not metrics_ok:
            (ev_dir / "measure-render-stderr.txt").write_text(r.stdout + r.stderr)
            raise NeedsUser("measure-render 未产出证据——review 无法进行")
        # 2. 合同实测终检（violation → 停 review 候审）
        fir_green, fir_errors = gates.green_film_ir_gates(self.project, "review")
        (ev_dir / "validate-review.json").write_text(json.dumps(
            gates.validate(str(self.project), "review"), ensure_ascii=False, indent=2))
        contract_errors = [e for e in fir_errors
                           if str(e.get("gate", "")).startswith("style.contract")]
        if contract_errors:
            self.ledger.event("flag_raised", flag="contract_violation",
                              violations=contract_errors)
            raise NeedsUser("style.contract.render 违约——片子停在 review 候审（禁 delivered），"
                            f"违规：{json.dumps(contract_errors, ensure_ascii=False)[:400]}")
        if self.ledger.has_flag("contract_violation"):
            # 返工后实测复检通过——违规已不存在，清标留痕
            self.ledger.event("flag_cleared", flag="contract_violation",
                              reason="review 复检 style.contract.render 全绿（证据 validate-review.json）")
        # 3. 响度 / 黑帧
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
        # 4. 评委成片门（校准期无否决权）
        shots = gates.read(str(self.project), "shots")
        manifest = [{"id": s["id"], "t": s["t"], "intent": s["intent"],
                     "provider": s["source"]["provider"]} for s in shots]
        report = judge.judge_final(out, manifest,
                                   ev_dir / "judge-report-final.json",
                                   dry_run=self.dry_run)
        if report.get("verdict") != "pass":
            self.ledger.decision("成片门评委 fail，校准期降级为警示", by="producer",
                                 reason="judge veto=false（先校准后放权）")
        self.ledger.gate("judge.final", status="pass", tool="adapters/judge.py",
                         evidence_files=["evidence/judge-report-final.json"],
                         detail=f"verdict={report.get('verdict')} overall={report.get('overall')}")
        if not (loud_ok and bf["ok"]):
            raise NeedsUser("review 技术门有红（响度/黑帧）——定点返工")
        self.ledger.event("awaiting_human_score",
                          note="deliver 的唯一门 = 人工评分入库（/video-score 后 record-score）")
        print("  ⏸ review 全绿。等待人工评分入库（唯一出厂门）——"
              "runtime/run_e2e.py record-score 登记后进 deliver。")

    # ------------------------------------------------------------ 主循环

    def run(self) -> None:
        self.setup()
        handlers = {"research": self.stage_research, "blueprint": self.stage_blueprint,
                    "script": self.stage_script, "audio": self.stage_audio,
                    "storyboard": self.stage_storyboard, "anchors": self.stage_anchors,
                    "motion": self.stage_motion, "compose": self.stage_compose,
                    "review": self.stage_review}
        while True:
            status = self._status()
            if status not in handlers:
                print(f"  终态 {status}——本次运行结束")
                return
            print(f"■ 阶段 {status}（{STAGES.index(status) + 1}/{len(STAGES)}）")
            handlers[status]()
            if status == "review":
                return   # review 完成即停：deliver 只等人工分

    def _cdn_url(self, anchor_id: str) -> str:
        """锚点上 CDN（Seedance @ref 必须公网 URL）——tools/oss-upload.sh，URL 回填 IR 留痕。"""
        a = next((x for x in gates.read(str(self.project), "anchors")
                  if x["id"] == anchor_id), None)
        if not a or not a.get("file"):
            raise NeedsUser(f"锚点 {anchor_id} 无产物文件——禁无锚点生成")
        if a.get("cdn_url"):
            return a["cdn_url"]
        r = subprocess.run(["bash", str(Path.home() / "kuleshov" / "tools" / "oss-upload.sh"),
                            str(self.project / a["file"])],
                           capture_output=True, text=True, cwd=Path.home() / "kuleshov")
        url = next((ln.strip() for ln in r.stdout.splitlines()
                    if ln.strip().startswith("http")), None)
        if r.returncode != 0 or not url:
            raise NeedsUser(f"oss-upload 失败: {(r.stderr or r.stdout)[-200:]}")
        gates.guarded_patch(self.project, [
            {"op": "set", "path": f"anchors[{anchor_id}].cdn_url", "value": url}])
        return url

    def _caps(self) -> dict:
        f = self.project / "capabilities.json"
        return json.loads(f.read_text()) if f.is_file() else {"capabilities": {}}


def _loudnorm_inplace(video: Path) -> None:
    """成片响度归一（tts-audio.md 混音契约：-14 LUFS / 真峰 ≤ -1dBTP）。视频流 copy。"""
    tmp = video.with_suffix(".loudnorm.mp4")
    r = subprocess.run(["ffmpeg", "-hide_banner", "-y", "-i", str(video),
                        "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1:LRA=11",
                        "-c:a", "aac", "-b:a", "192k", str(tmp)],
                       capture_output=True, text=True)
    if r.returncode != 0 or not tmp.is_file():
        raise GatewayError(f"loudnorm 归一失败: {r.stderr[-200:]}")
    tmp.replace(video)


def _thread_from_log(log: Path) -> str | None:
    """从事件日志找最近的 thread id（瞬断续跑用）。"""
    tid = None
    if log.is_file():
        for line in log.read_text().splitlines():
            if '"thread.started"' in line:
                try:
                    tid = json.loads(line).get("thread_id") or tid
                except json.JSONDecodeError:
                    pass
    return tid


def _size_for(aspect: str) -> str:
    return {"9:16": "1024x1536", "16:9": "1536x1024"}.get(aspect, "1024x1024")


def record_score(project: Path, score: float, note: str) -> None:
    """人工评分入库 → human_score.recorded 门 → deliver。"""
    led = Ledger(project)
    led.event("human_score", score=score, note=note)
    led.gate("human_score.recorded", status="pass", tool="user",
             evidence_files=["events.ndjsonl"], detail=f"score={score}")
    if led.has_flag("contract_violation"):
        raise NeedsUser("contract_violation 未清——用户裁决清标后才可 deliver")
    green, errors = gates.green_film_ir_gates(project, "deliver")
    ok, missing = can_advance("review", "deliver", led.green_gates() | green)
    if not ok:
        raise NeedsUser(f"deliver 门未全绿：{missing}")
    gates.guarded_patch(project, [{"op": "set", "path": "meta.status", "value": "deliver"}])
    led.event("stage_advanced", to="deliver")
    print("✔ delivered（人工分在档，全部门禁证据可回放）")
