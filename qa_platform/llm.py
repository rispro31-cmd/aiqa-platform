"""LLM-based code understanding.

Two interchangeable reasoners share one interface:

* ``ClaudeReasoner``  - calls the Anthropic API (set ANTHROPIC_API_KEY). Finds
  logical errors and security weaknesses, writes extra unit tests and proposes
  fixes for functions that small mutations cannot repair (e.g. unfinished code).
* ``HeuristicReasoner`` - offline fallback with no network access. It checks
  the code against its own docstring (spec/implementation mismatch) and looks
  for classic logic-error shapes. It is clearly labelled in every report so
  nobody mistakes it for model output.

The platform picks Claude automatically when a key is present.
"""
from __future__ import annotations

import ast
import json
import os
import re
import textwrap

from .findings import Finding
from .parsing import CodeBase, FunctionInfo

DEFAULT_MODEL = os.environ.get("AIQA_MODEL", "claude-sonnet-5-5")


class Reasoner:
    name = "base"

    def review(self, cb: CodeBase) -> list[Finding]:
        raise NotImplementedError

    def generate_tests(self, fn: FunctionInfo) -> str:
        return ""

    def propose_fix(self, fn: FunctionInfo, failures: list[str]) -> str | None:
        return None


# --------------------------------------------------------------------------- heuristic
class HeuristicReasoner(Reasoner):
    name = "heuristic-reasoner (offline)"

    def review(self, cb):
        out = []
        for m in cb.modules:
            for fn in m.functions:
                out += self._review_fn(fn)
        return out

    def _f(self, fn, line, **kw):
        return Finding(file=fn.file, line=line, function=fn.qualname, detector=self.name, **kw)

    def _review_fn(self, fn: FunctionInfo):
        out = []
        try:
            tree = ast.parse(textwrap.dedent(fn.source))
        except SyntaxError:
            return out
        doc = fn.docstring.lower()
        offset = fn.lineno - 1
        for node in ast.walk(tree):
            # range(len(x) - 1) used to iterate: classic off-by-one
            if isinstance(node, ast.For) and isinstance(node.iter, ast.Call) and getattr(node.iter.func, "id", "") == "range":
                txt = ast.unparse(node.iter)
                if re.search(r"range\(len\([^)]*\)\s*-\s*1\)", txt):
                    out.append(self._f(fn, offset + node.lineno, rule="logic:off-by-one", category="bug", severity="high",
                                       title="Likely off-by-one loop",
                                       message=f"`for ... in {txt}` skips the last element.",
                                       cause="Loop bound subtracts 1 from the length; range() already excludes the end.",
                                       suggestion="Iterate with `range(len(...))` or directly over the sequence.",
                                       confidence="medium"))
            # docstring says "or more"/"at least" but code uses a strict comparison
            if isinstance(node, ast.Compare) and len(node.ops) == 1:
                op = node.ops[0]
                if re.search(r"\b(or more|at least|minimum of|or above)\b", doc) and isinstance(op, ast.Gt):
                    out.append(self._f(fn, offset + node.lineno, rule="logic:boundary", category="bug", severity="high",
                                       title="Boundary condition contradicts docstring",
                                       message=f"Docstring promises an inclusive threshold, code uses `{ast.unparse(node)}`.",
                                       cause="Strict `>` excludes the boundary value the spec includes.",
                                       suggestion="Use `>=`.", confidence="high"))
                if re.search(r"\b(or less|at most|maximum of|or below)\b", doc) and isinstance(op, ast.Lt):
                    out.append(self._f(fn, offset + node.lineno, rule="logic:boundary", category="bug", severity="high",
                                       title="Boundary condition contradicts docstring",
                                       message=f"Docstring promises an inclusive limit, code uses `{ast.unparse(node)}`.",
                                       suggestion="Use `<=`.", confidence="high"))
            # mean/average divided by n-1
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and re.search(r"\b(mean|average)\b", doc):
                if re.search(r"len\([^)]*\)\s*-\s*1", ast.unparse(node.right)):
                    out.append(self._f(fn, offset + node.lineno, rule="logic:wrong-denominator", category="bug", severity="high",
                                       title="Mean divides by n - 1",
                                       message="An arithmetic mean divides by the count, not count - 1.",
                                       cause="Sample-variance formula (Bessel's correction) used for a plain average.",
                                       suggestion="Divide by `len(values)` and guard against an empty list.",
                                       confidence="high"))
            # discount/subtract wording but the code adds
            if isinstance(node, ast.Return) and isinstance(node.value, ast.BinOp) and isinstance(node.value.op, ast.Add):
                if re.search(r"\b(discount|off|minus|subtract|deduct)\b", doc):
                    out.append(self._f(fn, offset + node.lineno, rule="logic:wrong-operator", category="bug", severity="high",
                                       title="Operator contradicts docstring",
                                       message=f"Docstring describes a reduction but the code returns `{ast.unparse(node.value)}`.",
                                       cause="`+` used where the spec implies `-`.",
                                       suggestion="Subtract the discount amount instead of adding it.",
                                       confidence="medium"))
        return out


