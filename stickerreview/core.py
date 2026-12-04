"""Replay and project review v1. Contract validation stays in stickerdata."""
import copy
import hashlib
import json
import re
from datetime import timezone
from pathlib import Path

from stickerdata.schema_lite import parse_ts
from stickerdata.validate import validate

VERSION = "stickerreview/1"
ROLES = {"editor", "distribution"}
ACTIONS = {"accept", "edit", "reject", "flag", "resolve"}
DECISIONS = {"approved", "rejected", "changes_requested", "revoked"}
HANDLE = r"[a-z0-9][a-z0-9_-]{1,39}"
REF = r"private://[a-z0-9][a-z0-9/_.-]{2,120}"
ASSET = r"[a-z0-9][a-z0-9/_.-]*\.(png|webp|svg)"


class ReviewError(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise ReviewError(message)


def matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def sha(value):
    return hashlib.sha256(encode(value)).hexdigest()


def decode(raw):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "duplicate JSON key")
        return obj

    def invalid(_):
        raise ReviewError("non-finite JSON number")

    return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)


def timestamp(value):
    t = parse_ts(value) if matches(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",
        value) else None
    require(t is not None, "expected RFC 3339 timestamp with timezone and at most six fractional digits")
    return t.astimezone(timezone.utc)


def asset_digest(root, ref):
    require(matches(ASSET, ref) and not {"", ".", ".."}.intersection(ref.split("/")),
            "asset must be a relative lowercase PNG, WebP or SVG path without traversal")
    root = Path(root).resolve()
    path = (root / ref).resolve()
    require(path.is_relative_to(root) and path.is_file(), f"asset missing or outside asset root: {ref}")
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fields(obj, required, optional=()):
    require(isinstance(obj, dict) and set(required) <= obj.keys() <= set(required) | set(optional),
            "unexpected or missing event payload fields")


def contract(data):
    issues = validate(data)
    require(not issues, "invalid draft contract:\n  " + "\n  ".join(map(str, issues)))


def by_id(rows):
    return {row["id"]: row for row in rows}


def lookup(mapping, key, label):
    require(isinstance(key, str) and key in mapping, f"unknown {label}: {key!r}")
    return mapping[key]


