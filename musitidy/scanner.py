"""Library scanner: walk a music directory, snapshot every track to NDJSON.

Snapshot fields are what every downstream stage (dedup / genre / report)
consumes, so a scan is the single source of truth and everything else stays
pure (DRY-RUN friendly: analyses never need to re-open files).

Output line (one JSON object per track):
  {path, format, size, title, artist, album, composer, year, genre[],
   bitrate, length, sample_rate, channels, mtime}
"""
from __future__ import annotations

import json
import os
import time

AUDIO_EXTS = {".flac", ".mp3", ".m4a", ".dsf", ".ape", ".wv", ".wav",
              ".aif", ".aiff", ".ogg", ".opus", ".dff", ".mp4", ".alac"}


def iter_audio_files(root: str):
    """Yield absolute paths of audio files under root (follows symlinks)."""
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        # Skip obvious noise directories
        dirnames[:] = [d for d in dirnames
                       if not d.startswith((".", "@", "#")) and d not in
                       ("quarantine", ".quarantine", "Thumbs", "AppleDouble")]
        for fn in sorted(filenames):
            ext = os.path.splitext(fn)[1].lower()
            if ext in AUDIO_EXTS:
                yield os.path.join(dirpath, fn)


def scan(root: str, out_path: str, progress: bool = True,
         on_progress=None) -> dict:
    """Scan root -> tracks.ndjson. Returns summary dict.

    on_progress(current, total_found) is called as a best-effort progress
    hook (total is only known after the first walk, so it may be 0).
    """
    from .tags import read_tags

    t0 = time.time()
    total = 0
    written = 0
    errors = 0
    by_fmt = {}

    def walk():
        nonlocal total
        for p in iter_audio_files(root):
            total += 1
            yield p

    with open(out_path, "w", encoding="utf-8") as f:
        for idx, p in enumerate(walk(), 1):
            try:
                st = os.stat(p)
                tags = read_tags(p)
                rec = {
                    "path": p,
                    "format": tags["format"],
                    "size": st.st_size,
                    "mtime": st.st_mtime,
                    "title": tags["title"],
                    "artist": tags["artist"],
                    "album": tags["album"],
                    "composer": tags["composer"],
                    "year": tags["year"],
                    "genre": tags["genre"],
                    "bitrate": tags["bitrate"],
                    "length": tags["length"],
                    "sample_rate": tags["sample_rate"],
                    "channels": tags["channels"],
                }
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                written += 1
                by_fmt[rec["format"]] = by_fmt.get(rec["format"], 0) + 1
            except Exception:
                errors += 1
            if progress and (idx % 200 == 0 or idx == total):
                msg = f"[{idx}/{total or '?'}]"
                if on_progress:
                    on_progress(idx, total)
                else:
                    print(f"\r{msg}  scanned={written} err={errors}", end="", flush=True)
    if progress:
        print()

    summary = {
        "root": root,
        "scanned": total,
        "written": written,
        "errors": errors,
        "by_format": by_fmt,
        "elapsed_s": round(time.time() - t0, 1),
        "out": out_path,
    }
    return summary


def load_tracks(ndjson_path: str):
    """Yield track dicts from tracks.ndjson (robust to partial lines)."""
    with open(ndjson_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except Exception:
                continue


def load_manifest(manifest_path: str) -> set:
    """Load quarantine manifest (one path per line) into a set of dir paths
    and file paths — used to exclude quarantined content from analyses."""
    out = set()
    if not os.path.exists(manifest_path):
        return out
    with open(manifest_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            p = line.strip()
            if p:
                out.add(p.rstrip("/"))
    return out


def is_under(p: str, roots: set) -> bool:
    p = p.rstrip("/")
    return p in roots or any(p.startswith(r + "/") for r in roots)


def stats(tracks) -> dict:
    """Summary stats over a track iterable (used by `analyze`)."""
    n = 0
    with_genre = 0
    genre_variants = set()
    total_size = 0
    by_fmt = {}
    by_top = {}
    for t in tracks:
        n += 1
        total_size += t.get("size", 0)
        g = t.get("genre") or []
        if g:
            with_genre += 1
            genre_variants.update(x.strip() for x in g)
        f = t.get("format", "?")
        by_fmt[f] = by_fmt.get(f, 0) + 1
        top = t["path"].split("/")[3] if len(t["path"].split("/")) > 4 else "/"
        by_top[top] = by_top.get(top, 0) + 1
    return {
        "tracks": n,
        "with_genre": with_genre,
        "genre_coverage_pct": round(100 * with_genre / n, 1) if n else 0.0,
        "genre_variants": len(genre_variants),
        "total_gb": round(total_size / 2**30, 2),
        "by_format": by_fmt,
        "by_top_dir": dict(sorted(by_top.items(), key=lambda x: -x[1])),
    }
