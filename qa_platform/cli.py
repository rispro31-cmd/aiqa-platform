"""Command line entry point.

    python -m qa_platform analyze <folder | project.zip | git-url> [--out DIR] [--allow-exec]
    python -m qa_platform serve [--port 8000]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .sandbox import ExecutionPolicy


def main(argv=None):
    p = argparse.ArgumentParser(prog="aiqa", description="AI-powered software QA platform")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze", help="analyse a project")
    a.add_argument("source", help="folder, .zip file or git URL")
    a.add_argument("--out", default="aiqa_report", help="output folder for reports")
    a.add_argument("--allow-exec", action="store_true",
                   help="permit running the project's tests inside the sandbox (off by default)")
    a.add_argument("--ask", action="store_true", help="ask interactively before executing any project code")
    a.add_argument("--reasoner", choices=["auto", "claude", "heuristic"], default="auto")
    a.add_argument("--timeout", type=int, default=60)
    a.add_argument("--knowledge", default=None, help="path of the self-learning knowledge file")
    s = sub.add_parser("serve", help="start the web upload UI")
    s.add_argument("--port", type=int, default=None)
    s.add_argument("--host", default=None)
    args = p.parse_args(argv)

    if args.cmd == "serve":
        from . import web
        sys.argv = ["aiqa-web"] + (["--host", args.host] if args.host else []) + (["--port", str(args.port)] if args.port else [])
        web.main()
        return 0

    allow = args.allow_exec
    if args.ask and not allow:
        ans = input("The project's tests will run in an isolated sandbox (no network, resource limits). Allow? [y/N] ")
        allow = ans.strip().lower() in ("y", "yes")
    from .pipeline import analyse_project
    r = analyse_project(args.source, Path(args.out), ExecutionPolicy(allow_execution=allow, timeout_s=args.timeout),
                        reasoner_pref=args.reasoner, knowledge_path=Path(args.knowledge) if args.knowledge else None)
    s = r["summary"]
    print(f"\nDefects: {s['findings_total']}  Verified fixes: {s['fixes_verified']}  "
          f"Quality: {s['quality_before']['score']} -> {s['quality_after']['score']}  "
          f"Original unmodified: {s['original_unmodified']}")
    print(f"Open {Path(args.out) / 'dashboard.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
