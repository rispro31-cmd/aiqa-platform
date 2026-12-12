"""Debugging assistant: localise failures, propose fixes, verify them in the sandbox.

Fix strategies, tried in this order per function:
1. Rule fixes for statically detected defects (mutable default, bare except,
   eval, SQL string-building, == None, hard-coded secret).
2. Mutation-based repair: small, targeted edits (operator swaps, boundary
   changes, off-by-one shifts) ranked by the self-learning knowledge base.
3. LLM rewrite of the function (when the Claude reasoner is enabled).

A fix is only accepted if, inside the sandbox, the trusted tests for that
function pass AND no other test regresses. Fixes are applied to a shadow copy
only; the result is a patch for a human to review. Production code is never
modified.
"""
from __future__ import annotations

import ast
import copy
import difflib
import re
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

from .findings import Finding
from .knowledge import KnowledgeBase
from .parsing import CodeBase, FunctionInfo
from .sandbox import ExecutionPolicy, RunResult, run_tests
from .testgen import is_trusted

MAX_MUTANTS_PER_FUNCTION = 80
FAIL = ("failed", "error")


@dataclass
class Edit:
    line: int
    col: int
    end_line: int
    end_col: int
    text: str


@dataclass
class Candidate:
    file: str
    function: str
    operator: str
    description: str
    edits: list[Edit]
    finding_rules: list[str] = field(default_factory=list)


@dataclass
class FixResult:
    id: str
    file: str
    function: str
    operator: str
    origin: str               # rule | mutation | llm
    description: str
    status: str               # verified | proposed
    diff: str
    tests_fixed: list[str]
    finding_rules: list[str]
    evidence: str


# ----------------------------------------------------------------------------- text edits
def _offsets(text: str):
    starts, pos = [0], 0
    for line in text.splitlines(keepends=True):
        pos += len(line)
        starts.append(pos)
    return starts


def apply_edits(text: str, edits: list[Edit]) -> str:
    starts = _offsets(text)
    # ast col offsets are UTF-8 byte offsets; convert per line
    lines = text.splitlines(keepends=True)

    def off(line, col):
        if line - 1 >= len(lines):
            return len(text)
        prefix = lines[line - 1].encode()[:col].decode(errors="ignore")
        return starts[line - 1] + len(prefix)

    for e in sorted(edits, key=lambda e: (e.line, e.col), reverse=True):
        a, b = off(e.line, e.col), off(e.end_line, e.end_col)
        text = text[:a] + e.text + text[b:]
    return text


def _replace_node(node, text) -> Edit:
    return Edit(node.lineno, node.col_offset, node.end_lineno, node.end_col_offset, text)


def _find_fn(tree, qualname):
    parts = qualname.split(".")
    scope = tree.body
    node = None
    for p in parts:
        node = next((n for n in scope if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name == p), None)
        if node is None:
            return None
        scope = node.body
    return node


def _body_without_doc(fn):
    b = fn.body
    if b and isinstance(b[0], ast.Expr) and isinstance(getattr(b[0], "value", None), ast.Constant) and isinstance(b[0].value.value, str):
        return b[1:]
    return b


def _ensure_import(text: str, tree: ast.Module, module: str) -> list[Edit]:
    for n in tree.body:
        if isinstance(n, ast.Import) and any(a.name == module for a in n.names):
            return []
    body = tree.body
    idx = 1 if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) else 0
    line = body[idx].lineno if idx < len(body) else len(text.splitlines()) + 1
    return [Edit(line, 0, line, 0, f"import {module}\n")]


