"""Schema + relational + production-eligibility validation (stdlib only)."""
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .schema_lite import check, parse_ts

SUPPORTED_VERSION = (1, 0)
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schema" / "sticker-data.schema.json"
LIVE_STATES = ("ready_for_export", "exported")


@dataclass(frozen=True)
class Issue:
    code: str      # stable machine-readable code, see docs/data-contract.md
    record: str    # record id or JSON path the problem belongs to
    message: str

    def __str__(self):
        return f"{self.code} [{self.record}]: {self.message}"


def _load_schema():
    return json.loads(SCHEMA_PATH.read_text())


def validate(data, mode="draft", pack_ids=None, now=None):
    """Return a list of Issue (empty = valid).

    mode="draft": structure, ids, references, creator isolation, ordering, time ranges.
        Packs in state 'draft' may have incomplete clearance. A pack that claims
        ready_for_export/exported must still be fully eligible.
    mode="production": additionally every pack (or only `pack_ids`) must be eligible
        for export, whatever its state.
    """
    if mode not in ("draft", "production"):
        raise ValueError("mode must be 'draft' or 'production'")
    ver = data.get("schema_version") if isinstance(data, dict) else None
    try:
        major, minor = (int(x) for x in ver.split("."))
    except (AttributeError, ValueError):
        return [Issue("schema", "$.schema_version", f"missing or malformed version {ver!r}")]
    if major != SUPPORTED_VERSION[0]:
        return [Issue("version", "$.schema_version", f"major {major} unsupported (reader supports {SUPPORTED_VERSION[0]}.x)")]
    strict = minor <= SUPPORTED_VERSION[1]  # newer minor: tolerate unknown optional fields
    issues = [Issue("schema", p, m) for p, m in check(data, _load_schema(), _load_schema(), "$", strict)]
    if issues:
        return issues  # relational checks assume well-formed records
    now = now or datetime.now(timezone.utc)
    ctx = _Ctx(data, now)
    ctx.relational()
    ctx.packs(mode, set(pack_ids) if pack_ids else None)
    return ctx.issues


def validate_file(path, **kw):
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, json.JSONDecodeError) as e:
        return [Issue("schema", str(path), f"cannot read JSON: {e}")]
    return validate(data, **kw)


