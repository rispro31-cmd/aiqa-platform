"""End-to-end orchestration of an analysis run."""
from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import asdict
from pathlib import Path

from . import duplication, static_analysis, testgen
from .findings import Finding, dedupe, SEVERITY_ORDER
from .ingest import fingerprint_tree, ingest, make_shadow_copy
from .knowledge import KnowledgeBase
from .llm import get_reasoner
from .parsing import parse_codebase
from .repair import RepairEngine, map_tests_to_functions
from .sandbox import ExecutionPolicy, run_tests

SEV_WEIGHT = {"critical": 12, "high": 6, "medium": 3, "low": 1, "info": 0.1}

GENERIC_CAUSE = {
    "ZeroDivisionError": "An input (often an empty collection) made the code divide by zero.",
    "NotImplementedError": "The function is a stub and has not been implemented.",
    "IndexError": "A sequence was indexed past its end (possible off-by-one).",
    "KeyError": "A dictionary key the code expects is missing.",
    "TypeError": "A value of the wrong type reached the function.",
    "AttributeError": "An object does not have the attribute the code expects (often None).",
    "AssertionError": "The function returned a value different from the expected one.",
}


def quality_score(findings, coverage_pct):
    penalty = sum(SEV_WEIGHT[f.severity] for f in findings)
    base = max(0.0, 100 - penalty)
    cov = coverage_pct if coverage_pct is not None else 50
    score = round(0.75 * base + 0.25 * cov, 1)
    grade = "A" if score >= 85 else "B" if score >= 70 else "C" if score >= 55 else "D" if score >= 40 else "F"
    return score, grade


def _cases(run):
    return [asdict(c) for c in run.cases] if run else []


