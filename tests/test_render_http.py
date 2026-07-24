"""producer/adapters/render_http.py 的渲染失败摘要门回归。

背景（dvorak-office 深夜临交付调试实测复现）：真 hyperframes CLI 失败时的输出形状是
"一条长度不定的单行 JSON `[INFO] [Render] Failure summary {...帧/抽取统计...}`，紧跟着
才是真正有用的人话 `✗  Render failed` / `Render blocked by ...`"。旧写法对
`(stderr or stdout)` 做 flat 尾部字符切片（`[-400:]` / `[-500:]`），JSON 长度一变，
切片位置就可能砍在 JSON 中间——实测切出的账本证据结尾停在 "...Re"，真正失败原因
（sub_timeline_readiness_timeout）没能留下来，账本看不出真败因，直接导致 EP 盲重跑
3 轮（烧掉一大截诊断 turn 预算）。见 render_http.py `_summarize_render_failure()`
文档字符串。
"""

import subprocess

import pytest

from producer.adapters import render_http
from producer.util import GatewayError


def _long_json_blob(n=2200):
    """构造 >2000 字符、且不含 ✗ / Render failed / Failure summary 字面量落在"真败因"
    位置的假 JSON 前缀——`Failure summary` 字样本身按真实场景放在最前面（渲染机原始
    输出就是 `[INFO] [Render] Failure summary {...}`），但它出现的位置远早于末尾的
    人话摘要块，摘要函数必须认得"这不是最后一个标记"，见下方
    test_summarize_finds_last_of_multiple_markers。"""
    body = '{"stat":"ok","frames":1543,"browserConsoleErrors":[]},' * 60
    return ("[INFO] [Render] Failure summary " + body)[:n]


_REAL_REASON_TAIL = (
    "\n\n✗  Render failed\n\n"
    "   Render blocked by 1 correctness warning: sub_timeline_readiness_timeout\n"
    "   Try --docker for containerized rendering\n\n"
    "   Environment:\n"
    "     node        v20.11.1\n"
    "     hyperframes 0.7.68\n"
    "     chromium    headless-shell 124.0.6367.78\n"
    "     compose     projects/dvorak-office/compose/index.html\n"
    "     duration    64.291667s @ 24fps (1543 frames)\n"
    "     frames      1543/1543 captured\n"
    "   See https://docs.hyperframes.dev/render/correctness-warnings"
    "#sub-timeline-readiness-timeout for background on the 45 second sub-composition "
    "timeline registration poll and how to avoid it in future renders.\n"
)


def test_summarize_keeps_real_reason_after_long_json_blob():
    """核心回归：>2000 字符 JSON 前缀 + 人话尾巴，真实失败原因必须完整幸存
    （任务验收原话：assert 返回串 contains "sub_timeline_readiness_timeout"）。"""
    combined = _long_json_blob() + _REAL_REASON_TAIL
    assert len(combined) > 2000
    out = render_http._summarize_render_failure(combined)
    assert "sub_timeline_readiness_timeout" in out
    assert "Render blocked by" in out
    assert "Try --docker" in out


def test_summarize_beats_naive_flat_tail_slice():
    """证明这不是巧合——旧写法 [-400:]/[-500:] 在这个真实长度上确实会把
    "Render blocked by..." 砍掉（复现实测症状：证据结尾停在 "...Re"），新写法不会。"""
    combined = _long_json_blob() + _REAL_REASON_TAIL
    naive_400 = combined[-400:]
    naive_500 = combined[-500:]
    assert "sub_timeline_readiness_timeout" not in naive_400
    assert "sub_timeline_readiness_timeout" not in naive_500
    assert "sub_timeline_readiness_timeout" in render_http._summarize_render_failure(combined)


def test_summarize_no_marker_falls_back_to_tail_slice():
    """没有任何强标记（换了种没见过的失败形状，比如渲染机压根没起来的纯网络错误）→
    退回 flat 尾部切片，仍要非空、仍要有内容——不能把没见过的形状搞出空结果或崩溃
    （任务验收原话：a string with no marker at all should still return something
    useful, i.e. a non-empty tail）。"""
    combined = ("curl: (7) Failed to connect to render-gw.internal port 443: "
                "Connection refused") * 20
    out = render_http._summarize_render_failure(combined)
    assert out
    assert out == combined[-700:]
    assert "Connection refused" in out


def test_summarize_short_no_marker_input_returned_whole():
    short = "connection reset by peer"
    assert render_http._summarize_render_failure(short) == short


def test_summarize_empty_input():
    assert render_http._summarize_render_failure("") == ""


def test_summarize_finds_last_of_multiple_markers():
    """真机在硬失败前常先打几条 advisory ✗ 行（如 missing_timeline_registry /
    missing_data_no_timeline），要定位到最后一次出现（最接近真败因），不是第一次。"""
    combined = ("✗ missing_timeline_registry: Missing `window.__timelines` registration.\n"
                "✗ missing_data_no_timeline: ...missing `data-no-timeline`...\n"
                + _long_json_blob(1500) + _REAL_REASON_TAIL)
    out = render_http._summarize_render_failure(combined)
    assert "sub_timeline_readiness_timeout" in out


def test_render_remote_gateway_error_preserves_real_reason(tmp_path, monkeypatch):
    """端到端回归：render_remote() 在子进程失败时真的用上了摘要函数——
    抛出的 GatewayError 消息里能看到真败因，而不是被砍烂的证据
    （防止只测好了 helper、却忘了在调用点接上）。"""
    combined = _long_json_blob() + _REAL_REASON_TAIL

    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, returncode=1, stdout="", stderr=combined)

    monkeypatch.setattr(render_http.subprocess, "run", fake_run)
    compose_dir = tmp_path / "compose"
    compose_dir.mkdir()
    out_mp4 = tmp_path / "out" / "final.mp4"

    with pytest.raises(GatewayError) as ei:
        render_http.render_remote(compose_dir, out_mp4)
    assert "sub_timeline_readiness_timeout" in str(ei.value)
    assert "Render blocked by" in str(ei.value)
