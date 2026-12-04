# Sticker data contract v1.0

One JSON file (or several merged by a caller) holding six collections. Plain JSON, no database, stdlib-only validation.
Machine-readable parts: [`schema/sticker-data.schema.json`](../schema/sticker-data.schema.json) (JSON Schema 2020-12, structure) and
`stickerdata/validate.py` (relational + export rules). Fixture: [`examples/two-creators.json`](../examples/two-creators.json) (synthetic).

```
creator 1─* source 1─* candidate.evidence[*]   (candidate *─1 creator; each evidence source must share the candidate's creator)
candidate 1─* artwork_revision 1─* approval    (approval = one decision by type: editor | distribution)
pack 1─* item(position, candidate, artwork_revision)    pack *─1 creator
```

## Records
| Record | Id | Key fields |
|---|---|---|
| creator | `cr_<slug>` | `display_name`, `opt_in{status: pending/opted_in/withdrawn, recorded_at, evidence_ref}` |
| source | `src_<slug>` | `creator_id`, `kind`, `url` (https) and/or `private_ref`, `captured_at`, `duration_s`, `permission{status: pending/granted/denied/revoked, scope[sticker_pack/preview_only], granted_at, expires_at, evidence_ref}` |
| candidate | `cand_<slug>` | `creator_id`, `title`, `status`, `evidence[{source_id, start_s, end_s}]` (span optional; both or neither) |
| artwork_revision | `art_<slug>` | `candidate_id`, `revision` (int, unique per candidate), `sha256` of the file, `file_ref`, `created_at` |
| approval | `apr_<slug>` | `artwork_revision_id`, `type` editor/distribution, `decision` approved/rejected/changes_requested/revoked, `approver` (pseudonymous handle), `decided_at`, `evidence_ref` |
| pack | `pack_<slug>` | `creator_id`, `title`, `items[{position, candidate_id, artwork_revision_id}]`, `release{state: draft/ready_for_export/exported, export_id, exported_at}` |

Ids: lowercase prefix + `[a-z0-9-]`, 3-40 chars after the prefix, immutable, unique per collection. Timestamps: RFC 3339 with `Z` or offset.
Seconds (`*_s`) are offsets into the source media.

**Permission is not approval.** `source.permission` records whether the creator allows use of the material. `approval` records whether an editor, and separately distribution, accepts one exact artwork revision. Neither implies the other.

**Privacy.** `evidence_ref` / `private_ref` are opaque `private://…` pointers to a private store. Do not put transcripts, quotes, emails, legal names or private URLs in this repo. `approver` is a role-style handle (`ed-ana`). Names of fields are asserted free of free-text evidence by a test.

## What validation guarantees
Codes in `[brackets]` appear in each message as `code [record]: message`.

Always (draft mode), on every file:
- `[schema]` shape, enums, id patterns, timestamp format, unknown fields (only `x_*` keys are allowed extra).
- `[duplicate_id]`, `[dangling_ref]` every foreign id resolves.
- `[cross_creator]` candidate ↔ source and pack ↔ candidate creators match.
- `[revision_mismatch]` a pack item's artwork revision belongs to its candidate. `[duplicate_revision]`.
- `[duplicate_position]`, `[position_gap]` (positions are exactly 1..n), `[duplicate_item]`.
- `[time_range]` `end_s > start_s`, within `duration_s`; approval not before the artwork exists; permission expiry after grant.
- `[source_locator]` a source has a url or private_ref. `[export_fields]` `exported` needs `export_id`+`exported_at`, other states must not have them.
- `[not_exportable]` for any pack whose state is `ready_for_export` or `exported`: it cannot claim readiness unless eligible (below).

Draft packs (`state: draft`) may have pending permission, missing approvals, or a creator not yet opted in.

Production (`--production`, optionally `--pack ID`…) additionally requires **every** selected pack, of any state, to be eligible. A pack is eligible when:
1. its creator is `opted_in` with `recorded_at` and `evidence_ref`;
2. it has at least one item;
3. every evidence source of every item's candidate belongs to the pack's creator, has permission `granted`, scope containing `sticker_pack`, `granted_at` and `evidence_ref`, and has not expired (checked at `exported_at` for exported packs, otherwise now);
4. for the exact `artwork_revision_id` in the item, the latest `editor` decision and the latest `distribution` decision are both `approved` (a later revoke/reject wins; same-instant conflicts count as not approved; approvals of other revisions never count), and the two approvals use different `approver` values.

Not guaranteed: that evidence pointers resolve, that `sha256` matches a file, that the approver is who they say, or that URLs are live. Those need the private store and are out of scope. Production validation proves the record set is consistent and gated, not that the real-world clearance is genuine.

## Versioning (`schema_version: "MAJOR.MINOR"`)
- Minor bump: only new optional fields or new enum values readers may ignore. Files with older minors stay valid unchanged.
- A reader accepts the same major and any minor. If the file's minor is newer than the reader's, unknown fields are tolerated but all known rules still apply. At the reader's own minor or older, unknown fields are errors (typo protection).
- Major bump: renamed/removed fields or changed meaning. Readers reject other majors with `[version]`.
- Local extensions: `x_`-prefixed keys on top level and records are always allowed.
- Creator-specific data (Theo or anyone) belongs in `x_` keys or private store; the schema has no creator-specific fields.

## Usage
```
python3 -m unittest discover -s tests          # 48 tests
python3 -m stickerdata examples/two-creators.json
python3 -m stickerdata --production --pack pack_ember-vol1 examples/two-creators.json
```
Exit code 1 on any problem. In Python: `validate(data, mode="production", pack_ids=[...])` returns `Issue(code, record, message)` list.

## Handoff
- **BUO-93 / BUO-95 (research, candidates):** emit `sources` + `candidates` with `evidence` spans; leave `permission.status: pending` until the private record exists. Use `private://` pointers only.
- **BUO-96 (art):** add an `artwork_revision` per export of a sticker (new `revision`, new `sha256`); never edit an old one. A new revision needs fresh approvals.
- **BUO-100 (approval/release flow):** append `approval` records (never mutate); editor and distribution must be different `approver`s. Gate release on `python3 -m stickerdata --production --pack <id>`.
- **BUO-104 (export/packaging):** read `pack.items` by `position`, export only `artwork_revision_id` named there, then set `release` to `exported` with `export_id`/`exported_at` and re-validate.
