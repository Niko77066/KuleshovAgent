"""Director 阶段任务卡（四段式：目标/上下文/约束/完成条件）+ 输出 schema。

任务卡原则（调研共识）：单一明确目标、传路径不传全文、显式禁区、
结构化完成条件。品味底线在 ROLE.md（每会话注入一次），这里只放阶段特定内容。
"""

from __future__ import annotations

import json

# ---------------------------------------------------------------- 输出 schema（codex --output-schema）

SCHEMA_SUBMIT_ASSET = {
    "type": "object", "additionalProperties": False,
    "required": ["type", "film", "task_id", "artifacts"],
    "properties": {
        "type": {"type": "string", "const": "submit_asset"},
        "film": {"type": "string"},
        "task_id": {"type": "string"},
        "artifacts": {"type": "array", "items": {"type": "string"}, "minItems": 1},
        "qc_claims": {"type": "object", "additionalProperties": True},
    },
}

SCHEMA_PATCH_IR = {
    "type": "object", "additionalProperties": False,
    "required": ["type", "film", "ops", "reason"],
    "properties": {
        "type": {"type": "string", "const": "patch_ir"},
        "film": {"type": "string"},
        "ops": {"type": "array", "minItems": 1, "items": {
            "type": "object", "additionalProperties": True,
            "required": ["op", "path"],
            "properties": {"op": {"type": "string", "enum": ["set", "append", "insert", "remove"]},
                           "path": {"type": "string"}}}},
        "reason": {"type": "string"},
    },
}

SCHEMA_STORYBOARD = {
    "type": "object", "additionalProperties": False,
    "required": ["type", "film", "shots"],
    "properties": {
        "type": {"type": "string", "const": "storyboard_proposal"},
        "film": {"type": "string"},
        "shots": {"type": "array", "minItems": 1, "items": {
            "type": "object", "additionalProperties": True,
            "required": ["id", "intent", "provider", "duration_s"],
            "properties": {
                "id": {"type": "string"},
                "intent": {"type": "string"},
                "provider": {"type": "string", "enum": ["hyperframes", "seedance", "image_motion", "avatar", "footage", "collage_broll"]},
                "voice": {"type": "string"},
                "traits": {"type": "object", "additionalProperties": True},
                "duration_s": {"type": "number"},
                "voice_ref": {"type": "string"},
                "framing": {"type": "string"},
                "motion": {"type": "string"},
                "static_class": {"type": "boolean"},
                "group_ref": {"type": "string"},
                "anchor_refs": {"type": "array", "items": {"type": "string"}},
                "reason": {"type": "string"}}}},
        "shot_groups": {"type": "array", "items": {
            "type": "object", "additionalProperties": True,
            "required": ["id", "shots"],
            "properties": {"id": {"type": "string"},
                           "shots": {"type": "array", "items": {"type": "string"}},
                           "duration_planned_s": {"type": "number"},
                           "seam_out": {"type": "string", "enum": ["tail_relay", "hard_cut", "transition", "none"]}}}},
        "overlays": {"type": "array", "items": {"type": "object",
                                                 "additionalProperties": True}},
        "edit": {"type": "object", "additionalProperties": True},
    },
}


# ---------------------------------------------------------------- 任务卡

def route_card(topic: str, audience: str, format_: str, packs_digest: str) -> str:
    return f"""目标：为一个新片选题推荐风格包（你只推荐，最终选择权在用户）。
选题：{topic}
受众：{audience}
片型：{format_}
可用风格包（名称 + playbook 摘要）：
{packs_digest}
约束：从"这个选题的气质、受众的语境、片型的节奏"三个轴给判断；如果没有一个包合适，
如实说 none 并给一句理由（宁缺毋滥——错配风格包的返工成本远高于新建一个包）。
完成条件：最终回复只输出 JSON：
{{"recommended": "<包名或 none>", "reason": "<两三句给用户看的推荐理由>",
 "runner_up": "<次选包名或 none>", "runner_up_reason": "<一句话>"}}"""

