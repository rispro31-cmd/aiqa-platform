"""Code duplication and maintainability metrics."""
from __future__ import annotations

import ast
import hashlib
from collections import defaultdict

from .findings import Finding
from .parsing import CodeBase


class _Normalise(ast.NodeTransformer):
    """Rename identifiers so copy-paste-with-renames still matches."""

    def visit_Name(self, node):
        return ast.copy_location(ast.Name(id="_v", ctx=node.ctx), node)

    def visit_arg(self, node):
        node.arg = "_a"
        node.annotation = None
        return node

    def visit_Constant(self, node):
        if isinstance(node.value, str):
            return ast.copy_location(ast.Constant(value="_s"), node)
        return node

    def visit_FunctionDef(self, node):
        node.name = "_f"
        if node.body and isinstance(node.body[0], ast.Expr) and isinstance(getattr(node.body[0], "value", None), ast.Constant):
            node.body = node.body[1:] or [ast.Pass()]
        self.generic_visit(node)
        return node


def _norm_stmt(stmt) -> str:
    import copy
    return ast.dump(_Normalise().visit(copy.deepcopy(stmt)), annotate_fields=False)


def find_duplicates(cb: CodeBase, window: int = 4) -> tuple[list[Finding], list[dict]]:
    """Detect clones as runs of >= `window` structurally identical statements."""
    index = defaultdict(list)
    for m in cb.modules:
        for node in ast.walk(m.tree):
            body = getattr(node, "body", None)
            if not isinstance(body, list) or len(body) < window:
                continue
            stmts = [s for s in body if not (isinstance(s, ast.Expr) and isinstance(getattr(s, "value", None), ast.Constant))]
            norms = [_norm_stmt(s) for s in stmts]
            for i in range(len(stmts) - window + 1):
                h = hashlib.md5("|".join(norms[i:i + window]).encode()).hexdigest()
                index[h].append((m.file, stmts[i].lineno, stmts[i + window - 1].end_lineno, getattr(node, "name", "<module>")))

    clusters, seen = [], set()
    for h, locs in index.items():
        uniq = sorted(set(locs))
        if len(uniq) < 2:
            continue
        key = tuple((l[0], l[3]) for l in uniq)
        if key in seen:
            continue
        seen.add(key)
        clusters.append({"locations": [{"file": f, "start": s, "end": e, "function": fn} for f, s, e, fn in uniq],
                         "lines": uniq[0][2] - uniq[0][1] + 1})

    findings = []
    for c in clusters:
        first, others = c["locations"][0], c["locations"][1:]
        for o in others:
            findings.append(Finding(file=o["file"], line=o["start"], function=o["function"], rule="duplicate-code",
                                    category="duplication", severity="medium", detector="clone-detector",
                                    title="Duplicated code block",
                                    message=f"Lines {o['start']}-{o['end']} in `{o['function']}` duplicate "
                                            f"{first['file']}:{first['start']}-{first['end']} (`{first['function']}`), ignoring renamed variables.",
                                    cause="Copy-paste programming: a bug fixed in one copy stays in the other.",
                                    suggestion=f"Extract the shared logic into one helper used by both `{first['function']}` and `{o['function']}`.",
                                    confidence="high"))
    return findings, clusters


def maintainability(cb: CodeBase) -> list[dict]:
    """Per-file metrics. Uses radon's Maintainability Index when available."""
    try:
        from radon.metrics import mi_visit
    except ImportError:
        mi_visit = None
    rows = []
    for m in cb.modules:
        cc = [f.complexity for f in m.functions] or [1]
        mi = round(mi_visit(m.source, multi=True), 1) if mi_visit else None
        documented = sum(1 for f in m.functions if f.docstring)
        rows.append({"file": m.file, "loc": m.loc, "functions": len(m.functions),
                     "avg_complexity": round(sum(cc) / len(cc), 2), "max_complexity": max(cc),
                     "maintainability_index": mi,
                     "rank": None if mi is None else ("A" if mi >= 20 else "B" if mi >= 10 else "C"),
                     "doc_coverage": round(100 * documented / len(m.functions), 1) if m.functions else 100.0})
    return rows
