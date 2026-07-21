"""Judge adapter（隔离评委）：gemini-3.5-flash 原生视频优先，kimi 腿被网关阻塞（母仓三坑记）。

契约源：母仓 tools/judge/README.md（2026-07-21 live 验证）：
- 视频入参：OpenAI 兼容层 video_url 部件被网关静默丢弃——必须走 image_url +
  data:video/mp4;base64（15MB 实测透传）；禁抽帧；>30MB 转低码率 proxy；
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

MODEL = "gemini-3.5-flash"
MAX_VIDEO_MB = 28

RUBRIC = """你是独立评委，只依据给到的证据评审，禁止臆测创作过程。
九维评分（各 1–5 分，可 0.5 步进）：D1 叙事结构 D2 信息密度与出处感 D3 节奏呼吸
D4 版式与视觉克制 D5 音画同步与混音 D6 质感缝合（AI 塑料感/LUT/颗粒）
D7 运动意图 D8 创意 D9 网感。
反模式逐条核（命中即在 antipatterns 列出并扣分）：幻灯片化/冻结帧补时长、转场遮丑、
模板味（换选题还成立=没做够）、无意图运镜、AI 光泽不缝合。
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


def _ask(parts: list[dict], out_report: Path) -> dict:
    from ..util import key_pool
    import time as _time
    pool = key_pool("GEMINI_API_KEY", "MINIMAX_MUSIC_API_KEY", "NEW_API_KEY")
    if not pool:
        raise GatewayError("评委凭据缺席", retryable=False)
    payload = {"model": MODEL, "max_tokens": 4000,
               "messages": [{"role": "system", "content": RUBRIC},
                            {"role": "user", "content": parts}]}
    data = meta = None
    for attempt, token in enumerate(pool * 2):     # 视频负载大，坏窗口退避 + key 轮换
        try:
            data, meta = curl_json(gateway_root() + "/v1/chat/completions",
                                   token=token, payload=payload, timeout=600)
            break
        except GatewayError as e:
            if not e.retryable or attempt == len(pool) * 2 - 1:
                raise
            _time.sleep(30 * (attempt + 1))
    content = data["choices"][0]["message"]["content"]
    m = re.search(r"\{.*\}", content, re.S)
    if not m:
        raise GatewayError(f"评委输出非 JSON: {content[:200]}", retryable=True)
    report = json.loads(m.group(0))
    # 引用纪律：notes 里必须有镜头 ID（s\d+）或时间码
    cite = re.compile(r"(s\d{2,3}|\d{1,2}:\d{2})")
    notes = report.get("notes", {})
    report["citations_valid"] = bool(notes) and all(
        cite.search(str(v)) for v in notes.values())
    report["model"] = MODEL
    report["oneapi_request_id"] = meta.get("oneapi_request_id")
    out_report.parent.mkdir(parents=True, exist_ok=True)
    out_report.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def judge_final(video: Path, manifest: dict, out_report: Path, *,
                dry_run: bool = False) -> dict:
    """成片门。manifest 只含镜头事实（id/t/intent/provider），零创作理由。"""
    if dry_run:
        report = {"verdict": "pass", "dry_run": True, "citations_valid": True,
                  "overall": None,
                  "detail": "dry-run 评委占位报告——不进校准语料，不拿否决权"}
        out_report.parent.mkdir(parents=True, exist_ok=True)
        out_report.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        return report
    parts = [
        {"type": "text", "text": "成片门（final）。镜头事实清单：\n"
                                 + json.dumps(manifest, ensure_ascii=False)},
        {"type": "image_url", "image_url": {"url": _b64_video(video, out_report.parent)}},
    ]
    report = _ask(parts, out_report)
    if not report.get("citations_valid"):
        # 引用纪律不过：整报重评一次
        report = _ask(parts, out_report)
        report.setdefault("re_evaluated", True)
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
    parts: list[dict] = [{"type": "text", "text":
        f"hero-frame 品味门：前 {len(frames)} 张是本片 hero frame 候选，"
        f"其后 {len(golden_frames)} 张是该风格包 Golden 基准。评审视觉承诺是否立得住："
        "风格贴合/版式克制/质感（halftone、纸感、缝合）。逐帧引用 frame 序号。"}]
    for f in [*frames, *golden_frames]:
        parts.append({"type": "image_url", "image_url": {"url": _b64_image(f)}})
    return _ask(parts, out_report)