def research_card(film: str, dry_run: bool) -> str:
    debt = ("\n【dry-run 口径】当前沙箱无网络：允许用你的既有知识写事实，每条出处标 "
            "`[DEBT-unverified]` 前缀 + 你记忆中的来源；正式生产会重跑联网校验。"
            if dry_run else
            "\n事实必须真实检索核验（curl 可用），禁止编造出处。")
    return f"""目标：为影片 {film} 建立事实底座。
上下文：读 ./brief.md（选题、受众、片型）。
约束：5–10 条核心事实，每条带出处 URL 与获取日期；宁可少说一件事，不说一件没根据的事；
news_recap 片型加时效戳。{debt}
完成条件：写 ./research.md，事实编号 F01…F10，每条一行结论 + 出处行；
最终回复输出 submit_asset JSON（task_id="research"，artifacts=["research.md"]）。"""


def blueprint_card(film: str, target_duration_s: float, char_budget: str) -> str:
    return f"""目标：为 {film} 写定稿剧本（结构 + 逐节旁白），这是三处全局屏障的第一处，由你单上下文完成。
上下文：./brief.md、./research.md（事实主张必须回链 F 编号）。
约束：But/Therefore 叙事链禁 And-then 流水账；开头 3 秒必须有钩子；时长目标 ~{target_duration_s:.0f}s
（字数预算：{char_budget}，超预算砍内容不掺水）；每节旁白平实克制禁表演腔；
每 8–10 秒一次视觉变化的空间要在结构里留出来。
完成条件：
1. 写 ./script.md（结构说明 + 分节剧本，节 id 用 sec01…secNN，每节标事实引用与重音词）；
2. 写 ./script/narration.json：[{{"id":"sec01","text":"<该节旁白纯文本>"}}, …]（TTS 直接吃它，
   禁 markdown/舞台指示混入 text）；
3. 最终回复输出 submit_asset JSON（task_id="blueprint"，artifacts=["script.md","script/narration.json"]）。"""


def script_card(film: str, style_pack: str) -> str:
    return f"""目标：剧本已定稿。现在提交 IR 补丁：旁白条目 + 3 个 hero-frame 锚点提案（品味门在铺开生产前采样最大方差决策）。
上下文：./script.md、./script/narration.json；风格包 {style_pack}（读 ../../skills/styles/{style_pack}/SKILL.md 与 ../../contracts/styles/{style_pack}.contract.json 了解视觉语言）。
约束：hero frame 是全片视觉承诺的 3 张定调帧（风格锚，不是分镜）；prompt 写进 anchors[].intent，
遵守风格包美学；锚点静帧禁一切文字数字（文字走叠层）。你无直写权——只提交补丁提案。
完成条件：最终回复输出 patch_ir JSON，ops 恰好为：
1. {{"op":"set","path":"audio.voiceover","value":{{"text_prompt_file":"script/narration.json","voice_profile":"<音色意图一句话>","status":"planned"}}}}
2–4. 三条 {{"op":"append","path":"anchors","value":{{"id":"hero01|hero02|hero03","type":"style_frame","intent":"<英文 imagegen prompt，含风格包视觉语言>","status":"planned"}}}}"""


