"""musiTidy — Local music library manager.

Tag editing, classification and duplicate detection/dedup for local music
libraries, designed to be safe alongside database-driven players (Roon,
Plex, Jellyfin): we only touch metadata, never move/rename the files that
the player watches, and every mutation is DRY-RUN-first + audit-logged +
reversible.

Roon-inspired design notes:
  - Roon is database-driven: it identifies tracks by path + fingerprint and
    keeps playlists/favorites/play-counts keyed to its own DB. Physical file
    moves break it.  =>  musiTidy never reorganizes the directory tree; it
    only writes tags and produces *proposals* (JSON) for any move/isolation
    you explicitly approve.
  - Roon rescans watched folders and picks up tag changes automatically.
    =>  after an --apply run, just let the player rescan (or trigger it via
    the optional roon_bridge).
  - Genres in Roon are a curated taxonomy, not free text.
    =>  musiTidy normalizes to a configurable standard vocabulary and infers
    missing values with explicit confidence levels (high/medium).
"""

__version__ = "0.1.0"