def analyse_project(source: str, out_dir: Path, policy: ExecutionPolicy, reasoner_pref="auto",
                    knowledge_path: Path | None = None, log=print) -> dict:
    t0 = time.time()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    work = out_dir / "_work"
    if work.exists():
        shutil.rmtree(work)

    log(f"[1/8] Ingesting {source}")
    project = ingest(source, work)

    log("[2/8] Parsing source and dependencies")
    cb = parse_codebase(project.workspace)

    reasoner = get_reasoner(reasoner_pref)
    log(f"[3/8] Static analysis, clone detection and code review ({reasoner.name})")
    raw = static_analysis.analyse(cb)
    dup_findings, clusters = duplication.find_duplicates(cb)
    raw += dup_findings
    raw += reasoner.review(cb)
    findings = dedupe(raw)
    metrics = duplication.maintainability(cb)

    log("[4/8] Generating unit tests")
    suite = testgen.generate(cb, findings, reasoner)
    families = {}
    for t in suite.tests:
        families[t["family"]] = families.get(t["family"], 0) + 1

    kb = KnowledgeBase(knowledge_path) if knowledge_path else KnowledgeBase()
    result = {"project": {"name": project.name, "source": source, "files": len(cb.modules),
                          "test_files": cb.test_files, "loc": sum(m.loc for m in cb.modules),
                          "functions": sum(len(m.functions) for m in cb.modules)},
              "reasoner": reasoner.name,
              "dependencies": {"internal": cb.internal_deps, "external": cb.external_deps,
                               "declared": cb.declared_requirements,
                               "undeclared": sorted(set(cb.external_deps) - {r.lower().replace("-", "_") for r in cb.declared_requirements}
                                                    - set(cb.declared_requirements))},
              "metrics": metrics, "duplicates": clusters,
              "generated_tests": {"count": len(suite.tests), "families": families, "tests": suite.tests,
                                  "files": list(suite.files)},
              "execution": {"allowed": policy.allow_execution}}

    gen_dir = out_dir / "generated_tests"
    gen_dir.mkdir(exist_ok=True)
    for rel, src in suite.files.items():
        (gen_dir / Path(rel).name).write_text(src)

    cov_src = sorted({m.module.split(".")[0] for m in cb.modules})
    runs = {}
    fixes, unresolved, failure_analysis = [], {}, []
    if not policy.allow_execution:
        log("[5/8] Skipped test execution: not authorised (use --allow-exec)")
    else:
        shadow = make_shadow_copy(project, work / "shadow")
        log("[5/8] Running existing tests in the sandbox")
        runs["before"] = run_tests(shadow, policy, coverage_source=cov_src) if cb.test_files else None
        testgen.write_suite(suite, shadow)
        log("[6/8] Running existing + generated tests in the sandbox")
        runs["generated"] = run_tests(shadow, policy, coverage_source=cov_src)
        result["execution"]["isolation"] = runs["generated"].isolation

        log("[7/8] Debugging: localising failures, trying fixes, verifying in the sandbox")
        engine = RepairEngine(shadow, cb, findings, suite.tests, runs["generated"], policy, kb, reasoner, log=log)
        fixes = engine.run()
        unresolved = engine.unresolved
        runs["after"] = run_tests(shadow, policy, coverage_source=cov_src)
        result["execution"]["repair_attempts"] = engine.attempts

        # link fixes to findings
        for fx in fixes:
            for f in findings:
                same_fn = f.function == fx.function.split(".")[-1] or f.function == fx.function or (fx.function == "<module>" and not f.function)
                logic_fix = fx.origin in ("mutation", "llm") and f.rule.startswith(("logic:", "llm:"))
                llm_completes = fx.origin == "llm" and f.rule == "incomplete-function"
                if f.file == fx.file and same_fn and (f.rule in fx.finding_rules or logic_fix or llm_completes):
                    f.fix_id = (f.fix_id + ", " if f.fix_id else "") + fx.id
                    f.status = "fix-verified" if fx.status == "verified" else "fix-proposed"
        # findings that remain need a person
        for f in findings:
            q_fn = next((x for x in cb.functions() if x.file == f.file and x.qualname == f.function), None)
            if f.status == "open" and q_fn and f"{q_fn.module}.{q_fn.qualname}" in unresolved:
                f.status = "needs-human"

        # failure analysis on the run with generated tests (original code)
        t2f = map_tests_to_functions(shadow, cb, suite.tests, runs["generated"].cases)
        fixed_by = {t: fx for fx in fixes for t in fx.tests_fixed}
        fam = {t["name"]: t["family"] for t in suite.tests}
        for c in runs["generated"].cases:
            if c.outcome not in ("failed", "error"):
                continue
            fns = sorted(t2f.get(c.name, []))
            m = re.match(r"(\w+(?:Error|Exception))", c.message or "")
            kind = m.group(1) if m else "AssertionError"
            am = re.search(r"assert (.+?) == (.+?)(\n|$)", c.message or "")
            observed = f"got {am.group(1)}, expected {am.group(2)}" if am and kind == "AssertionError" else (c.message or "").splitlines()[0][:160] if c.message else ""
            related = [f for f in findings if any(fn.endswith("." + f.function) for fn in fns) and f.category in ("bug", "incomplete", "security")]
            fx = fixed_by.get(c.name)
            if fx:
                cause = f"Confirmed by repair: {fx.description}"
                suggestion = f"Apply {fx.id} (verified in sandbox)."
                status = "fixed (verified)"
            else:
                cause = related[0].cause or related[0].message if related else GENERIC_CAUSE.get(kind, "Unexpected behaviour.")
                suggestion = related[0].suggestion if related else "Inspect the function against its specification."
                status = "advisory" if c.name.startswith("test_robust__") else "needs human"
            failure_analysis.append({"test": c.name, "family": fam.get(c.name, "existing"), "functions": fns,
                                     "error": kind, "observed": observed, "likely_cause": cause,
                                     "suggestion": suggestion, "status": status})

    log("[8/8] Writing reports")
    open_findings = [f for f in findings if f.status not in ("fix-verified",)]
    cov_before = runs.get("generated").coverage["total_percent"] if runs.get("generated") and runs["generated"].coverage else None
    cov_after = runs.get("after").coverage["total_percent"] if runs.get("after") and runs["after"].coverage else None
    score_before = quality_score(findings, runs["before"].coverage["total_percent"] if runs.get("before") and runs["before"].coverage else None)
    score_after = quality_score(open_findings, cov_after)

    patches = out_dir / "patches"
    if patches.exists():
        shutil.rmtree(patches)
    patches.mkdir()
    combined = ""
    for fx in fixes:
        (patches / f"{fx.id}.diff").write_text(fx.diff)
        combined += fx.diff
    (patches / "all_fixes.diff").write_text(combined)

    unchanged = fingerprint_tree(project.origin_path or project.workspace) == project.fingerprint
    summary = {
        "findings_total": len(findings),
        "by_severity": {s: sum(1 for f in findings if f.severity == s) for s in SEVERITY_ORDER},
        "by_category": {},
        "fixes_verified": sum(1 for f in fixes if f.status == "verified"),
        "fixes_proposed": sum(1 for f in fixes if f.status == "proposed"),
        "needs_human": sorted(unresolved),
        "tests_before": runs["before"].summary if runs.get("before") else None,
        "tests_with_generated": runs["generated"].summary if runs.get("generated") else None,
        "tests_after_fixes": runs["after"].summary if runs.get("after") else None,
        "coverage_existing_tests": runs["before"].coverage["total_percent"] if runs.get("before") and runs["before"].coverage else None,
        "coverage_with_generated": cov_before,
        "coverage_after_fixes": cov_after,
        "quality_before": {"score": score_before[0], "grade": score_before[1]},
        "quality_after": {"score": score_after[0], "grade": score_after[1]},
        "original_unmodified": unchanged,
        "duration_s": round(time.time() - t0, 1),
    }
    for f in findings:
        summary["by_category"][f.category] = summary["by_category"].get(f.category, 0) + 1

    result.update({
        "summary": summary,
        "findings": [f.to_dict() for f in findings],
        "fixes": [asdict(f) for f in fixes],
        "failure_analysis": failure_analysis,
        "runs": {k: {"summary": v.summary, "cases": _cases(v), "coverage": v.coverage} for k, v in runs.items() if v},
        "learning": {"runs_so_far": kb.data["runs"] + 1, "ranking_before": kb.snapshot_before, "ranking_after": kb.ranking()},
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    })
    kb.finish_run({"project": project.name, "fixes": len(fixes), "attempts": result["execution"].get("repair_attempts", 0)})

    from .report import write_reports
    write_reports(result, out_dir)
    shutil.rmtree(work, ignore_errors=True)
    log(f"Done in {summary['duration_s']}s -> {out_dir}")
    return result
