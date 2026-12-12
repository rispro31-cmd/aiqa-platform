"""AIQA web app.

Pages
  /                 home: live demo button, analyse form (zip upload or Git URL), recent runs
  /runs/<id>        live progress, then the dashboard with download buttons
  /how-it-works     architecture and safety model
API
  POST /api/analyze          multipart: zip | git, allow_exec
  POST /api/demo             run the bundled defective demo project
  GET  /api/runs             list runs
  GET  /api/runs/<id>        status, steps, summary
  GET  /healthz

Settings (environment variables)
  AIQA_DATA                  where runs are stored (default ~/.aiqa/runs)
  AIQA_PUBLIC=1              public mode: uploads are analysed statically only,
                             unless AIQA_ALLOW_UPLOAD_EXEC=1 is also set
  AIQA_MAX_UPLOAD_MB         upload limit (default 20)
"""
from __future__ import annotations

import io
import json
import os
import queue
import re
import shutil
import threading
import time
import uuid
import zipfile
from pathlib import Path

from flask import Flask, abort, jsonify, redirect, render_template_string, request, send_file, url_for

from .pipeline import analyse_project
from .sandbox import ExecutionPolicy

DEMO_DIR = Path(os.environ.get("AIQA_DEMO_DIR", Path(__file__).resolve().parent.parent / "demo_project"))
STEP_NAMES = ["Ingest project", "Parse code and dependencies", "Static analysis and AI review", "Generate unit tests",
              "Run existing tests (sandbox)", "Run generated tests (sandbox)", "Debug, fix and re-verify", "Write reports"]
GIT_OK = re.compile(r"^https://(github\.com|gitlab\.com|bitbucket\.org)/[\w.\-]+/[\w.\-]+(\.git)?/?$")


# ----------------------------------------------------------------------------- run store + worker
class RunStore:
    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.q: queue.Queue = queue.Queue()
        threading.Thread(target=self._worker, daemon=True).start()
        # runs interrupted by a restart are marked failed
        for m in self.list():
            if m["status"] in ("queued", "running"):
                m.update(status="error", error="Interrupted by a server restart.")
                self.save(m)

    def path(self, rid):
        if not re.fullmatch(r"[a-f0-9]{12}", rid or ""):
            abort(404)
        return self.root / rid

    def save(self, meta):
        with self.lock:
            p = self.root / meta["id"] / "meta.json"
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(meta, indent=1))
            tmp.replace(p)

    def get(self, rid):
        p = self.path(rid) / "meta.json"
        if not p.exists():
            abort(404)
        return json.loads(p.read_text())

    def list(self):
        out = []
        for d in self.root.iterdir():
            f = d / "meta.json"
            if f.exists():
                try:
                    out.append(json.loads(f.read_text()))
                except json.JSONDecodeError:
                    pass
        return sorted(out, key=lambda m: m["created"], reverse=True)

    def create(self, name, label, source, allow_exec, kind, enqueue=True):
        rid = uuid.uuid4().hex[:12]
        (self.root / rid).mkdir()
        meta = {"id": rid, "name": name, "label": label, "kind": kind, "allow_exec": allow_exec,
                "status": "queued", "step": 0, "log": [], "created": time.time(), "summary": None, "error": None}
        self.save(meta)
        if enqueue:
            self.q.put((rid, source))
        return meta

    def enqueue(self, rid, source):
        self.q.put((rid, source))

    def _worker(self):
        while True:
            rid, source = self.q.get()
            meta = self.get(rid)
            meta["status"] = "running"
            self.save(meta)

            def log(*parts):
                line = " ".join(str(p) for p in parts)
                m = re.match(r"\[(\d)/8\]", line)
                if m:
                    meta["step"] = int(m.group(1))
                meta["log"] = (meta["log"] + [line])[-200:]
                self.save(meta)

            try:
                r = analyse_project(source, self.root / rid / "out", ExecutionPolicy(allow_execution=meta["allow_exec"]),
                                    log=log)
                meta.update(status="done", step=9, summary=r["summary"], reasoner=r["reasoner"],
                            project=r["project"])
            except Exception as e:  # report any failure to the user instead of crashing the worker
                meta.update(status="error", error=f"{type(e).__name__}: {e}"[:500])
            finally:
                up = self.root / rid / "upload.zip"
                if up.exists():
                    up.unlink()
                self.save(meta)