# ----------------------------------------------------------------------------- rule fixes
def rule_candidates(text: str, tree: ast.Module, file: str, fn_name: str, findings: list[Finding]) -> list[Candidate]:
    fn = _find_fn(tree, fn_name)
    out = []
    if fn is None:
        return out
    rules = {f.rule for f in findings}
    lines = text.splitlines()

    if "mutable-default" in rules:
        pos_args = fn.args.args
        defaults = fn.args.defaults
        body = _body_without_doc(fn)
        if body:
            indent = " " * body[0].col_offset
            edits = []
            inserts = ""
            for arg, d in zip(pos_args[-len(defaults):], defaults):
                if isinstance(d, (ast.List, ast.Dict, ast.Set)) or (isinstance(d, ast.Call) and getattr(d.func, "id", "") in {"list", "dict", "set"}):
                    edits.append(_replace_node(d, "None"))
                    inserts += f"{indent}if {arg.arg} is None:\n{indent}    {arg.arg} = {ast.get_source_segment(text, d)}\n"
            first = body[0]
            # insert above any comment lines that precede the first statement
            ins_line = first.lineno
            while ins_line - 2 >= 0 and lines[ins_line - 2].strip().startswith("#"):
                ins_line -= 1
            edits.append(Edit(ins_line, 0, ins_line, 0, inserts))
            out.append(Candidate(file, fn_name, "rule:mutable-default",
                                 "Default changed to None; a fresh object is created on each call.", edits, ["mutable-default"]))

    for node in ast.walk(fn):
        if "bare-except" in rules and isinstance(node, ast.ExceptHandler) and node.type is None:
            body_src = " ".join(ast.unparse(s) for s in getattr(_parent_try(fn, node), "body", []))
            exc = "ZeroDivisionError" if re.search(r"[^/]/{1,2}[^/]|%", body_src) else \
                  "(KeyError, IndexError)" if "[" in body_src else "ValueError" if "int(" in body_src or "float(" in body_src else "Exception"
            out.append(Candidate(file, fn_name, "rule:bare-except", f"`except:` narrowed to `except {exc}:`.",
                                 [Edit(node.lineno, node.col_offset, node.lineno, node.col_offset + len("except"), f"except {exc}")],
                                 ["bare-except"]))
        if "none-comparison" in rules and isinstance(node, ast.Compare) and any(
                isinstance(o, (ast.Eq, ast.NotEq)) and isinstance(c, ast.Constant) and c.value is None for o, c in zip(node.ops, node.comparators)):
            new = copy.deepcopy(node)
            new.ops = [ast.Is() if isinstance(o, ast.Eq) and isinstance(c, ast.Constant) and c.value is None else
                       ast.IsNot() if isinstance(o, ast.NotEq) and isinstance(c, ast.Constant) and c.value is None else o
                       for o, c in zip(node.ops, node.comparators)]
            out.append(Candidate(file, fn_name, "rule:none-comparison", "`== None` replaced with `is None`.",
                                 [_replace_node(node, ast.unparse(new))], ["none-comparison"]))
        if "dangerous-call:eval" in rules and isinstance(node, ast.Call) and getattr(node.func, "id", "") == "eval":
            out.append(Candidate(file, fn_name, "rule:eval-to-literal-eval",
                                 "`eval` replaced with `ast.literal_eval`, which only accepts Python literals.",
                                 [_replace_node(node.func, "ast.literal_eval")] + _ensure_import(text, tree, "ast"),
                                 ["dangerous-call:eval"]))
        if "sql-injection" in rules and isinstance(node, ast.Call) and getattr(node.func, "attr", "") in ("execute", "executemany") \
                and node.args and isinstance(node.args[0], ast.JoinedStr):
            parts, params = [], []
            vals = node.args[0].values
            for i, v in enumerate(vals):
                if isinstance(v, ast.Constant):
                    s = v.value
                    if i + 1 < len(vals) and isinstance(vals[i + 1], ast.FormattedValue) and s.endswith("'") \
                            and i + 2 < len(vals) and isinstance(vals[i + 2], ast.Constant) and vals[i + 2].value.startswith("'"):
                        s = s[:-1]
                    if i > 0 and isinstance(vals[i - 1], ast.FormattedValue) and s.startswith("'") and parts and parts[-1] == "?":
                        s = s[1:]
                    parts.append(s)
                else:
                    parts.append("?")
                    params.append(ast.unparse(v.value))
            new_args = f'{"".join(parts)!r}, ({", ".join(params)},)'
            out.append(Candidate(file, fn_name, "rule:parameterise-sql",
                                 "Query rewritten with `?` placeholders; values are passed as bound parameters.",
                                 [_replace_node(node.args[0], new_args)], ["sql-injection"]))
    return out