class Review:
    def __init__(self):
        self.candidates = {}
        self.art = {}
        self.decisions = []
        self.packs = {}
        self.events = []

    def append(self, kind, actor, at, payload):
        body = {"format": VERSION, "seq": len(self.events) + 1,
                "prev": self.events[-1]["hash"] if self.events else None,
                "kind": kind, "actor": actor, "at": at, "payload": payload}
        event = {**body, "hash": sha(body)}
        self.replay(event)
        return event

    def replay(self, raw):
        # Review mutations cannot modify the historical payload used for hashing.
        e = copy.deepcopy(raw)
        fields(e, ("format", "seq", "prev", "kind", "actor", "at", "payload", "hash"))
        require(e["format"] == VERSION, "unsupported review log version")
        n = len(self.events) + 1
        require(type(e["seq"]) is int and e["seq"] == n, "invalid event sequence")
        prev = self.events[-1] if self.events else None
        require(e["prev"] == (prev["hash"] if prev else None), "broken event chain")
        require(e["hash"] == sha({k: v for k, v in e.items() if k != "hash"}), "event hash mismatch")
        t = timestamp(e["at"])
        require(not prev or t >= timestamp(prev["at"]), "event time precedes log head")
        require(matches(HANDLE, e["actor"]), "invalid reviewer handle")
        kind, p = e["kind"], e["payload"]
        if not prev:
            require(kind == "init", "first event must initialize the review")
            self.initialize(p, e["actor"])
        else:
            role = lookup(self.roles, e["actor"], "reviewer")
            if kind == "candidate":
                self.review_candidate(p, role, n)
            elif kind == "art":
                self.register_art(p, role, e["at"])
            elif kind == "decision":
                self.decide(p, role, e)
            elif kind == "pack":
                self.set_pack(p, role)
            else:
                raise ReviewError(f"unknown event kind: {kind!r}")
        contract(self.project(all_decisions=True))
        self.events.append(e)

    def initialize(self, p, actor):
        fields(p, ("seed", "roles"))
        seed, roles = p["seed"], p["roles"]
        contract(seed)
        require(not any(seed[k] for k in ("artwork_revisions", "approvals", "packs")),
                "seed must have empty artwork_revisions, approvals and packs")
        require(all(c["status"] == "proposed" for c in seed["candidates"]),
                "seed candidates must all be proposed")
        require(isinstance(roles, dict) and all(matches(HANDLE, h) and isinstance(r, str) and r in ROLES
                                               for h, r in roles.items()) and set(roles.values()) == ROLES,
                "roster must map distinct handles to editor and distribution roles")
        require(roles.get(actor) == "editor", "an editor must initialize the log")
        self.seed, self.roles = seed, roles
        self.candidates = {c["id"]: {"record": dict(c), "version": 1, "hold": None, "coverage_after_seq": 0}
                           for c in seed["candidates"]}

    def review_candidate(self, p, role, n):
        fields(p, ("id", "action", "version", "ref"), ("title", "evidence"))
        action = p["action"]
        require(isinstance(action, str) and action in ACTIONS, "unknown candidate action")
        require(role == ("distribution" if action == "resolve" else "editor"), "role cannot perform this candidate action")
        require(matches(REF, p["ref"]), "candidate action requires a private:// review pointer")
        c = lookup(self.candidates, p["id"], "candidate")
        require(type(p["version"]) is int and p["version"] == c["version"],
                f"candidate version changed; current version is {c['version']}")
        record = c["record"]
        changes = {k: p[k] for k in ("title", "evidence") if k in p}
        require(action == "edit" or not changes, "title and evidence may only accompany edit")
        if action == "edit":
            require(any(record[k] != v for k, v in changes.items()), "edit must change title or evidence")
            record.update(changes, status="in_review")
            c["version"] += 1
        elif action == "accept":
            require(c["hold"] is None, "candidate is flagged for clearance; resolve the hold first")
            record["status"] = "selected"
        elif action == "reject":
            record["status"] = "rejected"
            c["coverage_after_seq"] = n
        elif action == "flag":
            require(c["hold"] is None, "candidate already has a clearance hold")
            c["hold"] = p["ref"]
            c["coverage_after_seq"] = n
            if record["status"] != "rejected":
                record["status"] = "in_review"
        else:
            require(c["hold"] is not None, "candidate has no clearance hold")
            c["hold"] = None

    def register_art(self, p, role, at):
        fields(p, ("id", "candidate_id", "version", "revision", "sha256", "file_ref"))
        require(role == "editor", "only editors may register artwork")
        c = lookup(self.candidates, p["candidate_id"], "candidate")
        require(type(p["version"]) is int and p["version"] == c["version"], "artwork must bind the current candidate version")
        require(isinstance(p["id"], str) and p["id"] not in self.art, "artwork id already exists or is invalid")
        last = max((a["record"]["revision"] for a in self.art.values()
                    if a["record"]["candidate_id"] == p["candidate_id"]), default=0)
        require(type(p["revision"]) is int and p["revision"] > last,
                f"artwork revision must be greater than {last}; prior revisions are immutable")
        ref = p["file_ref"]
        require(matches(ASSET, ref) and not {"", ".", ".."}.intersection(ref.split("/")), "invalid local artwork path")
        a = {k: v for k, v in p.items() if k != "version"}
        self.art[p["id"]] = {"record": {**a, "created_at": at}, "version": p["version"]}

    def decide(self, p, role, e):
        fields(p, ("id", "role", "sha256", "decision", "ref"))
        require(p["role"] == role, "reviewer is not assigned the requested decision role")
        require(isinstance(p["decision"], str) and p["decision"] in DECISIONS, "invalid artwork decision")
        require(matches(REF, p["ref"]), "artwork decision requires a private:// review pointer")
        a = lookup(self.art, p["id"], "artwork revision")
        require(p["sha256"] == a["record"]["sha256"], "decision digest does not match the registered revision")
        c = self.candidates[a["record"]["candidate_id"]]
        if p["decision"] == "approved":
            require(c["hold"] is None and c["record"]["status"] == "selected", "select the candidate and resolve clearance holds before approving")
            require(c["version"] == a["version"], "artwork covers a superseded candidate version")
        require(not any(d["artwork_revision_id"] == p["id"] and d["type"] == role
                        and timestamp(d["decided_at"]) == timestamp(e["at"])
                        for _, d in self.decisions), "decisions for the same revision and role require distinct timestamps")
        self.decisions.append((e["seq"], {
            "id": f"apr_review-{e['seq']:06d}", "artwork_revision_id": p["id"],
            "type": role, "decision": p["decision"], "approver": e["actor"],
            "decided_at": e["at"], "evidence_ref": p["ref"],
        }))

    def set_pack(self, p, role):
        fields(p, ("id", "title", "artwork"))
        require(role == "editor", "only editors may set draft pack contents")
        require(isinstance(p["id"], str), "pack id must be a string")
        require(isinstance(p["artwork"], list) and p["artwork"], "pack requires at least one artwork revision")
        items = []
        for position, aid in enumerate(p["artwork"], 1):
            a = lookup(self.art, aid, "artwork revision")["record"]
            items.append({"position": position, "candidate_id": a["candidate_id"], "artwork_revision_id": aid})
        creator = self.candidates[items[0]["candidate_id"]]["record"]["creator_id"]
        old = self.packs.get(p["id"])
        require(not old or old["creator_id"] == creator, "pack creator cannot change")
        self.packs[p["id"]] = {"id": p["id"], "creator_id": creator, "title": p["title"],
                               "items": items, "release": {"state": "draft"}}

    def covered(self, n, decision):
        a = self.art[decision["artwork_revision_id"]]
        c = self.candidates[a["record"]["candidate_id"]]
        return (n > c["coverage_after_seq"] and c["version"] == a["version"] and c["hold"] is None
                and c["record"]["status"] == "selected")

    def project(self, all_decisions=False):
        return {**self.seed,
                "candidates": [c["record"] for c in self.candidates.values()],
                "artwork_revisions": [a["record"] for a in self.art.values()],
                "approvals": [d for n, d in self.decisions if all_decisions or self.covered(n, d)],
                "packs": list(self.packs.values())}

    def status(self):
        latest = {}
        for n, d in self.decisions:
            if self.covered(n, d):
                latest.setdefault(d["artwork_revision_id"], {})[d["type"]] = d
        return {"head": self.events[-1]["hash"], "events": len(self.events), "roles": self.roles,
                "candidates": list(self.candidates.values()), "packs": list(self.packs.values()),
                "artwork": [{**a, "current_decisions": latest.get(aid, {})} for aid, a in self.art.items()]}
