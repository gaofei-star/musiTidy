"""Duplicate detection + quality-tiered keeper selection.

Detection pipeline (ordered by certainty):

  Stage 0  exact audio hash   — same payload hash => certain duplicates
                                (identical recording, different tags).
  Stage 1  metadata group     — normalized (title, artist, album) fuzzy match
                                => candidate group, verified by duration.
  Stage 2  property match     — same artist+title with |duration diff| <= 2s,
                                used when album tags are unreliable.

Keeper selection (which copy to KEEP, rest go to quarantine proposal):

  quality_score(track) =
      format_tier  (lossless > high-bitrate lossy > low-bitrate lossy)
    + bitrate / sample-rate contribution within tier
    + tag-completeness bonus (has artist+title+album+genre)

Design principle (Roon-compatible): dedup NEVER deletes. It produces a
*proposal* listing, for every duplicate group: keeper + candidates-to-isolate
with tier and reason. Only an explicit `--apply` moves candidates into the
quarantine dir (reversible via `quarantine undo`).
"""
from __future__ import annotations

import re
from collections import defaultdict

from .tags import audio_hash

# format -> base score (lossless wins over lossy)
FORMAT_TIER = {
    "dsf": 100, "dff": 100, "flac": 95, "ape": 92, "wv": 92,
    "alac": 90, "m4a": 90, "wav": 88, "aiff": 88, "aif": 88,
    "mp3": 0, "ogg": 0, "opus": 0,
}
LOSSLESS = {"dsf", "dff", "flac", "ape", "wv", "alac", "m4a", "wav", "aiff", "aif"}
LOSSY = {"mp3", "ogg", "opus"}
# bitrate baseline for lossy (mp3/ogg/opus): 320 > 256 > 192 > 128 > 96...
LOSSY_BITRATE_BONUS = {320: 40, 256: 30, 224: 25, 192: 22, 160: 18, 128: 12,
                       112: 8, 96: 5, 64: 0}


def norm_key(s):
    """Normalize a title/artist string for fuzzy comparison."""
    s = (s or "").lower().strip()
    s = re.sub(r"[\(\[].*?[\)\]]", "", s)          # drop parentheticals
    s = re.sub(r"[^\w\u4e00-\u9fff]+", "", s)      # keep word chars + CJK
    return s


def _lcs(a, b):
    """Longest common subsequence ratio — cheap fuzzy equality."""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    m, n = len(a), len(b)
    dp = [0] * (n + 1)
    for i in range(1, m + 1):
        prev = 0
        for j in range(1, n + 1):
            tmp = dp[j]
            if a[i - 1] == b[j - 1]:
                dp[j] = prev + 1
            else:
                dp[j] = max(dp[j], dp[j - 1])
            prev = tmp
    return dp[n] / max(m, n)


def _sim(x, y):
    a, b = norm_key(x), norm_key(y)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return max(_lcs(a, b), 1 - abs(len(a) - len(b)) / max(len(a), len(b)))


