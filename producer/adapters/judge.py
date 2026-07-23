"""Judge adapter（隔离评委）：gpt-5.6-sol 密集抽帧主评，gemini-3.5-flash 原生视频兜底。

链路口径（2026-07-23 拍板）：
- 腿 1 gpt-5.6-sol + **密集抽帧**（本地 ffmpeg 均匀抽帧 ≤2fps、上限 120 帧，
  连同时间标尺一起给评委）：视觉推理强于 flash 且帧密度我们自己控——运动工艺
  （缓动/stagger/静帧堆时长）从帧间差可判。网关 image_url 多模态 2026-07-23 实测 200；
  **input_audio 部件被网关静默丢弃**（200 但模型收不到音频，2026-07-23 实测）——
  音频语义靠 manifest.audio_facts（旁白时间轴文本事实，toolface 注入）判文案×画面
  对位；混音/音色按 RUBRIC 感知诚实条款标「证据不足」；响度等机械面归 review_checks
  实测硬门。
- 腿 2 gemini-3.5-flash + 原生视频：OpenAI 兼容层 video_url 部件被网关静默丢弃——
  必须走 image_url + data:video/mp4;base64（15MB 实测透传）；>30MB 转低码率 proxy。
  模型内部稀疏抽帧，对运动工艺半盲（2026-07-23 三连测：烂动画全 pass 且 rubric
  越细幻觉越多）——仅作兜底腿。
- kimi-k3 腿已撤出：网关 kimi 多模态通道未接（图片/视频一律 524，纯文本 200）。
- 证据隔离：只给镜头事实（manifest 无创作理由）；无镜头 ID/时间码引用判 invalid 整报重评；
- 先校准后放权：ρ≥0.7 前 fail 降级为警示+记 ledger，只并行记录不拿否决权（veto=false）。
"""

from __future__ import annotations

import base64
import json
import re
import subprocess
from pathlib import Path

from ..util import curl_json, env, gateway_root, GatewayError

# 评委链（models.yaml judge.chain 的落地）：顺序即优先级，前腿失败自动落下一腿。
# input: frames = 本地密集抽帧（评委 subagent 口径）；video = 整条 base64 原生视频。
JUDGE_CHAIN = [
    {"model": "gpt-5.6-sol", "keys": ("NEW_API_KEY",),
     "input": "frames", "timeout": 600},
    {"model": "gemini-3.5-flash", "keys": ("GEMINI_API_KEY", "MINIMAX_MUSIC_API_KEY",
                                           "NEW_API_KEY"),
     "input": "video", "timeout": 600},
]
MODEL = JUDGE_CHAIN[0]["model"]     # 名义主评模型（实际以报告 model 字段为准）
MAX_VIDEO_MB = 28
FRAME_FPS = 2.0                     # 密集抽帧密度上限
MAX_FRAMES = 120                    # 单次评审帧数上限（超长片自动降 fps）
FRAME_WIDTH = 360                   # 抽帧宽度（9:16 下 360×640，工艺可辨且载荷可控）

RUBRIC = """你是独立评委，只依据给到的证据评审，禁止臆测创作过程。
九维评分（各 1–5 分，可 0.5 步进）：D1 叙事结构 D2 信息密度与出处感 D3 节奏呼吸
D4 版式与视觉克制 D5 音画同步与混音 D6 质感缝合（AI 塑料感/LUT/颗粒）
D7 运动意图 D8 创意 D9 网感。
评分锚：3 = 合格可发布下限；4 = 明显高于平均；5 = 该维度挑不出可改进点。
先找缺陷再给分——note 里说不出具体缺陷或改进点的维度，禁止给到 4.5 以上。
【运动工艺专项】D3/D7 按工艺细节评：缓动有无设计（单一线性/统一 cubic = 没设计）、
元素入场有无层次（stagger）、有无次级运动与收尾定帧、动静对比是否有意图。
仅"元素在动"不构成 4 分；线性平移缩放淡入的堆砌 = D7 ≤ 3 并计入反模式。
【版式专项】克制 ≠ 稀疏：单屏元素孤立漂浮、留白无信息承载、构图重心失衡 = 扣分；
D4 给 5 的标准是每一屏都经得起单帧海报级审视。
反模式逐条核（命中即在 antipatterns 列出并扣分）：幻灯片化/冻结帧补时长、转场遮丑、
模板味（换选题还成立=没做够）、无意图运镜、AI 光泽不缝合、
动效工艺缺失（仅线性平移缩放淡入、无缓动设计/无 stagger/无次级运动）、
画面稀疏空板（元素孤立漂浮、留白无信息承载）。
【感知诚实】只评你确实看到/听到的证据。工艺判断（缓动类型/stagger/次级运动/音效/BGM）
必须能描述出具体画面或声音证据——描述不出的一律视为**不存在**，禁止按本 rubric 的词表脑补；
对无法确认的维度给 ≤3.5 并在 note 标注「证据不足」。夸赞不存在的元素 = 整报作废。
【引用纪律】每个维度的 note 必须引用镜头 ID 或时间码（如 s03 / 00:12–00:17），
无引用的判断无效。只输出 JSON：
{"scores": {"D1": x, ...}, "overall": x, "antipatterns": [".."],
 "notes": {"D1": "..引用..", ...}, "verdict": "pass|fail", "one_line": ".."}"""


