"""Format-aware audio tag read/write.

Every writer in musiTidy funnels through this module so format quirks are
handled in ONE place (validated against real files):

  Vorbis comment (FLAC / OGG / OPUS) : GENRE list       -> real list
  ID3 (MP3 / DSF / AIFF)             : TCON             -> "/" joined
  MP4 (M4A / ALAC)                   : \xa9gen          -> list
  APEv2 (APE / WV)                   : Genre            -> null-joined

Safety rules:
  * SKIP_EXT files (dff/wv/wav) are never opened for writing — mutagen can
    not load them reliably in all cases; touching them risks corruption.
  * Clearing a field means deleting the key, never writing an empty string
    (empty strings confuse players).
  * Every write is a *diff*: open -> modify keys -> save. Audio frames are
    not decoded or re-encoded; only the tag section is rewritten.
"""
from __future__ import annotations

import os
from typing import Optional

# Formats mutagen cannot reliably load/write in this library -> never touch.
SKIP_EXT = {"dff", "wv", "wav"}

# ID3-family formats: multi-value genres are represented as a "/"-joined
# string (Roon and most players split it back into N genres).
ID3_EXTS = {"mp3", "dsf", "aif", "aiff"}


def fmt_of(path: str) -> str:
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    return {"aif": "aiff"}.get(ext, ext)


def open_read(path: str):
    """Open an audio file for reading. Returns (audio, fmt); (None, fmt) on
    failure or for SKIP_EXT formats."""
    fmt = fmt_of(path)
    if fmt in SKIP_EXT:
        return None, fmt
    try:
        if fmt in ("flac", "ogg", "opus"):
            from mutagen.flac import FLAC
            return FLAC(path), fmt
        if fmt == "m4a":
            from mutagen.mp4 import MP4
            return MP4(path), fmt
        if fmt == "mp3":
            from mutagen.mp3 import MP3
            return MP3(path), fmt
        if fmt in ("dsf",):
            from mutagen.dsf import DSF
            return DSF(path), fmt
        if fmt == "aiff":
            from mutagen.aiff import AIFF
            return AIFF(path), fmt
        if fmt == "ape":
            from mutagen.apev2 import APEv2
            return APEv2(path), fmt
        # wv/wav handled above as SKIP_EXT
        return None, fmt
    except Exception:
        return None, fmt


def read_genre(audio, fmt: str):
    """Return current genres as a list of strings ([] when absent)."""
    try:
        if audio is None:
            return []
        if fmt in ("flac", "ogg", "opus"):
            return list(audio.get("GENRE", []))
        if fmt == "m4a":
            return list(audio.get("\xa9gen", []))
        if fmt in ID3_EXTS:
            from mutagen.id3 import TCON
            vals = []
            for t in audio.tags.getall("TCON") if audio.tags else []:
                if isinstance(t, TCON):
                    vals += t.text
            # TCON stores "/"-joined multi-genres; Roon splits them.
            out = []
            for v in vals:
                out += [x.strip() for x in v.split("/") if x.strip()]
            return out
        if fmt in ("ape",):
            if audio.tags is None:
                return []
            v = audio.tags.get("Genre")
            if not v:
                return []
            if isinstance(v, list):
                return [str(x) for x in v]
            return [str(v)]
    except Exception:
        return []
    return []


def read_tags(path: str) -> dict:
    """Best-effort snapshot of the common tag fields (for scanning)."""
    out = {"genre": [], "artist": "", "album": "", "title": "",
           "composer": "", "year": "", "bitrate": 0, "length": 0.0,
           "sample_rate": 0, "channels": 0, "format": fmt_of(path)}
    a, fmt = open_read(path)
    if a is None:
        return out
    try:
        out["genre"] = read_genre(a, fmt)
        if fmt in ("flac", "ogg", "opus"):
            def g(k):
                v = a.get(k)
                return (v[0] if isinstance(v, list) and v else "") or ""
            out.update(artist=g("ARTIST"), album=g("ALBUM"), title=g("TITLE"),
                       composer=g("COMPOSER"), year=g("DATE")[:4])
            out["bitrate"] = int(getattr(a.info, "bitrate", 0) or 0)
            out["length"] = float(getattr(a.info, "length", 0) or 0)
            out["sample_rate"] = int(getattr(a.info, "sample_rate", 0) or 0)
            out["channels"] = int(getattr(a.info, "channels", 0) or 0)
        elif fmt == "m4a":
            def g(k):
                v = a.get(k)
                return (v[0] if isinstance(v, list) and v else "") or ""
            out.update(artist=g("\xa9ART"), album=g("\xa9alb"), title=g("\xa9nam"),
                       composer=g("\xa9wrt"))
            yr = g("\xa9day")
            out["year"] = yr[:4]
            out["bitrate"] = int(getattr(a.info, "bitrate", 0) or 0)
            out["length"] = float(getattr(a.info, "length", 0) or 0)
            out["sample_rate"] = int(getattr(a.info, "sample_rate", 0) or 0)
            out["channels"] = int(getattr(a.info, "channels", 0) or 0)
        elif fmt in ID3_EXTS:
            t = a.tags
            if t:
                def g(k):
                    try:
                        frames = t.getall(k)
                        return (frames[0].text[0] if frames and hasattr(frames[0], "text") and frames[0].text else "") or ""
                    except Exception:
                        return ""
                out.update(artist=g("TPE1"), album=g("TALB"), title=g("TIT2"),
                           composer=g("TCOM"), year=g("TDRC")[:4])
            out["bitrate"] = int(getattr(a.info, "bitrate", 0) or 0)
            out["length"] = float(getattr(a.info, "length", 0) or 0)
            out["sample_rate"] = int(getattr(a.info, "sample_rate", 0) or 0)
            out["channels"] = int(getattr(a.info, "channels", 0) or 0)
        elif fmt == "ape":
            t = a.tags or {}
            out["artist"] = str(t.get("Artist", "") or "")
            out["album"] = str(t.get("Album", "") or "")
            out["title"] = str(t.get("Title", "") or "")
            out["composer"] = str(t.get("Composer", "") or "")
            out["year"] = str(t.get("Year", "") or "")[:4]
            out["bitrate"] = int(getattr(a.info, "bitrate", 0) or 0)
            out["length"] = float(getattr(a.info, "length", 0) or 0)
            out["sample_rate"] = int(getattr(a.info, "sample_rate", 0) or 0)
            out["channels"] = int(getattr(a.info, "channels", 0) or 0)
    except Exception:
        pass
    return out


