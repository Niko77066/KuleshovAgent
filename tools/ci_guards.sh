#!/usr/bin/env bash
# 临交付静态护栏（无 Python 依赖，本地/CI 同一份）——把 2026-07-23 那轮交付前体检
# 踩到的失败类固化成回归门。纯 grep 快检：合并冲突、母仓依赖、死引用、崩点反模式。
# 用法：bash tools/ci_guards.sh   （在仓根跑；命中任一门即非零退出）
# 重活（pytest / 风格包 registry 漂移）在 .github/workflows/ci.yml 里另跑，需 venv。
set -uo pipefail
cd "$(dirname "$0")/.."

FAIL=0
note() { printf '  %s\n' "$1"; }
fail() { printf '✗ %s\n' "$1"; FAIL=1; }
pass() { printf '✓ %s\n' "$1"; }

# 源码扫描范围（避开生成态/依赖/跑片产物；这些要么 gitignore 要么不该被门管）
SRC=(agent producer director judge runtime tools ir/src skills docs
     README.md CLAUDE.md agent-manifest.yaml .env.example)
scan() {  # scan <extended-regex> ；命中行打印，返回是否命中
  grep -rnE "$1" "${SRC[@]}" 2>/dev/null | grep -v '/.venv/' | grep -v '__pycache__'
}
scanF() { # scanF <fixed-string>
  grep -rnF -- "$1" "${SRC[@]}" 2>/dev/null | grep -v '/.venv/' | grep -v '__pycache__'
}

echo "== 门1：合并冲突标记 =="
# 只查 <<<<<<< / >>>>>>>（近零误报）；单独的 ======= 在 markdown 里合法，不查
if hits=$(scan '^(<<<<<<<|>>>>>>>)'); then
  [ -n "$hits" ] && { fail "发现未解决的合并冲突标记："; echo "$hits"; } || pass "无冲突标记"
else pass "无冲突标记"; fi

echo "== 门2：母仓运行依赖零命中（独立仓验收，spec v2 §12.3）=="
# 与 runtime/bootstrap.sh 同口径：只查可执行代码（*.py/*.sh），不查 docs——文档里成段
# 描述"已删除母仓路径"是合法的（迁移表/验收标准），不是运行时依赖。自检脚本自身不算。
if hits=$(grep -rnE --include='*.py' --include='*.sh' \
            '~/kuleshov|KULESHOV_MOTHER|Path\.home\(\) / "kuleshov"' \
            agent producer director judge runtime tools ir/src 2>/dev/null \
          | grep -v '/.venv/' | grep -v 'runtime/bootstrap.sh' | grep -v 'tools/ci_guards.sh'); then
  [ -n "$hits" ] && { fail "仍有母仓运行时路径："; echo "$hits"; } || pass "母仓依赖零命中"
else pass "母仓依赖零命中"; fi

echo "== 门3：死引用防回归（2026-07-23 交付前体检清除，禁再引入）=="
# MOONSHOT_*：K3 运行时实读的是 KIMI_*，MOONSHOT_ 全仓无代码消费 → 死键，干净机器照它填会哑火
# gemini-3.1-pro-preview：代码里不存在的模型 ID（评委链早已换 gpt-5.6-sol 抽帧 → gemini-3.5-flash）
DEAD=("MOONSHOT_" "gemini-3.1-pro-preview")
dead_hit=0
for d in "${DEAD[@]}"; do
  if hits=$(scanF "$d" | grep -v 'tools/ci_guards.sh'); then
    [ -n "$hits" ] && { fail "死引用 '$d' 又出现（见下），换用现行键名/模型："; echo "$hits"; dead_hit=1; }
  fi
done
[ "$dead_hit" = 0 ] && pass "无已知死引用"

echo "== 门4：模型输出 JSON 解析崩点反模式（Finding 1 同类）=="
# 贪婪 re.search(r"{.*}") + json.loads 遇"散文+JSON/多花括号"抛 ValueError，会穿透 toolface
# 只接 GatewayError/RuntimeError 的兜底 → 炸主循环。统一走 judge._extract_json（括号配平）。
if hits=$(scanF 're.search(r"\{.*\}"' | grep -v 'tools/ci_guards.sh'); then
  [ -n "$hits" ] && { fail "贪婪 JSON 正则（改走 judge._extract_json 稳健解析）："; echo "$hits"; } || pass "无贪婪 JSON 正则崩点"
else pass "无贪婪 JSON 正则崩点"; fi

echo
[ "$FAIL" = 0 ] && echo "== ci_guards 全绿 ==" || echo "== ci_guards 命中，见上 =="
exit "$FAIL"