def quality_score(track):
    fmt = track.get("format", "")
    score = FORMAT_TIER.get(fmt, 0)
    if fmt in LOSSY:
        br = int(track.get("bitrate", 0) or 0)
        # round to nearest known baseline
        base = min(LOSSY_BITRATE_BONUS.keys(), key=lambda k: abs(k - br))
        score += LOSSY_BITRATE_BONUS.get(base, 0)
    else:
        # lossless: prefer higher sample rate
        sr = int(track.get("sample_rate", 0) or 0)
        score += min(10, sr // 44100)
        if int(track.get("bitrate", 0) or 0) >= 900:
            score += 5  # hi-res
    # tag completeness bonus
    tags_ok = sum(1 for k in ("artist", "title", "album") if track.get(k))
    score += tags_ok * 2
    if track.get("genre"):
        score += 1
    return score


def reason_for(track, keeper):
    """Explain why `track` lost to `keeper` (used in proposals)."""
    qk, qt = quality_score(keeper), quality_score(track)
    if qk > qt:
        return f"quality {qt} < keeper {qk}"
    return "tie (deterministic path order)"


def find_duplicates(tracks, hash_cache=None, verbose=False):
    """Group tracks into duplicate groups.

    Returns list of groups, each: {key, members:[track,...], keeper:track}.
    Each member dict is augmented with: 'score', 'audio_hash', 'keep' (bool),
    'reason'.
    """
    tracks = list(tracks)
    if hash_cache is None:
        hash_cache = {}

    # Stage 0: exact audio hash
    hash_groups = defaultdict(list)
    for t in tracks:
        h = hash_cache.get(t["path"])
        if h is None:
            h = audio_hash(t["path"])
            hash_cache[t["path"]] = h
        t["audio_hash"] = h
        if h:
            hash_groups[h].append(t)

    # Stage 1: metadata fuzzy grouping
    meta_groups = []
    used = set()
    by_key = defaultdict(list)
    for t in tracks:
        by_key[norm_key((t.get("artist", "") or "") + "|" +
                        (t.get("title", "") or ""))].append(t)
    for key, members in by_key.items():
        if not key or "|" not in key:
            continue
        # drop the lone-empty-key groups
        members = [m for m in members if norm_key(m.get("title", ""))]
        if len(members) < 2:
            continue
        # cluster by title similarity + duration agreement
        clusters = []
        for m in members:
            placed = False
            for cl in clusters:
                ref = cl[0]
                if (_sim(m.get("title", ""), ref.get("title", "")) >= 0.92 and
                        _dur_close(m, ref)):
                    cl.append(m)
                    placed = True
                    break
            if not placed:
                clusters.append([m])
        meta_groups += [c for c in clusters if len(c) >= 2]

    # Stage 2: property-only match (artist+title agree, album unreliable)
    prop_groups = []
    for key, members in by_key.items():
        if not key or "|" not in key or len(members) < 2:
            continue
        dur_clusters = []
        for m in members:
            placed = False
            for cl in dur_clusters:
                ref = cl[0]
                if _dur_close(m, ref):
                    cl.append(m)
                    placed = True
                    break
            if not placed:
                dur_clusters.append([m])
        prop_groups += [c for c in dur_clusters if len(c) >= 2]

    # merge: hash groups supersede; meta/prop groups filter out members that
    # already appear in a bigger group
    groups = []

    def member_set(group):
        return {id(t) for t in group}

    claimed = set()
    for h, members in hash_groups.items():
        if len(members) >= 2:
            groups.append(("hash", members))
            claimed |= member_set(members)

    for mg in meta_groups:
        ids = member_set(mg)
        if ids & claimed:
            continue
        groups.append(("meta", mg))
        claimed |= ids

    for pg in prop_groups:
        ids = member_set(pg)
        if ids & claimed:
            continue
        # only keep if at least two members share title >= 0.92 (avoid
        # same-artist-different-album overreach)
        if len(pg) < 2:
            continue
        pairs_ok = 0
        for i in range(len(pg)):
            for j in range(i + 1, len(pg)):
                if _sim(pg[i].get("title", ""), pg[j].get("title", "")) >= 0.92:
                    pairs_ok += 1
        if pairs_ok == 0:
            continue
        groups.append(("prop", pg))
        claimed |= ids

    # finalize: pick keeper per group
    out = []
    for kind, members in groups:
        for m in members:
            m["score"] = quality_score(m)
        keeper = max(members, key=lambda m: (m["score"], -len(m["path"])))
        for m in members:
            m["keep"] = (m is keeper)
            m["reason"] = "keeper" if m is keeper else reason_for(m, keeper)
            m["group_kind"] = kind
        out.append({
            "key": keeper["audio_hash"] or norm_key(
                keeper.get("artist", "") + "|" + keeper.get("title", "")),
            "kind": kind,
            "members": members,
            "keeper": keeper,
        })
    return out


def _dur_close(a, b, tol=2.5):
    la, lb = float(a.get("length", 0) or 0), float(b.get("length", 0) or 0)
    if not la or not lb:
        return True  # unknown durations: don't block
    return abs(la - lb) <= tol