def _b64_video(video: Path, workdir: Path) -> str:
    src = Path(video)
    if src.stat().st_size > MAX_VIDEO_MB << 20:
        proxy = workdir / (src.stem + ".proxy.mp4")
        subprocess.run(["ffmpeg", "-hide_banner", "-y", "-i", str(src),
                        "-vf", "scale=-2:540", "-b:v", "800k", "-b:a", "96k",
                        str(proxy)], capture_output=True, text=True)
        src = proxy   # 完整视频转码，不是抽帧
    return "data:video/mp4;base64," + base64.b64encode(src.read_bytes()).decode()


def _b64_image(p: Path) -> str:
    suffix = Path(p).suffix.lstrip(".").lower() or "png"
    return f"data:image/{suffix};base64," + base64.b64encode(Path(p).read_bytes()).decode()


# 音频质检唯一真听通道：gemini-3.5-flash + input_audio（2026-07-23 全网关探测：
# GPT-5.x 系列音频部件静默丢弃/超时，kimi-k3 不认该部件，网关无 whisper 端点，
# 本地也无 mlx_whisper——gemini input_audio 是唯一能真转写的路径）。
AUDIO_MODEL = "gemini-3.5-flash"
AUDIO_KEYS = ("GEMINI_API_KEY", "MINIMAX_MUSIC_API_KEY", "NEW_API_KEY")
AUDIO_ACC_MIN = 0.95   # 转写 vs 脚本字符重合率下限（回转写 G1）


def _mp3_track(source: Path, workdir: Path) -> Path:
    """拿到可送 gemini 的 mp3：已是音频直接用，视频则抽音轨。"""
    src = Path(source)
    if src.suffix.lower() in (".mp3", ".m4a", ".aac", ".wav", ".ogg"):
        return src
    out = Path(workdir) / (src.stem + ".audio.mp3")
    subprocess.run(["ffmpeg", "-hide_banner", "-y", "-i", str(src), "-vn",
                    "-b:a", "64k", str(out)], capture_output=True, text=True,
                   errors="replace")
    if not out.is_file():
        raise GatewayError("音频抽轨失败", retryable=False)
    return out


def _char_overlap(ref: str, hyp: str) -> float:
    """LCS 比——粗粒度转写准确率代理（中文同音字/数字是转写噪声，此度量足够挡真吞字）。"""
    import difflib
    import re as _re
    norm = lambda s: _re.sub(r"[\s，。、！？,.!?：:；;“”\"'（）()]", "", s or "")
    ref, hyp = norm(ref), norm(hyp)
    if not ref or not hyp:
        return 0.0
    return difflib.SequenceMatcher(None, ref, hyp, autojunk=False).ratio()


VERDICT_RULE = "overall<3.5 或命中任一反模式 → fail（2026-07-23 拍板；模型自报仅存 verdict_model）"


def _derive_verdict(report: dict) -> None:
    """verdict 规则推导：模型对自己的判决字段偏宽（实测 3.2 分 + 4 条反模式仍自报 pass）。"""
    report["verdict_model"] = report.get("verdict")
    overall = report.get("overall")
    if not isinstance(overall, (int, float)):
        vals = [v for v in (report.get("scores") or {}).values()
                if isinstance(v, (int, float))]
        overall = (sum(vals) / len(vals)) if vals else None
    fail = (isinstance(overall, (int, float)) and overall < 3.5) \
        or bool(report.get("antipatterns"))
    report["verdict"] = "fail" if fail else "pass"
    report["verdict_rule"] = VERDICT_RULE