class _Ctx:
    def __init__(self, d, now):
        self.d, self.now, self.issues = d, now, []
        self.by = {}
        for key in ("creators", "sources", "candidates", "artwork_revisions", "approvals", "packs"):
            for rid, n in Counter(r["id"] for r in d[key]).items():
                if n > 1:
                    self.add("duplicate_id", rid, f"id appears {n} times in {key}")
            self.by[key] = {r["id"]: r for r in d[key]}

    def add(self, code, record, msg):
        self.issues.append(Issue(code, record, msg))

    def ref(self, coll, rid, record, field):
        if rid not in self.by[coll]:
            self.add("dangling_ref", record, f"{field} '{rid}' does not exist in {coll}")
            return None
        return self.by[coll][rid]

    # ---- always-on integrity -------------------------------------------------
    def relational(self):
        d = self.d
        for s in d["sources"]:
            self.ref("creators", s["creator_id"], s["id"], "creator_id")
            if "url" not in s and "private_ref" not in s:
                self.add("source_locator", s["id"], "needs a url or private_ref")
            p = s["permission"]
            if "granted_at" in p and "expires_at" in p and parse_ts(p["expires_at"]) <= parse_ts(p["granted_at"]):
                self.add("time_range", s["id"], "permission expires_at is not after granted_at")
        for c in d["candidates"]:
            self.ref("creators", c["creator_id"], c["id"], "creator_id")
            for i, ev in enumerate(c["evidence"]):
                rec = f"{c['id']}.evidence[{i}]"
                s = self.ref("sources", ev["source_id"], rec, "source_id")
                if not s:
                    continue
                if s["creator_id"] != c["creator_id"]:
                    self.add("cross_creator", rec, f"source {s['id']} belongs to {s['creator_id']}, candidate to {c['creator_id']}")
                a, b = ev.get("start_s"), ev.get("end_s")
                if (a is None) != (b is None):
                    self.add("time_range", rec, "start_s and end_s must be given together")
                elif a is not None:
                    if b <= a:
                        self.add("time_range", rec, f"end_s {b} must be greater than start_s {a}")
                    if "duration_s" in s and b > s["duration_s"]:
                        self.add("time_range", rec, f"end_s {b} exceeds source {s['id']} duration_s {s['duration_s']}")
        seen = {}
        for a in d["artwork_revisions"]:
            if self.ref("candidates", a["candidate_id"], a["id"], "candidate_id"):
                k = (a["candidate_id"], a["revision"])
                if k in seen:
                    self.add("duplicate_revision", a["id"], f"revision {a['revision']} of {a['candidate_id']} already used by {seen[k]}")
                seen[k] = a["id"]
        for ap in d["approvals"]:
            a = self.ref("artwork_revisions", ap["artwork_revision_id"], ap["id"], "artwork_revision_id")
            if a and parse_ts(ap["decided_at"]) < parse_ts(a["created_at"]):
                self.add("time_range", ap["id"], f"decided_at precedes creation of {a['id']}")
        for p in d["packs"]:
            self.pack_integrity(p)

    def pack_integrity(self, p):
        pid = p["id"]
        self.ref("creators", p["creator_id"], pid, "creator_id")
        pos = Counter(i["position"] for i in p["items"])
        for n, c in pos.items():
            if c > 1:
                self.add("duplicate_position", pid, f"position {n} used {c} times")
        if not any(c > 1 for c in pos.values()) and sorted(pos) != list(range(1, len(pos) + 1)):
            self.add("position_gap", pid, f"positions must be 1..{len(pos)} without gaps, got {sorted(pos)}")
        for n, c in Counter(i["candidate_id"] for i in p["items"]).items():
            if c > 1:
                self.add("duplicate_item", pid, f"candidate {n} appears {c} times")
        for it in p["items"]:
            rec = f"{pid}.items[position={it['position']}]"
            c = self.ref("candidates", it["candidate_id"], rec, "candidate_id")
            a = self.ref("artwork_revisions", it["artwork_revision_id"], rec, "artwork_revision_id")
            if c and c["creator_id"] != p["creator_id"]:
                self.add("cross_creator", rec, f"candidate {c['id']} belongs to {c['creator_id']}, pack to {p['creator_id']}")
            if a and a["candidate_id"] != it["candidate_id"]:
                self.add("revision_mismatch", rec, f"artwork {a['id']} belongs to {a['candidate_id']}, not {it['candidate_id']}")
        r, state = p["release"], p["release"]["state"]
        if state == "exported" and not ("export_id" in r and "exported_at" in r):
            self.add("export_fields", pid, "exported packs need export_id and exported_at")
        if state != "exported" and ("export_id" in r or "exported_at" in r):
            self.add("export_fields", pid, f"export_id/exported_at only allowed when state is exported (state={state})")

    # ---- export eligibility --------------------------------------------------
    def packs(self, mode, only):
        for p in self.d["packs"]:
            live = p["release"]["state"] in LIVE_STATES
            if only is not None and p["id"] not in only:
                continue
            if live or mode == "production":
                for msg in self.eligibility(p):
                    self.add("not_exportable", p["id"], msg)
        if only:
            for m in only - set(self.by["packs"]):
                self.add("dangling_ref", m, "requested pack id does not exist")

    def latest_decisions(self, rev_id, typ):
        aps = [a for a in self.d["approvals"] if a["artwork_revision_id"] == rev_id and a["type"] == typ]
        if not aps:
            return []
        top = max(parse_ts(a["decided_at"]) for a in aps)
        return [a for a in aps if parse_ts(a["decided_at"]) == top]

    def eligibility(self, p):
        """Reasons the pack cannot be exported; empty list = eligible."""
        out = []
        cr = self.by["creators"].get(p["creator_id"])
        if cr is None or cr["opt_in"]["status"] != "opted_in":
            out.append(f"creator {p['creator_id']} is not opted in")
        elif "recorded_at" not in cr["opt_in"] or "evidence_ref" not in cr["opt_in"]:
            out.append(f"creator {p['creator_id']} opt-in lacks recorded_at/evidence_ref")
        if not p["items"]:
            out.append("pack has no items")
        ref_time = parse_ts(p["release"].get("exported_at", "")) or self.now
        for it in sorted(p["items"], key=lambda i: i["position"]):
            c = self.by["candidates"].get(it["candidate_id"])
            a = self.by["artwork_revisions"].get(it["artwork_revision_id"])
            tag = f"item {it['position']} ({it['candidate_id']})"
            if c is None or a is None:
                out.append(f"{tag}: unresolved candidate or artwork reference")
                continue
            if c["creator_id"] != p["creator_id"] or a["candidate_id"] != c["id"]:
                out.append(f"{tag}: creator or artwork linkage is inconsistent")
            for ev in c["evidence"]:
                s = self.by["sources"].get(ev["source_id"])
                if s is None:
                    continue
                perm = s["permission"]
                st = f"source {s['id']}"
                if s["creator_id"] != p["creator_id"]:
                    out.append(f"{tag}: {st} belongs to another creator")
                if perm["status"] != "granted":
                    out.append(f"{tag}: {st} permission is {perm['status']}, not granted")
                    continue
                if "sticker_pack" not in perm.get("scope", []):
                    out.append(f"{tag}: {st} permission scope lacks sticker_pack")
                if "granted_at" not in perm or "evidence_ref" not in perm:
                    out.append(f"{tag}: {st} permission lacks granted_at/evidence_ref")
                if "expires_at" in perm and parse_ts(perm["expires_at"]) <= ref_time:
                    out.append(f"{tag}: {st} permission expired {perm['expires_at']}")
            who = {}
            for typ in ("editor", "distribution"):
                latest = self.latest_decisions(a["id"], typ)
                if not latest or any(x["decision"] != "approved" for x in latest):
                    got = "none recorded" if not latest else "/".join(sorted({x["decision"] for x in latest}))
                    out.append(f"{tag}: no current {typ} approval for artwork {a['id']} (latest: {got})")
                else:
                    who[typ] = {x["approver"] for x in latest}
            if len(who) == 2 and who["editor"] & who["distribution"]:
                out.append(f"{tag}: editor and distribution approvals for {a['id']} share an approver")
        return out