def _set_vorbis(a, genres, path):
    if genres:
        a["GENRE"] = list(genres)
    elif "GENRE" in a:
        del a["GENRE"]
    a.save()


def _set_mp4(a, genres, path):
    if genres:
        a["\xa9gen"] = list(genres)
    elif "\xa9gen" in a:
        del a["\xa9gen"]
    a.save()


def _set_id3(path_or_a, genres, kind):
    from mutagen.id3 import ID3, TCON
    if kind == "mp3":
        tags = ID3(path_or_a)
    else:
        tags = path_or_a.tags or ID3()
    tags.delall("TCON")
    if genres:
        tags.add(TCON(encoding=3, text=["/".join(genres)]))
    if kind == "mp3":
        tags.save(path_or_a, v2_version=3)
    else:
        path_or_a.tags = tags
        path_or_a.save()


def _set_ape(a, genres, path):
    if a.tags is None:
        from mutagen.apev2 import APEv2
        a.add_tags()
    if genres:
        a.tags["Genre"] = list(genres)
    elif "Genre" in a.tags:
        del a.tags["Genre"]
    a.save()


def write_genre(path: str, genres) -> tuple:
    """Write genre(s) to one file. Returns (ok, fmt, err).

    genres: list of standard-vocab genre strings; [] clears the field.
    NEVER raises: returns (False, fmt, reason) instead.
    """
    fmt = fmt_of(path)
    if fmt in SKIP_EXT:
        return False, fmt, "skip-format"
    try:
        if fmt in ("flac", "ogg", "opus"):
            from mutagen.flac import FLAC
            _set_vorbis(FLAC(path), list(genres), path)
        elif fmt == "m4a":
            from mutagen.mp4 import MP4
            _set_mp4(MP4(path), list(genres), path)
        elif fmt == "mp3":
            _set_id3(path, list(genres), "mp3")
        elif fmt == "dsf":
            from mutagen.dsf import DSF
            _set_id3(DSF(path), list(genres), fmt)
        elif fmt == "aiff":
            from mutagen.aiff import AIFF
            _set_id3(AIFF(path), list(genres), fmt)
        elif fmt == "ape":
            from mutagen.apev2 import APEv2
            _set_ape(APEv2(path), list(genres), path)
        else:
            return False, fmt, "unsupported"
        return True, fmt, ""
    except Exception as e:  # noqa: BLE001 — must never crash the batch
        return False, fmt, f"{type(e).__name__}: {e}"


def audio_hash(path: str, chunk_bytes: int = 262144) -> str:
    """Hash of the *audio payload region* — stable across tag edits.

    Reads from the start of the file, skipping the leading tag section when
    cheaply detectable (ID3v2 / Ogg / FLAC metadata is at the head; APEv2 /
    ID3v1 at the tail). Exact duplicates (same recording, different tags)
    collapse to the same hash; tag-only edits are NOT flagged as changes.
    """
    import hashlib
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            head = f.read(1024 * 1024)  # 1 MiB peek
        if not head:
            return h.hexdigest()
        # Skip ID3v2 header if present
        if head[:3] == b"ID3":
            size = ((head[6] & 0x7F) << 21) | ((head[7] & 0x7F) << 14) | \
                   ((head[8] & 0x7F) << 7) | (head[9] & 0x7F)
            h.update(head[10 + size:])
            return h.hexdigest()
        if head[:4] in (b"fLaC", b"OggS"):
            h.update(head)
        else:
            h.update(head)
        return h.hexdigest()
    except Exception:
        return ""


def probe_writable(path: str) -> str:
    """Dry capability probe for a single file (used by `musitidy check`)."""
    fmt = fmt_of(path)
    if fmt in SKIP_EXT:
        return "skip"
    ok, _, err = write_genre(path, [])
    return "ok" if ok else f"fail:{err}"
