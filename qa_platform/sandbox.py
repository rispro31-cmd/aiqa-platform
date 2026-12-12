"""Secure, isolated test execution.

Untrusted project code only ever runs here, and only after explicit permission
(``ExecutionPolicy.allow_execution``). Layers of isolation:

1. Runs on a throw-away *shadow copy*, never the original or the snapshot.
2. Separate process with a scrubbed environment (no API keys, no HOME secrets).
3. No network: a private Linux network namespace (``unshare -rn``) when the
   kernel allows it, plus a socket-blocking ``sitecustomize`` as a second guard.
4. Resource limits: CPU seconds, memory, max file size, open files.
5. Wall-clock timeout; the whole process group is killed on expiry.

For production deployments run this inside a container/VM (Docker with
``--network none --read-only``, gVisor or Firecracker); the interface is the same.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path


class PermissionDenied(RuntimeError):
    pass


@dataclass
class ExecutionPolicy:
    allow_execution: bool = False
    timeout_s: int = 60
    cpu_s: int = 30
    memory_mb: int = 1024
    max_file_mb: int = 50
    network: bool = False


@dataclass
class TestCase:
    nodeid: str
    file: str
    name: str
    outcome: str          # passed | failed | error | skipped
    message: str = ""
    traceback: str = ""
    duration: float = 0.0


@dataclass
class RunResult:
    cases: list[TestCase] = field(default_factory=list)
    coverage: dict | None = None
    isolation: list[str] = field(default_factory=list)
    returncode: int = 0
    timed_out: bool = False
    stderr: str = ""

    @property
    def summary(self):
        s = {"passed": 0, "failed": 0, "error": 0, "skipped": 0}
        for c in self.cases:
            s[c.outcome] = s.get(c.outcome, 0) + 1
        s["total"] = len(self.cases)
        return s

    def by_id(self):
        return {c.nodeid: c for c in self.cases}


_NETBLOCK = '''
import socket as _s
def _blocked(*a, **k):
    raise OSError("network access is disabled in the AIQA sandbox")
_s.socket.connect = _blocked
_s.socket.connect_ex = _blocked
_s.create_connection = _blocked
_s.getaddrinfo = _blocked
'''

_UNSHARE_OK = None


def _unshare_available() -> bool:
    global _UNSHARE_OK
    if _UNSHARE_OK is None:
        try:
            _UNSHARE_OK = shutil.which("unshare") is not None and subprocess.run(
                ["unshare", "-rn", "true"], capture_output=True, timeout=5).returncode == 0
        except Exception:
            _UNSHARE_OK = False
    return _UNSHARE_OK


def _limits(policy: ExecutionPolicy):
    def apply():
        import resource
        os.setsid()
        resource.setrlimit(resource.RLIMIT_CPU, (policy.cpu_s, policy.cpu_s))
        mem = policy.memory_mb * 1024 * 1024
        try:
            resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        except (ValueError, OSError):
            pass
        fsz = policy.max_file_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_FSIZE, (fsz, fsz))
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
    return apply


def run_tests(project_dir: Path, policy: ExecutionPolicy, test_paths: list[str] | None = None,
              coverage_source: list[str] | None = None, select: list[str] | None = None) -> RunResult:
    if not policy.allow_execution:
        raise PermissionDenied("Execution of project code was not authorised. Re-run with --allow-exec "
                               "(or tick 'Allow sandboxed execution' in the web UI).")
    project_dir = Path(project_dir).resolve()
    work = Path(tempfile.mkdtemp(prefix="aiqa_run_"))
    junit = work / "junit.xml"
    cov_json = work / "coverage.json"
    guard = work / "guard"
    guard.mkdir()
    isolation = ["shadow copy", "scrubbed environment", "resource limits (CPU/memory/file size)", f"timeout {policy.timeout_s}s"]
    if not policy.network:
        (guard / "sitecustomize.py").write_text(_NETBLOCK)
        isolation.append("socket guard")

    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--no-header",
           f"--junitxml={junit}", "-o", "junit_family=xunit2", "--rootdir", str(project_dir)]
    if coverage_source:
        cmd += [f"--cov={s}" for s in coverage_source] + [f"--cov-report=json:{cov_json}", "--cov-branch"]
    if select:
        cmd += select
    else:
        cmd += test_paths or ["."]

    if not policy.network and _unshare_available():
        cmd = ["unshare", "-rn"] + cmd
        isolation.append("network namespace (no interfaces)")

    env = {"PATH": os.environ.get("PATH", "") if os.name == "nt" else "/usr/local/bin:/usr/bin:/bin", "PYTHONPATH": f"{guard}{os.pathsep}{project_dir}", "PYTHONDONTWRITEBYTECODE": "1",
           "HOME": str(work), "LANG": "C.UTF-8", "COVERAGE_FILE": str(work / ".coverage")}
    if os.name == "nt":  # Windows: no rlimits/process groups; use WSL or Docker for full isolation
        env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", r"C:\Windows")
        isolation = [i for i in isolation if not i.startswith("resource limits")]
    result = RunResult(isolation=isolation)
    try:
        proc = subprocess.Popen(cmd, cwd=project_dir, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, preexec_fn=_limits(policy) if os.name != "nt" else None)
        try:
            out, err = proc.communicate(timeout=policy.timeout_s)
        except subprocess.TimeoutExpired:
            if os.name != "nt":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
            out, err = proc.communicate()
            result.timed_out = True
        result.returncode = proc.returncode
        result.stderr = (err or "")[-4000:] + ("" if junit.exists() else (out or "")[-4000:])
        if junit.exists():
            result.cases = _parse_junit(junit)
        if cov_json.exists():
            result.coverage = _parse_cov(json.loads(cov_json.read_text()))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return result


def _parse_junit(path: Path) -> list[TestCase]:
    cases = []
    for tc in ET.parse(path).getroot().iter("testcase"):
        cls = tc.get("classname", "")
        name = tc.get("name", "")
        file = cls.replace(".", "/") + ".py" if cls else ""
        # classname may include a class: tests.test_x.TestFoo
        outcome, msg, tb = "passed", "", ""
        for tag in ("failure", "error", "skipped"):
            el = tc.find(tag)
            if el is not None:
                outcome = {"failure": "failed", "error": "error", "skipped": "skipped"}[tag]
                msg = el.get("message", "")
                tb = (el.text or "")[-3000:]
                break
        cases.append(TestCase(nodeid=f"{cls}::{name}", file=file, name=name, outcome=outcome,
                              message=msg[:500], traceback=tb, duration=float(tc.get("time", 0) or 0)))
    return cases


def _parse_cov(data: dict) -> dict:
    files = {}
    for f, d in data.get("files", {}).items():
        s = d["summary"]
        files[f] = {"statements": s["num_statements"], "covered": s["covered_lines"],
                    "percent": round(s["percent_covered"], 1), "missing_lines": d.get("missing_lines", [])[:50],
                    "branches": s.get("num_branches", 0), "covered_branches": s.get("covered_branches", 0)}
    t = data.get("totals", {})
    return {"total_percent": round(t.get("percent_covered", 0), 1), "statements": t.get("num_statements", 0),
            "covered": t.get("covered_lines", 0), "files": files}
