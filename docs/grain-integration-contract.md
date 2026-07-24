# grain 对接契约备忘（produce 作业面 v1）

> 状态：**草案，待人评审**（2026-07-23）。评审通过前 grain 侧不得据此开工。
> 对接模型已拍板：**模型 A —— grain 侧写薄 TS 胶水调本仓能力，本仓 Python 本体一行不动**。
> 接缝是语言无关的 CLI/JSON 契约，不是进程内共享 runtime；"两边都用 codex"与对接无关。
> 本备忘只覆盖 **produce（整条出片）作业面**。IR 四动词（`kuleshov-ir` CLI）已是
> JSON stdout 契约（ir/DESIGN.md §1.5），grain 直接用，不在此重复。

## 0. 设计原则

1. **语义契约绑定在 envelope / 退出码 / error code 三层，不绑死传输方式**。
   CLI 子进程是 v1 传输层；HTTP / MCP 皮是同一个 envelope 换壳（DESIGN.md §0
   "按需再包 HTTP/MCP 皮"），届时 envelope 字段与 code 表原样复用。
2. **produce 是长时·有状态·花钱作业**，契约是【异步作业】而非同步请求/响应：
   拉起 → 拿作业句柄 → 轮询/流式读进度 → 进程退出后读结果 envelope。
3. **stdout 不承载结果**。EP 主循环下挂 codex / ffmpeg / curl 子进程，stdout 天然
   会被污染；结果 envelope 唯一权威落点是 `session_dir/result.json`。
   （`--json` 模式下本仓会把人读日志全部改道 stderr，并在 fd 层把 stdout 重定向到
   stderr——真实 stdout 只在退出前写一份 envelope 副本作为便利通道；**权威仍是
   result.json**，两者不一致以 result.json 为准。）
4. 凡涉及 grain 侧内部形态的假设，一律标 **【TODO 待母仓确认】**，本仓不代拍。

## 1. 作业生命周期

```
grain                                   KuleshovAgent（本仓）
─────                                   ─────────────────────
spawn(argv, cwd=仓根)  ───────────────▶  runtime/run_e2e.py produce <brief> --json [--dry-run]
                                         ├─ 抢项目锁 projects/<film>/.produce.lock（flock，抢不到即退）
                                         ├─ 写 session/job.json {pid, argv, started_at}
读 job.json 拿 pid ◀────────────────────┤
轮询进度：                                ├─ EP 主循环跑（分钟～小时级）
  session/agent-events.ndjsonl 增量读     │    统一事件流逐条追加（§4.3 词表）
  projects/<film>/events.ndjsonl          │    账本事件（成本/门禁/阶段推进）
                                         ├─ 收束：写 session/result.json（原子写）
进程退出（退出码 0/2/3） ◀───────────────┘
读 session/result.json → 按 status/error.code 分支
  deliver      → 取 project/<final>
  needs_input  → 停车通知用户 → 补答 → resume（重跑同一命令）
  failed       → 按 error.code 决定重试/升级
```

- **作业句柄** = `{brief 路径, project 目录, pid}`。project 目录 =
  `projects/<film>/`，`<film>` 取自 brief JSON 的 `film` 字段。
- **session_dir** = `projects/<film>/session/`。
- **resume = 重跑同一条命令**。项目状态活在 film.json + 账本里（铁律：上下文压缩后
  从文件恢复，不靠记忆）；已完成的生成有幂等键（键命中且产物在盘即跳过，零重付），
  重跑只做未完成的活。**超时/失联的默认动作是 resume，不是删项目重启**——重启 =
  重复花钱。
- **作业级互斥**：同一 project 的并发重入被 `.produce.lock`（fcntl flock，裸 produce 与
  `--json` 两条入口共用同一把锁）硬拒，
  第二个进程立即以 `failed / PROJECT_BUSY` 退出，不排队不等待。盲重试因此安全：
  最坏情况是撞锁退出，不会出现双 EPLoop 打架。

## 2. 结果 envelope（`session/result.json`）

