# AIQA Technical Documentation

## 1. Architecture

```
 source (folder | .zip | git URL)
        │
        ▼
 ┌─────────────┐   read-only snapshot + SHA-256 fingerprint of the original
 │  ingest     │
 └─────┬───────┘
       ▼
 ┌─────────────┐   modules, functions, docstrings, complexity,
 │  parsing    │   internal import graph, third-party deps, declared requirements
 └─────┬───────┘
       ▼
 ┌──────────────────────────────────────────────────────────┐
 │ analysis                                                 │
 │  static_analysis (AST rules, pyflakes, bandit)           │
 │  duplication (structural clones, maintainability index)  │
 │  llm reasoner (Claude, or offline heuristic fallback)    │
 └─────┬────────────────────────────────────────────────────┘
       ▼  deduplicated findings
 ┌─────────────┐   spec / state / robust / security / LLM tests
 │  testgen    │
 └─────┬───────┘
       ▼   ── permission gate (--allow-exec / web checkbox / --ask) ──
 ┌─────────────┐   shadow copy; run 1 existing tests; run 2 existing + generated
 │  sandbox    │
 └─────┬───────┘
       ▼
 ┌─────────────┐   localise → rule fixes → mutation search → LLM rewrite
 │  repair     │   each candidate re-run in the sandbox; accept only if
 │  + knowledge│   trusted tests pass and nothing regresses; learn from outcome
 └─────┬───────┘
       ▼   run 3: all tests on the patched shadow copy, with coverage
 ┌─────────────┐
 │  report     │   report.json, quality_report.md, dashboard.html, patches/
 └─────────────┘   + fingerprint re-check of the original
```

## 2. Requirement mapping

| # | Requirement | Where | How |
|---|---|---|---|
| 1 | Accept repositories or uploaded files | `ingest.py`, `web.py`, `cli.py` | Folder, `.zip` (path-traversal, symlink and size checks), `git clone --depth 1`; web upload form |
| 2 | Parse code, identify dependencies | `parsing.py` | Python `ast`; import graph between internal modules; third-party imports vs `requirements.txt`/`pyproject.toml`; flags undeclared imports |
| 3 | Static analysis | `static_analysis.py` | Built-in AST rules (mutable defaults, bare except, `== None`, eval/exec, SQL string building, `shell=True`, hard-coded secrets, possible zero division, incomplete functions, complexity, long functions, missing docstrings) plus pyflakes and bandit when installed |
| 4 | LLM logic and security review | `llm.py` | `ClaudeReasoner` sends each module with a structured JSON prompt; offline `HeuristicReasoner` compares code to its docstring (inclusive thresholds vs `>`, "discount" vs `+`, mean divided by `n-1`) and flags off-by-one loops |
| 5 | Generate unit tests | `testgen.py` | Docstring examples → assertion tests; mutable-default state tests; empty-input robustness tests; SQL-injection and eval probes; Claude-written tests when enabled |
| 6 | Secure isolated execution | `sandbox.py` | See section 3 |
| 7 | Analyse failures, suggest fixes | `repair.py`, `pipeline.py` | Maps each failing test to the functions it calls (test AST + traceback frames); extracts observed vs expected; links to findings; confirms root cause via a verified fix |
| 8 | Duplication and maintainability | `duplication.py` | Identifier-normalised structural clone detection over 4-statement windows; radon Maintainability Index; cyclomatic complexity; docstring coverage |
| 9 | Quality and coverage reports | `report.py` | coverage.py statements + branches before/after; quality score; Markdown report and JSON |
| 10 | Developer dashboard | `dashboard_template.html` | Self-contained HTML: score/defect/test/coverage tiles, severity and category charts, filterable defect table with cause, fix and diff, failure analysis, generated tests before/after, maintainability, duplicates, dependencies, learning ranking |

Advanced challenge: `demo_project/` contains a wrong operator, an off-by-one loop, a wrong boundary
comparison, a wrong denominator, a mutable default, an unfinished function, SQL injection, `eval`,
a bare except, a hard-coded secret, duplicated code and 3 failing tests. The demo run identifies all of
them, explains causes, generates 19 extra tests, suggests corrections, re-runs tests to verify them,
and writes the final report (`demo_report/`).

## 3. Safety model

**Production code is never modified.**
- The input is copied to a snapshot whose files are made read-only (`chmod 444`).
- All test runs and candidate fixes happen on a separate, throw-away shadow copy.
- Fixes are delivered as unified diffs (`patches/`) for a person to review and apply.
- The original is fingerprinted (SHA-256 over paths and contents) before and after the run; the
  report states whether it is unchanged.

**Untrusted code never runs without permission and isolation.**
- Execution is off by default. It requires `--allow-exec`, an interactive yes (`--ask`), or the
  "Allow sandboxed execution" checkbox in the web UI. Without it the run is static-only, and
  `run_tests` raises `PermissionDenied` if called.
- Each run is a separate process with a scrubbed environment (no API keys, temporary HOME).
- No network: a private Linux network namespace (`unshare -rn`) with no interfaces, plus a
  `sitecustomize` guard that disables socket connections.
