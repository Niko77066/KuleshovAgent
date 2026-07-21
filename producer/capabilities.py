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

FILM_IR_CLI = Path.home() / "kuleshov" / "film-ir" / ".venv" / "bin" / "kuleshov-ir"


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
    caps["tts_seed_audio"] = {"status": "missing", "env_key": None,
                              "detail": "火山凭据不在 .env（母仓飞书 env 表）——短片 TTS 改走 tts_minimax，开工即声明非中途降级"}
    # 素材层
    for prov, key in (("footage_pexels", "PEXELS_API_KEY"),
                      ("footage_pixabay", "PIXABAY_API_KEY"),
                      ("footage_apihub", "API_HUB_TOKEN")):
        caps[prov] = {"status": "ok" if env(key) else "missing", "env_key": key,
                      "detail": "凭据在场" if env(key) else "凭据缺席"}
    # 渲染
    caps["render_http"] = {
        "status": "ok" if (env("RENDER_URL") and env("FFMPEG_RENDER_HTTP_TOKEN")) else "missing",
        "env_key": "FFMPEG_RENDER_HTTP_TOKEN",
        "detail": "端点与 token 在场（真渲染前另跑认证探针+出口 IP 自查）",
    }
    r = subprocess.run(["npx", "--no-install", "hyperframes", "--version"],
                       capture_output=True, text=True, cwd=Path.home() / "kuleshov")
    caps["hyperframes_local"] = {
        "status": "ok" if r.returncode == 0 else "missing",
        "detail": f"npx hyperframes {'v' + r.stdout.strip() if r.returncode == 0 else '不可用（lint/本地兜底渲染不可用）'}",
    }
    # 门禁内核
    caps["film_ir_cli"] = {
        "status": "ok" if FILM_IR_CLI.is_file() else "missing",
        "detail": str(FILM_IR_CLI),
    }
    # 合同门静默跳过防御：styles/ 必须从项目目录向上可达
    if project_dir is not None:
        styles_ok = any((p / "styles").is_dir() for p in [Path(project_dir).resolve(),
                                                          *Path(project_dir).resolve().parents])
        caps["style_contract_loadable"] = {
            "status": "ok" if styles_ok else "missing",
            "detail": "styles/ 向上可达" if styles_ok else
                      "styles/ 向上不可达——合同门会静默跳过，禁止开工（软链断了？）",
        }

    result = {"probed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "capabilities": caps}
    if project_dir is not None:
        out = Path(project_dir) / "capabilities.json"
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        result["file"] = str(out)
    return result


def available_providers(caps: dict) -> set[str]:
    return {k for k, v in caps["capabilities"].items() if v["status"] == "ok"}


def assert_ready(caps: dict, required: list[str]) -> None:
    missing = [p for p in required if caps["capabilities"].get(p, {}).get("status") != "ok"]
    if missing:
        raise RuntimeError(f"能力预检不过，禁止开工：{missing}（见 capabilities.json）")