```jsonc
{
  "envelope": "produce/v1",
  "status": "deliver",                    // deliver | needs_input | failed
  "film": "ai-privacy-news",
  "project": "projects/ai-privacy-news",  // 仓根相对路径
  "final": "out/final.mp4",               // project 相对路径；仅 deliver 时在场。不内联二进制
  "dry_run": false,
  "resumed": true,                        // 本次是否续跑既有项目
  "gates": {                              // 门禁快照（只认账本，不认自报）
    "green": ["render.metrics", "loudness", "blackframe", "judge.final", "..."],
    "blocking": []                        // deliver 被挡时的缺门清单（failed/needs_input 可在场）
  },
  "ledger": {
    "cost_usd": 5.41,                     // 账本 cost 条目求和（三账 append-only）
    "runtime": "gpt56sol",                // 收束时的 EP runtime（fallback 切换在账本有 runtime_fallback 事件）
    "wallclock_s": 1873.4
  },
  "needs_input": {                        // 仅 status=needs_input 在场
    "code": "ELICITATION",                // §4 needs_input code 表
    "hint": "EP 有 2 个结构化问题待答",
    "questions": [{"id": "q1", "question": "…", "options": ["…"], "default": "…"}],
    "resume": {
      "how": "把答案写到 <project>/session/answers.json（{\"q1\": \"…\"} 按 id 键入），然后重跑同一命令",
      "cmd": ["runtime/.venv/bin/python", "runtime/run_e2e.py", "produce", "briefs/x.json", "--json"]
    }
  },
  "error": {                              // 仅 status=failed 在场
    "code": "GATEWAY_524",                // §4 错误 code 表；grain 按 code 分支，禁 parse message
    "message": "…（人读，截断到 ≤600 字符）",
    "hint": "网关多模态通道 524——检查 VPN/网关状态后 resume"
  }
}
```

字段纪律：
- `status` 三值封闭；新增语义走新 code，不加第四个 status。
- `final` 只给相对路径，产物留在 project 目录，由 grain 自取（拷走/上 CDN 是 grain 的事）。
- `gates.green` 直接来自账本 `green_gates()`——**pass 均挂证据文件**（铁律 3），
  证据在 `projects/<film>/evidence/`，grain 需要审计时按账本 gate 条目反查。
- envelope 版本升级：加字段直接加（消费方容忍未知字段）；改字段语义 bump
  `envelope: produce/v2`。

## 3. 退出码

沿用 ir/DESIGN.md §1.5 的口径，映射到作业级：

| 退出码 | 含义 | result.json |
|---|---|---|
| `0` | deliver（review 门套件全绿出厂） | status=deliver |
| `2` | needs_input（停点问人，可补答后 resume） | status=needs_input |
| `3` | failed（含被取消 CANCELLED、撞锁 PROJECT_BUSY） | status=failed |
| 其他（1 / 130 / -9 / …） | harness 级异常死亡（未走到收束路径） | **可能缺失或陈旧** |

**退出码不是成功标准**（铁律 3）：grain 侧判断顺序 = ①result.json 存在且
`job.json.started_at` 之后写入 → 信 envelope；②缺失/陈旧 → 尝试解析子进程 stdout
（fd 层隔离保证它恰是一个 envelope）；③都没有 → 按 harness 崩溃处理（默认动作：
resume）。退出码只是快速通道。

**result.json 只由持锁作业写**：`PROJECT_BUSY`（不持锁，session/ 归在跑作业所有）、
`BRIEF_INVALID` / `ENV_MISSING`（项目未知）三种早退不写 result.json，envelope 只走
stdout 副本——这是上面②存在的原因。

## 4. 错误 code 表（作业级，稳定可枚举）

### 4.1 `error.code`（status=failed）

分类纪律：code 全部**类型化派生**（异常类 / `NeedsUser.code`（抛出点标注）/
`GatewayError.status`），本仓边界与 grain 同规——**禁 parse message**，措辞变更不改分类。