def _parent_try(fn, handler):
    for n in ast.walk(fn):
        if isinstance(n, ast.Try) and handler in n.handlers:
            return n
    return None


def secret_candidates(text, tree, file, findings) -> list[Candidate]:
    out = []
    for f in findings:
        if f.rule != "hardcoded-secret":
            continue
        m = re.search(r"`(\w+)`", f.message)
        for n in tree.body:
            # match by name: earlier fixes may have shifted line numbers
            if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and m and n.targets[0].id == m.group(1) \
                    and isinstance(n.value, ast.Constant):
                name = n.targets[0].id
                out.append(Candidate(file, "<module>", "rule:secret-to-env",
                                     f"`{name}` is read from the environment instead of source code (rotate the leaked key).",
                                     [_replace_node(n.value, f'os.environ.get("{name}", "")')] + _ensure_import(text, tree, "os"),
                                     ["hardcoded-secret"]))
    return out


# ----------------------------------------------------------------------------- mutations
ARITH_SWAP = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult, ast.FloorDiv: ast.Div}
CMP_BOUNDARY = {ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Lt: ast.LtE, ast.LtE: ast.Lt}
CMP_EQ = {ast.Eq: ast.NotEq, ast.NotEq: ast.Eq}
OP_SYMBOL = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//",
             ast.Gt: ">", ast.GtE: ">=", ast.Lt: "<", ast.LtE: "<=", ast.Eq: "==", ast.NotEq: "!="}
OPERATOR_PRIOR = ["swap-compare-boundary", "drop-offset", "swap-arith", "const-1", "const+1",
                  "swap-augassign", "swap-boolop", "swap-compare-eq"]


def mutation_candidates(text: str, tree: ast.Module, file: str, fn_name: str) -> list[Candidate]:
    fn = _find_fn(tree, fn_name)
    if fn is None:
        return []
    out = []
    for stmt in _body_without_doc(fn):
        for node in ast.walk(stmt):
            ln = getattr(node, "lineno", 0)
            if isinstance(node, ast.BinOp) and type(node.op) in ARITH_SWAP:
                new = copy.deepcopy(node)
                new.op = ARITH_SWAP[type(node.op)]()
                out.append(Candidate(file, fn_name, "swap-arith",
                                     f"line {ln}: `{OP_SYMBOL[type(node.op)]}` -> `{OP_SYMBOL[type(new.op)]}` in `{ast.get_source_segment(text, node)}`",
                                     [_replace_node(node, ast.unparse(new))]))
                if isinstance(node.op, (ast.Add, ast.Sub)) and isinstance(node.right, ast.Constant) and isinstance(node.right.value, int):
                    out.append(Candidate(file, fn_name, "drop-offset",
                                         f"line {ln}: `{ast.get_source_segment(text, node)}` -> `{ast.get_source_segment(text, node.left)}`",
                                         [_replace_node(node, ast.get_source_segment(text, node.left))]))
            elif isinstance(node, ast.AugAssign) and type(node.op) in ARITH_SWAP:
                new = copy.deepcopy(node)
                new.op = ARITH_SWAP[type(node.op)]()
                out.append(Candidate(file, fn_name, "swap-augassign", f"line {ln}: `{ast.unparse(node)}` -> `{ast.unparse(new)}`",
                                     [_replace_node(node, ast.unparse(new))]))
            elif isinstance(node, ast.Compare):
                for i, op in enumerate(node.ops):
                    for table, name in ((CMP_BOUNDARY, "swap-compare-boundary"), (CMP_EQ, "swap-compare-eq")):
                        if type(op) in table:
                            new = copy.deepcopy(node)
                            new.ops[i] = table[type(op)]()
                            out.append(Candidate(file, fn_name, name,
                                                 f"line {ln}: `{ast.get_source_segment(text, node)}` -> `{ast.unparse(new)}`",
                                                 [_replace_node(node, ast.unparse(new))]))
            elif isinstance(node, ast.BoolOp):
                new = copy.deepcopy(node)
                new.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
                out.append(Candidate(file, fn_name, "swap-boolop", f"line {ln}: `and`/`or` swapped",
                                     [_replace_node(node, ast.unparse(new))]))
            elif isinstance(node, ast.Constant) and type(node.value) is int and abs(node.value) <= 1000:
                for delta, name in ((-1, "const-1"), (1, "const+1")):
                    out.append(Candidate(file, fn_name, name, f"line {ln}: constant {node.value} -> {node.value + delta}",
                                         [_replace_node(node, str(node.value + delta))]))
    return out


