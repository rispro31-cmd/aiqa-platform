"""Tests for the AIQA platform itself."""
import ast
import zipfile
from pathlib import Path

import pytest

from qa_platform.findings import Finding
from qa_platform.ingest import ingest
from qa_platform.parsing import parse_codebase
from qa_platform.repair import Edit, apply_edits, mutation_candidates, rule_candidates
from qa_platform.sandbox import ExecutionPolicy, PermissionDenied, run_tests
from qa_platform.static_analysis import run_builtin
from qa_platform.pipeline import analyse_project

DEMO = Path(__file__).resolve().parent.parent / "demo_project"


def _proj(tmp_path, files):
    for rel, src in files.items():
        p = tmp_path / "proj" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(src)
    return tmp_path / "proj"


def test_zip_path_traversal_rejected(tmp_path):
    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("../../escape.py", "x = 1")
    with pytest.raises(ValueError, match="Unsafe path"):
        ingest(str(z), tmp_path / "work")


def test_snapshot_is_read_only_and_fingerprinted(tmp_path):
    proj = ingest(str(DEMO), tmp_path / "w")
    f = next(proj.workspace.rglob("pricing.py"))
    assert not (f.stat().st_mode & 0o222)
    assert len(proj.fingerprint) == 64


def test_static_rules_find_planted_defects():
    cb = parse_codebase(DEMO)
    rules = {f.rule for f in run_builtin(cb)}
    for expected in ("mutable-default", "incomplete-function", "bare-except", "sql-injection",
                     "dangerous-call:eval", "hardcoded-secret", "none-comparison"):
        assert expected in rules


def test_dependencies_detected():
    cb = parse_codebase(DEMO)
    assert "shopcart.pricing" in {m.module for m in cb.modules}
    assert "pytest" in cb.declared_requirements


def test_apply_edits_minimal():
    assert apply_edits("a = 1 + 2\n", [Edit(1, 6, 1, 7, "-")]) == "a = 1 - 2\n"


def test_rule_fix_mutable_default():
    src = "def f(x, acc=[]):\n    acc.append(x)\n    return acc\n"
    tree = ast.parse(src)
    finding = Finding("m.py", 1, "mutable-default", "bug", "high", "", "", "t", function="f")
    cand = rule_candidates(src, tree, "m.py", "f", [finding])[0]
    new = apply_edits(src, cand.edits)
    ns = {}
    exec(new, ns)
    assert ns["f"](1) == [1] and ns["f"](2) == [2]


def test_mutations_include_boundary_swap():
    src = "def ok(n):\n    return n > 5\n"
    descs = [c.description for c in mutation_candidates(src, ast.parse(src), "m.py", "ok")]
    assert any(">=" in d for d in descs)


def test_execution_requires_permission(tmp_path):
    with pytest.raises(PermissionDenied):
        run_tests(tmp_path, ExecutionPolicy(allow_execution=False))


def test_sandbox_blocks_network(tmp_path):
    proj = _proj(tmp_path, {"test_net.py": (
        "import socket\n"
        "def test_net():\n"
        "    s = socket.socket()\n"
        "    s.settimeout(2)\n"
        "    s.connect(('1.1.1.1', 80))\n")})
    res = run_tests(proj, ExecutionPolicy(allow_execution=True, timeout_s=20))
    assert res.summary["failed"] + res.summary["error"] == 1


def test_sandbox_timeout_kills_infinite_loop(tmp_path):
    proj = _proj(tmp_path, {"test_loop.py": "def test_loop():\n    while True:\n        pass\n"})
    res = run_tests(proj, ExecutionPolicy(allow_execution=True, timeout_s=3, cpu_s=2))
    assert res.timed_out or res.summary["passed"] == 0


def test_end_to_end_demo(tmp_path):
    r = analyse_project(str(DEMO), tmp_path / "out", ExecutionPolicy(allow_execution=True),
                        reasoner_pref="heuristic", knowledge_path=tmp_path / "kb.json", log=lambda *a: None)
    s = r["summary"]
    assert s["original_unmodified"]
    assert s["fixes_verified"] >= 6
    assert s["tests_after_fixes"]["passed"] > s["tests_with_generated"]["passed"]
    assert "shopcart.cart.remove_item" in s["needs_human"]
    assert (tmp_path / "out" / "dashboard.html").exists()


def test_web_app_demo_and_public_mode(tmp_path, monkeypatch):
    import time
    from qa_platform.web import create_app
    monkeypatch.setenv("AIQA_PUBLIC", "1")
    c = create_app(tmp_path / "runs").test_client()
    assert c.get("/").status_code == 200 and c.get("/healthz").json["ok"]
    rid = c.post("/api/demo").get_json()["id"]
    for _ in range(120):
        m = c.get(f"/api/runs/{rid}").get_json()
        if m["status"] in ("done", "error"):
            break
        time.sleep(0.5)
    assert m["status"] == "done" and m["summary"]["fixes_verified"] >= 6
    assert c.get(f"/runs/{rid}/download/bundle").status_code == 200
    # public mode: uploads never execute
    up = c.post("/api/analyze", data={"git": "https://github.com/a/b", "allow_exec": "on"}).get_json()
    assert up["allow_exec"] is False
    assert c.post("/api/analyze", data={"git": "http://internal/x"}).status_code == 400