| code | 来源 | grain 侧建议动作 |
|---|---|---|
| `PROJECT_BUSY` | 同 project 已有作业持锁 | 不重试；等既有作业退出 |
| `BRIEF_INVALID` | brief 缺失/非法 JSON/不合权威 schema（`schemas/brief.schema.json` 全量校验） | 修 brief，不重试 |
| `ENV_MISSING` | 预检失败：.env / venv / ffmpeg / codex / codex-home 缺席 | 跑 `runtime/bootstrap.sh` 后重试 |
| `GATEWAY_524` | **预留**：由 `GatewayError.status==524` 类型化判。当前 524 在 EP 回路内按 violations 消化不上浮，且 adapter 暂未回填 status——上浮前不会产出 | 退避后 resume |
| `PROVIDER_FAILURE` | GatewayError 逃逸到作业级（罕见——绝大多数被 toolface 拦成 violations 回喂 EP） | 看 message/账本，resume |
| `RENDER_FAILED` | **预留**：渲染失败当前在 EP 回路内消化（compose.lint 门 / violations），作业级上浮形态是 `NEEDS_USER` hint 或门禁不绿 | 看 hint；IP 不符=先修 VPN |
| `BUDGET_EXCEEDED` | **预留**：预算预留被拒当前是 violations 回喂 EP 改道，改道失败上浮为 `NEEDS_USER`（hint 带预算语境） | 提额或砍需求后 resume |
| `DELIVER_BLOCKED` | review 门绿但 deliver 门清单缺项（内部不一致） | 上报人工，勿盲 resume |
| `EP_NO_CONVERGENCE` | EP 主循环 24 轮未收束 / 连续触顶空转 | 上报人工；resume 通常无益 |
| `RUNTIME_AUTH` / `RUNTIME_TIMEOUT` / `RUNTIME_STALL` / `RUNTIME_PROCESS_EXIT` / `RUNTIME_REFUSAL` / `RUNTIME_EMPTY_OUTPUT` / `RUNTIME_LENGTH_TRUNCATION` / `RUNTIME_POLICY_DENIED` | `FAILURE_KINDS` 词表上浮（agent_runtime.py §4.3；双 runtime + fallback 都失败后到达作业级） | AUTH=修 key；TIMEOUT/STALL=resume；其余上报 |
| `CANCELLED` | 收到 SIGTERM/SIGINT，优雅收束 | 按需 resume |
| `INTERNAL` | 未分类异常（traceback 落 session/last-traceback.txt + stderr） | 上报人工，带 traceback |

### 4.2 `needs_input.code`（status=needs_input）

| code | 语义 | 补答方式 |
|---|---|---|
| `STYLE_UNSET` | brief 未写 style_pack 且未给 `--accept-style` | brief 里写死 `style_pack`，或加 `--accept-style` 接受路由推荐，重跑 |
| `ELICITATION` | EP 经 elicitation 工具提出结构化问题（含 questions 数组） | 答案按 id 写 `<project>/session/answers.json`，重跑同一命令；EP 重问时命中答案继续 |
| `CONTRACT_VIOLATION` | 合同违约候审：review 门绿但 `contract_violation` 标记在场，禁 deliver（spec §5.4） | 人工裁决（改合同带宽走 revision / 返工）后 resume |
| `NEEDS_USER` | 其余宪法级停点（3 轮修不过的门 / 预算耗尽改道 / 品味宪法冲突），hint 带原文 | 人读 hint 裁决后按指引 resume |

新 code 加进表才可用（同 IR errors.py 纪律：新增须记入本文档）。

## 5. 环境契约（拉起前的地基）

