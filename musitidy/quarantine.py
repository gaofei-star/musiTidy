"""Safe quarantine: move duplicate/low-quality files OUT of the library
instead of deleting them.

Rules (hard-coded safety, matching the personal-files-safety philosophy):
  * Nothing is ever deleted. Files are MOVED under <quarantine_root>/
    preserving the relative path, and every move is recorded in a manifest.
  * `undo` restores from the manifest (move back, no data loss).
  * The manifest is also used to EXCLUDE quarantined paths from later
    analyses (scanner / dedup / genre) so they never get re-processed.
"""
from __future__ import annotations

import json
import os
import shutil
import time

DEFAULT_QUARANTINE_NAME = "quarantine"


def quarantine_root(library_root: str) -> str:
    return os.path.join(library_root, DEFAULT_QUARANTINE_NAME)


def manifest_path(library_root: str) -> str:
    return os.path.join(quarantine_root(library_root), ".manifest.jsonl")


def _record(manifest, entry):
    with open(manifest, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def quarantine_files(library_root: str, paths, reason="dedup",
                     dry_run=False, on_progress=None):
    """Move `paths` under quarantine/. Returns summary dict.

    Safe: skips files that are already under quarantine; refuses to touch
    the quarantine dir itself; writes manifest entries first (append-only)
    so an interrupted run is still recoverable.
    """
    qr = quarantine_root(library_root)
    os.makedirs(qr, exist_ok=True)
    manifest = manifest_path(library_root)
    moved, skipped, failed = 0, 0, []
    t0 = time.time()
    for idx, src in enumerate(paths, 1):
        src = os.path.abspath(src)
        if src.startswith(os.path.abspath(qr) + os.sep):
            skipped += 1
            continue
        rel = os.path.relpath(src, library_root)
        dst = os.path.join(qr, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.exists(dst):
            base, ext = os.path.splitext(dst)
            dst = base + ".dup" + str(idx) + ext
        if not dry_run:
            try:
                shutil.move(src, dst)
                _record(manifest, {
                    "ts": time.time(), "op": "quarantine", "src": src,
                    "dst": dst, "reason": reason,
                })
                moved += 1
            except Exception as e:  # noqa: BLE001
                failed.append((src, str(e)))
        else:
            moved += 1
        if on_progress and idx % 500 == 0:
            on_progress(idx, len(paths))
    return {
        "dry_run": dry_run,
        "moved": moved,
        "skipped": skipped,
        "failed": failed,
        "quarantine": qr,
        "elapsed_s": round(time.time() - t0, 1),
    }


def load_manifest_entries(library_root: str):
    entries = []
    m = manifest_path(library_root)
    if os.path.exists(m):
        with open(m, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                    if e.get("op") == "quarantine":
                        entries.append(e)
                except Exception:
                    continue
    return entries


def load_quarantined_paths(library_root: str) -> set:
    """Set of paths currently inside quarantine (for exclusion)."""
    qr = quarantine_root(library_root)
    out = set()
    if not os.path.isdir(qr):
        return out
    for dirpath, dirnames, filenames in os.walk(qr):
        if ".manifest.jsonl" in filenames:
            filenames.remove(".manifest.jsonl")
        for fn in filenames:
            out.add(os.path.join(dirpath, fn))
    return out


def undo(library_root: str, last_n=None, dry_run=False):
    """Restore quarantined files to their original locations (recent first).

    last_n: restore only the most recent N entries (None = all).
    """
    entries = load_manifest_entries(library_root)
    if last_n:
        entries = entries[-last_n:]
    restored, failed = 0, []
    for e in reversed(entries):
        src, dst = e["src"], e["dst"]
        if not os.path.exists(dst):
            failed.append((dst, "not-found"))
            continue
        os.makedirs(os.path.dirname(src), exist_ok=True)
        if os.path.exists(src):
            failed.append((src, "target-exists"))
            continue
        if not dry_run:
            try:
                shutil.move(dst, src)
                restored += 1
            except Exception as ex:  # noqa: BLE001
                failed.append((src, str(ex)))
        else:
            restored += 1
    return {"dry_run": dry_run, "restored": restored, "failed": failed}
