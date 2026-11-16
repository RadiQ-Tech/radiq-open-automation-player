"""The window's code uses no name it never defines (no engine, no Qt): a name used in a function but
defined nowhere (a typo, or a word typed into the file by accident, e.g. "def configured_apican(") only
fails when that line runs, which can be at start-up, where the other tests don't go.

    python tools/names_test.py
"""
import ast
import builtins
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def undefined_names(path):
    """(line, name) of every name read in the file that nothing in the file defines (nor Python)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
    defined = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__spec__"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            defined.add(node.id)
        elif isinstance(node, ast.arg):
            defined.add(node.arg)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                defined.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            defined.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            defined.update(node.names)
        elif isinstance(node, ast.MatchAs) and node.name:
            defined.add(node.name)
    source = path.read_text(encoding="utf-8")
    if "globals().update(" in source:   # names set from tables (theme.py's palettes): their keys
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                defined.update(k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)
                               and k.value.isidentifier())
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "dict":
                defined.update(k.arg for k in node.keywords if k.arg)
    star = any(isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names) for n in ast.walk(tree))
    if star:
        return []
    return sorted({(n.lineno, n.id) for n in ast.walk(tree)
                   if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in defined})


def main():
    files = sorted((ROOT / "window").glob("*.py")) + sorted((ROOT / "tools").glob("*.py"))
    bad = []
    for path in files:
        try:
            bad += [(path, line, name) for line, name in undefined_names(path)]
        except SyntaxError as error:
            bad.append((path, error.lineno, f"syntax error: {error.msg}"))
    for path, line, name in bad:
        print(f"FAIL {path.relative_to(ROOT)}:{line}: {name} is used but never defined")
    passed = not bad
    print(f"{'PASS' if passed else 'FAIL'} every name used in the window's and tools' code is defined ({len(files)} files)")
    print(f"\n{1 if passed else 0}/1 passed")
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