def _dense_frames(video: Path, workdir: Path) -> tuple[list[Path], float]:
    """密集抽帧：均匀 ≤FRAME_FPS、上限 MAX_FRAMES。返回 (帧文件列表, 实际间隔秒)。"""
    from ..util import ffprobe
    dur = float(ffprobe(video).get("duration_s") or 0) or 1.0
    fps = min(FRAME_FPS, MAX_FRAMES / dur)
    fdir = Path(workdir) / "judge_frames"
    fdir.mkdir(parents=True, exist_ok=True)
    for old in fdir.glob("f_*.jpg"):
        old.unlink()
    r = subprocess.run(["ffmpeg", "-hide_banner", "-y", "-i", str(video),
                        "-vf", f"fps={fps:.4f},scale={FRAME_WIDTH}:-2",
                        "-q:v", "6", str(fdir / "f_%04d.jpg")],
                       capture_output=True, text=True, errors="replace")
    frames = sorted(fdir.glob("f_*.jpg"))
    if r.returncode != 0 or not frames:
        raise GatewayError(f"密集抽帧失败: {r.stderr[-200:]}", retryable=False)
    return frames, 1.0 / fps


REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_SAMPLES = REPO_ROOT / "golden" / "samples"
GOLDEN_BASELINE_FRAMES = 8   # 基准样片抽多少帧当评分锚（稀疏即可，只为定标尺）


def _sparse_frames(video: Path, workdir: Path, n: int, tag: str) -> list[Path]:
    """均匀抽 n 帧（不按 fps，按总时长均分）——给基准样片当评分锚用。"""
    from ..util import ffprobe
    dur = float(ffprobe(video).get("duration_s") or 0) or 1.0
    fps = max(n / dur, 0.01)
    fdir = Path(workdir) / f"baseline_{tag}"
    fdir.mkdir(parents=True, exist_ok=True)
    for old in fdir.glob("*.jpg"):
        old.unlink()
    subprocess.run(["ffmpeg", "-hide_banner", "-y", "-i", str(video),
                    "-vf", f"fps={fps:.5f},scale={FRAME_WIDTH}:-2", "-q:v", "6",
                    str(fdir / "b_%03d.jpg")], capture_output=True, text=True,
                   errors="replace")
    return sorted(fdir.glob("b_*.jpg"))[:n]


def _resolve_golden_body(fname: str) -> Path | None:
    """样片 mp4 本体解析（gitignored，环境特定）：仓内 → 环境变量目录 → manifest source 目录。"""
    from ..util import env
    cands = [GOLDEN_SAMPLES / fname]
    d = env("GOLDEN_SAMPLES_DIR")
    if d:
        cands.append(Path(d) / fname)
    # manifest.source 里若含绝对路径目录（如 ~/Downloads/Golden）作最后兜底
    try:
        src = json.loads((GOLDEN_SAMPLES / "manifest.json").read_text()).get("source", "")
        m = re.search(r"(/[^\s（(]+Golden)", src)
        if m:
            cands.append(Path(m.group(1)) / fname)
    except Exception:
        pass
    for p in cands:
        if p.is_file():
            return p
    return None


def golden_baseline(aspect: str, workdir: Path) -> dict | None:
    """按画幅从 golden/samples 选人工评分样片，抽稀疏基准帧当评分锚。
    本体缺席（gitignored、本机未拉）→ 返回 None（诚实降级，不阻断评审）。"""
    mani_f = GOLDEN_SAMPLES / "manifest.json"
    if not mani_f.is_file():
        return None
    try:
        samples = json.loads(mani_f.read_text()).get("samples", [])
    except Exception:
        return None
    want_portrait = aspect == "9:16"
    for s in samples:
        w, h = s.get("width", 0), s.get("height", 0)
        if (h > w) != want_portrait:
            continue
        body = _resolve_golden_body(s.get("file", ""))
        if not body:
            return {"skipped": f"样片 {s.get('file')} 本体缺席（gitignored/本机未拉）"}
        # sha256 校验：确保用的是被评分的那一版（防同名不同档）
        import hashlib
        h256 = hashlib.sha256(body.read_bytes()).hexdigest()
        if s.get("sha256") and h256 != s["sha256"]:
            return {"skipped": f"样片 {s.get('file')} sha256 不符（本体被换过？）"}
        frames = _sparse_frames(body, workdir, GOLDEN_BASELINE_FRAMES, s.get("file", "g"))
        if not frames:
            return {"skipped": f"样片 {s.get('file')} 抽帧失败"}
        return {"frames": frames, "human_score": s.get("human_score"),
                "chain": s.get("chain"), "file": s.get("file")}
    return None


