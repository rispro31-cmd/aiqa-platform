"""Report writers: JSON (machine), Markdown (final quality report), HTML dashboard."""
from __future__ import annotations

import html
import json
from pathlib import Path

TEMPLATE = (Path(__file__).parent / "dashboard_template.html")


def _t(s):
    return s or {"passed": 0, "failed": 0, "error": 0, "skipped": 0, "total": 0}


def markdown(r: dict) -> str:
    s = r["summary"]
    L = [f"# Code Quality Report: {r['project']['name']}", "",
         f"Generated {r['generated_at']} · reasoner: {r['reasoner']} · run time {s['duration_s']}s", "",
         "## Summary", "",
         "| Metric | Before | After fixes |", "|---|---|---|",
         f"| Quality score | {s['quality_before']['score']} ({s['quality_before']['grade']}) | {s['quality_after']['score']} ({s['quality_after']['grade']}) |"]
    if s["tests_with_generated"]:
        b, g, a = _t(s["tests_before"]), _t(s["tests_with_generated"]), _t(s["tests_after_fixes"])
        L += [f"| Existing tests passing | {b['passed']}/{b['total']} | - |",
              f"| All tests passing (existing + generated) | {g['passed']}/{g['total']} | {a['passed']}/{a['total']} |",
              f"| Statement + branch coverage | {s['coverage_existing_tests']}% (existing tests) | {s['coverage_after_fixes']}% |"]
    L += ["", f"- Defects found: **{s['findings_total']}** "
              f"({', '.join(f'{v} {k}' for k, v in s['by_severity'].items() if v)})",
          f"- Fixes verified in sandbox: **{s['fixes_verified']}**, proposed (no regressions, untested behaviour): **{s['fixes_proposed']}**",
          f"- Functions needing a human: {', '.join(s['needs_human']) or 'none'}",
          f"- Original code unmodified: **{'yes' if s['original_unmodified'] else 'NO'}** (fingerprint checked after the run)", ""]
    if r["execution"].get("isolation"):
        L += ["Sandbox isolation: " + ", ".join(r["execution"]["isolation"]) + ".", ""]

    L += ["## Defects", "", "| # | Severity | Category | Location | Defect | Status |", "|---|---|---|---|---|---|"]
    for i, f in enumerate(r["findings"], 1):
        loc = f"{f['file']}:{f['line']}" + (f" `{f['function']}`" if f["function"] else "")
        L.append(f"| {i} | {f['severity']} | {f['category']} | {loc} | {f['title']} | {f['status']}{(' ' + f['fix_id']) if f['fix_id'] else ''} |")
    L += ["", "### Details", ""]
    for i, f in enumerate(r["findings"], 1):
        if f["severity"] == "info":
            continue
        L += [f"**{i}. {f['title']}** ({f['severity']}, {f['detector']})  ", f"{f['message']}  "]
        if f["cause"]:
            L.append(f"Likely cause: {f['cause']}  ")
        if f["suggestion"]:
            L.append(f"Suggested fix: {f['suggestion']}")
        L.append("")

    if r["failure_analysis"]:
        L += ["## Failed test analysis", "", "| Test | Function | Error | Observed | Likely cause | Status |", "|---|---|---|---|---|---|"]
        for a in r["failure_analysis"]:
            L.append(f"| `{a['test']}` | {', '.join(a['functions'])} | {a['error']} | {a['observed'].replace('|', '/')} | {a['likely_cause']} | {a['status']} |")
        L.append("")

    if r["fixes"]:
        L += ["## Suggested corrections", "", "Applied only to a shadow copy. Review and apply with `git apply patches/all_fixes.diff`.", ""]
        for fx in r["fixes"]:
            L += [f"### {fx['id']}: {fx['file']} `{fx['function']}` ({fx['status']}, {fx['origin']})", "",
                  fx["description"], "", fx["evidence"], "", "```diff", fx["diff"].rstrip(), "```", ""]

    g = r["generated_tests"]
    L += ["## Generated tests", "", f"{g['count']} tests: " + ", ".join(f"{v} {k}" for k, v in g["families"].items()) + ".", ""]
    L += ["## Maintainability", "", "| File | LOC | Functions | Avg CC | Max CC | MI | Docstrings |", "|---|---|---|---|---|---|---|"]
    for m in r["metrics"]:
        L.append(f"| {m['file']} | {m['loc']} | {m['functions']} | {m['avg_complexity']} | {m['max_complexity']} | {m['maintainability_index']} ({m['rank']}) | {m['doc_coverage']}% |")
    if r["duplicates"]:
        L += ["", "Duplicated blocks:", ""]
        for c in r["duplicates"]:
            L.append("- " + " ≈ ".join(f"{l['file']}:{l['start']}-{l['end']} ({l['function']})" for l in c["locations"]))
    d = r["dependencies"]
    L += ["", "## Dependencies", "", f"- Third-party imports: {', '.join(d['external']) or 'none'}",
          f"- Declared requirements: {', '.join(d['declared']) or 'none'}",
          f"- Imported but not declared: {', '.join(d['undeclared']) or 'none'}",
          "- Internal module graph: " + "; ".join(f"{k} → {', '.join(v)}" for k, v in d["internal"].items() if v) or "none"]
    lr = r["learning"]
    if lr["ranking_after"]:
        L += ["", "## Self-learning: repair strategy ranking", "", f"Knowledge base runs so far: {lr['runs_so_far']}", "",
              "| Strategy | Score | Successes / tries |", "|---|---|---|"]
        for op, sc, ok, n in lr["ranking_after"]:
            L.append(f"| {op} | {sc} | {ok}/{n} |")
    return "\n".join(L) + "\n"


def write_reports(r: dict, out: Path):
    out = Path(out)
    (out / "report.json").write_text(json.dumps(r, indent=2, default=str))
    (out / "quality_report.md").write_text(markdown(r))
    page = TEMPLATE.read_text().replace("__TITLE__", html.escape(r["project"]["name"]))
    data = json.dumps(r, default=str).replace("</", "<\\/")
    (out / "dashboard.html").write_text(page.replace("/*__DATA__*/null", data))
