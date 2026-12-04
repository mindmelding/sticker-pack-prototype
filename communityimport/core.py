"""Approved community-source import (BUO-95). Stdlib only, offline, deterministic.

A URL is only a reference: nothing here opens a socket. All input is untrusted data.
Fail closed: an item is emitted only if every check passes; otherwise it is held
(quarantined, may be fixed), refused (denied/out of scope) or an error (malformed).
Reports carry item index, stable id and reason codes, never input values.
"""
import hashlib
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit, parse_qsl, urlencode

SCHEMA = "community-import/1"
SCOPES = ("sticker_pack", "preview_only")
STATUSES = ("pending", "granted", "denied", "revoked")
ORIGINS = ("external_public", "approved_export")
APPROVER_ROLES = ("creator", "moderator", "rights_reviewer")
PRIVATE_RE = re.compile(r"^private://[a-z0-9][a-z0-9/_.-]{2,120}$")
CREATOR_RE = re.compile(r"^cr_[a-z0-9][a-z0-9-]{2,39}$")
PROVIDER_RE = re.compile(r"^[a-z][a-z0-9-]{1,11}$")
ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
TS_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)$")
# content-bearing fields: accepted so exports can be ingested, never copied out
DROPPED = ("text", "body", "title", "author", "quote", "html")
ITEM_FIELDS = {"origin", "provider", "url", "private_ref", "creator_id", "captured_at",
               "approval", "platform_terms_ref", "lineage"} | set(DROPPED)
AUTH_FIELDS = {"creator_id", "status", "scope", "granted_at", "expires_at", "evidence_ref",
               "allowed_providers", "platform_terms_refs", "applies_to_listed_items"}
APPROVAL_FIELDS = {"status", "scope", "granted_at", "expires_at", "evidence_ref", "approver_role"}
LINEAGE_FIELDS = {"topic_id", "post_id", "independent_lineage_id"}
SHORTENERS = {"bit.ly", "t.co", "tinyurl.com", "goo.gl", "ow.ly", "is.gd", "buff.ly", "lnkd.in", "youtu.be"}
SECRET_PARAMS = re.compile(r"(token|key|sig|auth|pass|secret|session|sid|code|cred)", re.I)
TRACKING = re.compile(r"^(utm_.*|fbclid|gclid|igshid|ref|ref_src|si|feature|context)$", re.I)
PROVIDER_HOSTS = {"reddit": ("reddit.com",), "youtube": ("youtube.com",)}


class ImportFailure(Exception):
    def __init__(self, errors):
        super().__init__("; ".join("%s: %s" % (e["code"], e.get("field", "")) for e in errors))
        self.errors = errors


def _err(code, index=None, field=None):
    e = {"code": code}
    if index is not None:
        e["item"] = index
    if field is not None:
        e["field"] = field
    return e


def _ts(v):
    if not isinstance(v, str) or not TS_RE.match(v):
        return None
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else None


def _host_in(host, domains):
    return any(host == d or host.endswith("." + d) for d in domains)


