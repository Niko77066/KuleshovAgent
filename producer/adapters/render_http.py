"""渲染 adapter：默认远程渲染机 HTTP（母仓 2026-07-20 双跑验收切默认）。

真渲染直接调母仓 tools/render-remote.sh（出口 IP 自查/认证/退避全在脚本里，
运维契约不复制）；本地 docker 是兜底通路——切换执行环境 = 复现性降级，
必须带 contract_violation 标记（禁"同版本所以不算降级"的语义缩窄）。

dry-run 渲染 = ffmpeg 把 shots 按 timeline 拼接 + 旁白混轨出 out/final.mp4：
产出真文件（review 门全部可跑），marked dry_run。

工艺硬规（写给 Director 的 compose 任务卡，也在此断言）：
compose 一律自带 woff2、禁 local() 系统字体（SSIM 0.981 换行漂移的根因）。
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path

from ..util import GatewayError
from ..verify import verify_media
from .base import GenResult

_REPO_ROOT = Path(__file__).resolve().parents[2]
RENDER_REMOTE_SH = _REPO_ROOT / "tools" / "render_remote.sh"


def render_remote(compose_dir: Path, out_mp4: Path, *, version: str = "0.7.3",
                  quality: str = "high") -> GenResult:
    assert_no_local_fonts(compose_dir)
    Path(out_mp4).parent.mkdir(parents=True, exist_ok=True)   # curl -o 不建目录（rc=23 实教训）
    # errors="replace"：远程/脚本 stderr 出非 UTF-8 字节（实测 0xef）时不崩在解码上，
    # 让真错误（HyperFrames PAGEERROR / composition render failed）原样透传给 EP。
    r = subprocess.run(["bash", str(RENDER_REMOTE_SH), str(compose_dir), str(out_mp4),
                        version, quality], capture_output=True,
                       encoding="utf-8", errors="replace", cwd=_REPO_ROOT)
    if r.returncode != 0:
        raise GatewayError(f"远程渲染失败 rc={r.returncode}: "
                           f"{(r.stderr or r.stdout)[-400:]}", retryable="503" in r.stdout)
    ev = verify_media(out_mp4, expect_kind="video", min_duration_s=1.0)
    return GenResult(ok=True, file=str(out_mp4), probe=ev, detail="render_http remote")


# 本地 docker 渲染通路曾于 2026-07-21 退役（渲染机唯一通路）。2026-07-24 用户拍板恢复
# 本地渲染兜底：渲染机走 AWS 安全组只放行东京 VPN 出口 IP（13.158.136.168），出口 IP
# 不匹配即 000 超时（非机器宕机、非代码 bug）。本地通路 = hyperframes CLI + 无头 Chromium
# 直接渲 compose 目录（媒体走目录内相对路径，与远程 tar 同一份资产），仅在
# KULESHOV_LOCAL_RENDER=1 显式开启时启用；执行环境切换 = 复现性降级，调用点须留痕
# （render_leg=local），不搞"同产物所以不算降级"的语义缩窄。
HF_VERSION = os.environ.get("KULESHOV_HF_VERSION", "latest")


def render_local(compose_dir: Path, out_mp4: Path, *, quality: str = "high") -> GenResult:
    """本地渲染：npx hyperframes render <compose 目录> → MP4（无头 Chromium 抓帧 + ffmpeg 编码）。

    与 render_remote 同工艺纪律：字体 woff2 硬断言不放松。媒体用 compose 目录内相对路径
    （assets/media/*、voiceover.mp3），与远程 tar 打进去的是同一份，故 index.html 无需改写。
    """
    assert_no_local_fonts(compose_dir)
    Path(out_mp4).parent.mkdir(parents=True, exist_ok=True)   # CLI 不建输出父目录
    cmd = ["npx", "--yes", f"hyperframes@{HF_VERSION}", "render", str(compose_dir),
           "--quality", quality, "--output", str(out_mp4), "--format", "mp4", "--quiet"]
    r = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace",
                       cwd=_REPO_ROOT)
    if r.returncode != 0 or not Path(out_mp4).is_file():
        raise GatewayError(f"本地渲染失败 rc={r.returncode}: "
                           f"{(r.stderr or r.stdout)[-400:]}", retryable=False)
    ev = verify_media(out_mp4, expect_kind="video", min_duration_s=1.0)
    return GenResult(ok=True, file=str(out_mp4), probe=ev,
                     detail="render_http local（hyperframes CLI + 无头 Chromium）")


def render_stub(project_dir: Path, out_mp4: Path, *, shots: list[dict],
                voiceover_mp3: Path | None) -> GenResult:
    """dry-run 渲染：按 shots[].t 顺序拼 clip + 混旁白。产出可过 review 门的真 mp4。"""
    project_dir, out_mp4 = Path(project_dir), Path(out_mp4)
    files = []
    for s in sorted(shots, key=lambda x: x["t"][0]):
        slot = float(s["t"][1]) - float(s["t"][0])
        f = (s.get("gen") or {}).get("file")
        p = (project_dir / f) if f else None          # gen.file 是项目相对路径
        if p is None or not p.is_file():
            # 声明型（hyperframes）镜头在 stub 里用占位段充位
            from .base import placeholder_video
            p = project_dir / "shots" / f"{s['id']}.stub.mp4"
            if not p.is_file():
                placeholder_video(p, duration_s=max(slot, 1.0), color="0x3A3A55")
        files.append((p, slot))
    if not files:
        raise GatewayError("stub 渲染无可用 clip", retryable=False)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        norm = []
        for i, (f, slot) in enumerate(files):
            seg = Path(td) / f"seg{i:02d}.mp4"
            subprocess.run(["ffmpeg", "-hide_banner", "-y", "-i", str(f),
                            "-t", f"{slot:.3f}",
                            "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,"
                                   "crop=1080:1920,fps=24",
                            "-pix_fmt", "yuv420p", "-an",
                            "-g", "12", "-keyint_min", "12", "-sc_threshold", "0",
                            str(seg)], capture_output=True, text=True)
            if seg.is_file():
                norm.append(seg)
        concat = Path(td) / "concat.txt"
        concat.write_text("".join(f"file '{p}'\n" for p in norm))
        silent = Path(td) / "video.mp4"
        r = subprocess.run(["ffmpeg", "-hide_banner", "-y", "-f", "concat", "-safe", "0",
                            "-i", str(concat), "-c", "copy", str(silent)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise GatewayError(f"stub 拼接失败: {r.stderr[-300:]}")
        if voiceover_mp3 and Path(voiceover_mp3).is_file():
            r = subprocess.run(["ffmpeg", "-hide_banner", "-y", "-i", str(silent),
                                "-i", str(voiceover_mp3), "-map", "0:v", "-map", "1:a",
                                "-af", "loudnorm=I=-14:TP=-1", "-shortest",
                                "-c:v", "copy", str(out_mp4)],
                               capture_output=True, text=True)
            if r.returncode != 0:
                raise GatewayError(f"stub 混轨失败: {r.stderr[-300:]}")
        else:
            subprocess.run(["ffmpeg", "-hide_banner", "-y", "-i", str(silent),
                            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                            "-map", "0:v", "-map", "1:a", "-shortest", "-c:v", "copy",
                            str(out_mp4)], capture_output=True, text=True)
    ev = verify_media(out_mp4, expect_kind="video", min_duration_s=1.0)
    return GenResult(ok=True, file=str(out_mp4), dry_run=True, probe=ev,
                     detail="dry-run stub 渲染（非 HyperFrames，仅供 harness 贯通）")


def assert_no_local_fonts(compose_dir: Path) -> None:
    """字体纪律硬断言：正文/标题禁 local() 系统字体（woff2 之后的末位兜底除外）。"""
    for html in Path(compose_dir).rglob("*.html"):
        text = html.read_text(errors="replace")
        for m in re.finditer(r"src\s*:\s*([^;]+);", text):
            srcs = m.group(1)
            if "local(" in srcs and "woff2" not in srcs:
                raise GatewayError(
                    f"{html.name} @font-face 只有 local() 无 woff2——"
                    "渲染机字宽漂移根因，禁止渲染（server-render.md 字体纪律）",
                    retryable=False)
