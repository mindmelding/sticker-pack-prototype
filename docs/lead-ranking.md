# Private candidate leads (BUO-96)

`stickerlead` queues phrases and human-annotated moments for editorial review. It is a Python stdlib package, run from the repository root. It works offline and never opens a source URL or resolves a `private://` pointer.

```sh
python3 -m stickerlead rank examples/lead-ranking/observations.json
python3 -m stickerlead rank examples/lead-ranking/observations.json --method frequency
python3 -m stickerlead compare examples/lead-ranking/observations.json examples/lead-ranking/reference.json
python3 -m unittest discover -s tests -v
```

`from stickerlead import rank, InputError` is the equivalent Python API. CLI success writes JSON to stdout. Unsupported or invalid input fails the entire run (exit 1, no partial leads); diagnostics contain structural locations, not source content. Use a private workspace for real input and any redirected output. Output includes the selected words, spans and private pointers. Do not commit it, print it to CI logs or publish it. Only the supplied fictional fixtures belong in Git.

## Bundle (version `1.0`)

| Field | Contents |
|---|---|
| `schema_version` | `"1.0"` |
| `as_of` | Explicit timestamp for repeatable permission checks (RFC 3339 with timezone and up to six fractional digits). Check with a current `as_of` before using prior results and remove withdrawn/expired materials. |
| `sources` | BUO-90 source records, including a source locator and granted permission record with nonempty scope, grant timestamp and private evidence pointer. Grants must be active at `as_of`; expiration is exclusive. `preview_only` is sufficient for private preview under that grant, not distribution. Include only material that the operator is currently authorized to inspect and process. |
| `episode_lineages` | `{source_id, lineage_id, review_ref}` for each media source used as evidence, one row per source. The reviewer assigns the **same** lineage id to a full episode and all of its clips/reuploads. Use a different id only for an independent episode. `review_ref` is a `private://` pointer attesting to the mapping. |
| `captions` | `{document, creator_segments, review_ref}` bundles; see BUO-93 below. |
| `observations` | Private reviewer observations; see the table below. `observation_ref` must point to one specific observation, not a batch or a thread landing page. |
| `aliases` | Optional `{creator_id, kind, variant, canonical, review_ref}` records. Both labels must be observed in that creator and kind in this run after typography normalization. See grouping below. |

The last four lists may be omitted. A bundle of active source records with no selected observations produces no leads. This is not an authorization service: an operator must verify source-use rights, current creator opt-in, and withdrawal notices before preparing a bundle. A `private://` form check is not proof that a pointer resolves or contains the claimed evidence.

### Adapter from BUO-93 normalized captions

Embed the local `captionimport` v1.0 JSON object as `captions[i].document`. Keep its `source_id`, `provenance.input_sha256`, optional `provenance.input_ref`, segment ids, millisecond spans and `review_flags`. Supply a private `review_ref` for review of the source and attribution, plus a `creator_segments` list of `{segment_id}` or `{segment_id, excerpt}` selectors. By selecting a cue, the reviewer attests that the chosen wording belongs to that creator; a speaker string alone is not enough. Do not select a guest line, sound description or ambiguous speaker as creator wording.

A selected cue supplies the full phrase unless the reviewer gives a literal excerpt at word boundaries; each lead phrase or label is limited to 80 characters. An excerpt uses the **whole cue's bounds** because the importer does not provide timing for the excerpt itself. This ranker does not do speech recognition, n-gram mining, or automatic speaker assignment. Unselected cues never become leads. Caption uncertainty flags survive into the evidence and score explanation.

### Adapter from BUO-95 offline community metadata

Copy `sources` from the `community-import/1` output, preserving `x_community`; do not pass the importer wrapper or held/refused items. These records locate a thread or approved export. They carry no text or visual evidence. For any proposed community lead, supply a separate observation from an already permitted private reviewer record (no fetch, raw export ingestion, or re-harvesting). Give mirrored threads shared `independent_lineage_ids` upstream when reviewers know they belong together; a missing key cannot reveal a repost.

### Local reviewer observations and BUO-90 handoff

