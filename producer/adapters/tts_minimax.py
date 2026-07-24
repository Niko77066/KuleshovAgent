"""TTS adapter · MiniMax speech-2.8-hd（网关 OpenAI 兼容层）。

契约源：母仓 references/minimax-voices.md + tts-audio.md（2026-07-20 实测固化）：
- POST {v1}/audio/speech，响应体 = 二进制 mp3（网关忽略 response_format:hex）；
- 无时长上限、不带时间戳——timeline 走强制对齐；对齐工具缺席时降级为
  节级均分并标 DEBT（tts-audio.md 明文允许，分镜只能绑节级精度，出厂前补齐）；
- 改一个字整条重生成，禁分节拼接；
- 火山 seed-audio 凭据不在 .env → 本 adapter 是短片默认通路（开工声明，非中途降级）。
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path

from ..util import env, gateway_root, GatewayError
from ..verify import verify_media
from .base import GenResult, placeholder_audio

MODEL = "speech-2.8-hd"
DEFAULT_VOICE = "Chinese (Mandarin)_Warm_Girl"    # ECAPA 实测 min 0.862 最稳（母仓固化表）
CN_CHARS_PER_S = 4.5                              # 仅用于 dry-run 估时与预警


def synthesize(text: str, out_mp3: Path, *, voice_id: str = DEFAULT_VOICE,
               speed: float = 1.0, dry_run: bool = False) -> GenResult:
    out_mp3 = Path(out_mp3)
    if dry_run:
        placeholder_audio(out_mp3, duration_s=max(4.0, len(_cn(text)) / CN_CHARS_PER_S))
        ev = verify_media(out_mp3, expect_kind="audio")
        return GenResult(ok=True, file=str(out_mp3), dry_run=True, probe=ev,
                         cost_usd=0.0, detail="dry-run 占位音频")

    from ..util import key_pool
    pool = key_pool("MINIMAX_MUSIC_API_KEY")
    if not pool:
        raise GatewayError("MINIMAX_MUSIC_API_KEY 缺席——TTS 不可用", retryable=False)
    payload = {"model": MODEL, "voice": voice_id, "input": text,
               "metadata": {"audio_setting": {"format": "mp3"},
                            "voice_setting": {"speed": speed, "emotion": "calm",
                                              "english_normalization": True},
                            "language_boost": "Chinese"}}
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    json.dump(payload, tmp, ensure_ascii=False)
    tmp.close()
    import time as _time
    oneapi, last_err = None, None
    for attempt, token in enumerate(pool * 2):     # 中转站坏窗口：退避 + key 轮换
        r = subprocess.run(
            ["curl", "-sS", "--max-time", "600", "-X", "POST",
             gateway_root() + "/v1/audio/speech",
             "-H", f"Authorization: Bearer {token}",
             "-H", "content-type: application/json",
             "--data-binary", f"@{tmp.name}", "-o", str(out_mp3), "-D", "-"],
            capture_output=True, text=True)
        if r.returncode != 0:
            last_err = f"TTS curl 失败: {r.stderr[:200]}"
        else:
            head = out_mp3.read_bytes()[:64] if out_mp3.is_file() else b""
            if not head.startswith(b"{") and head:
                oneapi = next((ln.split(":", 1)[1].strip()
                               for ln in r.stdout.splitlines()
                               if ln.lower().startswith("x-oneapi-request-id:")), None)
                break
            last_err = (out_mp3.read_text(errors="replace")[:300]
                        if out_mp3.is_file() else "空响应")
            out_mp3.unlink(missing_ok=True)
        if attempt == len(pool) * 2 - 1:
            Path(tmp.name).unlink(missing_ok=True)
            raise GatewayError(f"TTS 重试耗尽: {last_err}", retryable=False)
        _time.sleep(20 * (attempt + 1))
    Path(tmp.name).unlink(missing_ok=True)
    ev = verify_media(out_mp3, expect_kind="audio", min_duration_s=1.0)
    return GenResult(ok=True, file=str(out_mp3), oneapi_request_id=oneapi, probe=ev,
                     detail=f"speech-2.8-hd voice={voice_id}")


def _cn(text: str) -> str:
    return re.sub(r"[^一-鿿A-Za-z0-9]", "", text)


def section_timeline(sections: list[dict], total_s: float) -> dict:
    """节级 DEBT timeline：按各节字数瓜分实测总时长（**估算**，仅作对齐器缺席时的降级兜底）。

    2026-07-24 用户拍板：字幕对齐口播是**最高优先级门禁**。本函数是纯比例估算——忽略停顿/
    重音/语速起伏，节内必漂（dvorak 片实测）。生产路径必须走 forced_align()；本函数产物
    alignment='section-estimate' 会被 caption_align 硬门判 fail（禁出厂）。
    """
    weights = [max(1, len(_cn(s["text"]))) for s in sections]
    total_w = sum(weights)
    t, out = 0.0, []
    for s, w in zip(sections, weights):
        dur = total_s * w / total_w
        out.append({"id": s["id"], "t": [round(t, 3), round(t + dur, 3)],
                    "text": s["text"]})
        t += dur
    return {"duration_s": round(total_s, 3), "sections": out,
            "alignment": "section-estimate",
            "debt": "词级强制对齐未跑——节级估算精度，caption_align 门判 fail（禁出厂）"}


# ---------------------------------------------------------------- 字幕强制对齐（最高优先级门）

def _whisper_words(audio: Path) -> tuple[list[dict], str] | tuple[None, str]:
    """出词级时间戳 [{start,end,word}]，跨机级联。返回 (words, aligner名) 或 (None, 原因)。

    级联（快→慢、专用→通用）：mlx_whisper（Apple Silicon）→ faster-whisper（pip 跨平台
    基线，bootstrap 装，首次自动下模型）→ whisper-cli（whisper.cpp，需 -m 模型）。
    模型档可经 KULESHOV_WHISPER_MODEL 覆写（默认 base，中英够用且下载轻）。
    """
    import os
    model_name = os.environ.get("KULESHOV_WHISPER_MODEL", "base")
    lang = os.environ.get("KULESHOV_WHISPER_LANG", "zh")
    # 1) mlx_whisper（Apple Silicon 原生，最快）
    try:
        import mlx_whisper  # type: ignore
        repo = f"mlx-community/whisper-{model_name}-mlx"
        res = mlx_whisper.transcribe(str(audio), path_or_hf_repo=repo, word_timestamps=True)
        words = [{"start": w["start"], "end": w["end"], "word": w["word"]}
                 for seg in res.get("segments", []) for w in seg.get("words", [])]
        if words:
            return words, f"mlx_whisper:{model_name}"
    except Exception:
        pass
    # 2) faster-whisper（跨平台基线；CTranslate2，CPU int8）
    try:
        from faster_whisper import WhisperModel  # type: ignore
        m = WhisperModel(model_name, device="cpu", compute_type="int8")
        segs, _ = m.transcribe(str(audio), word_timestamps=True, language=lang)
        words = [{"start": w.start, "end": w.end, "word": w.word}
                 for s in segs for w in (s.words or [])]
        if words:
            return words, f"faster_whisper:{model_name}"
    except Exception:
        pass
    # 3) whisper-cli（whisper.cpp）——需在盘模型
    cli = _which("whisper-cli")
    model_bin = os.environ.get("KULESHOV_WHISPER_CPP_MODEL")
    if cli and model_bin and Path(model_bin).is_file():
        import tempfile as _tf
        with _tf.TemporaryDirectory() as td:
            r = subprocess.run([cli, "-m", model_bin, "-l", lang, "-oj", "-sow",
                                "-of", str(Path(td) / "out"), str(audio)],
                               capture_output=True, text=True)
            jf = Path(td) / "out.json"
            if jf.is_file():
                data = json.loads(jf.read_text())
                words = [{"start": float(t["offsets"]["from"]) / 1000,
                          "end": float(t["offsets"]["to"]) / 1000, "word": t.get("text", "")}
                         for t in data.get("transcription", []) if t.get("offsets")]
                if words:
                    return words, f"whisper-cli:{Path(model_bin).stem}"
    return None, ("无可用对齐器（缺 mlx_whisper / faster-whisper / whisper-cli+模型）——"
                  "bootstrap 装 faster-whisper 或设 KULESHOV_WHISPER_CPP_MODEL")


def forced_align(audio: Path, sections: list[dict], total_s: float) -> dict | None:
    """真词级强制对齐 → 节边界按内容字符位落到**真实说话时刻**（含停顿/语速起伏）。

    返回 alignment='forced' 的 timeline；无对齐器/失败返回 None（caption_align 门据此判 fail）。
    映射法：whisper 词时间戳 → 逐内容字符的结束时刻序列；已知各节字数按占比映射到该序列
    → 读真实时刻。比纯节级估算多吃进停顿与语速（估算把这些抹平，正是字幕漂移根因）。
    """
    words, aligner = _whisper_words(Path(audio))
    if not words:
        return None
    char_t: list[float] = []
    for w in words:
        cs = _cn(w.get("word", ""))
        n = len(cs)
        if n == 0:
            continue
        s0, s1 = float(w["start"]), float(w["end"])
        step = (s1 - s0) / n if s1 > s0 else 0.0
        char_t.extend(s0 + step * (i + 1) for i in range(n))
    if not char_t:
        return None
    spoken = len(char_t)
    sec_len = [max(1, len(_cn(s["text"]))) for s in sections]
    known = sum(sec_len)
    out, cum, prev_t = [], 0, 0.0
    for s, L in zip(sections, sec_len):
        cum += L
        idx = min(spoken - 1, max(0, round(cum / known * spoken) - 1))
        t_end = max(prev_t, char_t[idx])            # 单调不倒退
        out.append({"id": s["id"], "t": [round(prev_t, 3), round(t_end, 3)], "text": s["text"]})
        prev_t = t_end
    out[-1]["t"][1] = round(total_s, 3)              # 末节收到实测总时长
    return {"duration_s": round(total_s, 3), "sections": out,
            "alignment": "forced", "aligner": aligner}


def transcript_check(audio: Path, script_text: str, out_json: Path, *,
                     dry_run: bool = False) -> dict:
    """回转写校验（G1：独立转写 vs 剧本 ≥95%）。mlx-whisper 在场才跑；缺席记 DEBT。"""
    if dry_run:
        report = {"ok": True, "dry_run": True, "detail": "dry-run 跳过回转写"}
    elif _which("mlx_whisper"):
        r = subprocess.run(["mlx_whisper", str(audio), "--output-format", "txt",
                            "--output-dir", str(out_json.parent)],
                           capture_output=True, text=True)
        hyp = ""
        txt = out_json.parent / (Path(audio).stem + ".txt")
        if txt.is_file():
            hyp = txt.read_text()
        acc = _char_overlap(_cn(script_text), _cn(hyp))
        report = {"ok": acc >= 0.95, "accuracy": round(acc, 4),
                  "tool": "mlx_whisper", "detail": r.stderr[-200:] if r.returncode else ""}
    else:
        report = {"ok": True, "debt": "mlx-whisper 缺席，回转写校验欠账——出厂前补",
                  "detail": "标 DEBT 放行（dry-run/冒烟口径）"}
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def _which(cmd: str) -> str | None:
    from shutil import which
    return which(cmd)


def _char_overlap(ref: str, hyp: str) -> float:
    """最长公共子序列比——粗粒度词准确率代理（中文数字/同音字属转写噪声，此度量足够挡真吞字）。"""
    if not ref:
        return 0.0
    if not hyp:
        return 0.0
    import difflib
    sm = difflib.SequenceMatcher(None, ref, hyp, autojunk=False)
    return sm.ratio() * (max(len(ref), len(hyp)) / len(ref)) if ref else 0.0
