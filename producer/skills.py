"""Skill 加载（spec v2 §8.3 [不变式]）：load_skill() 是唯一加载入口。

- 解析 required_references 并**确实注入**（返回内容，不依赖模型"记得读取"）；
- 把实际加载的 skill/reference 清单 + 哈希写进项目 context-manifest.json；
- unusable 风格包直接拒（Pre-Hook 语义：双件套缺任一侧不可用）。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "skills" / "registry.json"
MAX_REF_CHARS = 30000


def registry() -> dict:
    if not REGISTRY.is_file():
        raise KeyError("skills/registry.json 缺席——先跑 tools/build_skill_registry.py")
    return json.loads(REGISTRY.read_text())


def find(name: str) -> dict:
    for e in registry()["skills"]:
        if e["name"] == name:
            return e
    raise KeyError(f"skill {name!r} 不在 registry（tools/build_skill_registry.py 重建？）")


def load_skill(name: str, *, project_dir: Path | None = None) -> dict:
    e = find(name)
    if e.get("usable") is False:
        raise KeyError(f"风格包 {name!r} unusable：{e.get('unusable_reasons')}——禁止开工")
    skill_path = REPO_ROOT / e["path"]
    content = skill_path.read_text(errors="replace")
    refs: dict[str, str] = {}
    loaded = [{"path": e["path"], "sha256": e["sha256"], "kind": "skill"}]
    for rel in e.get("required_references") or []:
        p = REPO_ROOT / "skills" / rel if not rel.startswith("skills/") else REPO_ROOT / rel
        if p.is_file():
            refs[rel] = p.read_text(errors="replace")[:MAX_REF_CHARS]
            loaded.append({"path": str(p.relative_to(REPO_ROOT)),
                           "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                           "kind": "required_reference"})
        else:
            refs[rel] = f"[MISSING] {rel} 不存在——先补文件或改 frontmatter"
    if project_dir is not None:
        _record_manifest(Path(project_dir), loaded)
    return {"name": name, "content": content, "references": refs,
            "available_references": e.get("references", [])}


def _record_manifest(project_dir: Path, loaded: list[dict]) -> None:
    """context-manifest.json：本片实际注入上下文的知识清单 + 哈希（可审计）。"""
    f = project_dir / "context-manifest.json"
    data = {"schema": "context-manifest@1", "loaded": []}
    if f.is_file():
        data = json.loads(f.read_text())
    seen = {(x["path"], x["sha256"]) for x in data["loaded"]}
    for item in loaded:
        if (item["path"], item["sha256"]) not in seen:
            data["loaded"].append({**item, "at": datetime.now(timezone.utc)
                                   .isoformat(timespec="seconds")})
    f.write_text(json.dumps(data, ensure_ascii=False, indent=1))