def _leg_media(leg: dict, evidence: dict, workdir: Path) -> tuple[list[tuple[str, str]], str]:
    """按腿准备证据载荷。evidence = {"video": Path} 或 {"images": [Path…]}。
    返回 (media parts, 附加说明文本)。"""
    if "images" in evidence:
        return [("image", _b64_image(p)) for p in evidence["images"]], ""
    video = evidence["video"]
    baseline = evidence.get("baseline")   # golden 回归锚：{"frames","human_score","chain"}
    if leg.get("input") == "frames":
        frames, step = _dense_frames(video, workdir)
        media = [("image", _b64_image(p)) for p in frames]
        legend = (f"\n【证据形态】待评成片密集抽帧共 {len(frames)} 帧，等间隔 {step:.2f}s："
                  f"第 k 帧时间 ≈ (k-1)×{step:.2f}s（首帧 00:00）。引用时把帧号换算成时间码。"
                  "抽帧序列无音轨——音频相关维度只可依据镜头事实清单里的文本事实，"
                  "否则按「证据不足」处理。运动工艺请对比相邻帧位移/形变来判断。")
        if baseline and baseline.get("frames"):
            media += [("image", _b64_image(p)) for p in baseline["frames"]]
            legend += (f"\n【评分锚·golden 回归】其后 {len(baseline['frames'])} 帧来自同画幅"
                       f"人工评分 {baseline.get('human_score')} 的基准样片（{baseline.get('chain')}），"
                       "是这个格式下的合格线参照。请把成片相对它定标：成片各维明显不如基准"
                       "就往下压分，达到或超过才给高分——避免脱离基准的分数漂移。")
        return media, legend
    if baseline and baseline.get("frames"):
        # video 腿：基准帧作为图片附在原生视频之后
        return ([("video", _b64_video(video, workdir))]
                + [("image", _b64_image(p)) for p in baseline["frames"]],
                f"\n【评分锚·golden 回归】附带 {len(baseline['frames'])} 帧同画幅人工评分 "
                f"{baseline.get('human_score')} 的基准样片，请相对它定标打分。")
    return [("video", _b64_video(video, workdir))], ""


def _extract_json(content: str) -> dict:
    """从模型输出里稳健地抽出第一个可解析的 JSON 对象。

    旧实现 `re.search(r"\\{.*\\}")` 贪婪：模型若吐'散文+JSON'、多个对象、或
    带说明性花括号，会把一整段抓成非法串，`json.loads` 直接抛 JSONDecodeError——
    而 toolface 只接 GatewayError/RuntimeError，ValueError 会穿透炸掉整条主循环
    （本次 hero_frames 真跑的崩点）。改为：先整体试解析，再按括号配平（跳过字符串
    内花括号）逐个候选试解析；全失败按可重试网关错误抛 → toolface 收成 tool_failure，
    评委腿重试/降级照旧，主循环不炸。"""
    try:
        obj = json.loads(content.strip())
        if isinstance(obj, dict):
            return obj
    except (ValueError, TypeError):
        pass
    for start in (i for i, ch in enumerate(content) if ch == "{"):
        depth, in_str, esc = 0, False, False
        for j in range(start, len(content)):
            ch = content[j]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(content[start:j + 1])
                    except (ValueError, TypeError):
                        break                       # 此 { 不成 → 换下一个候选起点
                    if isinstance(obj, dict):
                        return obj
                    break
    raise GatewayError(f"评委输出无法解析为 JSON: {content[:200]}", retryable=True)