def canonical_url(url, provider=None):
    """Return (permalink, derived_topic, derived_post) or raise ValueError(code)."""
    if not isinstance(url, str) or not url or len(url) > 2048 or re.search(r"[\s\x00-\x1f\\]", url):
        raise ValueError("url_invalid")
    if not url.startswith("https://"):
        raise ValueError("url_not_https")
    try:
        s = urlsplit(url)
        host, port = s.hostname, s.port
    except ValueError:
        raise ValueError("url_invalid")
    if not host or s.username is not None or s.password is not None:
        raise ValueError("url_userinfo_or_host")
    host = host.lower().rstrip(".")
    if port not in (None, 443):
        raise ValueError("url_port")
    if "." not in host or host == "localhost" or re.fullmatch(r"[0-9.]+|[0-9a-f:]+", host) or host.endswith((".local", ".internal")):
        raise ValueError("url_host_private_or_ip")
    if host in SHORTENERS:
        raise ValueError("url_shortener_ambiguous")
    if host.startswith("www."):
        host = host[4:]
    if provider in PROVIDER_HOSTS and not _host_in(host, PROVIDER_HOSTS[provider]):
        raise ValueError("url_provider_mismatch")
    q = []
    for k, v in parse_qsl(s.query, keep_blank_values=True):
        if TRACKING.match(k):
            continue
        if SECRET_PARAMS.search(k):
            raise ValueError("url_secret_param")
        q.append((k, v))
    path = re.sub(r"/{2,}", "/", s.path or "/")
    if len(path) > 1:
        path = path.rstrip("/")
    topic = post = None
    segs = [x for x in path.split("/") if x]
    if provider == "reddit":
        if "comments" in segs:
            i = segs.index("comments")
            topic = segs[i + 1] if len(segs) > i + 1 else None
            post = segs[i + 3] if len(segs) > i + 3 else None
            if not topic:
                raise ValueError("url_no_thread")
            # source url is the thread permalink; the comment id lives in lineage post_ids
            path = "/" + "/".join(segs[:i + 2])
            q = []
            host = "reddit.com"
    elif provider == "youtube":
        d = dict(q)
        topic, post = d.get("v"), d.get("lc")
        if not topic:
            raise ValueError("url_no_thread")
        path, q = "/watch", [("v", topic)]
        host = "youtube.com"
    elif provider == "discourse":
        if "t" in segs:
            nums = [x for x in segs[segs.index("t") + 1:] if x.isdigit()]
            if nums:
                topic = nums[0]
                post = nums[1] if len(nums) > 1 else None
                path = "/t/" + topic
    return "https://" + host + path + ("?" + urlencode(sorted(q)) if q else ""), topic, post


def _slug(provider):
    return re.sub(r"[^a-z0-9]", "", provider)[:10]


def _stable_id(creator, provider, key):
    h = hashlib.sha256("\x1f".join((creator, provider, key)).encode()).hexdigest()[:12]
    return "src_%s-%s" % (_slug(provider), h)


def _check_auth(auth, as_of):
    errs = []
    if not isinstance(auth, dict):
        raise ImportFailure([_err("authorization_missing")])
    for k in auth:
        if k not in AUTH_FIELDS:
            errs.append(_err("authorization_unknown_field"))
    if not isinstance(auth.get("creator_id"), str) or not CREATOR_RE.match(auth.get("creator_id", "")):
        errs.append(_err("authorization_creator_invalid"))
    if auth.get("status") != "granted":
        errs.append(_err("authorization_not_granted"))
    sc = auth.get("scope")
    if not isinstance(sc, list) or not sc or any(x not in SCOPES for x in sc):
        errs.append(_err("authorization_scope_invalid"))
    if not _ts(auth.get("granted_at")):
        errs.append(_err("authorization_granted_at_invalid"))
    elif _ts(auth["granted_at"]) > as_of:
        errs.append(_err("authorization_not_yet_valid"))
    if "expires_at" in auth:
        e = _ts(auth["expires_at"])
        if not e:
            errs.append(_err("authorization_expires_invalid"))
        elif e <= as_of:
            errs.append(_err("authorization_expired"))
    if not isinstance(auth.get("evidence_ref"), str) or not PRIVATE_RE.match(auth.get("evidence_ref", "")):
        errs.append(_err("authorization_evidence_ref_invalid"))
    ap = auth.get("allowed_providers")
    if not isinstance(ap, list) or not ap or any(not isinstance(x, str) or not PROVIDER_RE.match(x) for x in ap):
        errs.append(_err("authorization_providers_invalid"))
    tr = auth.get("platform_terms_refs", {})
    if not isinstance(tr, dict) or any(not isinstance(v, str) or not PRIVATE_RE.match(v) for v in tr.values()):
        errs.append(_err("authorization_terms_refs_invalid"))
    if not isinstance(auth.get("applies_to_listed_items", False), bool):
        errs.append(_err("authorization_flag_invalid"))
    if errs:
        raise ImportFailure(errs)


