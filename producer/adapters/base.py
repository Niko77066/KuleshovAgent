"""adapter 共享件：统一结果形态 + dry-run 占位产物（真文件，门禁照跑）。

统一契约（承继 INVENTORY 硬规）：
- 每次调用留 request_id / oneapi_request_id / cost_usd / payload 摘要；
- 失败结构化返回（retryable / side_effects），禁静默降级、禁 adapter 内自动换 provider；
- dry_run 产物是 ffmpeg 真文件（可 ffprobe、可进 compose、可跑 review 门），
  但结果里 dry_run=true 且 ledger 留痕——dry-run 测的是 harness，不是画质。
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from ..util import request_id as _rid


@dataclass
class GenResult:
    ok: bool
    file: str | None = None
    request_id: str = field(default_factory=_rid)
    oneapi_request_id: str | None = None
    cost_usd: float | None = None
    dry_run: bool = False
    probe: dict = field(default_factory=dict)      # ffprobe 实测
    detail: str = ""
    extra: dict = field(default_factory=dict)

    def as_gen(self, model: str, prompt: str, **kw) -> dict:
        """回填 shots[].gen / anchors[].gen 的留痕形态（模型/prompt/成本/实测时长）。"""
        return {"model": model, "prompt": prompt, "request_id": self.request_id,
                "oneapi_request_id": self.oneapi_request_id, "cost_usd": self.cost_usd,
                "duration_actual_s": self.probe.get("duration_s"),
                "file": self.file, "dry_run": self.dry_run, **kw}


def _run_ffmpeg(args: list[str]) -> None:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-y", *args],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg 占位生成失败: {r.stderr[-300:]}")


def placeholder_video(dest: Path, *, duration_s: float, w: int = 1080, h: int = 1920,
                      color: str = "0x2B2B2B", label: str = "", fps: int = 24) -> Path:
    """dry-run 视频占位：纯色场 + 慢移测试条（有帧差，不会被静态持有检测全判死）。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    # 占位素材必须有**结构性全帧运动**：measure-render 的降采样+boxblur 口径专门
    # 压掉噪声/颗粒（防作弊设计），纯色+小块、加噪、testsrc2 都被判"静态持有 100%"。
    # gradients 全帧滚动渐变实测帧差 0.006–0.016（阈值 0.0015 的 4–10×），稳过。
    _run_ffmpeg(["-f", "lavfi",
                 "-i", f"gradients=s={w // 4}x{h // 4}:speed=1:r={fps}:d={duration_s}",
                 "-vf", f"scale={w}:{h}", "-pix_fmt", "yuv420p",
                 "-g", "12", "-keyint_min", "12", "-sc_threshold", "0", str(dest)])
    return dest


def placeholder_image(dest: Path, *, w: int = 1080, h: int = 1920,
                      color: str = "0x394B59", label: str = "") -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    vf = "noise=alls=8:allf=t"
    _run_ffmpeg(["-f", "lavfi", "-i", f"color=c={color}:s={w}x{h}", "-vf", vf,
                 "-frames:v", "1", str(dest)])
    return dest


def placeholder_audio(dest: Path, *, duration_s: float) -> Path:
    """dry-run 旁白占位:低幅度 440Hz 呼吸式正弦(有响度、能 loudnorm)。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg(["-f", "lavfi", "-i",
                 f"sine=frequency=440:duration={duration_s}",
                 "-af", "volume=0.1,tremolo=f=0.4:d=0.6",
                 "-c:a", "libmp3lame", "-b:a", "128k", str(dest)])
    return dest