def _ask(text: str, evidence: dict, out_report: Path) -> dict:
    """按 JUDGE_CHAIN 逐腿尝试：腿内 key 轮换（401/403 立即换），腿间自动降级并留痕。"""
    from ..util import key_pool
    import time as _time
    fallbacks: list[dict] = []
    data = meta = leg_used = None
    for leg in JUDGE_CHAIN:
        pool = key_pool(*leg["keys"])
        if not pool:
            fallbacks.append({"model": leg["model"], "reason": "凭据缺席"})
            continue
        try:
            media, legend = _leg_media(leg, evidence, out_report.parent)
        except GatewayError as e:
            fallbacks.append({"model": leg["model"], "reason": f"证据准备失败: {e}"[:160]})
            continue
        parts: list[dict] = [{"type": "text", "text": text + legend}]
        for kind, uri in media:
            if kind == "video" and leg.get("input") == "video_url":
                parts.append({"type": "video_url", "video_url": {"url": uri}})
            else:
                parts.append({"type": "image_url", "image_url": {"url": uri}})
        payload = {"model": leg["model"], "max_tokens": 4000,
                   "messages": [{"role": "system", "content": RUBRIC},
                                {"role": "user", "content": parts}]}
        leg_err = None
        for attempt, token in enumerate(pool * 2):   # 视频负载大，坏窗口退避 + key 轮换
            try:
                data, meta = curl_json(gateway_root() + "/v1/chat/completions",
                                       token=token, payload=payload,
                                       timeout=leg["timeout"])
                leg_used = leg["model"]
                break
            except GatewayError as e:
                leg_err = e
                if attempt == len(pool) * 2 - 1:
                    break                            # 本腿池子耗尽 → 落下一腿
                if e.status in (401, 403):
                    continue                         # 这把 key 无效——立即轮下一把（不退避）
                if not e.retryable:
                    break                            # 非鉴权硬错误 → 本腿放弃，落下一腿
                _time.sleep(15 * (attempt + 1))      # 429/5xx/524：退避后换下一把
        if leg_used:
            break
        fallbacks.append({"model": leg["model"], "reason": str(leg_err)[:160]})
    if not leg_used:
        raise GatewayError("评委链全部失败: " + json.dumps(fallbacks, ensure_ascii=False),
                           retryable=False)
    content = data["choices"][0]["message"]["content"]
    report = _extract_json(content)
    # 引用纪律：notes 里必须有镜头 ID（s\d+）或时间码
    cite = re.compile(r"(s\d{2,3}|\d{1,2}:\d{2})")
    notes = report.get("notes", {})
    report["citations_valid"] = bool(notes) and all(
        cite.search(str(v)) for v in notes.values())
    _derive_verdict(report)   # verdict 由规则推导——不信模型自报（存 verdict_model 作校准语料）
    report["model"] = leg_used
    if fallbacks:
        report["judge_leg_fallback"] = fallbacks     # 降级留痕：谁没接住、为什么
    report["oneapi_request_id"] = meta.get("oneapi_request_id")
    out_report.parent.mkdir(parents=True, exist_ok=True)
    out_report.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def judge_final(video: Path, manifest: dict, out_report: Path, *,
                aspect: str = "9:16", dry_run: bool = False) -> dict:
    """成片门。manifest 只含镜头事实（id/t/intent/provider），零创作理由。
    golden 回归：按 aspect 拉同画幅人工评分样片当评分锚（本体缺席则诚实降级、不阻断）。"""
    if dry_run:
        report = {"verdict": "pass", "dry_run": True, "citations_valid": True,
                  "overall": None,
                  "detail": "dry-run 评委占位报告——不进校准语料，不拿否决权"}
        out_report.parent.mkdir(parents=True, exist_ok=True)
        out_report.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        return report
    text = "成片门（final）。镜头事实清单：\n" + json.dumps(manifest, ensure_ascii=False)
    evidence = {"video": Path(video)}
    base = golden_baseline(aspect, out_report.parent)
    baseline_note = None
    if base and base.get("frames"):
        evidence["baseline"] = base
        baseline_note = {"file": base.get("file"), "human_score": base.get("human_score"),
                         "chain": base.get("chain")}
    elif base and base.get("skipped"):
        baseline_note = {"skipped": base["skipped"]}
    report = _ask(text, evidence, out_report)
    if not report.get("citations_valid"):
        # 引用纪律不过：整报重评一次
        report = _ask(text, evidence, out_report)
        report.setdefault("re_evaluated", True)
    report["golden_baseline"] = baseline_note or {"skipped": "无同画幅样片"}
    out_report.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    return report


AUDIO_QC_PROMPT = """你在做视频的音频质检与字幕/音频校对。给你一段音频（成片音轨）和它应当念出的
脚本分节文本。请**只依据你真实听到的声音**输出 JSON，禁止照抄脚本充当转写：
{"transcript": "你逐字听到的完整中文转写（听不清的词写□，不要用脚本补全）",
 "voice": "人声性别/音色/语速/情绪的客观描述",
 "mixing": "混音观感：人声清晰度、有无爆音/齿音/忽大忽小、响度是否稳",
 "bgm_sfx": "是否存在背景音乐(BGM)与音效(SFX)；有就描述，没有就明确说无",
 "subtitle_audio_issues": ["字幕/音频校对：脚本里有但没听到、或听到与脚本不一致、或多念漏念的逐条列出；无则空数组"],
 "issues": ["其它音频缺陷逐条；无则空数组"]}"""


