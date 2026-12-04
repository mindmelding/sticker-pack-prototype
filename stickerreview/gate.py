"""Selected-pack handoff: current rights, review coverage, and production validation."""
from .core import asset_digest, by_id, contract, lookup, require, ReviewError, sha, timestamp
from stickerdata.schema_lite import parse_ts
from stickerdata.validate import validate


def records(approved, current, ids, rights_key):
    def identity(row):
        return {k: v for k, v in row.items() if k != rights_key}

    current = by_id(current)
    result = []
    for row in approved:
        if row["id"] not in ids:
            continue
        fresh = lookup(current, row["id"], "current rights record")
        require(identity(row) == identity(fresh), f"current rights record changed non-rights fields: {row['id']}")
        result.append(fresh)
    return result


def check_pack(review, pack_id, rights, assets, now):
    pack = lookup(review.packs, pack_id, "pack")
    require(isinstance(rights, dict) and "creators" in rights and "sources" in rights,
            "rights input must contain stickerdata creators and sources arrays")
    current = {k: rights[k] for k in ("creators", "sources")}
    contract({"schema_version": review.seed["schema_version"], **current,
              "candidates": [], "artwork_revisions": [], "approvals": [], "packs": []})
    data = review.project()
    aids = {i["artwork_revision_id"] for i in pack["items"]}
    cids = {i["candidate_id"] for i in pack["items"]}
    candidates = [c for c in data["candidates"] if c["id"] in cids]
    sids = {e["source_id"] for c in candidates for e in c["evidence"]}
    handoff = {
        "schema_version": data["schema_version"],
        "creators": records(data["creators"], current["creators"], {pack["creator_id"]}, "opt_in"),
        "sources": records(data["sources"], current["sources"], sids, "permission"),
        "candidates": candidates,
        "artwork_revisions": [a for a in data["artwork_revisions"] if a["id"] in aids],
        "approvals": [d for d in data["approvals"] if d["artwork_revision_id"] in aids],
        "packs": [pack],
    }
    local = []
    if timestamp(review.events[-1]["at"]) > now:
        local.append("[future_history] log head is after the check time")
    for c in handoff["creators"]:
        opt = c["opt_in"]
        if opt["status"] == "opted_in" and "recorded_at" in opt and parse_ts(opt["recorded_at"]) > now:
            local.append(f"[future_opt_in] {c['id']}: creator opt-in is dated after the check time")
    for s in handoff["sources"]:
        p = s["permission"]
        if p["status"] == "granted" and "granted_at" in p and parse_ts(p["granted_at"]) > now:
            local.append(f"[future_grant] {s['id']}: source permission is dated after the check time")
    for item in pack["items"]:
        c = review.candidates[item["candidate_id"]]
        aid = item["artwork_revision_id"]
        a = review.art[aid]
        if c["hold"]:
            local.append(f"[clearance_hold] {item['candidate_id']}: resolve the clearance hold")
        if c["record"]["status"] != "selected":
            local.append(f"[candidate_not_selected] {item['candidate_id']}: {c['record']['status']}")
        if c["version"] != a["version"]:
            local.append(f"[stale_artwork] {aid}: covers candidate v{a['version']}, current v{c['version']}")
        try:
            if asset_digest(assets, a["record"]["file_ref"]) != a["record"]["sha256"]:
                local.append(f"[asset_changed] {aid}: bytes differ from the registered digest")
        except (ReviewError, OSError, RuntimeError) as exc:
            local.append(f"[asset_unavailable] {aid}: {exc}")
    production = [str(i) for i in validate(handoff, mode="production", pack_ids=[pack_id], now=now)]
    report = {"pack": pack_id, "eligible": not (local or production), "as_of": now.isoformat(),
              "head": review.events[-1]["hash"], "review": local, "stickerdata": production}
    if report["eligible"]:
        handoff["packs"] = [{**pack, "release": {"state": "ready_for_export"}}]
        handoff["x_review"] = {"format": review.events[-1]["format"], "head": report["head"],
                               "rights_sha256": sha({k: handoff[k] for k in current})}
    return report, handoff
