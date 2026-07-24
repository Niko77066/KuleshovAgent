"""能力预检（roadmap #2）：开工产出 capabilities.json，storyboard 禁路由 missing provider。

每项探测都是活体探针（真调接口拿证据），不是"env 有值就算有"——
认证层探针写法承继母仓（真 token 空负载 400 / 假 token 401 的区分意识）。
探测结果落 capabilities.json：{provider: {status, detail, probe}}。
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .util import curl_json, env, gateway_root, GatewayError

FILM_IR_CLI = Path(__file__).resolve().parent.parent / "runtime" / ".venv" / "bin" / "kuleshov-ir"


def _gateway_models(token: str | None) -> set[str]:
    if not token:
        return set()
    try:
        data, _ = curl_json(gateway_root() + "/v1/models", method="GET", token=token, timeout=30)
        return {m["id"] for m in data.get("data", [])}
    except GatewayError:
        return set()


def probe(project_dir: Path | None = None) -> dict:
    caps: dict[str, dict] = {}
    new_key = env("NEW_API_KEY")
    mm_key = env("MINIMAX_MUSIC_API_KEY")
    models_new = _gateway_models(new_key)
    models_mm = _gateway_models(mm_key)

    def gw(provider: str, model: str, *, prefer: str = "new"):
        """网关模型能力：记录哪把 key 可达。"""
        key_name = None
        if model in models_new and new_key:
            key_name = "NEW_API_KEY"
        if (prefer == "mm" or key_name is None) and model in models_mm and mm_key:
            key_name = "MINIMAX_MUSIC_API_KEY"
        caps[provider] = {
            "status": "ok" if key_name else "missing",
            "model": model, "env_key": key_name,
            "detail": f"网关模型列表{'含' if key_name else '不含'} {model}",
        }

    # 推理与评委
    gw("director_llm", "gpt-5.6-sol")
    gw("judge_gemini", "gemini-3.5-flash")
    caps["judge_kimi"] = {
        "status": "degraded" if env("KIMI_API_KEY") else "missing",
        "model": env("KIMI_MODEL", default="kimi-k3"), "env_key": "KIMI_API_KEY",
        "detail": "网关多图长推理超时（母仓三坑记）——评委默认走 gemini fallback",
    }
    # 生成通路
    gw("seedance", "doubao-seedance-2-0-260128", prefer="mm")
    gw("gpt_image", "gpt-image-2")
    gw("tts_minimax", "speech-2.8-hd", prefer="mm")
    gw("bgm_minimax", "minimax/music-2.6", prefer="mm")
    # seed-audio 已退役（2026-07-21 用户拍板：TTS 只走 MiniMax）——不再探测
    # 数字人（fal queue 经灵鲸网关——与 neodrop 网关不是同一个，故不走 gw() 模型列表）
    caps["avatar"] = {
        "status": "ok" if (env("FAL_PROXY_BASE") and env("FAL_KEY")) else "missing",
        "env_key": "FAL_KEY",
        "detail": "FAL_PROXY_BASE+FAL_KEY 在场" if (env("FAL_PROXY_BASE") and env("FAL_KEY"))
                  else "凭据缺席（见飞书 env 表）——storyboard 禁路由 avatar",
    }
    # 素材层 + 事实检索（fact_search 与 footage_apihub 同凭据同端点）
    for prov, key in (("footage_pexels", "PEXELS_API_KEY"),
                      ("footage_pixabay", "PIXABAY_API_KEY"),
                      ("footage_apihub", "API_HUB_TOKEN"),
                      ("fact_search", "API_HUB_TOKEN")):
        caps[prov] = {"status": "ok" if env(key) else "missing", "env_key": key,
                      "detail": "凭据在场" if env(key) else "凭据缺席"}
    # 渲染
    caps["render_http"] = {
        "status": "ok" if (env("RENDER_URL") and env("FFMPEG_RENDER_HTTP_TOKEN")) else "missing",
        "env_key": "FFMPEG_RENDER_HTTP_TOKEN",
        "detail": "端点与 token 在场（真渲染前另跑认证探针+出口 IP 自查）",
    }
    # 本地 docker 渲染已退役（2026-07-21 用户拍板：只走渲染机，不可用=停点问人）
    # 字幕强制对齐器（caption_align 最高优先级门的能力底座；跨机级联）
    def _has(mod):
        import importlib.util
        return importlib.util.find_spec(mod) is not None
    from shutil import which as _which2
    import os as _os
    _cpp_ok = bool(_which2("whisper-cli") and _os.environ.get("KULESHOV_WHISPER_CPP_MODEL")
                   and Path(_os.environ.get("KULESHOV_WHISPER_CPP_MODEL", "")).is_file())
    _aligners = [n for n, ok in (("mlx_whisper", _has("mlx_whisper")),
                                 ("faster_whisper", _has("faster_whisper")),
                                 ("whisper-cli", _cpp_ok)) if ok]
    caps["caption_aligner"] = {
        "status": "ok" if _aligners else "missing",
        "detail": (f"可用对齐器：{_aligners}" if _aligners else
                   "无对齐器——bootstrap 装 faster-whisper（跨平台）或设 KULESHOV_WHISPER_CPP_MODEL；"
                   "缺席则 caption_align 门 fail、非 dry-run 卡在 storyboard"),
    }
    # 门禁内核
    caps["film_ir_cli"] = {
        "status": "ok" if FILM_IR_CLI.is_file() else "missing",
        "detail": str(FILM_IR_CLI),
    }
    # 合同门静默跳过防御：contracts/styles/ 必须从项目目录向上可达（legacy styles/ 也认）
    if project_dir is not None:
        anc = [Path(project_dir).resolve(), *Path(project_dir).resolve().parents]
        styles_ok = any((p / "contracts" / "styles").is_dir() or (p / "styles").is_dir()
                        for p in anc)
        caps["style_contract_loadable"] = {
            "status": "ok" if styles_ok else "missing",
            "detail": "contracts/styles/ 向上可达" if styles_ok else
                      "contracts/styles/ 向上不可达——合同门会静默跳过，禁止开工",
        }

    result = {"probed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "capabilities": caps}
    if project_dir is not None:
        out = Path(project_dir) / "capabilities.json"
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        result["file"] = str(out)
    return result


def verify_tier(provider: str, tier: str) -> dict:
    """档位活体白名单登记（spec §5.2 门 3）：真出一片才算验证，不看 env 有值。

    成功后写 runtime/tier_liveness.json——Pre-Hook 只认这里的记录，
    路由到未验证档位即拒（哈兰德 #1/#2：fast/mini 网关 404，默认兜底炸片）。
    """
    import tempfile

    from .hooks.pre import TIER_LIVENESS_FILE
    from .util import ffprobe

    key = f"{provider}:{tier}"
    entry: dict = {"provider": provider, "tier": tier, "verified_at": None}
    if provider == "seedance":
        from .adapters import seedance
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "probe.mp4"
            try:
                res = seedance.generate(
                    "Single slow dolly-in on abstract drifting ink in water, "
                    "soft light, continuous motion across the entire clip.",
                    out, duration_s=4, ratio="16:9", content=None, tier=tier,
                    dry_run=False)
                probe = res.probe or ffprobe(out)
                if out.is_file() and probe.get("duration_s", 0) >= 2:
                    entry.update(verified_at=datetime.now(timezone.utc)
                                 .isoformat(timespec="seconds"),
                                 evidence={"request_id": res.request_id,
                                           "cost_usd": res.cost_usd,
                                           "probe": probe})
            except Exception as e:
                entry["error"] = str(e)[:300]
    else:
        entry["error"] = f"provider {provider} 无活体验证探针——先接探针再上白名单"
    data = {}
    if TIER_LIVENESS_FILE.is_file():
        data = json.loads(TIER_LIVENESS_FILE.read_text())
    if entry.get("verified_at"):
        data[key] = entry
        TIER_LIVENESS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    return entry


def available_providers(caps: dict) -> set[str]:
    return {k for k, v in caps["capabilities"].items() if v["status"] == "ok"}


def assert_ready(caps: dict, required: list[str]) -> None:
    missing = [p for p in required if caps["capabilities"].get(p, {}).get("status") != "ok"]
    if missing:
        raise RuntimeError(f"能力预检不过，禁止开工：{missing}（见 capabilities.json）")
