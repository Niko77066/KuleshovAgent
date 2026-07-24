#!/usr/bin/env python3
"""Kuleshov compose 出厂硬查——把散文铁律固化成会开火的门。
用法: python3 tools/kuleshov-lint.py projects/<片名>
检查：① woff2 字体纪律(禁 local 承担正文/标题) ② 时效词(相对时间词，出厂前须复核) ③ docsrc/脚注压容器边框(启发式)。
退出码 1 = 有 error（禁出厂）；warning 不阻断但必须人工确认。
背景见 docs/postmortem-hf-breach.md。"""
import sys, os, re, json

_ROOT_TAG_RE = re.compile(
    r'<[a-zA-Z][\w-]*\b[^>]*\bdata-composition-id\s*=\s*["\']([^"\']+)["\'][^>]*>')
_SUB_COMP_SRC_RE = re.compile(r'data-composition-src\s*=\s*["\']([^"\']+)["\']')
_TIMELINE_ASSIGN_RE = re.compile(r'window\.__timelines\[[^\]]*\]\s*=')


def discover_composition_files(proj):
    """发现该 project 下所有要过⑥号时间轴门的 compose HTML：
    compose/index.html 本身 + 它（递归）经 data-composition-src 引用的子合成文件。
    返回 [(abs_path, html_text), ...]；缺文件静默跳过（沿用本文件一贯的宽容风格）。"""
    top = os.path.join(proj, "compose", "index.html")
    out, seen, queue = [], set(), [top]
    while queue:
        path = queue.pop(0)
        rp = os.path.realpath(path)
        if rp in seen or not os.path.exists(path):
            continue
        seen.add(rp)
        text = open(path, encoding="utf-8", errors="replace").read()
        out.append((path, text))
        base = os.path.dirname(path)
        for m in _SUB_COMP_SRC_RE.finditer(text):
            queue.append(os.path.normpath(os.path.join(base, m.group(1))))
    return out


def timeline_registration_errors(html, file_label):
    """⑥ 时间轴注册门：合成根既没声明 data-no-timeline（主动放弃时间轴），也没有真
    window.__timelines[id] 注册 → HyperFrames 渲染机会原地轮询时间轴就绪最多 45s，
    再判定 sub_timeline_readiness_timeout 硬失败（strict 模式）。独立于④号 gsap 供给
    纪律门——那道门只在 html 已经提到 gsap/timeline 时才触发，管不到"压根没提时间轴"
    的合成（dvorak-office 实测复现：零 <script>，1543/1543 帧抓完后才在 strict 模式
    硬退，早前输出已打印 missing_timeline_registry / missing_data_no_timeline 两条
    可静态预判的提示）。见 skills/hyperframes-core →
    references/minimal-composition.md + references/sub-compositions.md。"""
    if not html:
        return []
    root_tag = comp_id = None
    for m in _ROOT_TAG_RE.finditer(html):
        tag_text = m.group(0)
        if "data-composition-src" in tag_text:
            continue          # 宿主里指向子合成的 host slot，不是该文件自己的根
        root_tag, comp_id = tag_text, m.group(1)
        break
    if root_tag is None:
        return []             # 找不到可判定的合成根，不在本门管辖（如纯局部片段）
    if "data-no-timeline" in root_tag or _TIMELINE_ASSIGN_RE.search(html):
        return []
    return [f"compose [{comp_id}]（{file_label}）missing_data_no_timeline：既没有 "
            f"window.__timelines[\"{comp_id}\"] 注册，也没有 data-no-timeline 声明——"
            f"HyperFrames 会为它轮询时间轴就绪最多 45s 才判定 sub_timeline_readiness_timeout "
            f"硬失败（渲染机原话：missing_timeline_registry / missing_data_no_timeline）。"
            f"Fix：在该合成根注册 window.__timelines[\"{comp_id}\"] = "
            "gsap.timeline({ paused: true })（或对应 runtime 的等效登记）；"
            "若该合成本就没有时间轴，给根元素加 data-no-timeline。"]


