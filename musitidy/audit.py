"""Audit log + rollback for every tag mutation.

Every write (normalize / clear / fill) appends a JSONL entry:

  {path, fmt, old:[...], new:[...], act, why, ts}

`rollback` replays the log backwards: it re-reads the CURRENT genre on disk
and only restores the `old` value when the current value still equals `new`
(the entry's effect). This makes rollback idempotent and safe even if some
later edit happened — it will not clobber unrelated changes.
"""
from __future__ import annotations

import json
import os
import time

from . import tags


def append(entries, log_path):
    with open(log_path, "a", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")


def log_entry(path, fmt, old, new, act, why, ts=None):
    return {
        "ts": ts if ts is not None else time.time(),
        "path": path, "fmt": fmt,
        "old": old or [], "new": new or [],
        "act": act, "why": why,
    }


def load(log_path):
    out = []
    if os.path.exists(log_path):
        with open(log_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:
                    continue
    return out


def rollback(log_path, dry_run=True, limit=None):
    """Roll back tag writes. Returns summary dict.

    For each entry (most recent first): if the file's current genre == entry
    new, restore entry old. Entries whose current value diverges are skipped
    (conservative: never clobber a newer edit).
    """
    entries = load(log_path)
    if limit:
        entries = entries[-limit:]
    restored, skipped, failed = 0, 0, []
    for e in reversed(entries):
        p = e.get("path")
        if not p or not os.path.exists(p):
            failed.append((p or "?", "file-missing"))
            continue
        a, fmt = tags.open_read(p)
        cur = tags.read_genre(a, fmt) if a is not None else None
        if cur is None:
            failed.append((p, "unreadable"))
            continue
        if cur != (e.get("new") or []):
            skipped += 1
            continue
        if not dry_run:
            ok, _, err = tags.write_genre(p, e.get("old") or [])
            if not ok:
                failed.append((p, err))
                continue
        restored += 1
    return {"dry_run": dry_run, "restored": restored,
            "skipped": skipped, "failed": failed}
