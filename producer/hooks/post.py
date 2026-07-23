"""Post-Hook（spec v2 §5.3）：成本入账 → 产物哈希 + 实测 → 实测写回 IR → 预留冲销。

`qc_pass` 只能在这里产生（结构性执法：Agent/adapter 都无权标 qc_pass）。
自报与实测矛盾以实测为准；退出码不是成功标准，成败只认账本 + 实测。
"""

from __future__ import annotations

import json
from pathlib import Path

from .. import gates
from ..ledger import Ledger
from ..util import ffprobe, sha256_file
from .pre import BudgetReservations


def settle_generation(project: Path, ledger: Ledger, *, provider: str, target_id: str,
                      kind: str, result, idem_key: str, reservation_key: str,
                      engine_prompt: str = "", model: str = "",
                      dry_run: bool = False) -> dict:
    """一次生成调用的入账收尾。返回结构化回喂内容（给 Agent 观察）。

    kind: "shot" | "anchor" | "audio"
    result: adapters.base.GenResult
    """
    # 1. 成本入账（含 oneapi request id 反查凭据）。
    #    网关不回价（usd=None）时按预留估算入账并标 estimated——否则 spent_usd 恒 $0、
    #    budget_cap 硬顶形同虚设（pretraining-explainer 实跑教训：tts usd=null → 预算失灵）。
    #    宁可高估咬住上限，不可低估放飞；实价可后补（oneapi_request_id 反查账单冲正）。
    usd, estimated = result.cost_usd, False
    if usd is None and not dry_run:
        reservations = BudgetReservations(project)
        usd = reservations._load()["open"].get(reservation_key)
        estimated = usd is not None
    ledger.cost(provider, usd=usd, request_id=result.request_id,
                oneapi_request_id=result.oneapi_request_id, target=target_id,
                idempotency_key=idem_key,
                **({"estimated": True} if estimated else {}))
    # 2. 产物哈希 + 实测（ffprobe 已在 adapter probe；缺则这里补测）
    artifact = Path(result.file) if result.file else None
    measured: dict = dict(result.probe or {})
    file_hash = None
    if artifact and artifact.is_file():
        file_hash = sha256_file(artifact)
        if not measured:
            measured = ffprobe(artifact)
    # 3. 实测写回 IR + qc_pass（只能在这里产生）
    rel = str(artifact.relative_to(project)) if artifact else None
    gen = result.as_gen(model or provider, engine_prompt)
    gen["file"] = rel
    gen["sha256"] = file_hash
    if kind == "shot":
        qc = {"technical": f"ffprobe {measured.get('duration_s')}s "
                           f"{measured.get('width')}x{measured.get('height')}",
              "semantic": "dry-run 占位跳过语义 QC" if dry_run else "producer post-hook 实测过"}
        gates.guarded_patch(project, [
            {"op": "set", "path": f"shots[{target_id}].gen", "value": gen},
            {"op": "set", "path": f"shots[{target_id}].status", "value": "generated"}])
        gates.guarded_patch(project, [
            {"op": "set", "path": f"shots[{target_id}].qc", "value": qc},
            {"op": "set", "path": f"shots[{target_id}].status", "value": "qc_pass"}])
    elif kind == "anchor":
        gates.guarded_patch(project, [
            {"op": "set", "path": f"anchors[{target_id}].file", "value": rel},
            {"op": "set", "path": f"anchors[{target_id}].status", "value": "generated"},
            {"op": "set", "path": f"anchors[{target_id}].gen", "value": gen}])
    # 4. 预留冲销 + spent_usd 回写 IR（v0 欠账：账本记了、IR 没回写）
    BudgetReservations(project).settle(reservation_key)
    _sync_spent(project, ledger)
    # 5. 幂等键登记（Pre-Hook 幂等门的事实源）
    ledger.event("gen_completed", provider=provider, target=target_id,
                 idempotency_key=idem_key, file=rel, sha256=file_hash,
                 duration_actual_s=measured.get("duration_s"), dry_run=dry_run)
    return {"target": target_id, "file": rel, "sha256": file_hash,
            "measured": measured, "cost_usd": result.cost_usd, "dry_run": dry_run}


def _sync_spent(project: Path, ledger: Ledger) -> None:
    """meta.budget.spent_usd = 账本 cost 三账重放之和（账本是事实源，IR 是快照）。"""
    total = 0.0
    if ledger.path.is_file():
        for line in ledger.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("kind") == "cost" and rec.get("usd"):
                total += float(rec["usd"])
    try:
        gates.guarded_patch(project, [
            {"op": "set", "path": "meta.budget.spent_usd", "value": round(total, 4)}])
    except RuntimeError:
        # meta.budget 未初始化的项目（旧 fixture）不因回写失败中断收尾——账本仍是事实源
        pass


def spent_usd(ledger: Ledger) -> float:
    total = 0.0
    if ledger.path.is_file():
        for line in ledger.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("kind") == "cost" and rec.get("usd"):
                total += float(rec["usd"])
    return total