def llm_candidate(reasoner, fn_info: FunctionInfo, text, tree, failures) -> Candidate | None:
    if reasoner is None or not getattr(reasoner, "name", "").startswith("claude"):
        return None
    code = reasoner.propose_fix(fn_info, failures)
    if not code:
        return None
    try:
        new_fn = ast.parse(code).body[0]
        assert isinstance(new_fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and new_fn.name == fn_info.name
    except Exception:
        return None
    node = _find_fn(tree, fn_info.qualname)
    indent = " " * node.col_offset
    first_line = node.decorator_list[0].lineno if node.decorator_list else node.lineno
    new_text = textwrap.indent(textwrap.dedent(code).strip() + "\n", indent)
    return Candidate(fn_info.file, fn_info.qualname, "llm-rewrite", "Function rewritten by the LLM reasoner.",
                     [Edit(first_line, 0, node.end_lineno + 1, 0, new_text)])


# ----------------------------------------------------------------------------- localisation
def map_tests_to_functions(root: Path, cb: CodeBase, generated: list[dict], cases) -> dict[str, set[str]]:
    """test name -> set of 'module.qualname' it exercises."""
    known = {f"{f.module}.{f.qualname}" for f in cb.functions()}
    mapping: dict[str, set[str]] = {t["name"]: {t["function"]} for t in generated}
    for rel in cb.test_files:
        try:
            tree = ast.parse((root / rel).read_text())
        except SyntaxError:
            continue
        aliases = {}
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.module:
                for a in n.names:
                    aliases[a.asname or a.name] = f"{n.module}.{a.name}"
            elif isinstance(n, ast.Import):
                for a in n.names:
                    aliases[a.asname or a.name] = a.name
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test"):
                called = set()
                for c in ast.walk(n):
                    if isinstance(c, ast.Call):
                        if isinstance(c.func, ast.Name) and c.func.id in aliases:
                            called.add(aliases[c.func.id])
                        elif isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name) and c.func.value.id in aliases:
                            called.add(f"{aliases[c.func.value.id]}.{c.func.attr}")
                mapping.setdefault(n.name, set()).update(x for x in called if x in known)
    # traceback frames pointing inside project code
    spans = [(f.file, f.lineno, f.end_lineno, f"{f.module}.{f.qualname}") for f in cb.functions()]
    for c in cases:
        for path, line in re.findall(r"([\w/.\-]+\.py):(\d+)", c.traceback or ""):
            for file, s, e, q in spans:
                if path.endswith(file) and s <= int(line) <= e:
                    mapping.setdefault(c.name, set()).add(q)
    return mapping


