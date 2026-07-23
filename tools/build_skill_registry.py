#!/usr/bin/env python3
"""构建 skills/registry.json（spec v2 §8.3 [不变式]）。

每个 skill 的 name/path/version/sha256；风格包条目校验
**skill name == style_id == 目录基名 == contract 基名**，缺任一侧标 unusable。
registry 是构建产物：改 skill 后重跑本脚本（bootstrap 自动跑）。
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS = REPO_ROOT / "skills"


def parse_frontmatter(text: str) -> dict:
    """极简 frontmatter：--- 包围的 key: value / key:\n  - item 列表。"""
    meta: dict = {}
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return meta
    key = None
    for ln in lines[1:]:
        if ln.strip() == "---":
            break
        if ln.startswith("  - ") and key:
            meta.setdefault(key, [])
            if isinstance(meta[key], list):
                meta[key].append(ln.strip()[2:].strip())
        elif ":" in ln and not ln.startswith(" "):
            key, _, val = ln.partition(":")
            key = key.strip()
            val = val.strip()
            meta[key] = val if val else []
    return meta


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build() -> dict:
    entries = []
    for kind in ("stages", "scenes", "styles"):
        base = SKILLS / kind
        if not base.is_dir():
            continue
        for d in sorted(base.iterdir()):
            if not d.is_dir() or d.name.startswith("_"):
                continue
            skill_md = d / "SKILL.md"
            if not skill_md.is_file():
                continue
            meta = parse_frontmatter(skill_md.read_text(errors="replace"))
            name = str(meta.get("name") or d.name)
            entry = {
                "name": name, "type": kind[:-1],
                "path": str(skill_md.relative_to(REPO_ROOT)),
                "version": str(meta.get("version") or "0"),
                "sha256": sha256(skill_md),
                "required_references": meta.get("required_references") or [],
                "references": sorted(str(p.relative_to(REPO_ROOT))
                                     for p in (d / "references").glob("**/*")
                                     if p.is_file()) if (d / "references").is_dir() else [],
            }
            if kind == "styles":
                contract = REPO_ROOT / "contracts" / "styles" / f"{d.name}.contract.json"
                problems = []
                if name != d.name:
                    problems.append(f"skill name {name!r} != 目录基名 {d.name!r}")
                if not contract.is_file():
                    problems.append(f"合同缺席 {contract.relative_to(REPO_ROOT)}")
                else:
                    cid = json.loads(contract.read_text()).get("style_pack")
                    if cid != d.name:
                        problems.append(f"contract.style_pack {cid!r} != {d.name!r}")
                    entry["contract"] = str(contract.relative_to(REPO_ROOT))
                    entry["contract_sha256"] = sha256(contract)
                entry["usable"] = not problems
                if problems:
                    entry["unusable_reasons"] = problems
            entries.append(entry)
    return {"schema": "skill-registry@1", "skills": entries}


def main() -> int:
    reg = build()
    out = SKILLS / "registry.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(reg, ensure_ascii=False, indent=1))
    bad = [e for e in reg["skills"] if e.get("usable") is False]
    for e in bad:
        print(f"  ✗ unusable 风格包 {e['name']}: {e['unusable_reasons']}", file=sys.stderr)
    print(f"registry: {len(reg['skills'])} skills（unusable 风格包 {len(bad)}）→ {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
