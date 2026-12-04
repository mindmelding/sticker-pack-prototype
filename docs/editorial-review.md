# Local editorial and artwork review (BUO-100)

Run `sh examples/review/demo.sh` from the repository root. It creates a disposable private workspace, shows a missing decision blocking production, records a clearance hold and candidate edit, then approves the new revision and validates the selected-pack handoff with `stickerdata`. The data, artwork, and permissions are fictional. Requires Python 3.11+ on a POSIX local filesystem; no package installation.

## Prepare a workspace

Start with a [stickerdata v1](data-contract.md) JSON file containing creators, sources, and `proposed` candidates. Set `artwork_revisions`, `approvals`, and `packs` to empty arrays; this workflow does not silently promote existing edits or import prior approvals. Keep the log, asset files and any nonsynthetic data outside the repository.

To use [stickerlead](lead-ranking.md), choose a lead and evidence after checking attribution. Make a BUO-90 candidate with a privacy-safe title, the lead's `creator_id`, and selected `contract_evidence` entries in `candidate.evidence`. Optionally retain the opaque `lead_id` as `x_lead_id`; do not paste the full ranked payload into the seed. `examples/review/seed.json` demonstrates that handoff. Ranking makes no editorial or distribution decision and establishes no permission.

Create a local JSON roster such as `{"ed-demo":"editor","dist-demo":"distribution"}`. Each handle has one role and the roster must include both roles. The operator supplies the assigned handle on each write. The roster is fixed in the first event.

```sh
r() { python3 -m stickerreview --log "$WORK/review.jsonl" --assets "$WORK/art" "$@"; }
r init "$WORK/seed.json" --roles "$WORK/roles.json" --actor ed-demo --at 2025-03-02T12:00:00Z
r status
```

`$WORK` must already exist; set it to a private local directory. In a live local review use the actual time of each decision, in RFC 3339. The fixed times below are for synthetic replay. Writes require `--actor` and `--at`. Candidate actions and artwork decisions also require an opaque `--ref private://…` pointing to the corresponding review evidence, not the evidence itself.

## Review the draft and artwork

| Command after `r` | Actor | Effect |
|---|---|---|
| `candidate accept ID --version N` | Editor | Selects the current candidate. It creates no artwork approval. |
| `candidate edit ID --version N --title 'New title'` | Editor | Changes title and/or `--evidence FILE` (a JSON array of contract evidence), increments the candidate version, and puts it back in review. Prior artwork and its approvals remain in history and cannot cover the edited version. |
| `candidate reject ID --version N` | Editor | Blocks release and invalidates earlier coverage. Reaccepting requires fresh artwork decisions. |
| `candidate flag ID --version N` | Editor | Adds a clearance hold and invalidates earlier coverage. |
| `candidate resolve ID --version N` | Distribution | Removes the hold with a separate evidence reference. This creates no permission or artwork decision. The editor must select the candidate again. |
| `art ART_ID CAND_ID --version N --revision N --file path.svg` | Editor | Binds an immutable artwork ID and increasing revision number to the current candidate version, file path, and calculated SHA-256. Store each revision under its own path. |
| `decide ART_ID editor approved --sha256 DIGEST` | Editor | Records the editor decision on the named revision and digest. |
| `decide ART_ID distribution approved --sha256 DIGEST` | Distribution | Records a separate distribution decision on that exact revision. |
| `pack PACK_ID --title 'Pack name' ART_ID [ART_ID ...]` | Editor | Sets the pack's ordered draft contents. It never switches automatically to a newer artwork revision. |

`decide` accepts `approved`, `rejected`, `changes_requested`, or `revoked`. Approval requires a selected, unheld candidate and artwork bound to its current version. The CLI recalculates the SHA-256 from the local asset before accepting approval. A negative decision may be recorded even if the file is missing. The latest decision per role and revision controls coverage; conflicting writes at the same instant for one role and revision are refused. Rights remain a separate production check.

Use `r status` to see each candidate `version`, any `hold`, the registered artwork digest and its `current_decisions`. `coverage_after_seq` shows the last rejection or hold that reset earlier coverage. `r history` verifies and prints every event, including superseded approvals and edits.

## Inspect production eligibility and hand off

Provide a **current** snapshot of the authoritative `creators` and `sources` arrays (a full stickerdata document also works; its other fields are ignored). It must include the selected pack's creator and evidence sources. Only `opt_in` and `permission` may differ from the reviewed seed records. Keep the IDs and other record fields unchanged. Review commands never write this snapshot; resolving a hold or recording distribution approval cannot update it.

```sh
r gate pack_synth-sparks --rights "$WORK/current-rights.json"
r export pack_synth-sparks --rights "$WORK/current-rights.json" > "$WORK/handoff-new.json"
python3 -m stickerdata --production --pack pack_synth-sparks "$WORK/handoff-new.json"
```

`gate` reports local workflow and asset blockers under `review`, and blockers from the existing production validator under `stickerdata`. Use `gate --as-of TIME` for a reproducible simulation against the **current log head**, not historical state reconstruction. `export` always rechecks at current UTC and emits only the chosen pack in `ready_for_export` state, with its referenced records and currently applicable approval history. It emits no contract to stdout on failure; redirect to a new file and use it only when the command exits 0. `x_review` identifies the verified log head and digest of the supplied rights records used for the pack. The log stays unchanged. Packaging, copying bytes, and marking a pack `exported` are downstream responsibilities (BUO-104); consume those same asset bytes and recheck eligibility at packaging time.

Exit codes: **0** success/eligible; **1** blocked, invalid data or local I/O error; **2** CLI usage error.

## Audit and limits

The JSON Lines format is versioned separately as `stickerreview/1`. Each event carries a sequence, previous hash, actor, explicit timestamp, kind, and payload. Its SHA-256 is over UTF-8/ASCII JSON with sorted keys and compact separators, excluding the `hash` field. Replay checks the chain and revalidates state against `stickerdata`; unknown event versions or kinds, partial lines, and illegal transitions fail closed. Explicit timestamps produce identical histories on replay of the same input and commands. Writers use advisory locking and flush each event; readers verify the log under a shared lock. Keep verified backups and retain known head hashes separately if tail deletion must be detectable. Do not edit or truncate an existing log to correct history.

This is a small local workflow. It trusts the operator to use the correct handle and current rights snapshot, does not authenticate reviewers or resolve evidence pointers, and cannot establish real-world rights. The hash chain is not a signature or protection against someone who can rewrite the log and recompute it. The asset digest checks verify bytes at review and handoff time; they do not freeze files afterwards. Keep assets stable and reverify before packaging. Candidate/source IDs and the roster are fixed at initialization; new batches or roster changes require a new workspace. The implementation replays the full log on each command and is intended for small batches.
