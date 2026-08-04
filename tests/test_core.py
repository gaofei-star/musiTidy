"""Smoke tests: run the full pipeline on synthetic audio files (no real
music library needed). Uses mutagen to create tiny FLAC/MP3/M4A files."""
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

MUSITIDY = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, MUSITIDY)

from musitidy import audit, dedup, genres, quarantine, scanner  # noqa: E402


def make_flac(path, artist, title, album, genre=None, bitrate=0):
    """Write a tiny valid FLAC with tags via mutagen (hand-rolled STREAMINFO,
    works on mutagen 1.48 where StreamInfo() no longer has an empty ctor)."""
    from mutagen.flac import FLAC
    import struct

    # STREAMINFO payload (34 bytes): blocksize(2+2) framesize(3+3)
    # sample_rate(20b)|channels-1(3b)|bits-1(5b)|total_samples(36b) + md5(16b)
    payload = struct.pack(">HH", 4096, 4096)
    payload += (0).to_bytes(3, "big") + (0).to_bytes(3, "big")
    combined = (44100 << 44) | (1 << 41) | (15 << 36) | 1
    payload += combined.to_bytes(8, "big") + bytes(16)
    header = bytes([0x80]) + len(payload).to_bytes(3, "big")
    # one (fake) audio frame so mutagen reports a positive length
    data = b"fLaC" + header + payload + b"\xff\xfb\x90\x00" + b"\x00" * 417
    with open(path, "wb") as f:
        f.write(data)
    a = FLAC(path)
    a["TITLE"] = [title]
    a["ARTIST"] = [artist]
    a["ALBUM"] = [album]
    if genre:
        a["GENRE"] = genre if isinstance(genre, list) else [genre]
    a.save()
    return path


def make_mp3(path, artist, title, album, genre=None):
    from mutagen.id3 import ID3, TIT2, TPE1, TALB, TCON
    tags = ID3()
    tags.add(TIT2(encoding=3, text=title))
    tags.add(TPE1(encoding=3, text=artist))
    tags.add(TALB(encoding=3, text=album))
    if genre:
        tags.add(TCON(encoding=3, text=genre))
    tags.save(path, v2_version=3)
    # mutagen needs >= 4 consecutive valid MPEG frames; frame_length for
    # MPEG1-L3 128kbps/44.1kHz = 144*128000/44100 = 417 bytes INCLUDING the
    # 4-byte header -> payload = 413 bytes
    frame = b"\xff\xfb\x90\x00" + b"\x00" * 413
    with open(path, "ab") as f:
        f.write(frame * 5)
    return path


@pytest.fixture()
def lib(tmp_path):
    """A small synthetic library: 1 dup group + 1 genre-less track."""
    root = tmp_path / "music"
    a = root / "Classical"
    b = root / "Pop"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    make_flac(str(a / "01.flac"), "Ludwig van Beethoven", "Symphony 9",
              "Sym9", genre=["Game"])  # wrong genre -> normalize to Video Game? no:
    # "Game" maps to Video Game, but artist is classical -> genre stays as tagged;
    # our normalize turns "Game" -> "Video Game". Good test of normalization.
    make_flac(str(a / "02.flac"), "Ludwig van Beethoven", "Symphony 5",
              "Sym5")  # no genre -> infer via artist dict
    make_flac(str(a / "03.flac"), "Miles Davis", "So What",
              "Kind of Blue")  # no genre -> infer Jazz via artist dict
    make_flac(str(b / "01.flac"), "Various Artists", "Comp 1",
              "Compilation")  # VA -> stays unresolved
    make_mp3(str(b / "02.mp3"), "Taylor Swift", "Shake It Off",
             "1989", genre=["Pop"])  # already standard
    return root


def test_scan(lib):
    nd = str(lib.parent / "tracks.ndjson")
    s = scanner.scan(str(lib), nd, progress=False)
    assert s["written"] == 5
    tracks = list(scanner.load_tracks(nd))
    assert len(tracks) == 5


