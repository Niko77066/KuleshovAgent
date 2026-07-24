"""tools/lint.py 的⑥号时间轴注册门回归。

背景（dvorak-office 实测复现，2026-07-24 深夜临交付调试）：compose 合成零 <script>
标签（无 gsap、无 window.__timelines、无 data-no-timeline）时，既有的④号 GSAP 供给
纪律门整段被 `if html and (gsap 相关 substring 命中)` 挡在门外——html 压根没提 gsap，
④号门自然不触发，于是"合成没有任何时间轴注册"这件事在 lint 阶段零检出。真渲染机
（npx hyperframes render --no-best-effort）会先老老实实抓完全部帧（dvorak-office
实测 1543/1543 帧），再在 strict 模式判 `sub_timeline_readiness_timeout` 硬失败,
渲染机自己的输出其实早就打印了可静态预判的提示：
    missing_timeline_registry: Missing `window.__timelines` registration.
    missing_data_no_timeline: ...missing `data-no-timeline`...（本门要提前拦的正是这个）

本测试覆盖 timeline_registration_errors()（合成根 data-no-timeline / __timelines
注册的纯内容判定）与 discover_composition_files()（compose/index.html 本身 +
data-composition-src 引用的子合成文件发现，见 hyperframes-core 技能
references/composition-patterns.md 的宿主/子合成两种根形态）。
"""

import os

from tools.lint import discover_composition_files, timeline_registration_errors


# dvorak-office 原始复现形状的最小复刻：root div 带 data-composition-id/data-start/
# data-width/data-height/data-duration，.clip 子节点带 data-start/data-duration/
# data-track-index，{extra} 处按测试需要插 data-no-timeline；{script} 处插时间轴注册脚本。
_ROOT_OPEN = ('<div id="root" data-composition-id="dvorak-office" data-start="0" '
              'data-width="1280" data-height="720" data-duration="64.291667"{extra}>')
_CLIP_BODY = (
    '<section id="s01" class="clip" data-start="0" data-duration="4.208333" '
    'data-track-index="1"><div class="safe-title">如果 Dvorak 赢了</div></section>'
    '<video id="s02-video" class="clip vclip" src="assets/media/s02.mp4" '
    'data-start="4.208333" data-duration="5.916667" data-track-index="1" '
    'muted playsinline></video>'
)


def _compose_html(root_extra="", script=""):
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="UTF-8"/>'
            f'<link rel="stylesheet" href="style.css"/></head><body>'
            f'{_ROOT_OPEN.format(extra=root_extra)}{_CLIP_BODY}</div>{script}'
            f'</body></html>')


def test_no_script_composition_fails_timeline_gate():
    """dvorak-office 原始复现：零 <script>，无 data-no-timeline，无 __timelines 注册——
    这正是④号 gsap 门看不到（html 压根没提 gsap/timeline）、只有本门能拦的洞。"""
    html = _compose_html()
    errs = timeline_registration_errors(html, "compose/index.html")
    assert len(errs) == 1
    assert "dvorak-office" in errs[0]
    assert "compose/index.html" in errs[0]
    assert "data-no-timeline" in errs[0] or "__timelines" in errs[0]


def test_data_no_timeline_opt_out_passes():
    """给根元素加 data-no-timeline（主动声明该合成本就没有时间轴）→ 放行。"""
    html = _compose_html(root_extra=" data-no-timeline")
    assert timeline_registration_errors(html, "compose/index.html") == []


def test_real_gsap_timeline_registration_passes():
    """自带 assets/gsap.min.js + 真注册 window.__timelines[id] → 放行。"""
    script = ('<script src="assets/gsap.min.js"></script>'
              '<script>window.__timelines = window.__timelines || {};'
              'window.__timelines["dvorak-office"] = gsap.timeline({ paused: true });'
              '</script>')
    html = _compose_html(script=script)
    assert timeline_registration_errors(html, "compose/index.html") == []


def test_single_or_double_quoted_timeline_key_both_recognized():
    """window.__timelines[...] 赋值不挑引号风格（"id" 与 'id' 都要认得）。"""
    html = _compose_html(script="<script>window.__timelines['dvorak-office'] = "
                                 "gsap.timeline({paused:true});</script>")
    assert timeline_registration_errors(html, "compose/index.html") == []


def test_no_composition_root_is_out_of_scope():
    """没有可判定的合成根（纯局部片段/空字符串）→ 不在本门管辖，不误报。"""
    assert timeline_registration_errors("<div>no composition id here</div>", "x.html") == []
    assert timeline_registration_errors("", "x.html") == []


def test_host_slot_data_composition_src_not_mistaken_for_root():
    """宿主 index.html 里指向子合成的 host slot 自己也带 data-composition-id，
    但那不是该文件自己的"根"——根（root-comp）已注册时间轴，不能因为 slot 没有
    自己的 __timelines 条目就误判宿主本身违规（slot 的时间轴由它引用的子合成文件
    自己登记，属于另一个文件，由 discover_composition_files 单独发现、单独判）。"""
    html = ('<div id="root" data-composition-id="root-comp" data-start="0" '
            'data-width="1920" data-height="1080" data-duration="10">'
            '<div id="el-intro" data-composition-id="intro" '
            'data-composition-src="compositions/intro.html" data-start="0" '
            'data-duration="5" data-track-index="1"></div>'
            '</div><script>window.__timelines = window.__timelines || {};'
            'window.__timelines["root-comp"] = gsap.timeline({paused:true});</script>')
    assert timeline_registration_errors(html, "compose/index.html") == []


def test_discover_composition_files_walks_sub_composition_links(tmp_path):
    """discover_composition_files 要递归发现 data-composition-src 引用的子合成文件，
    且新门要对"顶层 index.html + 每个被发现的子合成文件"分别判定
    （任务描述原话："both the top-level index.html and any sub-composition files it
    discovers"）。这里子合成 scene-a.html 故意漏注册，必须被单独抓到。"""
    proj = tmp_path / "proj"
    compose = proj / "compose"
    (compose / "compositions").mkdir(parents=True)
    (compose / "index.html").write_text(
        '<div data-composition-id="root-comp" data-start="0" data-width="10" '
        'data-height="10" data-duration="6">'
        '<div data-composition-id="scene-a" data-composition-src="compositions/scene-a.html" '
        'data-start="0" data-duration="6" data-track-index="1"></div></div>'
        '<script>window.__timelines={};'
        'window.__timelines["root-comp"]=gsap.timeline({paused:true});</script>',
        encoding="utf-8")
    (compose / "compositions" / "scene-a.html").write_text(
        '<template><div data-composition-id="scene-a" data-width="10" data-height="10">'
        '</div></template>',   # 故意漏注册：应被发现且被判违规
        encoding="utf-8")

    files = discover_composition_files(str(proj))
    labels = {os.path.relpath(p, str(proj)) for p, _ in files}
    assert labels == {os.path.join("compose", "index.html"),
                       os.path.join("compose", "compositions", "scene-a.html")}

    all_errors = []
    for path, html in files:
        all_errors.extend(
            timeline_registration_errors(html, os.path.relpath(path, str(proj))))
    assert len(all_errors) == 1
    assert "scene-a" in all_errors[0]


def test_discover_composition_files_missing_project_returns_empty(tmp_path):
    """compose/index.html 不存在（如尚未到 compose 阶段）→ 静默返回空，不炸。"""
    assert discover_composition_files(str(tmp_path / "no-such-project")) == []