def _approval_of(item, auth):
    if "approval" in item:
        return item["approval"]
    if auth.get("applies_to_listed_items") is True:
        return {k: auth[k] for k in ("status", "scope", "granted_at", "expires_at", "evidence_ref") if k in auth} | {"approver_role": "creator"}
    return None


def _norm_item(i, item, auth):
    """Return (normalised dict, errors). Never reads content fields beyond presence."""
    errs = []
    if not isinstance(item, dict):
        return None, [_err("item_not_object", i)]
    for k in item:
        if k not in ITEM_FIELDS and not (isinstance(k, str) and k.startswith("x_")):
            errs.append(_err("unknown_field", i))
    origin = item.get("origin", "external_public")
    if origin not in ORIGINS:
        errs.append(_err("origin_invalid", i, "origin"))
    provider = item.get("provider")
    if not isinstance(provider, str) or not PROVIDER_RE.match(provider):
        errs.append(_err("provider_invalid", i, "provider"))
    cid = item.get("creator_id", auth["creator_id"])
    if not isinstance(cid, str) or not CREATOR_RE.match(cid):
        errs.append(_err("creator_invalid", i, "creator_id"))
    pref = item.get("private_ref")
    if pref is not None and (not isinstance(pref, str) or not PRIVATE_RE.match(pref)):
        errs.append(_err("private_ref_invalid", i, "private_ref"))
    if origin == "approved_export" and pref is None:
        errs.append(_err("private_ref_required", i, "private_ref"))
    if origin == "external_public" and (pref is not None or "url" not in item):
        errs.append(_err("external_needs_url_only", i, "url"))
    topic = post = None
    permalink = None
    if "url" in item:
        try:
            permalink, topic, post = canonical_url(item["url"], provider if isinstance(provider, str) else None)
        except ValueError as e:
            errs.append(_err(str(e), i, "url"))
    lin = item.get("lineage", {})
    if not isinstance(lin, dict) or any(k not in LINEAGE_FIELDS for k in lin):
        errs.append(_err("lineage_invalid", i, "lineage"))
        lin = {}
    for k in LINEAGE_FIELDS:
        if k in lin and (not isinstance(lin[k], str) or not ID_RE.match(lin[k])):
            errs.append(_err("lineage_id_invalid", i, "lineage." + k))
    if lin.get("topic_id") and topic and lin["topic_id"] != topic:
        errs.append(_err("lineage_url_conflict", i, "lineage.topic_id"))
    topic = lin.get("topic_id", topic)
    post = lin.get("post_id", post)
    if "captured_at" in item and not _ts(item["captured_at"]):
        errs.append(_err("captured_at_invalid", i, "captured_at"))
    tref = item.get("platform_terms_ref")
    if tref is not None and (not isinstance(tref, str) or not PRIVATE_RE.match(tref)):
        errs.append(_err("platform_terms_ref_invalid", i, "platform_terms_ref"))
    ap = _approval_of(item, auth)
    if ap is not None:
        if not isinstance(ap, dict) or any(k not in APPROVAL_FIELDS for k in ap):
            errs.append(_err("approval_invalid", i, "approval"))
        else:
            if ap.get("status") not in STATUSES:
                errs.append(_err("approval_status_invalid", i, "approval.status"))
            sc = ap.get("scope", [])
            if not isinstance(sc, list) or any(x not in SCOPES for x in sc):
                errs.append(_err("approval_scope_invalid", i, "approval.scope"))
            for k in ("granted_at", "expires_at"):
                if k in ap and not _ts(ap[k]):
                    errs.append(_err("approval_time_invalid", i, "approval." + k))
            if "evidence_ref" in ap and (not isinstance(ap["evidence_ref"], str) or not PRIVATE_RE.match(ap["evidence_ref"])):
                errs.append(_err("approval_evidence_ref_invalid", i, "approval.evidence_ref"))
            if "approver_role" in ap and ap["approver_role"] not in APPROVER_ROLES:
                errs.append(_err("approver_role_invalid", i, "approval.approver_role"))
    if errs:
        return None, errs
    key = permalink if permalink and not topic else None
    if topic:
        key = "thread:" + topic
    elif pref:
        key = "ref:" + pref
    return {"i": i, "origin": origin, "provider": provider, "creator_id": cid, "permalink": permalink,
            "private_ref": pref, "topic": topic, "post": post, "lineage": lin.get("independent_lineage_id"),
            "captured_at": item.get("captured_at"), "terms_ref": tref, "approval": ap,
            "content_dropped": any(k in item for k in DROPPED), "key": key}, []


