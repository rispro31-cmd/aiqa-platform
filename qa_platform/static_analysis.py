"""Static analysis: built-in AST rules plus pyflakes and bandit when installed."""
from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import sys

from .findings import Finding
from .parsing import CodeBase

SECRET_NAME = re.compile(r"(api[_-]?key|secret|token|passw(or)?d|private[_-]?key)", re.I)
SECRET_VALUE = re.compile(r"^(sk|pk|ghp|xox[bap]|AKIA)[-_A-Za-z0-9]{8,}|^[A-Za-z0-9+/_-]{24,}$")
DANGEROUS_CALLS = {"eval": "critical", "exec": "critical", "pickle.loads": "high",
                   "yaml.load": "high", "os.system": "high", "marshal.loads": "high"}


def _call_name(node: ast.Call) -> str:
    f = node.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        base = f.value.id if isinstance(f.value, ast.Name) else ""
        return f"{base}.{f.attr}" if base else f.attr
    return ""


def _enclosing_functions(tree):
    spans = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            spans.append((n.lineno, n.end_lineno or n.lineno, n.name))
    return spans


def _func_at(spans, line):
    best = ""
    for s, e, name in spans:
        if s <= line <= e:
            best = name
    return best


class RuleVisitor(ast.NodeVisitor):
    def __init__(self, file, spans):
        self.file, self.spans, self.out = file, spans, []

    def add(self, node, **kw):
        line = getattr(node, "lineno", 0)
        self.out.append(Finding(file=self.file, line=line, function=_func_at(self.spans, line),
                                detector="ast-rules", **kw))

    def visit_FunctionDef(self, node):
        for d in node.args.defaults + node.args.kw_defaults:
            if isinstance(d, (ast.List, ast.Dict, ast.Set)) or (
                    isinstance(d, ast.Call) and _call_name(d) in {"list", "dict", "set"}):
                self.add(d, rule="mutable-default", category="bug", severity="high",
                         title="Mutable default argument",
                         message=f"`{node.name}` uses a mutable default; it is created once and shared by every call.",
                         cause="Python evaluates default values once, at definition time, so state leaks between calls.",
                         suggestion="Default to None and create a fresh object inside the function.",
                         confidence="high")
        body = [b for b in node.body if not (isinstance(b, ast.Expr) and isinstance(getattr(b, "value", None), ast.Constant) and isinstance(b.value.value, str))]
        incomplete = (not body or all(isinstance(b, ast.Pass) for b in body)
                      or all(isinstance(b, ast.Expr) and isinstance(b.value, ast.Constant) and b.value.value is Ellipsis for b in body)
                      or any(isinstance(b, ast.Raise) and b.exc is not None and "NotImplementedError" in ast.unparse(b.exc) for b in body))
        if incomplete:
            self.add(node, rule="incomplete-function", category="incomplete", severity="high",
                     title="Incomplete function",
                     message=f"`{node.name}` has no implementation (pass / ... / NotImplementedError).",
                     cause="Function stub was committed before it was finished.",
                     suggestion="Implement the behaviour described in the docstring; generated tests describe the expected results.",
                     confidence="high")
        self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ExceptHandler(self, node):
        if node.type is None:
            self.add(node, rule="bare-except", category="bug", severity="medium",
                     title="Bare except",
                     message="`except:` also catches KeyboardInterrupt/SystemExit and hides real errors.",
                     cause="Overly broad error handling masks the original failure.",
                     suggestion="Catch the specific exception you expect, e.g. `except ZeroDivisionError:`.",
                     confidence="high")
        self.generic_visit(node)

    def visit_Compare(self, node):
        for op, comp in zip(node.ops, node.comparators):
            if isinstance(op, (ast.Eq, ast.NotEq)) and isinstance(comp, ast.Constant) and comp.value is None:
                self.add(node, rule="none-comparison", category="style", severity="low",
                         title="Comparison to None with ==",
                         message="Use `is None` / `is not None`; `==` can be overridden by custom classes.",
                         suggestion="Replace `== None` with `is None`.", confidence="high")
        self.generic_visit(node)

    def visit_Call(self, node):
        name = _call_name(node)
        if name in DANGEROUS_CALLS:
            self.add(node, rule=f"dangerous-call:{name}", category="security", severity=DANGEROUS_CALLS[name],
                     title=f"Use of {name}()",
                     message=f"`{name}` can execute arbitrary code if its input is attacker-controlled.",
                     cause="Untrusted text is interpreted as code.",
                     suggestion="For data literals use `ast.literal_eval`; for config use json.",
                     confidence="high")
        if name.endswith(("execute", "executemany")) and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.JoinedStr) or (isinstance(arg, ast.BinOp) and isinstance(arg.op, (ast.Mod, ast.Add))) or (
                    isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute) and arg.func.attr == "format"):
                self.add(node, rule="sql-injection", category="security", severity="critical",
                         title="SQL built from string formatting",
                         message="The query text is built from variables, allowing SQL injection.",
                         cause="User input becomes part of the SQL statement instead of a bound parameter.",
                         suggestion="Use placeholders (`?` / `%s`) and pass values as the second argument to execute().",
                         confidence="high")
        if name.startswith("subprocess.") or name in {"run", "Popen", "call", "check_output"}:
            for kw in node.keywords:
                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    self.add(node, rule="shell-true", category="security", severity="high",
                             title="subprocess with shell=True",
                             message="Shell interpolation enables command injection.",
                             suggestion="Pass an argument list and drop shell=True.", confidence="high")
        self.generic_visit(node)

    def visit_Assign(self, node):
        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            for t in node.targets:
                name = t.id if isinstance(t, ast.Name) else getattr(t, "attr", "")
                if name and SECRET_NAME.search(name) and (SECRET_VALUE.search(node.value.value) or len(node.value.value) >= 12):
                    self.add(node, rule="hardcoded-secret", category="security", severity="critical",
                             title="Hard-coded secret",
                             message=f"`{name}` holds what looks like a credential in source code.",
                             cause="Secrets in code end up in version control and logs.",
                             suggestion="Load it from an environment variable or secret manager and rotate the exposed key.",
                             confidence="high")
        self.generic_visit(node)

    def visit_BinOp(self, node):
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
            right = ast.unparse(node.right)
            if "len(" in right:
                self.add(node, rule="possible-zero-division", category="bug", severity="medium",
                         title="Possible division by zero",
                         message=f"Divides by `{right}`, which is zero for an empty collection.",
                         cause="No guard for empty input.",
                         suggestion="Handle the empty case explicitly (raise ValueError or return a default).",
                         confidence="medium")
        self.generic_visit(node)


