"""append-only 事件账本 + Gate 证据结构（roadmap #6）。

三账合一落 projects/<片名>/events.ndjsonl：决策（decision）、成本（cost）、门禁（gate）。
每个 gate pass 必须挂 tool/checked_at/evidence_files——无证据的 pass 判无效，
这是"不信自报信实测"的账本形态。文件只追加，历史不可事后改写。
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

_APPEND_LOCK = threading.Lock()      # 批量并发 worker 共享账本文件——追加必须串行


class Ledger:
    def __init__(self, project_dir: Path):
        self.path = Path(project_dir) / "events.ndjsonl"

    def _append(self, record: dict) -> dict:
        record = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **record}
        with _APPEND_LOCK:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    def event(self, kind: str, **fields) -> dict:
        return self._append({"kind": kind, **fields})

    def decision(self, what: str, *, by: str, reason: str, **fields) -> dict:
        """by 如实写：producer / director / user / ep(delegated)——禁写"用户已批准"顶替代决。"""
        return self._append({"kind": "decision", "what": what, "by": by,
                             "reason": reason, **fields})

    def cost(self, provider: str, *, usd: float | None, request_id: str | None,
             oneapi_request_id: str | None = None, **fields) -> dict:
        return self._append({"kind": "cost", "provider": provider, "usd": usd,
                             "request_id": request_id,
                             "oneapi_request_id": oneapi_request_id, **fields})

    def gate(self, gate_id: str, *, status: str, tool: str,
             evidence_files: list[str], detail: str = "", **fields) -> dict:
        """status: pass/fail/waived。pass 无证据直接抛——结构上不许发生。"""
        if status == "pass" and not evidence_files:
            raise ValueError(f"gate {gate_id} pass 无证据文件——判无效（roadmap #6）")
        return self._append({"kind": "gate", "gate": gate_id, "status": status,
                             "tool": tool, "evidence_files": evidence_files,
                             "detail": detail, **fields})

    def green_gates(self) -> set[str]:
        """从账本重放当前全绿门集合（同门后写覆盖先写）。状态活在文件里，不在内存里。"""
        latest: dict[str, str] = {}
        if self.path.is_file():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                if rec.get("kind") == "gate":
                    latest[rec["gate"]] = rec["status"]
        return {g for g, s in latest.items() if s == "pass"}

    def has_flag(self, flag: str) -> bool:
        """如 contract_violation 标记（flag_raised / flag_cleared 事件对）。"""
        state = False
        if self.path.is_file():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                if rec.get("kind") == "flag_raised" and rec.get("flag") == flag:
                    state = True
                elif rec.get("kind") == "flag_cleared" and rec.get("flag") == flag:
                    state = False
        return state
