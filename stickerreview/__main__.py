"""Dependency-free editorial and artwork review CLI (POSIX local workspace)."""
import argparse
import fcntl
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .core import (ACTIONS, DECISIONS, ROLES, Review, ReviewError, asset_digest,
                   decode, encode, lookup, require, timestamp)
from .gate import check_pack


def parser():
    p = argparse.ArgumentParser(prog="python3 -m stickerreview", description=__doc__)
    p.add_argument("--log", type=Path, required=True, help="private review log (JSONL)")
    p.add_argument("--assets", type=Path, default=Path("."), help="root for relative artwork paths")
    sub = p.add_subparsers(dest="command", required=True)

    def command(name, help_text, mutation=False, ref=False):
        s = sub.add_parser(name, help=help_text)
        if mutation:
            s.add_argument("--actor", required=True, help="handle from the initial roster")
            s.add_argument("--at", required=True, help="RFC 3339 event time")
        if ref:
            s.add_argument("--ref", required=True, help="opaque private:// review evidence pointer")
        return s

    s = command("init", "start a new log from a proposed-candidate contract", mutation=True)
    s.add_argument("seed", type=Path)
    s.add_argument("--roles", required=True, type=Path, help="JSON object mapping handles to their single role")
    s = command("candidate", "accept, edit, reject, flag, or resolve a candidate", mutation=True, ref=True)
    s.add_argument("action", choices=sorted(ACTIONS))
    s.add_argument("id")
    s.add_argument("--version", required=True, type=int)
    s.add_argument("--title", help="edited privacy-safe candidate title")
    s.add_argument("--evidence", type=Path, help="edited contract evidence array (JSON file)")
    s = command("art", "register a new immutable artwork revision", mutation=True)
    s.add_argument("id")
    s.add_argument("candidate_id")
    s.add_argument("--version", required=True, type=int, help="candidate version reviewed by the artwork")
    s.add_argument("--revision", required=True, type=int)
    s.add_argument("--file", required=True, help="path under --assets")
    s = command("decide", "record an explicit decision on one exact artwork revision", mutation=True, ref=True)
    s.add_argument("id")
    s.add_argument("role", choices=sorted(ROLES))
    s.add_argument("decision", choices=sorted(DECISIONS))
    s.add_argument("--sha256", required=True, help="registered asset digest from status")
    s = command("pack", "set or replace an ordered draft pack", mutation=True)
    s.add_argument("id")
    s.add_argument("--title", required=True)
    s.add_argument("artwork", nargs="+", help="exact artwork IDs in pack order")
    command("status", "show candidate versions, holds, artwork digests, decisions and draft packs")
    command("history", "verify and print the append-only history as JSON Lines")
    for name, text in (("gate", "inspect review and stickerdata production blockers"),
                       ("export", "recheck at current UTC and emit a selected-pack contract to stdout")):
        s = command(name, text)
        s.add_argument("id", help="pack id")
        s.add_argument("--rights", required=True, type=Path, help="current authoritative creators and sources JSON")
        if name == "gate":
            s.add_argument("--as-of", help="simulation time; does not affect export")
    return p


def load(path):
    try:
        return decode(path.read_bytes())
    except ValueError as exc:
        raise ReviewError(f"invalid JSON in {path}: {exc}") from exc


def read_log(f):
    review = Review()
    for i, line in enumerate(f, 1):
        try:
            require(line.endswith(b"\n"), "incomplete event; use a verified backup to recover")
            review.replay(decode(line))
        except ValueError as exc:
            raise ReviewError(f"log line {i}: {exc}") from exc
    require(review.events, "empty review log")
    return review


def append(f, event):
    f.write(encode(event) + b"\n")
    f.flush()
    os.fsync(f.fileno())


def initialize(a):
    review = Review()
    e = review.append("init", a.actor, a.at, {"seed": load(a.seed), "roles": load(a.roles)})
    # Publish the initialized log atomically without overwriting any history.
    with tempfile.NamedTemporaryFile(dir=a.log.parent, prefix=".review-", mode="wb") as f:
        append(f, e)
        os.link(f.name, a.log)
    return e


def mutation(r, a):
    if a.command == "candidate":
        p = {"id": a.id, "action": a.action, "version": a.version, "ref": a.ref}
        if a.title is not None:
            p["title"] = a.title
        if a.evidence is not None:
            p["evidence"] = load(a.evidence)
    elif a.command == "art":
        p = {"id": a.id, "candidate_id": a.candidate_id, "version": a.version,
             "revision": a.revision, "file_ref": a.file, "sha256": asset_digest(a.assets, a.file)}
    elif a.command == "decide":
        p = {"id": a.id, "role": a.role, "decision": a.decision, "sha256": a.sha256, "ref": a.ref}
        if a.decision == "approved":
            art = lookup(r.art, a.id, "artwork revision")["record"]
            require(asset_digest(a.assets, art["file_ref"]) == art["sha256"],
                    "asset bytes changed; register a new revision")
    else:
        p = {"id": a.id, "title": a.title, "artwork": a.artwork}
    return r.append("decision" if a.command == "decide" else a.command, a.actor, a.at, p)


def output(value, stream=sys.stdout):
    print(json.dumps(value, indent=2, sort_keys=True, allow_nan=False), file=stream)


def run(a):
    if a.command == "init":
        e = initialize(a)
        output({"seq": e["seq"], "head": e["hash"]})
        return 0
    mutating = a.command in {"candidate", "art", "decide", "pack"}
    with a.log.open("r+b" if mutating else "rb") as f:
        fcntl.flock(f, fcntl.LOCK_EX if mutating else fcntl.LOCK_SH)
        r = read_log(f)
        if mutating:
            e = mutation(r, a)
            append(f, e)
            output({"seq": e["seq"], "head": e["hash"]})
        elif a.command == "history":
            for e in r.events:
                sys.stdout.buffer.write(encode(e) + b"\n")
        elif a.command == "status":
            output(r.status())
        else:
            as_of = getattr(a, "as_of", None)
            now = timestamp(as_of) if as_of is not None else datetime.now(timezone.utc)
            report, handoff = check_pack(r, a.id, load(a.rights), a.assets, now)
            if a.command == "gate":
                output(report)
            elif report["eligible"]:
                output(handoff)
            else:
                output(report, sys.stderr)
            return 0 if report["eligible"] else 1
    return 0


def main():
    try:
        return run(parser().parse_args())
    except (ValueError, OSError, RuntimeError, OverflowError) as exc:
        print(f"stickerreview: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