def _judge(n, auth, as_of):
    """Return (verdict, reasons): emit | held | refused."""
    hold, refuse = [], []
    if n["creator_id"] != auth["creator_id"]:
        refuse.append("creator_outside_authorization")
    if n["provider"] not in auth["allowed_providers"]:
        refuse.append("provider_not_authorized")
    ap = n["approval"]
    if ap is None:
        hold.append("approval_missing")
    else:
        st = ap.get("status")
        if st in ("denied", "revoked"):
            refuse.append("permission_" + st)
        elif st == "pending":
            hold.append("permission_pending")
        else:
            scope = [s for s in ap.get("scope", []) if s in auth["scope"]]
            if not scope:
                refuse.append("scope_outside_authorization")
            if not ap.get("evidence_ref"):
                hold.append("approval_evidence_missing")
            if not ap.get("granted_at"):
                hold.append("approval_granted_at_missing")
            elif _ts(ap["granted_at"]) > as_of:
                hold.append("approval_not_yet_valid")
            if "expires_at" in ap and _ts(ap["expires_at"]) <= as_of:
                refuse.append("approval_expired")
            if "approver_role" not in ap:
                hold.append("approver_role_missing")
    # Moderator/creator approval never overrides platform terms: needs a separate reviewer ref.
    if not (n["terms_ref"] or auth.get("platform_terms_refs", {}).get(n["provider"])):
        hold.append("platform_terms_unreviewed")
    if refuse:
        return "refused", sorted(set(refuse))
    if hold:
        return "held", sorted(set(hold))
    return "emit", []


