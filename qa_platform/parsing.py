"""Source parsing: module/function inventory and dependency graph (Python)."""
from __future__ import annotations

import ast
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .ingest import iter_files

STDLIB = set(getattr(sys, "stdlib_module_names", ()))


@dataclass
class FunctionInfo:
    module: str
    name: str
    qualname: str
    file: str
    lineno: int
    end_lineno: int
    args: list[str]
    defaults: int
    docstring: str
    source: str
    is_method: bool = False
    complexity: int = 1


@dataclass
class ModuleInfo:
    module: str
    file: str
    tree: ast.Module
    source: str
    imports: list[str] = field(default_factory=list)
    functions: list[FunctionInfo] = field(default_factory=list)
    loc: int = 0


@dataclass
class CodeBase:
    root: Path
    modules: list[ModuleInfo]
    test_files: list[str]
    parse_errors: list[dict]
    internal_deps: dict[str, list[str]]
    external_deps: dict[str, list[str]]   # package -> modules using it
    declared_requirements: list[str]

    def functions(self):
        for m in self.modules:
            yield from m.functions

    def function(self, module: str, name: str):
        for f in self.functions():
            if f.module == module and f.qualname == name:
                return f
        return None


def cyclomatic(node: ast.AST) -> int:
    score = 1
    for n in ast.walk(node):
        if isinstance(n, (ast.If, ast.For, ast.While, ast.IfExp, ast.ExceptHandler,
                          ast.With, ast.Assert, ast.comprehension, ast.AsyncFor)):
            score += 1
        elif isinstance(n, ast.BoolOp):
            score += len(n.values) - 1
        elif isinstance(n, ast.match_case) if hasattr(ast, "match_case") else False:
            score += 1
    return score


def is_test_file(rel: str) -> bool:
    name = Path(rel).name
    return name.startswith("test_") or name.endswith("_test.py") or "/tests/" in f"/{rel}" or name == "conftest.py"


def module_name(rel: Path) -> str:
    parts = list(rel.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def parse_codebase(root: Path) -> CodeBase:
    modules, tests, errors = [], [], []
    for path in sorted(iter_files(root)):
        if path.suffix != ".py":
            continue
        rel = path.relative_to(root)
        if is_test_file(str(rel)):
            tests.append(str(rel))
            continue
        src = path.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(src, filename=str(rel))
        except SyntaxError as e:
            errors.append({"file": str(rel), "line": e.lineno or 0, "message": str(e.msg)})
            continue
        mi = ModuleInfo(module=module_name(rel), file=str(rel), tree=tree, source=src,
                        loc=sum(1 for l in src.splitlines() if l.strip() and not l.strip().startswith("#")))
        lines = src.splitlines()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                if isinstance(node, ast.Import):
                    mi.imports += [a.name for a in node.names]
                elif node.level == 0 and node.module:
                    mi.imports.append(node.module)
                elif node.level > 0:
                    base = mi.module.rsplit(".", node.level)[0] if "." in mi.module else ""
                    mi.imports.append(f"{base}.{node.module}".strip(".") if node.module else base)
        for node in tree.body:
            targets = []
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                targets.append((node, node.name, False))
            elif isinstance(node, ast.ClassDef):
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        targets.append((sub, f"{node.name}.{sub.name}", True))
            for fn, qual, is_method in targets:
                mi.functions.append(FunctionInfo(
                    module=mi.module, name=fn.name, qualname=qual, file=str(rel),
                    lineno=fn.lineno, end_lineno=fn.end_lineno or fn.lineno,
                    args=[a.arg for a in fn.args.args], defaults=len(fn.args.defaults),
                    docstring=ast.get_docstring(fn) or "",
                    source="\n".join(lines[fn.lineno - 1: fn.end_lineno]),
                    is_method=is_method, complexity=cyclomatic(fn)))
        modules.append(mi)

    internal_names = {m.module for m in modules}
    top_internal = {n.split(".")[0] for n in internal_names}
    internal, external = {}, {}
    for m in modules:
        internal[m.module] = sorted({i for i in m.imports if i in internal_names or i.split(".")[0] in top_internal and i != m.module})
        for imp in m.imports:
            top = imp.split(".")[0]
            if top and top not in top_internal and top not in STDLIB:
                external.setdefault(top, []).append(m.module)

    reqs = []
    for req_file in ("requirements.txt", "requirements-dev.txt"):
        p = root / req_file
        if p.exists():
            for line in p.read_text().splitlines():
                line = line.split("#")[0].strip()
                if line:
                    reqs.append(re.split(r"[<>=!~\[; ]", line)[0])
    pyproject = root / "pyproject.toml"
    if pyproject.exists():
        m = re.search(r"dependencies\s*=\s*\[(.*?)\]", pyproject.read_text(), re.S)
        if m:
            reqs += [re.split(r"[<>=!~\[; ]", d.strip().strip("\"'"))[0] for d in m.group(1).split(",") if d.strip()]

    return CodeBase(root=root, modules=modules, test_files=tests, parse_errors=errors,
                    internal_deps=internal, external_deps={k: sorted(set(v)) for k, v in external.items()},
                    declared_requirements=sorted(set(reqs)))