def main():
    proj = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "."
    html_path = os.path.join(proj, "compose", "index.html")
    errors, warns = [], []

    html = open(html_path, encoding="utf-8").read() if os.path.exists(html_path) else ""

    # ① woff2 纪律：任何 @font-face 的 src 只有 local(...) 而无 url(...) = 违规
    if html:
        for m in re.finditer(r"@font-face\s*\{([^}]*)\}", html):
            body = m.group(1)
            if "src:" in body and "local(" in body and "url(" not in body:
                fam = re.search(r'font-family:\s*["\']?([^;"\']+)', body)
                errors.append(f"woff2 纪律违规：@font-face 用 local() 系统字体承担 [{fam.group(1) if fam else '?'}]（渲染机会 font-kit 兜底→换行漂移）。改自带 woff2。")
        # 兜底：font-family 栈里出现常见 macOS 系统字体名（PingFang/Songti/SF Mono/Heiti）且未声明为 woff2 @font-face
        declared = set(re.findall(r'@font-face\s*\{[^}]*font-family:\s*["\']?([^;"\'{]+)["\']?[^}]*url\(', html))
        declared = {d.strip() for d in declared}
        for fam in re.findall(r'font-family:\s*([^;{}]+)[;}]', html):
            for sysf in ("PingFang", "Songti", "Heiti", "STHeiti", "Yuanti"):
                if sysf in fam and not any(sysf in d for d in declared):
                    warns.append(f"font-family 栈含系统字体 '{sysf}'（{fam.strip()[:60]}）——确认它只作 woff2 之后的末位兜底，不是主字体。")

    # ② 时效词：旁白/脚本里的相对时间词，出厂前须复核仍准确
    text = ""
    for p in (os.path.join(proj, "audio", "sections.json"),):
        if os.path.exists(p):
            try: text += json.load(open(p)).get("fulltext", "")
            except Exception: pass
    sm = os.path.join(proj, "script.md")
    if os.path.exists(sm):
        text += open(sm, encoding="utf-8").read()
    TIMEWORDS = ["昨天","今天","明天","前天","后天","昨日","今日","刚刚","刚才","眼下","这两天","这几天","本周","上周","下周","这个月","上个月","最近","日前","近日","目前","如今","现如今","today","yesterday","this week","last week"]
    hit = sorted({w for w in TIMEWORDS if w in text})
    if hit:
        warns.append(f"时效词命中 {hit}——48h 窗口内发布仍准确？出厂前逐个复核，或换绝对日期。")

    # ③ docsrc / 脚注压容器边框（启发式，针对案卷卡这类结构）
    if html:
        db = re.search(r"\.docbody\s*\{([^}]*)\}", html)
        ds = re.search(r"\.docsrc\s*\{([^}]*)\}", html)
        if db and ds and "border" in db.group(1):
            def px(block, key):
                m = re.search(rf"{key}:\s*(\d+)px", block)
                if m: return int(m.group(1))
                mi = re.search(r"inset:\s*(\d+)px", block)
                return int(mi.group(1)) if (mi and key in ("top","bottom","left","right")) else None
            frame_bottom = px(db.group(1), "bottom")
            ds_bottom = px(ds.group(1), "bottom")
            fs = re.search(r"font-size:\s*(\d+)px", ds.group(1))
            ds_fs = int(fs.group(1)) if fs else 28
            if frame_bottom is not None and ds_bottom is not None:
                # 脚注顶 ≈ ds_bottom + 行高(≈fs*1.5)；须低于内框底边(frame_bottom)才不压线
                if ds_bottom + ds_fs * 1.5 > frame_bottom:
                    errors.append(f".docsrc 脚注(bottom {ds_bottom}px + 行高≈{int(ds_fs*1.5)}px)顶过了 .docbody 内框底边({frame_bottom}px)——压边框线。加大 .docbody bottom 或降低 .docsrc。")

    # ④ GSAP 供给纪律：用了 gsap / 注册了 __timelines，就必须自带在盘的真 gsap.min.js
    #    或内联实现"生命周期全表"的 fallback shim。渲染机 seek 驱动会调 timeScale()/
    #    invalidate()/eventCallback() 等，手搓 shim 漏一个 → capture 阶段 [PAGEERROR]
    #    …is not a function → rc=1。见 skills/stages/composing-video/references/gsap-fallback-shim.md。
    if html and (("gsap.timeline(" in html) or ("window.__timelines" in html)
                 or re.search(r"\bgsap\.", html)):
        real_gsap = bool("GreenSock" in html or re.search(r"GSAP\s*3\.", html))  # 真 gsap 被内联
        for m in re.finditer(r'<script[^>]+src=["\']([^"\']*gsap[^"\']*\.js)["\']', html, re.I):
            if os.path.exists(os.path.join(proj, "compose", m.group(1).lstrip("/"))):
                real_gsap = True
        if not real_gsap:
            # 依赖内联实现——要么完整 shim，要么 gsap 根本没提供
            REQUIRED = ["seek", "totalTime", "timeScale", "pause", "paused", "play",
                        "resume", "restart", "kill", "invalidate", "eventCallback",
                        "progress", "duration"]
            if not re.search(r"window\.gsap\s*=", html):
                errors.append("compose 用了 gsap 但既没自带在盘的 assets/gsap.min.js（渲染机 404/undefined），"
                              "也没内联 fallback shim。首选自带真 GSAP："
                              "cp assets/gsap.min.js <proj>/compose/assets/；"
                              "或整块抄 skills/stages/composing-video/references/gsap-fallback-shim.md。")
            else:
                missing = [k for k in REQUIRED if not re.search(r"\b" + k + r"\b\s*[:=(]", html)]
                if missing:
                    errors.append("手搓 window.gsap shim 漏实现渲染机 seek 驱动会调的生命周期方法："
                                  + " / ".join(missing) + "——缺任一即 [Browser:PAGEERROR] …is not a function → "
                                  "capture rc=1。首选自带真 gsap.min.js；坚持 shim 则按 "
                                  "references/gsap-fallback-shim.md 补全（如 timeScale(v){return arguments.length?this:1}）。")

    # ⑤ document 声部工艺：voice=document 镜必须走文件精读 chrome（.docbody），不能退化成
    #    纯文字卡（§5 本包核心/§6 头号反模式；ai-privacy-news 事故）。交叉核验 IR 声部 ×
    #    compose 工艺——见 producer/hooks/pre.py 门5c。
    fj = os.path.join(proj, "film.json")
    if html and os.path.exists(fj):
        try:
            _repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            if _repo not in sys.path:
                sys.path.insert(0, _repo)
            from producer.hooks import pre as _pre
            film = json.load(open(fj, encoding="utf-8"))
            pack = (film.get("meta") or {}).get("style_pack")
            cpath = os.path.join(_repo, "contracts", "styles", f"{pack}.contract.json")
            contract = json.load(open(cpath, encoding="utf-8")) if os.path.exists(cpath) else {}
            for v in _pre.document_craft(film.get("shots") or [], html, contract):
                errors.append(v["message"])
        except Exception as e:
            warns.append(f"document 声部工艺门未运行（{type(e).__name__}: {str(e)[:80]}）"
                         "——人工核 voice=document 镜是否走了 .docbody 文件精读")

    # ⑥ 时间轴注册门：见 timeline_registration_errors 文档字符串。独立于④号 gsap 门
    #    （那道门只在 html 提到 gsap/timeline 时才触发），覆盖 compose/index.html 本身 +
    #    它（递归）经 data-composition-src 引用的全部子合成文件。
    for _comp_path, _comp_html in discover_composition_files(proj):
        errors.extend(timeline_registration_errors(
            _comp_html, os.path.relpath(_comp_path, proj)))

    print(f"=== kuleshov-lint: {proj} ===")
    for w in warns: print(f"  ⚠️  WARN  {w}")
    for e in errors: print(f"  ❌  ERROR {e}")
    if not errors and not warns: print("  ✅ 全过")
    elif not errors: print(f"  ✅ 无 error（{len(warns)} 条 warning 待人工确认）")
    sys.exit(1 if errors else 0)

if __name__ == "__main__":
    main()