| 项 | 要求 |
|---|---|
| cwd | **本仓仓根**（run_e2e.py 内部自定位仓根，但相对路径 brief、`projects/` 落点都按仓根算） |
| 解释器 | `runtime/.venv/bin/python`（bootstrap 建的 venv，装有 vendored film-ir；**不要用系统 python**） |
| `.env` | 仓根自持，键名见 `.env.example`（EP 网关 `NEW_API_KEY`、fallback `KIMI_*`、生成通路、渲染 `FFMPEG_RENDER_HTTP_TOKEN`、OSS `AWS_*` 等）。密钥零明文入仓（spec §12.4） |
| 系统依赖 | python3.12、ffmpeg/ffprobe、codex CLI（`npm i -g @openai/codex`）、curl |
| codex-home | `runtime/codex-home/config.toml` 随仓提交，勿动 |
| 网络 | 渲染机安全组只放行出口 IP `RENDER_EGRESS_IP`（VPN 东京节点）；render_remote.sh 自查不符即失败 |
| 预检 | **拉起前跑一次 `runtime/bootstrap.sh`**（幂等，含活体能力预检——真调网关列模型，不是看 env 有值）。`--json` 皮自身另做廉价在场性预检，缺项以 `ENV_MISSING` 快速失败，不静默崩 |

## 6. 工程风险与对策（逐条正面回应）

| # | 风险 | 对策 |
|---|---|---|
| 1 | **两层时钟对不齐**：内部闸是 turn 级（1800s/turn + stall 300s + 40 工具轮/turn + 24 turn），整片 wallclock 分钟～小时级无上限承诺。client 短超时会误杀健康作业 | grain **不得**对 produce 设请求级超时。活性判据 = `agent-events.ndjsonl` mtime：静默 > 45min（内部双闸 1800s+300s 的包络）才视为可疑；届时先 SIGTERM 优雅取消再 resume，不 SIGKILL。【TODO 待母仓确认】grain 侧调度器的超时/监控机制 |
| 2 | **超时盲重试 → 双花钱 + 双 EPLoop 打架** | 三层防：①`.produce.lock` flock 互斥，第二进程立即 `PROJECT_BUSY` 退出；②默认动作 resume 而非重启，幂等键保证已完成生成零重付；③预算预留台账落盘（budget-reservations.json），中断恢复后预留不蒸发，硬顶咬得住 |
| 3 | **跨作业并发打爆网关/key 池** | `GEN_CONCURRENCY=3` 只是**单作业内**的镜头生成闸；网关并发闸与 NEW_API key 池是**跨作业共享**的。并发多个 produce 的上限必须由 **grain 侧记账控制**，本仓不做全局闸。v1 建议全局并发 = 1，实测网关余量后再放。【TODO 待母仓确认】grain 侧作业队列/记账形态 |
| 4 | **needs_input 被误判成卡死** | needs_input **永不悬挂**：`--json` 下全部 tty 交互被掐（`_route_style` 的 input() 不进入；elicitation 无答案即抛停点），进程以退出码 2 + result.json 收束。只要进程还活着就不是在等人 |
| 5 | **强杀留孤儿远程作业 + 计费** | SIGTERM/SIGINT = 优雅取消：主线程抛 JobCancelled，**当前批次（在途 + 已排队）镜头在 worker 线程跑完并逐镜落账**（settle 在 worker 内完成，executor 退出等待保证不丢账），然后杀 codex 子进程、写 `CANCELLED` envelope 退出。**已活体验证**（2026-07-23，4 镜批次 SIGTERM 中断实测）：落账 4/4、resume 幂等跳过 4/4、成本条目零增长——**零重付成立**；代价是**取消延迟 ≈ 当前批次剩余生成时长**（实测 17.9s/4 镜 stub；生产 seedance 批次为分钟级），且排队未启动的镜头也会照跑照计费（这些产物 resume 时本来就要用，钱不白花，但"取消"不是急停）。**只发一次 SIGTERM 然后等退出**——重复 SIGTERM 可能打断落账等待，等同 SIGKILL。**SIGKILL 已知风险**：①在途网关生成照常计费但产物/账目不落盘 → 幂等键不命中，resume 该镜重付；②render_http 是同步 curl（client `--max-time 600`），**无 job id、无取消 API**——杀 curl 后渲染机继续渲到完为止（服务端自弃结果）。【TODO 待母仓确认】渲染服务是否可加 job id + cancel 端点；在此之前"渲染中强杀=服务端孤儿渲染"记为已知风险 |
| 6 | **stdout 被子进程污染** | 结果不走 stdout：envelope 权威落点 result.json。`--json` 下 fd 层 dup2 把 stdout 并入 stderr（连不听话的子进程也写不进真实 stdout），退出前仅向真实 stdout 写一份 envelope 副本 |
| 7 | **错误必须可枚举 code 而非 traceback** | §4 封闭 code 表；`FAILURE_KINDS` 词表上浮为 `RUNTIME_*`；未分类异常收敛为 `INTERNAL` + traceback 落盘留证，不向 stdout 喷栈 |
| 8 | **环境契约缺失静默崩** | §5 预检两层：bootstrap 活体预检（拉起前，grain 负责）+ `--json` 皮在场性快检（`ENV_MISSING` 快速失败带 hint） |

