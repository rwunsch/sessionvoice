"""No module imports fcntl directly: locks go through sessionplatform.locks.

fcntl does not exist on Windows, so one direct import keeps the whole package
from importing there. Modules that need more than flock (terminal ioctl) are
listed in ALLOWED and must guard the import themselves.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
# heard.py is copied standalone into guests and must stay stdlib-only: it imports
# fcntl itself and carries the Windows lock inline (tests/test_heard_lock_windows.py).
ALLOWED = ("ears/heard.py",)


def _fallbacks(tree: ast.AST) -> set[int]:
    """ids of `import fcntl` nodes that are only a fallback: in the `except ImportError`
    of a try whose body imports sessionplatform (a module run with -S, POSIX only)."""
    ok: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        tries_platform = any(isinstance(n, ast.ImportFrom) and n.module == "sessionplatform"
                             for n in node.body)
        for h in node.handlers:
            if tries_platform and isinstance(h.type, ast.Name) and h.type.id == "ImportError":
                ok |= {id(n) for n in ast.walk(h)}
    return ok


def _imports_fcntl(tree: ast.AST) -> bool:
    fallback = _fallbacks(tree)
    for node in ast.walk(tree):
        if id(node) in fallback:
            continue
        if isinstance(node, ast.Import) and any(a.name == "fcntl" for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and node.module == "fcntl":
            return True
    return False


def test_no_module_imports_fcntl_directly():
    offenders = sorted(
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if _imports_fcntl(ast.parse(path.read_text(encoding="utf-8")))
        and path.relative_to(SRC).as_posix() not in ALLOWED
    )
    assert offenders == []
