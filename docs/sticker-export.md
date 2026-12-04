# Local Messages sticker export (BUO-104)

From the checkout root, run the complete synthetic example:

```sh
work=$(mktemp -d)
sh examples/export/demo.sh "$work/sample"
cat "$work/sample/output/manifest.json"
```

The example generates two fictional transparent PNGs and registers and approves their exact bytes through [stickerreview](editorial-review.md). It then packages the reviewed pack in its declared order. It uses no external artwork or services. Use Python 3.11+; there are no third-party packages. The filesystem and OS must support atomic exclusive directory rename (Linux `renameat2` or macOS `renamex_np`; tested here on Linux only).

## Export a reviewed pack

From the same local workspace, rerun `stickerreview export` immediately before packaging, using the current review log and authoritative rights snapshot. Use the resulting JSON only if review export exits successfully. For example, with `WORK` set to an existing private directory:

```sh
pack=pack_synth-badges
stage=$(mktemp -d "$WORK/handoff.XXXXXX")
python3 -m stickerreview --log "$WORK/review.jsonl" --assets "$WORK/art" \
  export "$pack" --rights "$WORK/current-rights.json" > "$stage/handoff.json" &&
python3 -m stickerexport "$stage/handoff.json" --pack "$pack" \
  --assets "$WORK/art" --out "$WORK/messages-inputs"
```

The exporter accepts a single-pack stickerdata 1.0 handoff with BUO-100 metadata. It requires `ready_for_export`, resolves references with `stickerdata`, checks current UTC eligibility (including expiry), and requires a selected candidate and current separate editor and distribution approvals on each referenced immutable revision. The manifest identifies the handoff by exact SHA-256; review metadata includes a separate consistency digest for the supplied rights records. Neither digest authenticates an operator or proves clearance. Packaging does not open the review log, query live rights, or detect a change that happened after the supplied snapshot; do not use old handoffs or hand-edit release state, decisions, rights, or digests. Nothing in this tool confers real-world clearance or marks the pack `exported`.

`--assets` must name an existing local directory. Artwork paths must be lowercase relative `.png` paths, with no empty, `.`, or `..` segments. Every artwork path component below the explicit root must be nonsymlink. The file must be regular, and the same byte buffer is hashed, validated, and copied. Keep source and destination parent directories under your control; the CLI is not a sandbox against a hostile workspace operator.

This exporter deliberately accepts a narrower profile than Apple: static **408 × 408**, **8-bit RGBA** (non-interlaced), strictly **under 500,000 bytes**, with both visible and nonopaque pixels. It verifies chunk structure/CRC, bounded full decompression, row filters, and pixel alpha. Besides image chunks it accepts only `cHRM`, `gAMA`, `sRGB`, and `pHYs` before image data. Indexed, RGB-with-`tRNS`, interlaced, ICC-profile, animated and other formats are out of scope. Prepare a conforming PNG **before review**; changing even PNG metadata after approval requires a new reviewed revision. The exporter never resizes, recompresses, or optimizes approved bytes.

`--out` must be new, with an existing parent. The tool stages all files in a private sibling workspace and publishes the directory atomically only after validation; it will not replace any existing file, directory, or symlink. A reported eligibility or artwork failure leaves no output directory. This is not crash-durable storage; after a killed process, remove its abandoned `.stickerexport-*` staging directory once no exporter is using it. Exit codes: **0** succeeds, **1** blocks or reports a local I/O failure to stderr, **2** indicates a CLI usage error. Production diagnostics retain the `stickerdata` issue code and record; artwork failures include the revision ID and file reference. For a block, correct the source records or prepare and review a new revision, then generate a new handoff.

## Output and Xcode handoff

```text
messages-inputs/
├── manifest.json
└── Stickers.xcstickers/
    ├── Contents.json
    └── pack_synth-badges.stickerpack/
        ├── Contents.json
        ├── 0001-art_synth-moon-r1.sticker/
        │   ├── Contents.json
        │   └── 0001-art_synth-moon-r1.png
        └── 0002-art_synth-spark-r1.sticker/
            ├── Contents.json
            └── 0002-art_synth-spark-r1.png
```

Pack `Contents.json` lists the sticker directories by contract `position` and sets the `regular` grid. Sticker directories and artwork filenames use zero-padded positions and artwork revision IDs, not title slugs. Stickers use the selected candidate's title as `accessibility-label`; review these labels for clarity before build. The external `manifest.json` records the pack title and review head, and maps positions, labels, candidate/revision IDs, relative file paths, dimensions, byte sizes and exact SHA-256 values. Review evidence and approver handles are not copied. Identical valid inputs produce identical relative paths and file contents regardless of destination; unusual JSON whitespace or record order only changes the exact-input digest when the selected data are otherwise unchanged. Filesystem timestamps are not reproducible output.

On a Mac, create or use an Xcode **Sticker Pack App** target. Open its template `Stickers.xcstickers`, keep its icon assets (e.g. `iMessage App Icon.stickersiconset`), and replace its empty placeholder `.stickerpack` with the generated `.stickerpack` when Xcode is closed. Reopen and confirm the catalog is in the sticker-extension target. Keep `manifest.json` outside the catalog and target resources. The generated root is a minimal catalog payload, not a project, target, extension `Info.plist`, or app icon set. With a compatible iOS Simulator destination, build the target, open Messages, and verify no `actool` warnings, regular-grid ordering and rendering, transparent edges, and the VoiceOver labels. **No macOS/Xcode build or simulator check has been run.** No signing, credentials, hosting, or App Store work is part of this export.

Apple references: [Sticker Pack Type](https://developer.apple.com/library/archive/documentation/Xcode/Reference/xcode_ref-Asset_Catalog_Format/StickerPack.html) (`grid-size` from the tag table; the archived sample has a `grid-space` typo); [Sticker Type](https://developer.apple.com/library/archive/documentation/Xcode/Reference/xcode_ref-Asset_Catalog_Format/Sticker.html) (filename and VoiceOver label); [iMessage apps and stickers](https://developer.apple.com/design/human-interface-guidelines/imessage-apps-and-stickers) (regular dimensions and size limit).

Run the existing Python CI suite locally with `python3 -m unittest discover -s tests -v`.