def test_genre_engine_normalize_and_infer(lib):
    nd = str(lib.parent / "tracks.ndjson")
    scanner.scan(str(lib), nd, progress=False)
    tracks = list(scanner.load_tracks(nd))
    eng = genres.GenreEngine()
    # normalization: "Game" -> "Video Game"
    r = eng.normalize_track(["Game"])
    assert r["act"] == "normalize" and r["new"] == ["Video Game"]
    # junk cleared
    r2 = eng.normalize_track(["Other"])
    assert r2["act"] == "clear" and r2["new"] == []
    # inference: Beethoven -> Classical, Miles Davis -> Jazz; VA untouched
    fills = eng.infer(tracks)
    # use path suffix (not basename — two dirs can share 01.flac)
    def suf(p):
        return "/".join(p.split("/")[-3:])

    by_path = {suf(p): (g, c) for p, (g, c, _) in fills.items()}
    assert by_path["music/Classical/02.flac"] == (["Classical"], "high")
    assert by_path["music/Classical/03.flac"][0] == ["Jazz"]
    # tracks that already carry a genre are never re-filled
    assert "music/Classical/01.flac" not in by_path
    assert "music/Pop/02.mp3" not in by_path


def test_write_roundtrip_flac(tmp_path):
    p = str(tmp_path / "t.flac")
    make_flac(p, "A", "T", "AL", genre=["Rock"])
    from musitidy import tags
    ok, fmt, err = tags.write_genre(p, ["Jazz", "Blues"])
    assert ok, err
    a, f = tags.open_read(p)
    assert tags.read_genre(a, f) == ["Jazz", "Blues"]
    tags.write_genre(p, [])
    a, f = tags.open_read(p)
    assert tags.read_genre(a, f) == []


def test_write_roundtrip_mp3(tmp_path):
    p = str(tmp_path / "t.mp3")
    make_mp3(p, "A", "T", "AL", genre="Pop")
    from musitidy import tags
    ok, fmt, err = tags.write_genre(p, ["Jazz", "Blues"])
    assert ok, err
    a, f = tags.open_read(p)
    got = tags.read_genre(a, f)
    # ID3 stores "/"-joined; readers split back
    assert sorted(got) == sorted(["Jazz", "Blues"])


def test_skip_formats_safe():
    from musitidy import tags
    ok, fmt, err = tags.write_genre("/tmp/nope.dff", ["Jazz"])
    assert ok is False and fmt == "dff"


def test_dedup_exact_and_quality(lib):
    nd = str(lib.parent / "tracks.ndjson")
    scanner.scan(str(lib), nd, progress=False)
    tracks = list(scanner.load_tracks(nd))
    # clone one track to simulate an exact duplicate (same payload, new tags)
    dup_dir = lib / "Classical"
    src = str(dup_dir / "01.flac")
    dst = str(dup_dir / "01_copy.flac")
    shutil.copyfile(src, dst)
    tracks2 = list(scanner.load_tracks(nd)) + [
        {"path": dst, "format": "flac", "size": os.path.getsize(dst),
         "title": "Symphony 9 (copy)", "artist": "Ludwig van Beethoven",
         "album": "Sym9", "genre": ["Video Game"], "bitrate": 0,
         "length": 0, "sample_rate": 0, "channels": 0}]
    groups = dedup.find_duplicates(tracks2)
    assert len(groups) >= 1
    g = groups[0]
    assert len(g["members"]) >= 2
    keepers = [m for m in g["members"] if m["keep"]]
    assert len(keepers) == 1


def test_quarantine_roundtrip(lib):
    root = str(lib)
    victim = os.path.join(root, "Classical", "01.flac")
    res = quarantine.quarantine_files(root, [victim], dry_run=False)
    assert res["moved"] == 1
    assert not os.path.exists(victim)
    assert os.path.exists(res["quarantine"])
    assert len(quarantine.load_manifest_entries(root)) == 1
    # undo
    res2 = quarantine.undo(root, dry_run=False)
    assert res2["restored"] == 1
    assert os.path.exists(victim)


def test_audit_rollback(tmp_path):
    p = str(tmp_path / "t.flac")
    make_flac(p, "A", "T", "AL", genre=["Rock"])
    from musitidy import tags
    log = str(tmp_path / "log.jsonl")
    ok, _, err = tags.write_genre(p, ["Jazz"])
    assert ok
    audit.append([audit.log_entry(p, "flac", ["Rock"], ["Jazz"],
                                  "normalize", "test")], log)
    res = audit.rollback(log, dry_run=False)
    assert res["restored"] == 1
    a, f = tags.open_read(p)
    assert tags.read_genre(a, f) == ["Rock"]


def test_cli_help():
    r = subprocess.run([sys.executable, "-m", "musitidy.cli", "--help"],
                       capture_output=True, text=True,
                       cwd=MUSITIDY, env={**os.environ,
                                          "PYTHONPATH": MUSITIDY})
    assert r.returncode == 0
    assert "scan" in r.stdout
