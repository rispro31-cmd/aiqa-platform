"""Common defect record used by every analyser."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


@dataclass
class Finding:
    file: str
    line: int
    rule: str
    category: str      # bug | security | incomplete | maintainability | duplication | style | test-failure
    severity: str      # critical | high | medium | low | info
    title: str
    message: str
    detector: str      # which engine found it
    function: str = ""
    cause: str = ""
    suggestion: str = ""
    confidence: str = "medium"
    fix_id: str = ""            # link to a verified/proposed fix
    status: str = "open"        # open | fix-verified | fix-proposed | needs-human
    extra: dict = field(default_factory=dict)

    @property
    def key(self):
        return (self.file, self.line, self.rule)

    def to_dict(self):
        return asdict(self)


def dedupe(findings: list[Finding]) -> list[Finding]:
    """Merge findings that point at the same line and problem class."""
    out: dict[tuple, Finding] = {}
    for f in findings:
        k = (f.file, f.line, f.category, f.rule.split(":")[0])
        if k in out:
            prev = out[k]
            if f.detector not in prev.detector:
                prev.detector += f" + {f.detector}"
            if SEVERITY_ORDER[f.severity] < SEVERITY_ORDER[prev.severity]:
                prev.severity = f.severity
            if not prev.suggestion and f.suggestion:
                prev.suggestion = f.suggestion
        else:
            out[k] = f
    return sorted(out.values(), key=lambda f: (SEVERITY_ORDER[f.severity], f.file, f.line))
