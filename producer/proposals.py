"""Director↔Producer 宪法接口的执法器：提案 schema 校验 + 路径白名单 + 机器裁决。

Producer 不读散文：violations 来自 validator 原样输出，说服无效。
patch_ir 的路径白名单按阶段收紧——Director 永远改不了 meta.status /
ledger / 合同门控字段（那些只有 Producer 经 kuleshov-ir 走）。
"""

from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

REPO_ROOT = Path(__file__).resolve().parent.parent
_schema = json.loads((REPO_ROOT / "schemas" / "proposal.schema.json").read_text())
_validator = Draft202012Validator(_schema)

# Director patch_ir 可写路径前缀，按阶段（提案时 IR 的 meta.status）收紧。
# meta.status / ledger.* / meta.commitment / meta.budget 永远不在白名单——状态与钱是 Producer 的。
PATCH_ALLOW: dict[str, tuple[str, ...]] = {
    "brief": ("meta.title", "meta.format", "meta.aspect"),
    "research": (),
    "blueprint": ("audio.voiceover",),
    "script": ("audio.voiceover", "anchors"),
    "audio": ("audio.voiceover.text_prompt_file",),      # 音频定稿后旁白文本只许经重做流程
    "storyboard": ("shots", "shot_groups", "overlays", "edit", "meta.style_notes"),
    "anchors": ("anchors", "shots", "shot_groups"),
    "motion": ("shots", "shot_groups"),
    "compose": ("overlays", "edit"),
    "review": (),
    "deliver": (),
}

ALLOWED_ACTIONS_ON_REJECT = [
    "revise_and_resubmit", "amend_within_bounds",
    "flag_contract_violation", "request_user_decision",
]


def validate_proposal(raw: dict) -> list[dict]:
    """schema 层校验。返回 violations（空 = 结构合法）。"""
    out = []
    for e in _validator.iter_errors(raw):
        out.append({"code": "PROPOSAL_SCHEMA", "path": "/".join(map(str, e.absolute_path)),
                    "message": e.message[:300]})
    return out


def check_patch_paths(stage: str, ops: list[dict]) -> list[dict]:
    """patch_ir 路径白名单：越权路径逐条列出，不解释、不放行。"""
    allow = PATCH_ALLOW.get(stage, ())
    v = []
    for i, op in enumerate(ops):
        path = str(op.get("path", ""))
        if not any(path == p or path.startswith(p + ".") or path.startswith(p + "[")
                   for p in allow):
            v.append({"code": "PATCH_PATH_FORBIDDEN", "path": path,
                      "message": f"ops[{i}] 路径 {path!r} 不在阶段 {stage} 白名单 {list(allow)}"})
    return v


def verdict(proposal_type: str, status: str, *, violations: list[dict] | None = None,
            evidence_files: list[str] | None = None,
            ledger_refs: list[str] | None = None) -> dict:
    """构造 schemas/verdict.schema.json 形状的机器裁决。"""
    v = {"proposal_type": proposal_type, "status": status,
         "violations": violations or []}
    if status == "rejected":
        v["allowed_actions"] = ALLOWED_ACTIONS_ON_REJECT
    if evidence_files:
        v["evidence_files"] = evidence_files
    if ledger_refs:
        v["ledger_refs"] = ledger_refs
    return v
