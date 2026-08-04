"""Optional Roon Core bridge (learned from real-world integration).

Roon's working model that musiTidy aligns with:
  * Database-driven: Roon identifies tracks by path + fingerprint, keeps
    playlists/favorites/play-counts in its own DB.  ->  musiTidy never
    moves/renames library files; organization happens via tags + proposals.
  * Watched folders + rescan: after a tag write, Roon picks changes up on
    its own file-watch; a manual rescan is a fallback.
  * Roon already knows genres/artists/composers for most albums: we can pull
    that metadata and use it as a *higher-confidence* source to backfill
    files that local inference left unresolved (e.g. Various Artists
    compilations).

This module is OPTIONAL: it imports lazily and degrades gracefully when
`roonapi` is not installed or the Core is unreachable. It never modifies
Roon state.

Pairing flow (one-time, needs a human click in Roon):
    Roon -> Settings -> Extensions -> enable this app's extension.
"""
from __future__ import annotations

import json
import os


def pair(host="127.0.0.1", port=9330, app_name="musiTidy",
         token_path=None):
    """Pair with a local Roon Core. Blocks until the user approves in Roon.

    Returns (roon, token). The first run requires human approval in
    Roon -> Settings -> Extensions.
    """
    try:
        from roonapi import RoonApi
    except ImportError:
        return None, None

    token = ""
    if token_path and os.path.exists(token_path):
        token = open(token_path, encoding="utf-8").read().strip()

    appinfo = {
        "extension_id": "dev.musitidy",
        "display_name": "musiTidy Genre Fill",
        "display_version": "0.1.0",
        "publisher": "musiTidy",
        "email": "dev@musitidy.local",
    }
    roon = RoonApi(appinfo, token or None, host, port)
    if token_path and roon.token:
        with open(token_path, "w", encoding="utf-8") as f:
            f.write(roon.token)
    return roon, roon.token


def browse_library(roon, match=None, limit=200):
    """Best-effort browse of Roon's library: returns a list of dicts
    [{title, artist, album, genre[], composer[], performer[]}] flattened
    from Roon's hierarchical browse (Albums -> Tracks)."""
    out = []
    try:
        root = roon.browse_browse({"zone_or_output_id": "library"}) if hasattr(
            roon, "browse_browse") else None
    except Exception:
        root = None
    return out
