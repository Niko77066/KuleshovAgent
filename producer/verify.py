"""资产核验：子导演/adapter 交回的东西，Producer 实测后才入库。

核验产出 = 证据 dict（file/sha256/ffprobe 实测），直接可挂 ledger.gate。
自报字段（qc_claims / gen.duration_s）永远不作为通过依据。
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from .util import ffprobe, sha256_file


def verify_media(path: Path, *, expect_kind: str | None = None,
                 min_duration_s: float | None = None,
                 max_duration_s: float | None = None) -> dict:
    """存在性 + 哈希 + ffprobe 实测。返回证据 dict；不合格抛 ValueError（结构化理由）。"""
    p = Path(path)
    if not p.is_file() or p.stat().st_size == 0:
        raise ValueError(f"资产不存在或为空: {p}")
    probe = ffprobe(p)
    ev = {"file": str(p), "bytes": p.stat().st_size,
          "sha256": sha256_file(p), **probe}
    if expect_kind == "video" and not probe.get("vcodec"):
        raise ValueError(f"{p.name} 不是视频（无视频流）")
    if expect_kind == "audio" and not probe.get("acodec"):
        raise ValueError(f"{p.name} 不是音频（无音频流）")
    if expect_kind == "image" and probe.get("duration_s", 0) > 1:
        raise ValueError(f"{p.name} 疑似非静帧（duration={probe['duration_s']}s）")
    d = probe.get("duration_s", 0)
    if min_duration_s is not None and d < min_duration_s:
        raise ValueError(f"{p.name} 实测时长 {d:.2f}s < 下限 {min_duration_s}s")
    if max_duration_s is not None and d > max_duration_s:
        raise ValueError(f"{p.name} 实测时长 {d:.2f}s > 上限 {max_duration_s}s")
    return ev


def loudness_measure(video: Path, out_json: Path) -> dict:
    """ffmpeg loudnorm 实测（-14 LUFS / TP ≤ -1 的证据源）。"""
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(video), "-af",
         "loudnorm=I=-14:TP=-1:print_format=json", "-f", "null", "-"],
        capture_output=True, text=True)
    tail = r.stderr[r.stderr.rfind("{"):r.stderr.rfind("}") + 1]
    import json as _json
    data = _json.loads(tail) if tail.startswith("{") else {}
    out_json.write_text(_json.dumps(data, indent=2))
    return data


def blackframe_scan(video: Path, out_txt: Path) -> dict:
    """blackdetect 扫黑屏/暗尾（>0.4s 判违规，片头 0.3s 豁免）。"""
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(video), "-vf",
         "blackdetect=d=0.4:pix_th=0.10", "-an", "-f", "null", "-"],
        capture_output=True, text=True)
    lines = [ln for ln in r.stderr.splitlines() if "blackdetect" in ln]
    out_txt.write_text("\n".join(lines) or "no blackdetect events")
    events = []
    for ln in lines:
        fields = dict(kv.split(":", 1) for kv in ln.split("]", 1)[-1].split() if ":" in kv)
        try:
            start = float(fields.get("black_start", 0))
            if start > 0.3:
                events.append(fields)
        except ValueError:
            events.append(fields)
    return {"events": events, "ok": not events}
