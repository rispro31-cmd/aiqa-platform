"""Project ingestion: local folder, uploaded .zip, or git repository URL.

The original project is never touched. Everything is copied into a private
workspace and the copy is fingerprinted so the final report can prove the
original was not modified.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

IGNORED_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules", ".mypy_cache"}
MAX_FILES = 5000
MAX_ZIP_BYTES = 200 * 1024 * 1024


@dataclass
class Project:
    name: str
    source: str            # what the user gave us
    origin_path: Path | None  # original on disk (folder input only)
    workspace: Path        # private read-only snapshot
    fingerprint: str       # hash of the original before analysis


def fingerprint_tree(root: Path) -> str:
    h = hashlib.sha256()
    for path in sorted(iter_files(root)):
        h.update(str(path.relative_to(root)).encode())
        h.update(path.read_bytes())
    return h.hexdigest()


def iter_files(root: Path):
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS]
        for f in filenames:
            count += 1
            if count > MAX_FILES:
                raise ValueError(f"Project has more than {MAX_FILES} files")
            yield Path(dirpath) / f


def _safe_extract(zip_path: Path, dest: Path) -> None:
    """Extract a zip while refusing path traversal, links and zip bombs."""
    with zipfile.ZipFile(zip_path) as zf:
        total = sum(i.file_size for i in zf.infolist())
        if total > MAX_ZIP_BYTES:
            raise ValueError("Archive too large to analyse")
        for info in zf.infolist():
            target = (dest / info.filename).resolve()
            if not str(target).startswith(str(dest.resolve()) + os.sep) and target != dest.resolve():
                raise ValueError(f"Unsafe path in archive: {info.filename}")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"Symlink in archive refused: {info.filename}")
        zf.extractall(dest)


def _copy_tree(src: Path, dest: Path) -> None:
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(*IGNORED_DIRS), symlinks=False)


def ingest(source: str, work_root: Path | None = None) -> Project:
    work_root = Path(work_root or tempfile.mkdtemp(prefix="aiqa_"))
    snapshot = work_root / "snapshot"
    origin_path = None

    if source.startswith(("http://", "https://", "git@")) or source.endswith(".git"):
        subprocess.run(["git", "clone", "--depth", "1", source, str(snapshot)],
                       check=True, capture_output=True, timeout=300)
        shutil.rmtree(snapshot / ".git", ignore_errors=True)
        name = Path(source.rstrip("/")).stem
    else:
        p = Path(source).expanduser().resolve()
        if not p.exists():
            raise FileNotFoundError(source)
        if p.is_file() and p.suffix == ".zip":
            snapshot.mkdir(parents=True)
            _safe_extract(p, snapshot)
            # unwrap a single top-level folder
            kids = [k for k in snapshot.iterdir() if k.name not in IGNORED_DIRS and not k.name.startswith("__MACOSX")]
            if len(kids) == 1 and kids[0].is_dir():
                inner = kids[0]
                tmp = work_root / "_unwrap"
                inner.rename(tmp)
                shutil.rmtree(snapshot)
                tmp.rename(snapshot)
            name = p.stem
        elif p.is_dir():
            origin_path = p
            _copy_tree(p, snapshot)
            name = p.name
        else:
            raise ValueError("Give a folder, a .zip file or a git URL")

    fp = fingerprint_tree(origin_path or snapshot)
    # make the snapshot read-only: analysis must never write into it
    for f in iter_files(snapshot):
        f.chmod(0o444)
    return Project(name=name, source=source, origin_path=origin_path, workspace=snapshot, fingerprint=fp)


def make_shadow_copy(project: Project, dest: Path) -> Path:
    """Writable copy used for test runs and candidate fixes."""
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(project.workspace, dest, ignore=shutil.ignore_patterns(*IGNORED_DIRS))
    for f in iter_files(dest):
        f.chmod(0o644)
    return dest