def run_builtin(cb: CodeBase) -> list[Finding]:
    out = []
    for m in cb.modules:
        v = RuleVisitor(m.file, _enclosing_functions(m.tree))
        v.visit(m.tree)
        out += v.out
        for fn in m.functions:
            if fn.complexity > 10:
                out.append(Finding(file=m.file, line=fn.lineno, function=fn.qualname, rule="high-complexity",
                                   category="maintainability", severity="medium" if fn.complexity <= 20 else "high",
                                   title="High cyclomatic complexity",
                                   message=f"`{fn.qualname}` has complexity {fn.complexity} (threshold 10).",
                                   suggestion="Split into smaller functions.", detector="ast-rules"))
            n_lines = fn.end_lineno - fn.lineno + 1
            if n_lines > 60:
                out.append(Finding(file=m.file, line=fn.lineno, function=fn.qualname, rule="long-function",
                                   category="maintainability", severity="low", title="Long function",
                                   message=f"`{fn.qualname}` is {n_lines} lines long.", detector="ast-rules",
                                   suggestion="Extract helpers."))
            if not fn.docstring and not fn.name.startswith("_"):
                out.append(Finding(file=m.file, line=fn.lineno, function=fn.qualname, rule="missing-docstring",
                                   category="maintainability", severity="info", title="Missing docstring",
                                   message=f"`{fn.qualname}` has no docstring, so its intended behaviour is undocumented.",
                                   detector="ast-rules", suggestion="Document inputs, outputs and an example."))
    for e in cb.parse_errors:
        out.append(Finding(file=e["file"], line=e["line"], rule="syntax-error", category="bug", severity="critical",
                           title="Syntax error", message=e["message"], detector="parser"))
    return out


def run_pyflakes(cb: CodeBase) -> list[Finding]:
    try:
        import pyflakes  # noqa: F401
    except ImportError:
        return []
    files = [m.file for m in cb.modules]
    if not files:
        return []
    proc = subprocess.run([sys.executable, "-m", "pyflakes", *files], cwd=cb.root, capture_output=True, text=True)
    out = []
    for line in proc.stdout.splitlines():
        m = re.match(r"(.+?):(\d+):(?:\d+:)? (.*)", line)
        if m:
            msg = m.group(3)
            sev = "medium" if "undefined name" in msg else "low"
            out.append(Finding(file=m.group(1).removeprefix("./"), line=int(m.group(2)), rule="pyflakes", category="bug" if sev == "medium" else "style",
                               severity=sev, title="Pyflakes: " + msg.split("'")[0].strip(), message=msg, detector="pyflakes"))
    return out


def run_bandit(cb: CodeBase) -> list[Finding]:
    if not shutil.which("bandit"):
        return []
    files = [m.file for m in cb.modules]
    if not files:
        return []
    proc = subprocess.run(["bandit", "-q", "-f", "json", *files], cwd=cb.root, capture_output=True, text=True)
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return []
    sev_map = {"HIGH": "high", "MEDIUM": "medium", "LOW": "low"}
    cat_rules = {"B307": "dangerous-call:eval", "B608": "sql-injection", "B105": "hardcoded-secret", "B110": "bare-except"}
    out = []
    for r in data.get("results", []):
        out.append(Finding(file=r["filename"].removeprefix("./"), line=r["line_number"], rule=cat_rules.get(r["test_id"], f"bandit:{r['test_id']}"),
                           category="security", severity=sev_map.get(r["issue_severity"], "low"),
                           title=f"Bandit {r['test_id']}: {r['test_name']}", message=r["issue_text"], detector="bandit",
                           confidence=r["issue_confidence"].lower()))
    return out


def analyse(cb: CodeBase) -> list[Finding]:
    return run_builtin(cb) + run_pyflakes(cb) + run_bandit(cb)
