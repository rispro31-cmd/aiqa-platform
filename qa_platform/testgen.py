"""Automated unit-test generation.

Test families (the prefix of each generated test name says which):

* ``test_spec__``   - from docstring examples. These encode the *documented*
                      behaviour, so they are trusted as an oracle for repair.
* ``test_state__``  - functions with mutable defaults must give the same result
                      when called twice (catches state leaking between calls).
* ``test_robust__`` - edge inputs (empty collections) must not crash with an
                      unexpected exception. Advisory: a human decides the
                      intended behaviour, so they are not used to accept fixes.
* ``test_security__`` - probes for injection/eval weaknesses flagged by static
                      analysis. Trusted as an oracle.
* ``test_llm__``    - extra tests written by the LLM reasoner (when available).
"""
from __future__ import annotations

import ast
import doctest
import re
from dataclasses import dataclass, field
from pathlib import Path

from .findings import Finding
from .parsing import CodeBase, FunctionInfo

GEN_DIR = "aiqa_generated"
TRUSTED_PREFIXES = ("test_spec__", "test_state__", "test_security__", "test_llm__")
COLLECTION_HINT = re.compile(r"^(values|items|lst|list|seq|sequence|data|elements|numbers|nums|records|rows|xs|arr|array)$")


@dataclass
class GeneratedSuite:
    files: dict[str, str] = field(default_factory=dict)       # relative path -> source
    tests: list[dict] = field(default_factory=list)            # {name, function, family, module}

    def add(self, module_file: str, name: str, fn: FunctionInfo, family: str, body: str):
        self.files.setdefault(module_file, "")
        self.files[module_file] += body
        self.tests.append({"name": name, "function": f"{fn.module}.{fn.qualname}", "family": family,
                           "file": module_file})


def _safe(s: str) -> str:
    return re.sub(r"\W", "_", s)


def _examples(fn: FunctionInfo):
    try:
        return doctest.DocTestParser().get_examples(fn.docstring)
    except ValueError:
        return []


def _literal(text: str):
    try:
        return True, ast.literal_eval(text.strip())
    except Exception:
        return False, None


def _spec_tests(fn, suite, gen_file):
    for i, ex in enumerate(_examples(fn), 1):
        src = ex.source.strip()
        if fn.name not in src:
            continue
        name = f"test_spec__{_safe(fn.qualname)}__{i}"
        want = ex.want.strip()
        if ex.exc_msg is not None or want.startswith("Traceback"):
            exc = (ex.exc_msg or "Exception").split(":")[0].strip() or "Exception"
            body = f"\n\ndef {name}():\n    with pytest.raises({exc}):\n        {src}\n"
        else:
            ok, val = _literal(want)
            if ok:
                body = (f"\n\ndef {name}():\n    # documented example: {src} -> {want}\n"
                        f"    assert {src} == {val!r}\n")
            else:
                body = f"\n\ndef {name}():\n    assert repr({src}) == {want!r}\n"
        suite.add(gen_file, name, fn, "spec", body)


def _state_tests(fn, suite, gen_file, mutable_default_funcs):
    if fn.qualname not in mutable_default_funcs or fn.is_method:
        return
    exs = [e for e in _examples(fn) if fn.name in e.source]
    call = exs[0].source.strip() if exs else None
    if not call:
        required = len(fn.args) - fn.defaults
        call = f"{fn.name}({', '.join(['1'] * required)})"
    name = f"test_state__{_safe(fn.qualname)}"
    body = (f"\n\ndef {name}():\n    # calling twice with the default must not leak state\n"
            f"    first = copy.deepcopy({call})\n    second = copy.deepcopy({call})\n"
            f"    assert first == second\n")
    suite.add(gen_file, name, fn, "state", body)


def _robust_tests(fn, suite, gen_file):
    if fn.is_method:
        return
    exs = [e for e in _examples(fn) if e.source.strip().startswith(fn.name + "(")]
    if not exs:
        return
    try:
        call = ast.parse(exs[0].source.strip(), mode="eval").body
    except SyntaxError:
        return
    if not isinstance(call, ast.Call):
        return
    for idx, arg_name in enumerate(fn.args):
        if COLLECTION_HINT.match(arg_name) and idx < len(call.args):
            args = [ast.unparse(a) for a in call.args]
            args[idx] = "[]"
            src = f"{fn.name}({', '.join(args)})"
            name = f"test_robust__{_safe(fn.qualname)}__empty_{arg_name}"
            body = (f"\n\ndef {name}():\n    # edge case: empty `{arg_name}` should be handled deliberately\n"
                    f"    try:\n        {src}\n    except (ValueError, TypeError, NotImplementedError):\n        pass\n")
            suite.add(gen_file, name, fn, "robust", body)