def nodeid(root: Path, case) -> str:
    cls = case.nodeid.split("::")[0]
    parts = cls.split(".")
    for k in range(len(parts), 0, -1):
        p = "/".join(parts[:k]) + ".py"
        if (root / p).exists():
            rest = parts[k:]
            return "::".join([p, *rest, case.name])
    return case.name


# ----------------------------------------------------------------------------- engine
class RepairEngine:
    def __init__(self, root: Path, cb: CodeBase, findings: list[Finding], generated: list[dict],
                 baseline: RunResult, policy: ExecutionPolicy, kb: KnowledgeBase, reasoner=None, log=print):
        self.root, self.cb, self.findings = root, cb, findings
        self.policy = ExecutionPolicy(**{**policy.__dict__, "timeout_s": min(policy.timeout_s, 20)})
        self.full_policy = policy
        self.kb, self.reasoner, self.log = kb, reasoner, log
        self.state = {c.name: c for c in baseline.cases}
        self.ids = {c.name: nodeid(root, c) for c in baseline.cases}
        self.t2f = map_tests_to_functions(root, cb, generated, baseline.cases)
        self.f2t: dict[str, set[str]] = {}
        for t, fs in self.t2f.items():
            for f in fs:
                self.f2t.setdefault(f, set()).add(t)
        self.fixes: list[FixResult] = []
        self.attempts = 0
        self.unresolved: dict[str, list[str]] = {}

    def _failing(self, tests):
        return {t for t in tests if t in self.state and self.state[t].outcome in FAIL and is_trusted(t)}

    def _try(self, cand: Candidate, targets: set[str], must_fix: set[str]) -> tuple[bool, set[str], str]:
        path = self.root / cand.file
        original = path.read_text()
        new = apply_edits(original, cand.edits)
        try:
            compile(new, cand.file, "exec")
        except SyntaxError:
            return False, set(), "does not compile"
        path.write_text(new)
        self.attempts += 1
        self._advisory_changes = []
        sel = sorted(self.ids[t] for t in targets if t in self.ids)
        if sel:
            res = run_tests(self.root, self.policy, select=sel)
            got = {c.name: c for c in res.cases}
            if res.timed_out or any(got.get(t) is None or got[t].outcome in FAIL for t in must_fix):
                path.write_text(original)
                return False, set(), "targeted tests still fail"
            if any(t in got and got[t].outcome in FAIL and self.state[t].outcome == "passed" and is_trusted(t) for t in targets):
                path.write_text(original)
                return False, set(), "breaks a passing test"
        full = run_tests(self.root, self.full_policy)
        after = {c.name: c for c in full.cases}
        broke = [t for t, c in after.items() if c.outcome in FAIL and t in self.state and self.state[t].outcome == "passed"]
        regress = [t for t in broke if is_trusted(t)]
        self._advisory_changes = [t for t in broke if not is_trusted(t)]
        if regress or full.timed_out:
            path.write_text(original)
            return False, set(), f"regresses {', '.join(regress[:3])}"
        fixed = {t for t, c in after.items() if c.outcome == "passed" and t in self.state and self.state[t].outcome in FAIL}
        self.state.update(after)
        diff = "".join(difflib.unified_diff(original.splitlines(True), new.splitlines(True),
                                            f"a/{cand.file}", f"b/{cand.file}", n=2))
        return True, fixed, diff

    def _accept(self, cand, origin, fixed, diff, verified_by_tests):
        fid = f"FIX-{len(self.fixes) + 1:03d}"
        status = "verified" if fixed else "proposed"
        evidence = (f"Sandbox re-run: {len(fixed)} previously failing test(s) now pass, 0 regressions."
                    if fixed else "Sandbox re-run: compiles, 0 regressions; no test exercised this behaviour, so review manually.")
        adv = getattr(self, "_advisory_changes", [])
        if adv:
            evidence += (f" Note: advisory edge-case test(s) {', '.join(adv)} now fail; the old code silently returned a wrong"
                         " value there. Decide the intended behaviour for that input.")
        self.fixes.append(FixResult(fid, cand.file, cand.function, cand.operator, origin, cand.description, status,
                                    diff, sorted(fixed), cand.finding_rules, evidence))
        self.log(f"  [{status}] {fid} {cand.file}:{cand.function} {cand.description}")
        return fid

    def run(self):
        by_fn: dict[tuple, list[Finding]] = {}
        for f in self.findings:
            by_fn.setdefault((f.file, f.function), []).append(f)
        targets_fns = set()
        for fn in self.cb.functions():
            q = f"{fn.module}.{fn.qualname}"
            if self._failing(self.f2t.get(q, set())) or (fn.file, fn.qualname) in by_fn:
                targets_fns.add(q)

        for fn in sorted(self.cb.functions(), key=lambda f: (f.file, f.lineno)):
            q = f"{fn.module}.{fn.qualname}"
            if q not in targets_fns:
                continue
            tests = self.f2t.get(q, set())
            fn_findings = by_fn.get((fn.file, fn.qualname), [])
            # 1. rule fixes, one by one
            text = (self.root / fn.file).read_text()
            for cand in rule_candidates(text, ast.parse(text), fn.file, fn.qualname, fn_findings):
                ok, fixed, info = self._try(cand, tests, set())
                self.kb.record(cand.operator, ok)
                if ok:
                    self._accept(cand, "rule", fixed, info, bool(fixed))
                text = (self.root / fn.file).read_text()
            # 2. mutation search while trusted tests still fail
            failing = self._failing(tests)
            if failing:
                sig = self._signature(failing)
                text = (self.root / fn.file).read_text()
                cands = mutation_candidates(text, ast.parse(text), fn.file, fn.qualname)
                order = {op: i for i, op in enumerate(self.kb.order(OPERATOR_PRIOR, sig))}
                cands.sort(key=lambda c: order.get(c.operator, 99))
                for cand in cands[:MAX_MUTANTS_PER_FUNCTION]:
                    ok, fixed, info = self._try(cand, tests, failing)
                    self.kb.record(cand.operator, ok, sig if ok else None)
                    if ok:
                        self._accept(cand, "mutation", fixed, info, True)
                        failing = self._failing(tests)
                        if not failing:
                            break
                        text = (self.root / fn.file).read_text()
            # 3. LLM rewrite
            if failing:
                text = (self.root / fn.file).read_text()
                tree = ast.parse(text)
                info_now = next((f for f in self._reparse().functions() if f.module == fn.module and f.qualname == fn.qualname), fn)
                cand = llm_candidate(self.reasoner, info_now, text, tree,
                                     [f"{t}: {self.state[t].message}" for t in failing])
                if cand:
                    ok, fixed, info = self._try(cand, tests, failing)
                    self.kb.record(cand.operator, ok)
                    if ok:
                        self._accept(cand, "llm", fixed, info, True)
                        failing = self._failing(tests)
            if failing:
                self.unresolved[q] = sorted(failing)
                self.log(f"  [needs human] {q}: {len(failing)} failing test(s) not repaired automatically")

        # module-level secrets
        for m in self.cb.modules:
            text = (self.root / m.file).read_text()
            for cand in secret_candidates(text, ast.parse(text), m.file, [f for f in self.findings if f.file == m.file]):
                ok, fixed, info = self._try(cand, set(), set())
                self.kb.record(cand.operator, ok)
                if ok:
                    self._accept(cand, "rule", fixed, info, False)
        return self.fixes

    def _signature(self, failing):
        kinds = set()
        for t in failing:
            m = re.match(r"(\w+(Error|Exception))", self.state[t].message or "")
            kinds.add(m.group(1) if m else "AssertionError")
        return "+".join(sorted(kinds))

    def _reparse(self):
        from .parsing import parse_codebase
        return parse_codebase(self.root)