# --------------------------------------------------------------------------- Claude
REVIEW_PROMPT = """You are a senior Python reviewer. Find LOGICAL ERRORS and SECURITY WEAKNESSES in this file.
Ignore pure style. Compare each function with its docstring. Reply with JSON only:
{{"findings":[{{"line":int,"function":str,"category":"bug"|"security","severity":"critical"|"high"|"medium"|"low",
"title":str,"message":str,"cause":str,"suggestion":str,"confidence":"high"|"medium"|"low"}}]}}

File: {file}
```python
{source}
```"""

TEST_PROMPT = """Write additional pytest unit tests for this function, based on its docstring (the spec), not on its current
behaviour. Cover normal cases, boundaries and invalid input. Import it with `from {module} import {name}`.
Return only a python code block.

```python
{source}
```"""

FIX_PROMPT = """This function fails its tests. Return ONLY the corrected full function in one python code block,
same name and signature, no explanation. Do not touch anything else.

```python
{source}
```
Failures:
{failures}"""


class ClaudeReasoner(Reasoner):
    def __init__(self, model: str = DEFAULT_MODEL):
        import anthropic
        self.client = anthropic.Anthropic()
        self.model = model
        self.name = f"claude ({model})"

    def _ask(self, prompt: str, max_tokens=2000) -> str:
        msg = self.client.messages.create(model=self.model, max_tokens=max_tokens,
                                          messages=[{"role": "user", "content": prompt}])
        return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")

    @staticmethod
    def _code(text: str) -> str:
        m = re.search(r"```(?:python)?\n(.*?)```", text, re.S)
        return (m.group(1) if m else text).strip()

    def review(self, cb):
        out = []
        for m in cb.modules:
            try:
                raw = self._ask(REVIEW_PROMPT.format(file=m.file, source=m.source))
                data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
            except Exception as e:  # network/model/JSON problems must not kill the run
                out.append(Finding(file=m.file, line=0, rule="llm-error", category="style", severity="info",
                                   title="LLM review unavailable", message=str(e)[:200], detector=self.name))
                continue
            for f in data.get("findings", []):
                out.append(Finding(file=m.file, line=int(f.get("line", 0)), function=f.get("function", ""),
                                   rule=f"llm:{f.get('category', 'bug')}", category=f.get("category", "bug"),
                                   severity=f.get("severity", "medium"), title=f.get("title", "LLM finding"),
                                   message=f.get("message", ""), cause=f.get("cause", ""),
                                   suggestion=f.get("suggestion", ""), confidence=f.get("confidence", "medium"),
                                   detector=self.name))
        return out

    def generate_tests(self, fn):
        try:
            return self._code(self._ask(TEST_PROMPT.format(module=fn.module, name=fn.name, source=fn.source)))
        except Exception:
            return ""

    def propose_fix(self, fn, failures):
        try:
            return self._code(self._ask(FIX_PROMPT.format(source=fn.source, failures="\n".join(failures)[:3000])))
        except Exception:
            return None


def get_reasoner(prefer: str = "auto") -> Reasoner:
    if prefer in ("auto", "claude") and os.environ.get("ANTHROPIC_API_KEY"):
        try:
            return ClaudeReasoner()
        except Exception:
            if prefer == "claude":
                raise
    return HeuristicReasoner()
