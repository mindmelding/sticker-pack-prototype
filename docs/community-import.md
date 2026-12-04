# Approved community-source import (BUO-95)

Offline, stdlib-only. `python3 -m communityimport INPUT [--authorization FILE] [--as-of TS] [-o OUT]`.
Tests: `python3 -m unittest discover -s tests`. Synthetic fixtures: `examples/community/`.

## Authorization boundary (read first)
Nothing is imported without a **run-level authorization** (`creator_id`, `status: granted`, `scope`, `granted_at`,
`evidence_ref` as `private://…`, `allowed_providers`, optional `expires_at`). An invalid, missing, expired or non-granted
authorization stops the run (exit 2, no output). `.txt` permalink lists have no metadata, so `--authorization` is mandatory.
Per item, the approval must also be present; it is **not inherited** unless the authorization sets `applies_to_listed_items: true`.

Item outcomes, in order of severity:
| Outcome | When | Effect |
|---|---|---|
| error (exit 1) | malformed item, bad/ambiguous URL, unknown field, bad enum/timestamp/pointer | **nothing** emitted for the run |
| refused | denied/revoked, expired, provider or creator or scope outside the authorization | reported by id + reason code |
| held (quarantine) | pending, no approval, missing evidence ref/grant time/role, future grant, **platform terms unreviewed** | reported by id + reason code; not in `sources` |
| emitted | every check passes | a `sources` record |

Reports contain item index, stable id, field names from a fixed list and reason codes. They never contain URLs, private
pointers, text, handles or any other input value. Fields named `text/body/title/author/quote/html` are accepted so
exports can be fed in unchanged, counted (`omitted.content_fields`) and dropped. There is no flag to emit text.

## Provider boundaries
- A URL is a reference. No request is made, no listing/crawling, no credentials.
- Permission from a creator, forum moderator or rights reviewer does **not** override a platform's terms. Each emitted item
  needs a `private://` platform-terms review ref, either per item (`platform_terms_ref`) or per provider in
  `authorization.platform_terms_refs`; otherwise it is held as `platform_terms_unreviewed`. Moderator approvals also add the
  review reason `moderator_or_creator_approval_does_not_override_platform_terms` for the rights reviewer.
- `allowed_providers` is an explicit allowlist; unlisted providers are refused. Provider-aware URL parsing for `reddit`,
  `youtube`, `discourse`; any other provider is host-generic and needs `lineage.topic_id` to dedupe across posts.
- `external_public` items need a `url` and no private pointer (metadata only). `approved_export` items need a
  `private_ref` to the export held in the private store; an optional `url` is just a permalink reference.

## Normalisation and provenance
- URL: https only, lowercase host, no `www.`, no port/userinfo/IP/localhost/shorteners, tracking params removed, params that
  look like secrets (token, key, sig, auth, session…) rejected, fragments dropped. Source `url` is the **thread** permalink;
  comment/post ids go in `x_community.post_ids`.
- Id: `src_<provider>-<12 hex of sha256(creator, provider, thread key)>`. Thread key = topic id (from lineage or URL),
  else the private ref, else the canonical URL. Stable across order and re-runs; output is sorted and deterministic.
- Dedup merges only same creator + provider + thread. Different threads, providers or creators are never merged, even
  when they share an `independent_lineage_id` (kept as separate sources that carry the same lineage id so a reviewer can
  count independent evidence). Merged duplicates take the intersection of scopes, the latest grant, the earliest expiry,
  and any denial/hold wins (`duplicate_permission_conflict`).

## Mapping to BUO-90 `sources` (for BUO-96)
| Contract field | Value |
|---|---|
| `id`, `creator_id` | stable id above; authorization creator |
| `kind` | `post` |
| `url` / `private_ref` | thread permalink / export pointer (first sorted) |
| `captured_at` | earliest item value if given |
| `permission` | `granted`, scope ∩ authorization scope, `granted_at`, `expires_at` (earliest incl. authorization), `evidence_ref` |
| `x_community` | `source_type` (`community_external_public` / `community_approved_export`), `provider`, `topic_id`, `post_ids`, `independent_lineage_ids`, `permalinks`, `private_refs`, `reference_count`, `approver_roles`, `review_reasons`, `text_included: false` |

Only `x_` extras are added, so the output passes the BUO-90 schema. Held/refused items are not emitted as `pending`
sources, so BUO-96 never sees unapproved references; to track them, use the report ids (identical ids appear once approved).
Output wrapper: `{schema, contract, sources, report}`; merge `sources` into a data file. The importer does not create
candidates. Permission is not artwork approval (see the contract).

## Retention and safe storage
- Never commit real inputs, exports or output derived from them. Repo fixtures are synthetic only.
- Keep exports, consent records, terms reviews and original inputs in the private store; the repo holds `private://` pointers.
- Treat outputs as sensitive until reviewed: stable ids over real private refs and thread ids can still identify a community.
- Retain inputs only while the permission is active; on `revoked`/`withdrawn`/expiry delete the private export and re-run
  so the source is refused. Re-running with a later `--as-of` shows expiry.
- Run `--as-of` explicitly for reproducible output; default is the current UTC time.

## Limits
Does not verify that pointers resolve, that approvals are genuine, that a URL is live or that a thread is what the
declaration says. Does not detect cross-posts or reposts across providers without a shared lineage id. Text is never
inspected, so unpublished text cannot be scanned for leaks.