| `kind` | Required annotation | Accepted source |
|---|---|---|
| `creator_wording` | `{source_id, kind, text, observation_ref, start_ms, end_ms}`; reviewer attests this is the creator's actual wording | `video`, `stream`, `audio` |
| `community_language` | `{source_id, kind, text, observation_ref}`; reviewer attests that the phrase was observed in the discussion. A quotation or echo can show community use, but cannot establish origin. | BUO-95 `post` with `x_community`; no media span |
| `visual_moment` | `{source_id, kind, text, observation_ref, start_ms, end_ms}`; reviewer describes an action or pose actually observed in media; `text` is a label, not a quote. | `video`, `stream` |

Optional `review_flags` on local observations are lower-snake-case reason codes (for example `partly_obscured`, `known_quote_or_repost`). No metadata field is interpreted as a quote or an action. Time bounds must be positive-length and fit in a known source duration. Each output evidence item has a `contract_evidence` object compatible with BUO-90 `candidate.evidence[]`: `source_id`, and when applicable `start_s`/`end_s`, measured on that source (a clip-relative span is not an episode offset). The adjacent `pointer` holds the caption digest, segment id and review pointer, or the local reviewer observation pointer. Keep it and the verbatim wording in the private review store. This output is **not** a BUO-90 candidate document: a human must choose eligible evidence and create a `proposed` candidate with a privacy-safe title and BUO-90 id if needed. A `lead_id` is an opaque ranker identifier derived from its creator/kind/canonical key, not a candidate id. Source permission, editor review and distribution approval are separate gates; rank does not change any of them.

## Grouping and score

- Unicode NFC, lowercase, whitespace collapse, typographic quote folding and limited edge punctuation stripping (`.!?,;:…` and double quotes). Preserve accents, inner punctuation, word order, hyphens and apostrophes. Exact keys are grouped only within creator **and** kind. If an attested label appears in another origin type, flag the overlap without pooling or reattributing its evidence.
- Reviewed aliases add a single directed within-creator, within-kind mapping between two observed keys. A repeated variant, missing endpoint, chain or cycle rejects the run. No semantic similarity, stemming, wildcard, automatic paraphrase, or cross-kind/cross-creator match is allowed. Output shows observed variants and applied review pointers. If filtered input removes one endpoint, remove that alias for that run.
- Count connected lineage components. Media keys come from the reviewed episode id (and exact matching supplied media URLs, when present). Community keys come from provider + topic id, canonical thread URL, and any shared `independent_lineage_ids`, with private source pointer fallback when neither topic nor URL is present. Repeated posts in a thread, clips of an episode and linked mirror threads produce at most one vote per candidate. A source record can bridge components even when it contributes no wording or visual evidence; the component includes those source ids so a reviewer can see the merge. Components never join across creators or between media and discussions. Declarations can be wrong or omit mirrors; counts are based on supplied records, not independently established social or statistical independence.
- The score sorts by **descending distinct lineage count**, then **descending lineages with at least one unflagged evidence item**. No popularity proxy. Flags are review signals, not proof of whether wording is correct. Ties use creator id, kind and normalized key lexically, independent of input order. Raw item counts, distinct sources, and excess observations per lineage are reported separately. The frequency baseline sorts by distinct supplied caption cues / local observation records supporting a lead, with the same lexical tie-break. Exact record duplication does not increase either score; separate repeated cues, notes, clips and posts can inflate frequency but not lineage.
- Every lead remains `needs_human_review`. It reports evidence, counts, and limitations such as a single supporting lineage, uncertain evidence, alias use, or an overlapping origin. Review source wording or visual evidence before use. A strong one-off can be worth reviewing even if it ranks low.

## Synthetic comparison

The fixture contains two fictional creators and all three lead types. Manual relevance labels in `reference.json` are based on editorial specificity and possible sticker expressiveness, not recurrence; both methods rank the same 15 candidates, 7 relevant. The benchmark checks full label coverage and reports precision, false positives and relevant misses at each cutoff.

| K | Lineage | Raw frequency |
|---|---:|---:|
| 3 | 2/3 | 1/3 |
| 6 | 5/6 | 2/6 |
| 9 | 6/9 | 4/9 |
| 15 | 7/15 | 7/15 |

Repeat-heavy filler is deliberate, so this is a demonstration of what lineage scoring fixes, not a representative estimate. It has no holdout, no real audience behavior, no independent rater agreement and no evidence of sales or engagement. In particular, the recurrent but generic `Battery report` still makes the lineage top six, while the distinctive one-off `Fold-out moon badge` falls below the top nine. Ties at a cutoff can depend on lexical order; inspect the evidence and the below-cutoff lists rather than using the rank as a selection threshold.