- Resource limits: CPU seconds, address space (1 GB), maximum file size (50 MB), open files; the whole
  process group is killed on wall-clock timeout.
- Self-tests check the permission gate, network blocking, timeout and zip traversal rejection.

For multi-tenant production use, run the sandbox inside a container or micro-VM
(Docker `--network none --read-only --pids-limit`, gVisor or Firecracker). `run_tests` is the single
place to swap in.

## 4. Repair and verification

For every function that has failing trusted tests or a fixable static finding:

1. **Rule fixes**: mutable default → `None` + fresh object; bare except → specific exception inferred
   from the try body; `== None` → `is None`; `eval` → `ast.literal_eval`; f-string SQL → `?`
   placeholders with bound parameters; hard-coded secret → environment variable.
2. **Mutation search** (if trusted tests still fail): arithmetic operator swaps, comparison boundary
   swaps (`>`↔`>=`), dropping `± k` offsets, constant ±1, `and`↔`or`, augmented-assignment swaps. Up to
   80 candidates per function, ordered by the knowledge base.
3. **LLM rewrite** (Claude enabled): the function plus its failing test messages are sent to the model,
   which returns a replacement function.

Edits are spliced into the source at AST node positions, so diffs stay minimal and comments are kept.

**Acceptance rule:** a candidate is accepted only if (a) it compiles, (b) every trusted failing test
for that function now passes, (c) no previously passing trusted test fails, on a full sandbox re-run.

- *Verified*: at least one previously failing test now passes.
- *Proposed*: no regressions, but no test exercised the behaviour (e.g. narrowing an except clause);
  review manually.
- *Needs human*: nothing passed the acceptance rule.

Trusted tests are existing tests and spec/state/security/LLM tests. Robustness (edge-case) tests are
advisory: they never block or accept a fix, because the intended behaviour for, say, an empty list is
a product decision. If a fix changes an advisory result, the fix's evidence says so.

Patches are generated in sequence: `all_fixes.diff` applies cleanly to the original; individual
`FIX-nnn.diff` files assume the earlier ones are applied.

## 5. Self-learning

`knowledge.py` keeps `~/.aiqa/knowledge.json` (override with `--knowledge` or `AIQA_KNOWLEDGE`):

- per strategy: attempts and successes; strategies are ranked by Laplace-smoothed success rate
  `(s+1)/(n+2)`;
- per failure signature (e.g. `AssertionError+ZeroDivisionError`): which strategy fixed it, giving
  a bonus to that strategy the next time the same signature appears;
- a short history of runs.

The next run tries the strongest strategies first, so fewer sandbox runs are spent on unlikely
mutations. The ranking before and after each run is shown in the dashboard. Delete the file to reset.

## 6. Quality score

`score = 0.75 × max(0, 100 − Σ severity weights) + 0.25 × coverage%`, weights critical 12, high 6,
medium 3, low 1, info 0.1. The "after" score counts only findings that are not fix-verified, with
coverage from the final run. Grades: A ≥ 85, B ≥ 70, C ≥ 55, D ≥ 40, else F.

## 7. Test results

- Demo run: `demo_report/run_log.txt`, `demo_report/quality_report.md`, `demo_report/report.json`.
- Platform self-tests: `python -m pytest tests -q` → 11 passed (`demo_report/platform_self_tests.txt`).
- Patch check: `git apply demo_report/patches/all_fixes.diff` on a clean copy of `demo_project`,
  then the existing + generated tests give 23 passed, 2 failed (the unimplemented function and the
  advisory empty-list test), matching the report.

## 8. Web app and deployment

`qa_platform/web.py` (Flask, served by waitress): home page with live demo, upload / Git form and
permission checkbox, live progress page (polls `/api/runs/<id>`), dashboard with download links, run
history, How-it-works page, JSON API. Runs are stored under `AIQA_DATA` and processed by one background
worker. `Dockerfile` and `render.yaml` deploy it; public mode (`AIQA_PUBLIC=1`) never executes uploaded
code. In containers without user namespaces the sandbox drops the network-namespace layer and keeps the
socket guard, limits and timeout; the report lists the layers actually used. See `SHARING.md`.

## 9. Limitations and next steps

- Python only. The parser, rules and test generator sit behind small interfaces; a second language
  would need its own parser (e.g. tree-sitter), test runner and rule set.
- The offline heuristic reasoner catches common logic-error patterns and docstring contradictions; it is not
  a substitute for an LLM. Real logic and security review, LLM-written tests and repair of unfinished
  functions need `ANTHROPIC_API_KEY`.
- Spec tests come from docstring examples, so functions without examples get fewer generated tests
  unless Claude is enabled.
- Mutation repair can overfit to the available tests: a fix that passes them is a strong lead, not a
  proof. Every fix is a suggestion for a person to review.
- The process sandbox is suitable for a single-user tool; use a container or micro-VM for hosted or
  multi-tenant deployments.
- The web app is a single process with one background worker (runs are queued one at a time) and no
  user accounts; runs are stored on local disk, so a free host loses them when it restarts.
