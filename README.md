---
title: AIQA
emoji: 🧪
colorFrom: indigo
colorTo: blue
sdk: docker
app_port: 7860
pinned: false
---

# AIQA: Self-Learning AI System for Software Testing and Bug Detection

AIQA analyses a Python project, finds defects, writes unit tests, runs them in an isolated sandbox,
works out why tests fail, proposes code corrections, re-runs the tests to check each correction,
and produces a quality report and an interactive developer dashboard.

It never modifies the code it is given, and it never executes that code without explicit permission.

## Quick start

```bash
pip install -r requirements.txt

# Full analysis of the deliberately defective demo project (sandboxed execution allowed)
python -m qa_platform analyze demo_project --out demo_report --allow-exec

# Static analysis only (no project code is executed)
python -m qa_platform analyze path/to/project --out report

# Other inputs
python -m qa_platform analyze project.zip --allow-exec
python -m qa_platform analyze https://github.com/org/repo --allow-exec
python -m qa_platform analyze path/to/project --ask        # asks before running anything

```

## Web app

```bash
./start.sh                      # Mac / Linux / WSL  -> http://localhost:8000
start_windows.bat               # Windows
python -m qa_platform serve     # same thing, manual
```

Home page with a one-click live demo, zip upload or Git link, a permission checkbox for sandboxed
execution, live progress, the dashboard with downloads (report, JSON, patches + generated tests), run
history, a How-it-works page, and a JSON API (`/api/demo`, `/api/analyze`, `/api/runs`).

**To share it as a link with someone else** (an interviewer, a reviewer), see `SHARING.md`: a free permanent
Hugging Face Spaces link, or a temporary link from your laptop with `./share_link.sh`.

Open `demo_report/dashboard.html` in a browser after the run.

### Using Claude for code understanding

Set `ANTHROPIC_API_KEY` (and optionally `AIQA_MODEL`) and AIQA uses Claude to review code for
logic errors and security weaknesses, write extra unit tests, and rewrite functions that the
automatic repair cannot fix (for example unfinished functions). Without a key it falls back to an
offline heuristic reasoner, which is labelled as such in every report.

```bash
export ANTHROPIC_API_KEY=...
python -m qa_platform analyze demo_project --allow-exec --reasoner claude
```

## Outputs

| File | What it is |
|---|---|
| `dashboard.html` | Developer dashboard: defects, severity, recommended fixes with diffs, test runs, coverage, maintainability, dependencies, learning |
| `quality_report.md` | Final quality report |
| `report.json` | Full machine-readable result |
| `patches/FIX-nnn.diff`, `patches/all_fixes.diff` | Suggested corrections (apply with `git apply`) |
| `generated_tests/` | Generated pytest files |

## Demo results (deliberately defective `demo_project`)

| | Before | After suggested fixes |
|---|---|---|
| Quality score | 24.7 (F) | 71.3 (B) |
| Tests passing (6 existing + 19 generated) | 11 / 25 | 23 / 25 |
| Existing tests passing | 3 / 6 | 6 / 6 |
| Coverage (statements + branches) | 45.2% (existing tests) | 69.6% |

14 defects found, 7 fixes verified in the sandbox, 3 fixes proposed, 1 function left for a person
(`remove_item` is unimplemented; with Claude enabled it gets an LLM-written implementation that is verified the
same way). The 2 tests still failing are the unimplemented function and an advisory edge-case test
(`average([])`), where a person has to decide the intended behaviour. The original folder's fingerprint
is unchanged after the run.

See `docs/TECHNICAL.md` for architecture, the security model and limitations.

## Project layout

```
qa_platform/          the platform
  ingest.py           folder / zip / git ingestion, read-only snapshot, fingerprint
  parsing.py          AST inventory, complexity, dependency graph
  static_analysis.py  built-in rules + pyflakes + bandit
  duplication.py      clone detection, maintainability index
  llm.py              Claude reasoner + offline heuristic reasoner
  testgen.py          unit test generation
  sandbox.py          isolated test execution with permission control
  repair.py           failure localisation, fix generation, verification
  knowledge.py        self-learning store
  pipeline.py         orchestration, failure analysis, scoring
  report.py, dashboard_template.html, cli.py, web.py
demo_project/         deliberately defective codebase
demo_report/          output of the demo run, plus run log and self-test results
tests/                tests for the platform itself
docs/TECHNICAL.md     technical documentation
```
