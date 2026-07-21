"""APIhub adapter（时事新闻素材层——检索/实拍闭环的第三层）。

母仓知识包：produce/references/footage-sourcing.md（含 provenance/license 登记工序）。
认证：API_HUB_TOKEN（.env）。核心链：youtube_search → video_download。

来源分层铁律（禁顶替——每层的叙事角色不同）：
- Pexels/Pixabay：**只做纯空镜氛围**（API key 均在 .env）
- archive.org / Wikimedia Commons 公有领域：叙事/证据位
- APIhub 新闻：时事新闻位；broadcast-risk 素材 ≤3s 闪切 + 告知用户

空镜池五铁律（uk-argentina 片实证）：一素材全片一次（断言）/ 关键素材按段 RESERVE /
时代·地点错位过滤 / 素材窗尾留 0.8s 防暗尾 / 轨道零缝隙。

Producer 化要点：下载素材必须登记资产注册表（origin/source_id/url/license/sha256 +
selected/rejected 状态），镜头只引用 asset_id——五片实验的资产模型缺口（roadmap #5）。

注意：APIhub ≠ new-api 网关（Codex 曾把两者混为一谈写错汇报）——APIhub 是新闻素材 MCP，
TTS/评委走的是 new-api.neodrop.ai。
"""

ENV_TOKEN = "API_HUB_TOKEN"
MOTHER_KNOWLEDGE = "~/kuleshov/.claude/skills/produce/references/footage-sourcing.md"