def audio_qc(audio_or_video: Path, sections: list[dict], out_report: Path, *,
             dry_run: bool = False) -> dict:
    """音频质检 + 字幕/音频校对（gemini input_audio 真听——本地/网关均无 whisper）。

    转写为感知项交 gemini；准确率为确定项由 Python 按字符重合率算（不信模型自评数字）。
    sections: [{"id","t","text"}] 旁白脚本分节。返回含 ok/accuracy/per_section/audio 的报告。
    """
    out_report.parent.mkdir(parents=True, exist_ok=True)
    if dry_run:
        report = {"ok": True, "dry_run": True, "accuracy": None,
                  "detail": "dry-run 跳过音频质检"}
        out_report.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        return report

    from ..util import key_pool
    script_full = "".join(s.get("text", "") for s in sections)
    pool = key_pool(*AUDIO_KEYS)
    if not pool:
        raise GatewayError("音频质检凭据缺席（gemini key 池空）", retryable=False)
    with_ts = "\n".join(f"[{s['id']} {s['t'][0]:.1f}-{s['t'][1]:.1f}s] {s.get('text','')}"
                        for s in sections)
    text = f"{AUDIO_QC_PROMPT}\n\n【应念脚本分节（供你校对，不是让你照抄）】\n{with_ts}"
    b64 = base64.b64encode(_mp3_track(Path(audio_or_video), out_report.parent)
                           .read_bytes()).decode()
    payload = {"model": AUDIO_MODEL, "max_tokens": 2000,
               "messages": [{"role": "user", "content": [
                   {"type": "text", "text": text},
                   {"type": "input_audio",
                    "input_audio": {"data": b64, "format": "mp3"}}]}]}
    data = meta = None
    for attempt, token in enumerate(pool * 2):
        try:
            data, meta = curl_json(gateway_root() + "/v1/chat/completions",
                                   token=token, payload=payload, timeout=180)
            break
        except GatewayError as e:
            if attempt == len(pool) * 2 - 1:
                raise
            if e.status not in (401, 403) and not e.retryable:
                raise
    content = data["choices"][0]["message"]["content"]
    # 走稳健括号配平解析（同视觉腿 _ask）：旧贪婪 re.search+json.loads 遇散文+JSON/多花括号
    # 抛 JSONDecodeError(ValueError)，而 toolface._one 只接 GatewayError/RuntimeError → 穿透炸
    # 主循环（TTS 已花钱）。解不出 JSON 对象则退回"整段当转写"（保留旧 else 分支的降级语义）。
    try:
        heard = _extract_json(content)
    except GatewayError:
        heard = {"transcript": content}
    # 准确率确定性计算：整片转写 vs 脚本全文（回转写 G1）
    acc = _char_overlap(script_full, heard.get("transcript", ""))
    report = {
        "ok": acc >= AUDIO_ACC_MIN,
        "accuracy": round(acc, 4),
        "acc_min": AUDIO_ACC_MIN,
        "transcript": heard.get("transcript", ""),
        "audio": {k: heard.get(k) for k in ("voice", "mixing", "bgm_sfx")},
        "subtitle_audio_issues": heard.get("subtitle_audio_issues") or [],
        "issues": heard.get("issues") or [],
        "model": AUDIO_MODEL,
        "tool": "gemini_input_audio",
        "oneapi_request_id": meta.get("oneapi_request_id"),
    }
    out_report.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def judge_hero_frames(frames: list[Path], golden_frames: list[Path],
                      out_report: Path, *, dry_run: bool = False) -> dict:
    """hero-frame 品味门（③b）：最大方差决策在沉没成本前采样。"""
    if dry_run:
        report = {"verdict": "pass", "dry_run": True, "citations_valid": True,
                  "detail": "dry-run 品味门占位——校准期本门本就只警示不否决"}
        out_report.parent.mkdir(parents=True, exist_ok=True)
        out_report.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        return report
    text = (f"hero-frame 品味门：前 {len(frames)} 张是本片 hero frame 候选，"
            f"其后 {len(golden_frames)} 张是该风格包 Golden 基准。评审视觉承诺是否立得住："
            "风格贴合/版式克制（克制≠稀疏——元素孤立漂浮、留白无信息承载 = 扣分）/"
            "质感（halftone、纸感、缝合）。逐帧引用 frame 序号。")
    return _ask(text, {"images": [*frames, *golden_frames]}, out_report)