def storyboard_card(film: str, timeline_json: str, style_pack: str,
                    providers: list[str], verdict_feedback: str | None = None) -> str:
    fb = f"\n\n上一版被 Producer 裁决拒绝，violations 如下（修订后重交，不写辩护文）：\n{verdict_feedback}" if verdict_feedback else ""
    return f"""目标：全局分镜定稿（第三处全局屏障，单上下文完成）——逐镜来源路由提案。
上下文：音频时间线（真实时钟，视觉必须对齐它）：
{timeline_json}
风格包 {style_pack}：先读 ../../contracts/styles/{style_pack}.contract.json（声部下限/占比是机器硬门）与 ../../skills/styles/{style_pack}/SKILL.md。
可用 provider（能力预检实测，路由到别的直接被拒）：{providers}。
约束：镜头 id 语义命名（s01_hook 式）；每镜 duration_s 之和 = 音频总时长（±0.5s，Producer 硬校验）；
seedance 镜头按**镜头价值**在 traits 里声明 seedance_tier：决定成片上限的镜头（hook/hero/
情绪特写/产品质感）= "quality"，一般叙事镜头 = "fast"，普通过场 = "mini"——不要全片一个档；
**seedance/collage 镜头必须在 traits.engine_prompt 里写引擎提示词**——先读知识包
../../skills/stages/generating-shot-motion/references/seedance.md 的"提示词纪律"节：英文、摄影术语
（dolly/tracking/rack focus…）、每镜一个主动作+一个运镜、写"什么在动镜头怎么动"禁静态场景
描述、组装类配 "PACED EVENLY ACROSS THE ENTIRE CLIP" 且 duration 要 10s、锚点用 @Image1 引用
（顺序=anchor_refs 顺序）、外观描述禁与锚点冲突、禁文字数字 logo 入画。
intent/motion 是给人读的中文意图，engine_prompt 是给引擎的英文指令——两者都要有，职责不同；
voice 字段填合同声部名；voice_ref 填所属节 id；seedance 镜头必须归组（≤15s、≤5 镜/组，组时长和=音频总长口径）
并在 shot_groups 里声明接缝 seam_out（词表：tail_relay=尾帧接力续动作 / hard_cut / transition / none）；static_class 如实标注（成片实测会反查，
谎标是五片实验翻车根因）；连续静态镜 ≤2（防幻灯片化）；transitions 词汇 ≤4 种写进 edit；
每 8–10s 一次视觉变化。
完成条件：最终回复输出 storyboard_proposal JSON（含 shots、需要时 shot_groups、edit）。{fb}"""


def anchors_card(film: str, shots_brief: str) -> str:
    return f"""目标：为分镜里引用锚点的镜头提交锚点补丁提案（一致性问题在便宜的图像阶段解决）。
上下文：当前分镜镜头概要：
{shots_brief}
约束：锚点类型按需（style_frame/keyframe/prop）；intent 写成完整英文 imagegen prompt；
禁文字数字入图；已有 hero01–03 是风格锚可直接被 anchor_refs 引用，不必重复创建。
完成条件：最终回复输出 patch_ir JSON：为每个新锚点 append anchors 条目
（id/type/intent/status="planned"）；若分镜无需新锚点，提交一条
{{"op":"set","path":"anchors[hero01].note","value":"reused as global style anchor"}} 的空转补丁。"""


def compose_card(film: str, timeline_json: str, shots_json: str) -> str:
    return f"""目标：写 HyperFrames composition（compose/index.html），把已烘焙 clip、旁白、字幕组装成片。
上下文：
- 时间线（真实时钟）：{timeline_json}
- 镜头与产物：{shots_json}
- 素材已由制片预置到 compose/assets/media/（旁白 voiceover.mp3 + 各镜 clip），
  woff2 字体在 compose/assets/fonts/——一律用相对路径引用；
- **先读框架契约**：../../skills/stages/composing-video/references/hyperframes.md（组成结构、
  data-* 时序属性、确定性渲染规则）；
- **参考样例**（已出厂真片的 composition，抄结构不抄内容）：
  ../../golden/compositions/openai-78m-logs/index.html（9:16 竖屏）。
约束：一切挂载时间从 timeline 派生禁手写魔法秒数；@font-face 只用 assets/fonts 的 woff2，
禁 local() 系统字体承担正文/标题（渲染机字宽漂移）；<video> 必须 muted；转场词汇 ≤4；
字幕 ≤16 字/行、按句读切分挂 timeline 节区间。
完成条件：compose/index.html 落盘且引用的每个资产文件真实存在（逐一自查）；
最终回复输出 submit_asset JSON（task_id="compose"，artifacts=["compose/index.html"]）。"""


def triage_card(film: str, failures: str) -> str:
    return f"""目标：review 门禁出现失败，做失败归因并给修改方案（你只归因与提案，不放行）。
失败清单：
{failures}
完成条件：最终回复输出 submit_asset JSON（task_id="triage"，artifacts=[]，
qc_claims 里写 {{"attribution": "<归因>", "plan": "<修改方案>"}}）。"""


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1)
