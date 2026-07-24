"""版式门 adapter：薄封装 tools/layout_check（headless hyperframes check）。

放在 adapters 层是为了让 toolface 走统一副作用通道（铁律 2）；真逻辑在 tools/layout_check.py，
既可被 Post-Hook/compose 门调用，也可命令行独立跑。
"""
from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.layout_check import check  # noqa: E402  re-export

__all__ = ["check"]
