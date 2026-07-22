#!/usr/bin/env bash
# KuleshovAgent 环境引导（幂等，可重复跑）。
# 由来：2026-07-22 夜跑翻车——全新 checkout 缺 .venv/styles/.env（都是 gitignored 环境件），
# 两个无人值守 session 各自手工重建。环境重建必须是一条命令，不是口口相传。
set -euo pipefail
cd "$(dirname "$0")/.."

MOTHER="${KULESHOV_MOTHER:-$HOME/kuleshov}"
PY="${KULESHOV_PYTHON:-/opt/homebrew/bin/python3.12}"

echo "== KuleshovAgent bootstrap（仓根: $PWD，母仓: $MOTHER）"

[ -d "$MOTHER/styles" ] || { echo "✗ 母仓不存在或无 styles/: $MOTHER（export KULESHOV_MOTHER 指定）"; exit 1; }
[ -f "$MOTHER/.env" ]   || { echo "✗ 母仓 .env 缺席（凭据表）"; exit 1; }
[ -x "$PY" ]            || { echo "✗ python3.12 不在 $PY（export KULESHOV_PYTHON 指定）"; exit 1; }

# 1. 软链（合同门从项目目录向上找 styles/，断链=合同静默跳过，预检会拦）
ln -sfn "$MOTHER/styles" styles && echo "✓ styles -> $MOTHER/styles"
ln -sfn "$MOTHER/.env" .env     && echo "✓ .env   -> $MOTHER/.env"
mkdir -p projects

# 2. venv + 依赖
if [ ! -x runtime/.venv/bin/python ]; then
  "$PY" -m venv runtime/.venv && echo "✓ venv 新建"
fi
runtime/.venv/bin/pip -q install jsonschema numpy && echo "✓ 依赖就位（jsonschema/numpy）"

# 3. 外部工具在场性
[ -x "$MOTHER/film-ir/.venv/bin/kuleshov-ir" ] || { echo "✗ 门禁内核 kuleshov-ir 缺席（母仓 film-ir/.venv 未建？）"; exit 1; }
echo "✓ kuleshov-ir $($MOTHER/film-ir/.venv/bin/kuleshov-ir --help 2>&1 | head -1 | cut -c1-40)..."
command -v codex >/dev/null || { echo "✗ codex CLI 缺席：npm install -g @openai/codex"; exit 1; }
echo "✓ codex $(codex --version)"
command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null || { echo "✗ ffmpeg/ffprobe 缺席"; exit 1; }
[ -f runtime/codex-home/config.toml ] || { echo "✗ runtime/codex-home/config.toml 缺席（应随仓提交）"; exit 1; }

# 4. 活体预检（真调网关列模型，不是看 env 有值）
runtime/.venv/bin/python -c "
import sys; sys.path.insert(0, '.')
from producer import capabilities
caps = capabilities.probe()
bad = [k for k, v in caps['capabilities'].items() if v['status'] == 'missing']
for k, v in caps['capabilities'].items():
    print(f\"  {v['status']:8s} {k}\")
sys.exit(1 if any(k in ('director_llm', 'film_ir_cli') for k in bad) else 0)
" && echo "✓ 能力预检通过" || { echo "✗ 关键能力缺失（director_llm/film_ir_cli）"; exit 1; }

echo "== bootstrap 完成。跑片：runtime/.venv/bin/python runtime/run_e2e.py produce briefs/<brief>.json"