# ----------------------------------------------------------------------------- templates
BASE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{{ title }} · AIQA</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=Red+Hat+Display:wght@700;800&family=Red+Hat+Text:wght@400;500;600&display=swap" rel="stylesheet">
<style>
:root{--navy:#0b1433;--navy2:#141f47;--blue:#3b4fd8;--aqua:#4fc1c6;--yel:#f7e463;--red:#e8452c;--ok:#0aac23;--bg:#f5f6fa;--card:#fff;--ink:#141a2e;--mut:#5b6178;--line:#e2e5ee}
@media (prefers-color-scheme:dark){:root{--bg:#0e1329;--card:#161d3a;--ink:#eef0f7;--mut:#a3a9c2;--line:#262f55}}
*{box-sizing:border-box;min-width:0}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 "Red Hat Text",system-ui,sans-serif}
h1,h2,h3{font-family:"Red Hat Display",system-ui,sans-serif;line-height:1.1;margin:0 0 .4em}a{color:inherit}
nav{background:var(--navy);color:#fff;display:flex;align-items:center;gap:22px;padding:14px max(16px,calc(50% - 600px));flex-wrap:wrap}
nav .logo{font:800 20px "Red Hat Display",sans-serif;text-decoration:none;display:flex;align-items:center;gap:8px}
nav .logo i{width:14px;height:14px;border-radius:3px;background:linear-gradient(90deg,var(--blue),var(--aqua),var(--yel),var(--red))}
nav a{text-decoration:none;color:#c9cfe8}nav a:hover,nav a.on{color:#fff}nav .sp{flex:1}
.wrap{max-width:1240px;margin:auto;padding:0 16px}.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:22px}
.btn{display:inline-flex;align-items:center;gap:8px;min-height:44px;padding:10px 20px;border-radius:8px;border:0;font:600 16px "Red Hat Text",sans-serif;cursor:pointer;text-decoration:none}
.btn.pri{background:var(--aqua);color:var(--navy)}.btn.pri:hover{filter:brightness(1.08)}.btn.sec{background:transparent;color:inherit;border:1px solid currentColor}
.btn:focus-visible,input:focus-visible,select:focus-visible{outline:3px solid var(--yel);outline-offset:2px}
.mut{color:var(--mut)}.pill{display:inline-block;padding:2px 10px;border-radius:99px;font-size:13px;font-weight:600}
.s-done{background:#dff5e3;color:#0a6b1a}.s-running,.s-queued{background:#e2e7ff;color:#2b3bb3}.s-error{background:#fde3df;color:#a8260f}
@media (prefers-color-scheme:dark){.s-done{background:#133a1c;color:#7be08c}.s-running,.s-queued{background:#1e2a66;color:#aab6ff}.s-error{background:#4a1a12;color:#ff9c8a}}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:10px 8px;border-bottom:1px solid var(--line);font-size:15px}th{font-size:13px;color:var(--mut);font-weight:600}
[hidden]{display:none!important}footer{padding:30px 16px;text-align:center;color:var(--mut);font-size:14px}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}
</style></head><body>
<nav><a class="logo" href="/"><i></i>AIQA</a><a href="/#analyse">Analyse a project</a><a href="/#runs">Runs</a><a href="/how-it-works">How it works</a><span class="sp"></span>
<form method="post" action="/demo" style="margin:0"><button class="btn pri" style="min-height:36px;padding:6px 14px;font-size:14px">Run live demo</button></form></nav>
{{ body|safe }}
<footer>AIQA · self-learning AI system for software testing and bug detection</footer></body></html>"""

HOME = r"""
<style>
.hero{background:var(--navy);color:#fff;padding:56px 0 64px}
.hero .wrap{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(0,1fr);gap:44px;align-items:center}
@media(max-width:900px){.hero .wrap{grid-template-columns:minmax(0,1fr)}}
.hero h1{font-size:clamp(34px,5vw,52px)}.hero p{color:#c9cfe8;font-size:18px;max-width:560px}
.hero .acts{display:flex;gap:12px;flex-wrap:wrap;margin-top:26px}
.res{background:var(--navy2);border:1px solid #2a3770;border-radius:14px;padding:22px}
.res h3{font-size:15px;color:#a9b3df;font-weight:700;margin-bottom:14px}
.kp{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-bottom:18px}
.kp b{display:block;font:800 26px "Red Hat Display",sans-serif;color:#fff}.kp span{font-size:13px;color:#a9b3df}
.kp em{font-style:normal;color:var(--aqua)}
.sev{display:flex;height:14px;gap:2px;margin:6px 0 8px}.sev i{border-radius:2px}
.lg{display:flex;flex-wrap:wrap;gap:12px;font-size:13px;color:#c9cfe8}.lg i{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:5px}
.flow{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin-top:18px}
@media(max-width:560px){.flow{grid-template-columns:repeat(2,minmax(0,1fr))}.kp{grid-template-columns:minmax(0,1fr)}}
.flow div{background:#0f1a3d;border-radius:8px;padding:9px 10px;font-size:13px;color:#dfe3f5;border-left:3px solid var(--aqua)}
.sec2{padding:44px 0}.grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:22px}@media(max-width:900px){.grid{grid-template-columns:minmax(0,1fr)}}
.tabs{display:flex;gap:6px;margin:14px 0}.tabs button{flex:1;min-height:44px;border:1px solid var(--line);background:transparent;color:inherit;border-radius:8px;font:600 15px "Red Hat Text";cursor:pointer}
.tabs button.on{background:var(--navy);color:#fff;border-color:var(--navy)}
input[type=text],input[type=file]{width:100%;font-size:16px;padding:11px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:inherit}
label.chk{display:flex;gap:10px;align-items:flex-start;margin:16px 0;padding:14px;border:1px solid var(--line);border-radius:8px;cursor:pointer}
label.chk input{width:20px;height:20px;margin-top:2px}.warn{font-size:14px;color:var(--mut)}
.feat{display:grid;gap:14px}.feat div{display:flex;gap:12px}.feat b{display:block}.feat i{flex:none;width:10px;height:10px;border-radius:3px;margin-top:7px}
</style>
<section class="hero"><div class="wrap">
 <div><h1>AI testing and bug detection for Python projects</h1>
 <p>Upload a project. AIQA finds defects, writes unit tests, runs them in an isolated sandbox, suggests corrections and re-runs the tests to prove which fixes work. Your original code is never changed.</p>
 <div class="acts"><form method="post" action="/demo"><button class="btn pri">Run the live demo</button></form>
 <a class="btn sec" href="#analyse">Analyse your project</a>{% if demo %}<a class="btn sec" href="/runs/{{ demo.id }}">Latest demo report</a>{% endif %}</div></div>
 <div class="res">
 {% if demo and demo.summary %}{% set s = demo.summary %}
  <h3>Latest demo run · deliberately defective shop project</h3>
  <div class="kp"><div><b>{{ s.quality_before.score }} <em>→ {{ s.quality_after.score }}</em></b><span>quality score</span></div>
  <div><b>{{ s.tests_with_generated.passed }}/{{ s.tests_with_generated.total }} <em>→ {{ s.tests_after_fixes.passed }}/{{ s.tests_after_fixes.total }}</em></b><span>tests passing</span></div>
  <div><b>{{ s.fixes_verified }}</b><span>fixes verified in sandbox</span></div></div>
  <div style="font-size:13px;color:#a9b3df">{{ s.findings_total }} defects by severity</div>
  <div class="sev">{% for k,c in [('critical','#e8452c'),('high','#f39a4b'),('medium','#f7e463'),('low','#4fc1c6'),('info','#7d86b0')] %}{% if s.by_severity[k] %}<i style="flex:{{ s.by_severity[k] }};background:{{ c }}" title="{{ s.by_severity[k] }} {{ k }}"></i>{% endif %}{% endfor %}</div>
  <div class="lg">{% for k,c in [('critical','#e8452c'),('high','#f39a4b'),('medium','#f7e463'),('low','#4fc1c6'),('info','#7d86b0')] %}{% if s.by_severity[k] %}<span><i style="background:{{ c }}"></i>{{ s.by_severity[k] }} {{ k }}</span>{% endif %}{% endfor %}</div>
 {% else %}<h3>What happens in a run</h3><p style="color:#c9cfe8;margin:0">Click <b>Run the live demo</b> to analyse a project with planted bugs. It takes about 10 seconds.</p>{% endif %}
  <div class="flow">{% for n in steps %}<div>{{ loop.index }}. {{ n }}</div>{% endfor %}</div>
 </div></div></section>

<section class="sec2" id="analyse"><div class="wrap grid">
 <div class="card"><h2>Analyse a project</h2><p class="mut" style="margin:0">Python projects. Upload a .zip (up to {{ max_mb }} MB) or paste a public Git repository link.</p>
 <form method="post" action="/analyze" enctype="multipart/form-data" id="af">
  <div class="tabs"><button type="button" class="on" data-t="zip">Upload .zip</button><button type="button" data-t="git">Git link</button></div>
  <div id="t-zip"><input type="file" name="zip" accept=".zip"></div>
  <div id="t-git" hidden><input type="text" name="git" placeholder="https://github.com/owner/repo"></div>
  {% if public and not upload_exec %}
  <p class="warn">This public demo analyses uploaded code statically (no code is executed). The live demo above shows the full sandboxed test, fix and verify loop.</p>
  {% else %}
  <label class="chk"><input type="checkbox" name="allow_exec" checked><span><b>Allow running the project's tests in the sandbox</b><br><span class="warn">Runs on a throw-away copy with no network, CPU, memory and file-size limits and a timeout. Untick for static analysis only.</span></span></label>
  {% endif %}
  <button class="btn pri" style="margin-top:6px">Start analysis</button>
 </form></div>
 <div class="card"><h2>What you get</h2><div class="feat">
  <div><i style="background:#e8452c"></i><span><b>Defects with severity</b>Static analysis, security checks and AI code review, merged and ranked.</span></div>
  <div><i style="background:#f39a4b"></i><span><b>Generated unit tests</b>From docstrings, edge cases, state leaks and security probes.</span></div>
  <div><i style="background:#f7e463"></i><span><b>Sandboxed execution</b>Tests run isolated, only with your permission.</span></div>
  <div><i style="background:#4fc1c6"></i><span><b>Verified fixes</b>Each suggested correction is re-tested; only fixes that pass without regressions are marked verified.</span></div>
  <div><i style="background:#3b4fd8"></i><span><b>Quality report and dashboard</b>Coverage, duplication, maintainability, dependencies, downloadable patches.</span></div>
 </div></div>
</div></section>

<section class="sec2" id="runs" style="padding-top:0"><div class="wrap"><div class="card"><h2>Recent runs</h2>
 {% if runs %}<div style="overflow-x:auto"><table><thead><tr><th>Project</th><th>Started</th><th>Status</th><th>Defects</th><th>Tests passing</th><th>Verified fixes</th></tr></thead><tbody>
 {% for r in runs %}<tr><td><a href="/runs/{{ r.id }}"><b>{{ r.name }}</b></a><br><span class="mut" style="font-size:13px">{{ r.label }}</span></td><td>{{ r.when }}</td>
 <td><span class="pill s-{{ r.status }}">{{ r.status }}</span></td><td>{{ r.summary.findings_total if r.summary else '–' }}</td>
 <td>{% if r.summary and r.summary.tests_after_fixes %}{{ r.summary.tests_with_generated.passed }}/{{ r.summary.tests_with_generated.total }} → {{ r.summary.tests_after_fixes.passed }}/{{ r.summary.tests_after_fixes.total }}{% elif r.summary %}static only{% else %}–{% endif %}</td>
 <td>{{ r.summary.fixes_verified if r.summary else '–' }}</td></tr>{% endfor %}</tbody></table></div>
 {% else %}<p class="mut">No runs yet. Start with the live demo.</p>{% endif %}
</div></div></section>
<script>{
 const b=document.querySelectorAll('.tabs button');
 b.forEach(x=>x.onclick=()=>{b.forEach(y=>y.classList.toggle('on',y===x));
  document.getElementById('t-zip').hidden=x.dataset.t!=='zip';document.getElementById('t-git').hidden=x.dataset.t!=='git'});
}</script>"""

RUN = r"""
<style>.top{background:var(--navy);color:#fff;padding:34px 0}.top h1{font-size:clamp(28px,4vw,40px)}
.steps{display:grid;gap:8px;margin:20px 0}.st{display:flex;gap:12px;align-items:center;padding:12px 14px;border:1px solid var(--line);border-radius:8px}
.st i{flex:none;width:22px;height:22px;border-radius:50%;border:2px solid var(--line);display:grid;place-items:center;font-style:normal;font-size:13px}
.st.done i{background:var(--ok);border-color:var(--ok);color:#fff}.st.now i{border-color:var(--blue);border-top-color:transparent;animation:sp 0.8s linear infinite}
.st.now{border-color:var(--blue)}@keyframes sp{to{transform:rotate(360deg)}}
pre{background:#0b1433;color:#d6dcf5;border-radius:8px;padding:14px;max-height:260px;overflow:auto;font:13px/1.5 ui-monospace,Menlo,Consolas,monospace;white-space:pre-wrap}</style>
<section class="top"><div class="wrap"><h1 id="h">Analysing {{ m.name }}</h1><div style="color:#c9cfe8">{{ m.label }} · {{ 'sandboxed execution allowed' if m.allow_exec else 'static analysis only' }}</div></div></section>
<div class="wrap" style="padding:26px 16px;max-width:820px"><div class="card">
<div class="steps" id="steps"></div><div id="err" class="pill s-error" hidden></div><h3 style="margin-top:10px">Live log</h3><pre id="log">Waiting in queue…</pre></div></div>
<script>{
 const names={{ steps|tojson }}, id={{ m.id|tojson }};
 const S=document.getElementById('steps'),L=document.getElementById('log');
 function draw(m){
  S.innerHTML=names.map((n,i)=>{const k=i+1,c=m.step>k||m.status==='done'?'done':m.step===k&&m.status==='running'?'now':'';
   return `<div class="st ${c}"><i>${c==='done'?'✓':''}</i><span>${k}. ${n}</span></div>`}).join('');
  L.textContent=m.log.length?m.log.join('\n'):'Waiting in queue…';L.scrollTop=L.scrollHeight;
  if(m.status==='error'){const e=document.getElementById('err');e.hidden=false;e.textContent='Run failed: '+m.error;document.getElementById('h').textContent='Analysis failed'}
 }
 async function poll(){
  try{const r=await fetch('/api/runs/'+id);const m=await r.json();draw(m);
   if(m.status==='done'){location.reload();return}if(m.status==='error')return}catch(e){}
  setTimeout(poll,800)}
 poll();
}</script>"""

BAR = r"""<div style="background:#0b1433;color:#fff;font:500 14px 'Red Hat Text',system-ui,sans-serif;padding:10px max(16px,calc(50% - 700px));display:flex;gap:16px;align-items:center;flex-wrap:wrap;position:sticky;top:0;z-index:5">
<a href="/" style="color:#fff;text-decoration:none;font-weight:800">AIQA</a><span style="color:#a9b3df">Report for {{name}}</span><span style="flex:1"></span>
<a href="/runs/{{id}}/download/report" style="color:#4fc1c6">Quality report (.md)</a>
<a href="/runs/{{id}}/download/json" style="color:#4fc1c6">Data (.json)</a>
<a href="/runs/{{id}}/download/bundle" style="color:#4fc1c6">Patches + generated tests (.zip)</a>
<a href="/" style="color:#fff">New analysis</a></div>"""

HOW = r"""
<style>.top{background:var(--navy);color:#fff;padding:44px 0}.top h1{font-size:clamp(30px,4.5vw,46px)}.top p{color:#c9cfe8;max-width:720px;font-size:18px}
.pipe{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}@media(max-width:800px){.pipe{grid-template-columns:repeat(2,minmax(0,1fr))}}
.pipe div{border-top:4px solid var(--c);background:var(--card);border-radius:8px;padding:14px;border-left:1px solid var(--line);border-right:1px solid var(--line);border-bottom:1px solid var(--line)}
.pipe b{display:block;font-family:"Red Hat Display";font-size:17px;margin-bottom:4px}.pipe span{font-size:14px;color:var(--mut)}
.two{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:22px;margin-top:22px}@media(max-width:860px){.two{grid-template-columns:minmax(0,1fr)}}
ul{padding-left:20px;margin:0}li{margin:6px 0}</style>
<section class="top"><div class="wrap"><h1>How AIQA works</h1><p>Static analysis, automated testing and LLM code understanding in one loop, with a fix accepted only after the sandbox proves it works.</p></div></section>
<div class="wrap" style="padding:30px 16px">
<div class="pipe">{% for n,d,c in pipe %}<div style="--c:{{ c }}"><b>{{ loop.index }}. {{ n }}</b><span>{{ d }}</span></div>{% endfor %}</div>
<div class="two">
<div class="card"><h2>Safety model</h2><ul>
<li><b>Original code is never modified.</b> Input is copied to a read-only snapshot and fingerprinted; the report confirms it is unchanged.</li>
<li><b>Nothing runs without permission.</b> Execution is off unless the user allows it.</li>
<li><b>Isolation:</b> throw-away copy, separate process, scrubbed environment, no network (private network namespace + socket guard), CPU/memory/file-size limits, hard timeout.</li>
<li><b>Fixes are suggestions.</b> Delivered as patches for a human to review and apply.</li></ul></div>
<div class="card"><h2>How a fix is verified</h2><ul>
<li>Rule fixes for known defect patterns (mutable defaults, eval, SQL injection, bare except, secrets).</li>
<li>Mutation search: small operator, boundary and off-by-one edits, ordered by what worked before.</li>
<li>LLM rewrite with Claude when an API key is configured.</li>
<li>Accepted only if previously failing trusted tests pass and no other test breaks, on a full sandbox re-run.</li>
<li>Every outcome updates the self-learning knowledge base, which reorders strategies for the next run.</li></ul></div>
</div></div>"""

PIPE = [("Ingest", "Folder, .zip or Git URL into a read-only snapshot", "#3b4fd8"),
        ("Parse", "AST inventory, complexity, dependency graph", "#3b4fd8"),
        ("Analyse", "Built-in rules, pyflakes, bandit, clone detection, AI review", "#4fc1c6"),
        ("Generate tests", "Spec, state, edge-case, security and LLM tests", "#4fc1c6"),
        ("Execute", "Sandboxed pytest with coverage", "#f7e463"),
        ("Diagnose", "Map failures to functions, explain causes", "#f7e463"),
        ("Fix and verify", "Try fixes, re-run tests, keep only proven ones", "#e8452c"),
        ("Report", "Dashboard, quality report, patches", "#e8452c")]


def _when(ts):
    d = time.time() - ts
    return "just now" if d < 60 else f"{int(d // 60)} min ago" if d < 3600 else f"{int(d // 3600)} h ago" if d < 86400 else time.strftime("%d %b %H:%M", time.localtime(ts))


# ----------------------------------------------------------------------------- app
def create_app(data_dir: Path | None = None) -> Flask:
    app = Flask(__name__)
    public = os.environ.get("AIQA_PUBLIC") == "1"
    upload_exec = (not public) or os.environ.get("AIQA_ALLOW_UPLOAD_EXEC") == "1"
    max_mb = int(os.environ.get("AIQA_MAX_UPLOAD_MB", "20"))
    app.config["MAX_CONTENT_LENGTH"] = max_mb * 1024 * 1024
    store = RunStore(Path(data_dir or os.environ.get("AIQA_DATA", Path.home() / ".aiqa" / "runs")))
    app.config["store"] = store

    def page(title, body):
        return render_template_string(BASE, title=title, body=body)

    def start_upload():
        allow = upload_exec and bool(request.form.get("allow_exec"))
        f = request.files.get("zip")
        git = (request.form.get("git") or "").strip()
        if f and f.filename:
            if not f.filename.lower().endswith(".zip"):
                return None, "Please upload a .zip file."
            name = re.sub(r"[^\w.\-]", "_", Path(f.filename).stem)[:60] or "upload"
            # save the file first, then queue the run
            meta = store.create(name, f"uploaded {f.filename}", None, allow, "upload", enqueue=False)
            dest = store.path(meta["id"]) / "upload.zip"
            f.save(dest)
            store.enqueue(meta["id"], str(dest))
            return meta, None
        if git:
            if not GIT_OK.match(git):
                return None, "Use a public https link from GitHub, GitLab or Bitbucket."
            name = git.rstrip("/").split("/")[-1].removesuffix(".git")
            return store.create(name, git, git, allow, "git"), None
        return None, "Upload a .zip or paste a Git link."

    @app.get("/")
    def home():
        runs = store.list()[:15]
        for r in runs:
            r["when"] = _when(r["created"])
        demo = next((r for r in runs if r["kind"] == "demo" and r["status"] == "done"), None)
        body = render_template_string(HOME, runs=runs, demo=demo, steps=STEP_NAMES, public=public,
                                      upload_exec=upload_exec, max_mb=max_mb)
        return page("AI testing and bug detection", body)

    @app.get("/how-it-works")
    def how():
        return page("How it works", render_template_string(HOW, pipe=PIPE))

    def run_demo():
        return store.create("Demo: ShopCart (deliberately defective)", "bundled demo project", str(DEMO_DIR), True, "demo")

    @app.post("/demo")
    def demo():
        return redirect(url_for("run_page", rid=run_demo()["id"]))

    @app.post("/analyze")
    def analyze():
        meta, err = start_upload()
        if err:
            return page("Error", f'<div class="wrap" style="padding:40px 16px"><div class="card"><h2>Could not start</h2><p>{err}</p><a class="btn pri" href="/#analyse">Back</a></div></div>'), 400
        return redirect(url_for("run_page", rid=meta["id"]))

    @app.get("/runs/<rid>")
    def run_page(rid):
        m = store.get(rid)
        if m["status"] == "done":
            html = (store.path(rid) / "out" / "dashboard.html").read_text()
            bar = render_template_string(BAR, id=rid, name=m["name"])
            return html.replace("<body>", "<body>" + bar, 1)
        return page(f"Analysing {m['name']}", render_template_string(RUN, m=m, steps=STEP_NAMES))

    @app.get("/runs/<rid>/download/<kind>")
    def download(rid, kind):
        m = store.get(rid)
        out = store.path(rid) / "out"
        if m["status"] != "done":
            abort(404)
        safe = re.sub(r"[^\w\-]", "_", m["name"])[:40]
        if kind == "report":
            return send_file(out / "quality_report.md", as_attachment=True, download_name=f"{safe}_quality_report.md")
        if kind == "json":
            return send_file(out / "report.json", as_attachment=True, download_name=f"{safe}_report.json")
        if kind == "bundle":
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                for sub in ("patches", "generated_tests"):
                    for f in sorted((out / sub).glob("*")):
                        z.write(f, f"{sub}/{f.name}")
                z.write(out / "quality_report.md", "quality_report.md")
            buf.seek(0)
            return send_file(buf, as_attachment=True, download_name=f"{safe}_patches_and_tests.zip", mimetype="application/zip")
        abort(404)

    # ---- JSON API
    @app.post("/api/demo")
    def api_demo():
        return jsonify(run_demo()), 202

    @app.post("/api/analyze")
    def api_analyze():
        meta, err = start_upload()
        if err:
            return jsonify(error=err), 400
        return jsonify(meta), 202

    @app.get("/api/runs")
    def api_runs():
        return jsonify([{k: r[k] for k in ("id", "name", "status", "created", "summary")} for r in store.list()])

    @app.get("/api/runs/<rid>")
    def api_run(rid):
        return jsonify(store.get(rid))

    @app.get("/healthz")
    def health():
        return {"ok": True}

    @app.errorhandler(413)
    def too_big(_):
        return page("Too large", f'<div class="wrap" style="padding:40px 16px"><div class="card"><h2>File too large</h2><p>The limit is {max_mb} MB.</p><a class="btn pri" href="/#analyse">Back</a></div></div>'), 413

    return app


def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    p.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    a = p.parse_args()
    app = create_app()
    try:
        from waitress import serve
        print(f"AIQA running at http://{'localhost' if a.host in ('127.0.0.1', '0.0.0.0') else a.host}:{a.port}")
        serve(app, host=a.host, port=a.port, threads=8)
    except ImportError:
        app.run(host=a.host, port=a.port, threaded=True)


if __name__ == "__main__":
    main()
