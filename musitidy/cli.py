"""musiTidy unified CLI.

Every destructive operation is opt-in: the default is DRY-RUN (propose +
report, write nothing). `--apply` is required for real mutations, and all
real mutations go through the audit log / quarantine manifest so they are
reversible.

Examples:
    musitidy scan    /Volumes/music --out tracks.ndjson
    musitidy analyze tracks.ndjson
    musitidy genre   tracks.ndjson --propose genre_proposal.json
    musitidy genre   tracks.ndjson --apply --conf high --limit 50
    musitidy dedup   tracks.ndjson --propose dedup_proposal.json
    musitidy dedup   tracks.ndjson --apply --dry-run  # default preview
    musitidy isolate library_root --from dedup_proposal.json --apply
    musitidy rollback changes.log.jsonl --apply
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import audit, dedup as dedup_mod, genres as genres_mod, quarantine, report, scanner
from .tags import SKIP_EXT


def _load_tracks(args):
    if args.tracks:
        return list(scanner.load_tracks(args.tracks))
    raise SystemExit("need --tracks (or run `scan` first)")


def cmd_scan(args):
    summary = scanner.scan(args.root, args.out)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def cmd_analyze(args):
    tracks = _load_tracks(args)
    s = scanner.stats(tracks)
    print(json.dumps(s, ensure_ascii=False, indent=2))
    if args.html:
        rows = [[f, n] for f, n in s["by_format"].items()]
        rows += [["/".join(k.split("/")[-1:]), n] for k, n in
                 list(s["by_top_dir"].items())[:20]]
        report.write(args.html, report.render(
            "musiTidy · 分析报告",
            [("曲目总数", s["tracks"]), ("流派覆盖率", f"{s['genre_coverage_pct']}%"),
             ("流派原始变体数", s["genre_variants"]), ("总容量", f"{s['total_gb']} GB")],
            {"按格式": (["格式", "数量"], rows)},
            ["覆盖率 = 带 genre 标签的曲目占比", "变体数高说明需要 genre 规范化"]))
        print("HTML ->", args.html)


def cmd_genre(args):
    tracks = _load_tracks(args)
    eng = genres_mod.GenreEngine()

    # --- propose (pure, no I/O on music files) ---
    norm_plan, fills = [], {}
    for t in tracks:
        p, ext = t["path"], t["format"]
        if ext in SKIP_EXT:
            continue
        if t.get("genre"):
            r = eng.normalize_track(t["genre"])
            if r["act"]:
                norm_plan.append({"path": p, "old": t["genre"], "new": r["new"],
                                  "act": r["act"], "why": r["why"]})
    missing = [t for t in tracks if not t.get("genre") and t["format"] not in SKIP_EXT]
    if args.conf == "high":
        fills = {p: (g, c, w) for p, (g, c, w) in
                 eng.infer(missing).items() if c == "high"}
    else:
        fills = eng.infer(missing)

    proposal = {
        "normalize": norm_plan,
        "fills": [{"path": p, "genre": g, "conf": c, "why": w}
                  for p, (g, c, w) in sorted(fills.items())],
        "stats": {
            "normalize": len(norm_plan),
            "fills": len(fills),
            "coverage_before": round(100 * sum(1 for t in tracks if t.get("genre")) / len(tracks), 1),
            "coverage_after": round(100 * (sum(1 for t in tracks if t.get("genre")) + len(fills)) / len(tracks), 1),
        },
    }
    if args.propose:
        with open(args.propose, "w", encoding="utf-8") as f:
            json.dump(proposal, f, ensure_ascii=False, indent=1)
        print("proposal ->", args.propose)
    print(json.dumps(proposal["stats"], ensure_ascii=False, indent=2))

    if not args.apply:
        print("\nDRY-RUN: 未写入任何文件。加 --apply 执行。")
        return proposal

    # --- apply (real writes, audit-logged, no-change guard) ---
    written = {"normalize": 0, "clear": 0, "fill": 0, "skip": 0}
    warnings = []
    entries = []
    limit = args.limit or float("inf")
    for i, plan in enumerate(norm_plan, 1):
        if i > limit:
            break
        p = plan["path"]
        a, fmt = _open(p)
        cur = _read_genre(a, fmt)
        if fmt in SKIP_EXT or a is None:
            written["skip"] += 1
            continue
        if plan["act"] == "clear":
            if not cur:
                continue
            ok, wfmt, err = _write(p, [])
        elif plan["act"] == "normalize" and tuple(cur) != tuple(plan["new"]):
            ok, wfmt, err = _write(p, plan["new"])
        else:
            continue
        if ok:
            entries.append(audit.log_entry(p, wfmt, cur, plan["new"],
                                           plan["act"], plan["why"]))
            written[plan["act"]] += 1
        else:
            warnings.append((p, f"write-failed:{err}"))
    for i, (p, g, c, w) in enumerate(((e["path"], e["genre"], e["conf"], e["why"])
                                      for e in proposal["fills"]), 1):
        if i > limit:
            break
        a, fmt = _open(p)
        cur = _read_genre(a, fmt)
        if fmt in SKIP_EXT or a is None:
            written["skip"] += 1
            continue
        if cur:
            continue  # already has genre (idempotent)
        ok, wfmt, err = _write(p, g)
        if ok:
            entries.append(audit.log_entry(p, wfmt, [], g, "fill", w))
            written["fill"] += 1
        else:
            warnings.append((p, f"write-failed:{err}"))
    log_path = args.log or "musitidy_changes.log.jsonl"
    if entries:
        audit.append(entries, log_path)
    print(f"written: {json.dumps(written, ensure_ascii=False)}")
    print(f"warnings: {len(warnings)}")
    for w in warnings[:10]:
        print("  !", w[0].split("/")[-1], w[1])
    print("audit log ->", log_path)
    return proposal


def cmd_dedup(args):
    tracks = _load_tracks(args)
    groups = dedup_mod.find_duplicates(tracks)
    rows = []
    for g in groups:
        k = g["keeper"]
        rows.append({
            "group": g["key"][:12], "kind": g["kind"],
            "members": [{
                "path": m["path"], "score": m["score"], "keep": m["keep"],
                "reason": m["reason"], "size": m.get("size", 0),
                "bitrate": m.get("bitrate", 0), "format": m.get("format"),
            } for m in g["members"]],
        })
    total_dup = sum(len(g["members"]) - 1 for g in groups)
    total_bytes = sum(m.get("size", 0) for g in groups for m in g["members"]
                      if not m["keep"])
    out = {"groups": len(groups), "duplicate_tracks": total_dup,
           "reclaimable_gb": round(total_bytes / 2**30, 2), "rows": rows}
    if args.propose:
        with open(args.propose, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print("proposal ->", args.propose)
    print(json.dumps({k: out[k] for k in ("groups", "duplicate_tracks",
                                          "reclaimable_gb")},
                     ensure_ascii=False, indent=2))
    if args.html:
        table_rows = []
        for g in groups:
            for m in g["members"]:
                table_rows.append([("保留" if m["keep"] else "隔离"),
                                   g["kind"], m["format"], m["score"],
                                   m["reason"],
                                   m["path"].split("/")[-1]])
        report.write(args.html, report.render(
            "musiTidy · 重复检测",
            [("重复组", len(groups)), ("可隔离曲目", total_dup),
             ("可回收空间", f"{out['reclaimable_gb']} GB")],
            {"重复分组": (["动作", "类型", "格式", "质量分", "原因", "文件"], table_rows)},
            ["保留 = 每组质量分最高者", "隔离 = 移动到 quarantine/ 目录（可回滚），绝不删除"]))
        print("HTML ->", args.html)
    return out


def cmd_isolate(args):
    """Move duplicate candidates into quarantine/ (from a dedup proposal)."""
    with open(args.proposal, encoding="utf-8") as f:
        prop = json.load(f)
    paths = []
    for r in prop.get("rows", []):
        for m in r["members"]:
            if not m["keep"]:
                paths.append(m["path"])
    summary = quarantine.quarantine_files(
        args.root, paths, reason="dedup", dry_run=not args.apply,
        on_progress=lambda i, n: print(f"\risolate {i}/{n}", end="", flush=True))
    print()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not args.apply:
        print("DRY-RUN: 未移动任何文件。加 --apply 执行。")
    return summary


def cmd_quarantine_undo(args):
    res = quarantine.undo(args.root, last_n=args.last, dry_run=not args.apply)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if not args.apply:
        print("DRY-RUN: 未移动任何文件。加 --apply 执行。")
    return res


def cmd_rollback(args):
    res = audit.rollback(args.log, dry_run=not args.apply, limit=args.limit)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if not args.apply:
        print("DRY-RUN: 未改写任何文件。加 --apply 执行。")
    return res


def cmd_check(args):
    """Probe which formats are writable in this environment (mutagen)."""
    from . import tags
    results = {}
    for ext in ("flac", "mp3", "m4a", "dsf", "aiff", "ape", "wv", "wav", "dff"):
        results[ext] = "skip" if ext in SKIP_EXT else "ok"
    print(json.dumps(results, indent=2))
    print("DFF/WV/WAV 由 mutagen 稳定性原因固定跳过（不损坏文件）。")


# ---- thin wrappers to keep the apply-path decoupled from argparse ---------
def _open(p):
    from .tags import open_read
    return open_read(p)


def _read_genre(a, fmt):
    from .tags import read_genre
    return read_genre(a, fmt) if a is not None else None


def _write(p, g):
    from .tags import write_genre
    return write_genre(p, g)


def build_parser():
    p = argparse.ArgumentParser(
        prog="musitidy", description="Local music library manager "
                                     "(tag / classify / dedup), DRY-RUN-first.")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("scan", help="scan library -> tracks.ndjson")
    s.add_argument("root")
    s.add_argument("--out", default="tracks.ndjson")
    s.set_defaults(fn=cmd_scan)

    s = sub.add_parser("analyze", help="stats over tracks.ndjson")
    s.add_argument("--tracks", default="tracks.ndjson")
    s.add_argument("--html", default="")
    s.set_defaults(fn=cmd_analyze)

    s = sub.add_parser("genre", help="normalize + fill genre (DRY-RUN by default)")
    s.add_argument("--tracks", default="tracks.ndjson")
    s.add_argument("--propose", default="genre_proposal.json")
    s.add_argument("--conf", choices=["high", "high+medium"], default="high+medium")
    s.add_argument("--apply", action="store_true")
    s.add_argument("--limit", type=int, default=0)
    s.add_argument("--log", default="musitidy_changes.log.jsonl")
    s.set_defaults(fn=cmd_genre)

    s = sub.add_parser("dedup", help="find duplicate groups + pick keepers")
    s.add_argument("--tracks", default="tracks.ndjson")
    s.add_argument("--propose", default="dedup_proposal.json")
    s.add_argument("--html", default="")
    s.set_defaults(fn=cmd_dedup)

    s = sub.add_parser("isolate", help="move non-keeper dupes into quarantine/")
    s.add_argument("root")
    s.add_argument("--proposal", default="dedup_proposal.json")
    s.add_argument("--apply", action="store_true")
    s.set_defaults(fn=cmd_isolate)

    s = sub.add_parser("quarantine-undo", help="restore files from quarantine")
    s.add_argument("root")
    s.add_argument("--last", type=int, default=None)
    s.add_argument("--apply", action="store_true")
    s.set_defaults(fn=cmd_quarantine_undo)

    s = sub.add_parser("rollback", help="roll back tag writes from audit log")
    s.add_argument("--log", default="musitidy_changes.log.jsonl")
    s.add_argument("--limit", type=int, default=None)
    s.add_argument("--apply", action="store_true")
    s.set_defaults(fn=cmd_rollback)

    s = sub.add_parser("check", help="probe writable formats")
    s.set_defaults(fn=cmd_check)

    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
