#!/usr/bin/env bash
# KuleshovAgent 环境引导（幂等，可重复跑）——独立仓版（spec v2 §12.3 验收第 1 条）。
# 一台没有母仓的干净机器：本仓 clone + python3.12 + ffmpeg/ffprobe + codex CLI + curl +
# 按 .env.example 配好的 .env，一条命令完成引导（含活体能力预检）。
set -euo pipefail
export LC_ALL="${LC_ALL:-C.UTF-8}"
cd "$(dirname "$0")/.."

PY="${KULESHOV_PYTHON:-$(command -v python3.12 || command -v python3)}"

# 变量后紧跟中文必须 ${...} 花括号定界：macOS 系统 bash 3.2 在 UTF-8 locale 下
# 会把 $PWD 后那个全角"）"的首字节吞进变量名（→ set -u 报 "PWD…: unbound variable"），
# ${PWD} 显式定界可绕过（与 bash 版本/locale 无关）。
echo "== KuleshovAgent bootstrap（仓根: ${PWD}）"

[ -x "$PY" ] || { echo "✗ python3.12 缺席（export KULESHOV_PYTHON 指定）"; exit 1; }
[ -f .env ]  || { echo "✗ .env 缺席——按 .env.example 配置密钥（本仓自持，不再软链母仓）"; exit 1; }

# 1. venv + 依赖 + vendored film-ir（本仓独立版本化）
if [ ! -x runtime/.venv/bin/python ]; then
  "$PY" -m venv runtime/.venv && echo "✓ venv 新建"
fi
runtime/.venv/bin/pip -q install jsonschema numpy pytest && echo "✓ 依赖就位（jsonschema/numpy/pytest）"
# 字幕强制对齐（caption_align 最高优先级门）跨平台底座：faster-whisper（CTranslate2，CPU 可跑，
# 首次转写自动下模型）。Apple Silicon 上 mlx_whisper 更快、whisper.cpp+模型亦可，均为可选加速。
runtime/.venv/bin/pip -q install faster-whisper >/dev/null 2>&1 \
  && echo "✓ 字幕对齐器就位（faster-whisper 跨平台基线）" \
  || echo "⚠ faster-whisper 安装失败（网络？）——caption_align 门将 fail 直到装上或设 whisper.cpp 模型"
runtime/.venv/bin/pip -q install -e ir/ && echo "✓ film-ir（vendored）已安装：$(runtime/.venv/bin/kuleshov-ir --help 2>&1 | head -1 | cut -c1-40)..."

mkdir -p projects

# 2. 外部工具在场性
command -v codex >/dev/null || { echo "✗ codex CLI 缺席：npm install -g @openai/codex"; exit 1; }
echo "✓ codex $(codex --version)"
command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null || { echo "✗ ffmpeg/ffprobe 缺席"; exit 1; }
command -v curl >/dev/null || { echo "✗ curl 缺席"; exit 1; }
[ -f runtime/codex-home/config.toml ] || { echo "✗ runtime/codex-home/config.toml 缺席（应随仓提交）"; exit 1; }

# 3. 母仓运行依赖清零自检（独立性验收前置检查，§12.3）
# 排除自检脚本自身（bootstrap.sh / ci_guards.sh 成段带这些哨兵字符串是合法的，
# 与 tools/ci_guards.sh 门2同口径），否则清洁机器首跑即被自己的哨兵误伤。
if grep -rn --include='*.py' --include='*.sh' -e '~/kuleshov' -e 'KULESHOV_MOTHER' -e 'Path.home() / "kuleshov"' \
     agent producer director tools runtime/*.sh runtime/*.py 2>/dev/null \
     | grep -v bootstrap.sh | grep -v 'tools/ci_guards.sh'; then
  echo "✗ 仍有母仓运行时路径（上方命中行）——独立性违约"; exit 1
fi
echo "✓ 母仓运行依赖零命中"

# 4. Skill Registry 构建（风格包双件套校验）
runtime/.venv/bin/python tools/build_skill_registry.py && echo "✓ skills/registry.json 已构建"

# 5. 活体预检（真调网关列模型，不是看 env 有值）
runtime/.venv/bin/python -c "
import sys; sys.path.insert(0, '.')
from producer import capabilities
caps = capabilities.probe()
bad = [k for k, v in caps['capabilities'].items() if v['status'] == 'missing']
for k, v in caps['capabilities'].items():
    print(f\"  {v['status']:8s} {k}\")
sys.exit(1 if any(k in ('director_llm', 'film_ir_cli') for k in bad) else 0)
" && echo "✓ 能力预检通过" || { echo "✗ 关键能力缺失（director_llm/film_ir_cli）"; exit 1; }

echo "== bootstrap 完成。"
echo "   测试：runtime/.venv/bin/python -m pytest ir/tests/ tests/"
echo "   跑片：runtime/.venv/bin/python runtime/run_e2e.py produce briefs/<brief>.json"