def _security_tests(fn, suite, gen_file, findings_by_fn):
    rules = findings_by_fn.get((fn.file, fn.qualname), set())
    if fn.is_method:
        return
    if "dangerous-call:eval" in rules and len(fn.args) == 1:
        name = f"test_security__{_safe(fn.qualname)}__no_code_execution"
        body = (f"\n\ndef {name}(tmp_path):\n    # an injected expression must be rejected, not executed\n"
                f"    marker = tmp_path / 'pwned'\n"
                f"    payload = \"__import__('pathlib').Path(%r).write_text('x')\" % str(marker)\n"
                f"    try:\n        {fn.name}(payload)\n    except Exception:\n        pass\n"
                f"    assert not marker.exists()\n")
        suite.add(gen_file, name, fn, "security", body)
    if "sql-injection" in rules and len(fn.args) == 2:
        m = re.search(r"SELECT\s+(.+?)\s+FROM\s+(\w+)\s+WHERE\s+(\w+)\s*=", fn.source, re.I | re.S)
        if m:
            cols = [c.strip() for c in m.group(1).split(",") if re.match(r"^\w+$", c.strip())]
            table, key = m.group(2), m.group(3)
            if key not in cols:
                cols.append(key)
            values = ", ".join("'real'" if c == key else "1" for c in cols)
            name = f"test_security__{_safe(fn.qualname)}__sql_injection"
            body = (f"\n\ndef {name}():\n    # a classic injection payload must not match every row\n"
                    f"    conn = sqlite3.connect(':memory:')\n"
                    f"    conn.execute('CREATE TABLE {table} ({', '.join(cols)})')\n"
                    f"    conn.execute(\"INSERT INTO {table} VALUES ({values})\")\n"
                    f"    assert {fn.name}(conn, \"nope' OR '1'='1\") is None\n"
                    f"    assert {fn.name}(conn, 'real') is not None\n")
            suite.add(gen_file, name, fn, "security", body)


def generate(cb: CodeBase, findings: list[Finding], reasoner=None) -> GeneratedSuite:
    suite = GeneratedSuite()
    mutable = {f.function for f in findings if f.rule == "mutable-default"}
    by_fn: dict[tuple, set] = {}
    for f in findings:
        by_fn.setdefault((f.file, f.function), set()).add(f.rule)

    for m in cb.modules:
        gen_file = f"{GEN_DIR}/test_gen_{_safe(m.module)}.py"
        start = len(suite.tests)
        for fn in m.functions:
            if fn.name.startswith("_"):
                continue
            _spec_tests(fn, suite, gen_file)
            _state_tests(fn, suite, gen_file, mutable)
            _robust_tests(fn, suite, gen_file)
            _security_tests(fn, suite, gen_file, by_fn)
            if reasoner is not None and getattr(reasoner, "name", "").startswith("claude"):
                code = reasoner.generate_tests(fn)
                if code:
                    code = re.sub(r"def (test_\w+)", lambda mm: f"def test_llm__{_safe(fn.qualname)}__{mm.group(1)[5:]}", code)
                    names = re.findall(r"def (test_llm__\w+)", code)
                    try:
                        ast.parse(code)
                    except SyntaxError:
                        continue
                    suite.files[gen_file] = suite.files.get(gen_file, "") + "\n\n" + code + "\n"
                    for n in names:
                        suite.tests.append({"name": n, "function": f"{fn.module}.{fn.qualname}", "family": "llm",
                                            "file": gen_file})
        if len(suite.tests) > start:
            names = sorted({fn.name for fn in m.functions if not fn.is_method and not fn.name.startswith("_")})
            header = (f'"""Generated by AIQA for {m.module}. Review before committing."""\n'
                      f"import copy\nimport sqlite3\n\nimport pytest\n\nfrom {m.module} import {', '.join(names)}\n")
            suite.files[gen_file] = header + suite.files[gen_file]
    return suite


def write_suite(suite: GeneratedSuite, root: Path):
    d = root / GEN_DIR
    d.mkdir(exist_ok=True)
    (d / "__init__.py").write_text("")
    for rel, src in suite.files.items():
        (root / rel).write_text(src)


def is_trusted(test_name: str) -> bool:
    return test_name.startswith(TRUSTED_PREFIXES) or not test_name.startswith("test_robust__")