## 7. 边界：本仓看不到的，不代拍

以下全部【TODO 待母仓确认】，契约按"传输层可替换"设计，答案不影响 §2–§4 语义层：

1. grain 那个"codex 作 runtime"测试版的实际调用面：走 CLI 子进程 / HTTP / MCP？
2. grain 要整条出片（produce 作业面）还是只要 IR 四动词（后者直接用 `kuleshov-ir` CLI）？
3. 停点由谁接：grain 的 UI/人工回路怎么呈现 questions、怎么写回 answers.json？
4. grain 侧作业队列与全局并发记账形态（§6#3）。
5. 渲染服务能否补 job id + cancel 端点（§6#5）。

## 附录 A：grain 侧薄 TS client 骨架

供 grain 仓照抄的参考实现（本仓不进 grain 仓）。零依赖 Node ≥18。
体现三态分支 + needs_input 停车补答 + resume + 活性监控；**全局并发记账由调用方自持**。

```typescript
// kuleshov-client.ts —— thin glue, v1 (CLI subprocess transport).
// 契约来源：KuleshovAgent/docs/grain-integration-contract.md（envelope: produce/v1）
import { spawn } from "node:child_process";
import { readFile, stat, writeFile } from "node:fs/promises";
import * as path from "node:path";

export type Envelope = {
  envelope: "produce/v1";
  status: "deliver" | "needs_input" | "failed";
  film: string;
  project: string;            // repo-root relative
  final?: string;             // project relative, deliver only
  dry_run: boolean;
  resumed: boolean;
  gates: { green: string[]; blocking?: string[] };
  ledger: { cost_usd: number; runtime: string; wallclock_s: number };
  needs_input?: {
    code: "STYLE_UNSET" | "ELICITATION" | "CONTRACT_VIOLATION" | "NEEDS_USER";
    hint: string;
    questions?: { id: string; question: string; options?: string[]; default?: string }[];
    resume: { how: string; cmd: string[] };
  };
  error?: { code: string; message: string; hint?: string };
};

const REPO = process.env.KULESHOV_REPO!;          // KuleshovAgent 仓根（绝对路径）
const PY = path.join(REPO, "runtime/.venv/bin/python");
const STALL_MS = 45 * 60 * 1000;                  // 契约 §6#1：>45min 无事件才算可疑

// 跨作业并发闸（契约 §6#3：GEN_CONCURRENCY=3 只是单作业内闸；
// 网关+key 池跨作业共享，全局上限由 grain 记账）。v1 = 1。
let inflight = 0;
const MAX_JOBS = 1;

export async function produce(briefPath: string, opts?: { dryRun?: boolean }): Promise<Envelope> {
  if (inflight >= MAX_JOBS) throw new Error("kuleshov job slots exhausted — queue it");
  inflight++;
  try {
    const film = JSON.parse(await readFile(path.resolve(REPO, briefPath), "utf8")).film as string;
    const project = path.join(REPO, "projects", film);
    const resultF = path.join(project, "session", "result.json");
    const eventsF = path.join(project, "session", "agent-events.ndjsonl");
    const startedAt = Date.now();

    const argv = ["runtime/run_e2e.py", "produce", briefPath, "--json",
                  ...(opts?.dryRun ? ["--dry-run"] : [])];
    const child = spawn(PY, argv, { cwd: REPO, stdio: ["ignore", "pipe", "inherit"] });
    // 注意：不设 kill-on-timeout。活性 = 事件流 mtime（内部 turn 闸 ≠ 整片时长）。
    let stdout = "";                                  // fd 层隔离保证 stdout 恰是一个 envelope 副本
    child.stdout!.on("data", (c) => { stdout += c; });

    const exited = new Promise<void>((res) => child.on("exit", () => res()));
    const watchdog = (async () => {
      while (child.exitCode === null) {
        await sleep(60_000);
        const m = await stat(eventsF).then(s => s.mtimeMs).catch(() => startedAt);
        if (Date.now() - Math.max(m, startedAt) > STALL_MS) {
          child.kill("SIGTERM");                  // 优雅取消（契约 §6#5）；绝不 SIGKILL
          return;
        }
      }
    })();
    await exited; await watchdog;

    // 铁律 3：退出码不是成功标准——判定顺序：①本次运行写的 result.json；
    // ②stdout envelope 副本（PROJECT_BUSY/BRIEF_INVALID/ENV_MISSING 只有这个）；③HARNESS_DEAD。
    const st = await stat(resultF).catch(() => null);
    if (st && st.mtimeMs >= startedAt)
      return JSON.parse(await readFile(resultF, "utf8")) as Envelope;
    try { return JSON.parse(stdout) as Envelope; } catch { /* fallthrough */ }
    return { envelope: "produce/v1", status: "failed", film, project: `projects/${film}`,
             dry_run: !!opts?.dryRun, resumed: false, gates: { green: [] },
             ledger: { cost_usd: NaN, runtime: "?", wallclock_s: NaN },
             error: { code: "HARNESS_DEAD", message: `exit=${child.exitCode}, result.json 缺失/陈旧且 stdout 非 envelope`,
                      hint: "默认动作 = resume（重跑同一命令），项目状态活在 film.json+账本" } };
  } finally { inflight--; }
}

// —— 三态处理示例 ——————————————————————————————————————————
export async function runToCompletion(briefPath: string,
    askUser: (q: NonNullable<Envelope["needs_input"]>) => Promise<Record<string, string> | null>) {
  for (let attempt = 0; attempt < 5; attempt++) {
    const r = await produce(briefPath);
    switch (r.status) {
      case "deliver":
        return path.join(REPO, r.project, r.final!);       // 产物自取；不内联二进制
      case "needs_input": {
        const ni = r.needs_input!;
        if (ni.code === "STYLE_UNSET") {                    // 补答方式 A：改 brief 重跑
          /* 把用户选的 style_pack 写回 brief JSON，continue */
        }
        const answers = await askUser(ni);                  // 停车通知人（grain 的 UI 回路）
        if (!answers) return r;                             // 人不答 = 作业停在停点
        if (ni.code === "ELICITATION")                      // 补答方式 B：answers.json + resume
          await writeFile(path.join(REPO, r.project, "session/answers.json"),
                          JSON.stringify(answers), "utf8");
        continue;                                           // resume = 重跑同一命令
      }
      case "failed":
        switch (r.error!.code) {
          case "GATEWAY_524": case "RUNTIME_TIMEOUT": case "RUNTIME_STALL": case "HARNESS_DEAD":
            await sleep(120_000); continue;                 // 退避后 resume（幂等键保证零重付）
          case "PROJECT_BUSY":
            return r;                                       // 已有作业在跑——等它，别打架
          default:
            return r;                                       // 可枚举 code 上浮给运维/人工
        }
    }
  }
  throw new Error("produce 重试预算耗尽");
}

const sleep = (ms: number) => new Promise(r => setTimeout(r, ms));
```

【TODO 待母仓确认】骨架里 `askUser` 的落地形态、作业队列持久化、HARNESS_DEAD 的
告警通道——都是 grain 侧决策，本骨架只固定 envelope 消费语义。