def import_community(auth, items, as_of=None):
    now = _ts(as_of) if as_of else datetime.now(timezone.utc)
    if now is None:
        raise ImportFailure([_err("as_of_invalid")])
    _check_auth(auth, now)
    if not isinstance(items, list):
        raise ImportFailure([_err("items_not_list")])
    errors, groups = [], {}
    for i, item in enumerate(items):
        n, e = _norm_item(i, item, auth)
        errors += e
        if n:
            gk = (n["creator_id"], n["provider"], n["key"] or ("idx:%d" % i))
            groups.setdefault(gk, []).append(n)
    report = {"as_of": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "items_in": len(items), "errors": errors,
              "held": [], "refused": [], "omitted": {"content_fields": 0, "private_pointers_for_public_sources": 0},
              "duplicates_merged": 0}
    out = {"schema": SCHEMA, "contract": "sticker-data/1.0", "sources": [], "report": report}
    if errors:  # fail closed: nothing is emitted from a run with malformed items
        return out
    for gk in sorted(groups):
        g = groups[gk]
        creator, provider, key = gk
        sid = _stable_id(creator, provider, key)
        verdicts = [_judge(n, auth, now) for n in g]
        report["omitted"]["content_fields"] += sum(n["content_dropped"] for n in g)
        report["duplicates_merged"] += len(g) - 1
        idxs = [n["i"] for n in g]
        worst = "refused" if any(v == "refused" for v, _ in verdicts) else "held" if any(v == "held" for v, _ in verdicts) else "emit"
        reasons = sorted({r for _, rs in verdicts for r in rs})
        if len({v for v, _ in verdicts}) > 1:
            reasons = sorted(set(reasons) | {"duplicate_permission_conflict"})
        if worst != "emit":
            report[worst].append({"id": sid, "items": idxs, "reasons": reasons})
            continue
        base = g[0]
        scopes = None
        for n in g:  # duplicates must all permit a scope: use the intersection
            s = set(n["approval"].get("scope", [])) & set(auth["scope"])
            scopes = s if scopes is None else scopes & s
        if not scopes:
            report["refused"].append({"id": sid, "items": idxs, "reasons": ["scope_outside_authorization"]})
            continue
        ap = min((n["approval"] for n in g), key=lambda a: a["evidence_ref"])
        perm = {"status": "granted", "scope": sorted(scopes), "granted_at": max((n["approval"]["granted_at"] for n in g), key=_ts),
                "evidence_ref": ap["evidence_ref"]}
        exps = [n["approval"]["expires_at"] for n in g if "expires_at" in n["approval"]]
        if exps:
            perm["expires_at"] = min(exps, key=_ts)
        if "expires_at" in auth:
            perm["expires_at"] = min(perm.get("expires_at", auth["expires_at"]), auth["expires_at"], key=_ts)
        src = {"id": sid, "creator_id": creator, "kind": "post", "permission": perm}
        links = sorted({n["permalink"] for n in g if n["permalink"]})
        privs = sorted({n["private_ref"] for n in g if n["private_ref"]})
        if links:
            src["url"] = links[0]
        if privs:
            src["private_ref"] = privs[0]
        caps = sorted(n["captured_at"] for n in g if n["captured_at"])
        if caps:
            src["captured_at"] = caps[0]
        lins = sorted({n["lineage"] for n in g if n["lineage"]})
        comm = {"source_type": "community_" + base["origin"], "provider": provider,
                "text_included": False, "reference_count": len(g),
                "permalinks": links, "private_refs": privs,
                "post_ids": sorted({n["post"] for n in g if n["post"]}),
                "review_reasons": ["moderator_or_creator_approval_does_not_override_platform_terms"]
                if any((n["approval"] or {}).get("approver_role") == "moderator" for n in g) else [],
                "approver_roles": sorted({n["approval"].get("approver_role") for n in g})}
        if base["topic"]:
            comm["topic_id"] = base["topic"]
        if lins:
            comm["independent_lineage_ids"] = lins
        if len(lins) > 1:
            comm["review_reasons"].append("conflicting_lineage_ids")
        src["x_community"] = comm
        out["sources"].append(src)
    out["sources"].sort(key=lambda s: s["id"])
    for k in ("held", "refused"):
        report[k].sort(key=lambda r: r["id"])
    return out


def load_input(path, auth_path=None):
    """Read a local fixture. Returns (authorization, items). Raises ImportFailure."""
    def readjson(p, code):
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            raise ImportFailure([_err(code)])
    auth = readjson(auth_path, "authorization_unreadable") if auth_path else None
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
    except (OSError, UnicodeDecodeError):
        raise ImportFailure([_err("input_unreadable")])
    if path.endswith(".txt"):
        items = []
        for line in raw.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                items.append({"url": line, "provider": _infer_provider(line)})
        return auth, items
    if path.endswith(".jsonl"):
        items = []
        for n, line in enumerate(raw.splitlines()):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                raise ImportFailure([_err("jsonl_line_invalid", n + 1)])
            if isinstance(obj, dict) and "authorization" in obj and len(obj) == 1:
                if auth is not None or items:
                    raise ImportFailure([_err("authorization_misplaced", n + 1)])
                auth = obj["authorization"]
            else:
                items.append(obj)
        return auth, items
    try:
        doc = json.loads(raw)
    except ValueError:
        raise ImportFailure([_err("input_not_json")])
    if not isinstance(doc, dict) or set(doc) - {"authorization", "items"}:
        raise ImportFailure([_err("input_shape_invalid")])
    if "authorization" in doc:
        if auth is not None:
            raise ImportFailure([_err("authorization_duplicated")])
        auth = doc["authorization"]
    return auth, doc.get("items", [])


def _infer_provider(url):
    host = (urlsplit(url).hostname or "") if isinstance(url, str) else ""
    for p, doms in PROVIDER_HOSTS.items():
        if _host_in(host.lower(), doms):
            return p
    return "other"
