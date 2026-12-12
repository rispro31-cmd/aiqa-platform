"""Self-learning store.

Every verified (or rejected) repair attempt is recorded. Next time, repair
strategies are tried in order of their observed success rate (Laplace-smoothed),
and failure signatures that were fixed before are matched to the operator that
fixed them. The store is a small JSON file so it is easy to inspect and reset.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

DEFAULT_PATH = Path(os.environ.get("AIQA_KNOWLEDGE", Path.home() / ".aiqa" / "knowledge.json"))


class KnowledgeBase:
    def __init__(self, path: Path = DEFAULT_PATH):
        self.path = Path(path)
        self.data = {"runs": 0, "operators": {}, "signatures": {}, "history": []}
        if self.path.exists():
            try:
                self.data.update(json.loads(self.path.read_text()))
            except json.JSONDecodeError:
                pass
        self.snapshot_before = self.ranking()

    def score(self, op: str, signature: str | None = None) -> float:
        s = self.data["operators"].get(op, {"tried": 0, "succeeded": 0})
        base = (s["succeeded"] + 1) / (s["tried"] + 2)
        if signature and op in self.data["signatures"].get(signature, {}):
            base += 0.5 * self.data["signatures"][signature][op] / (1 + self.data["signatures"][signature][op])
        return base

    def order(self, ops: list[str], signature: str | None = None) -> list[str]:
        return sorted(ops, key=lambda o: -self.score(o, signature))

    def record(self, op: str, success: bool, signature: str | None = None):
        s = self.data["operators"].setdefault(op, {"tried": 0, "succeeded": 0})
        s["tried"] += 1
        if success:
            s["succeeded"] += 1
            if signature:
                sig = self.data["signatures"].setdefault(signature, {})
                sig[op] = sig.get(op, 0) + 1

    def ranking(self):
        return sorted(((op, round(self.score(op), 3), v["succeeded"], v["tried"])
                       for op, v in self.data["operators"].items()), key=lambda r: -r[1])

    def finish_run(self, summary: dict):
        self.data["runs"] += 1
        self.data["history"] = (self.data["history"] + [{"time": time.strftime("%Y-%m-%d %H:%M:%S"), **summary}])[-50:]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2))
