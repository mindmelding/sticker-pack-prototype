#!/bin/sh
# Run from the repository root. Fixtures and all decisions are fictional.
set -eu
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fixtures=examples/review
review() { python3 -m stickerreview --log "$work/history.jsonl" --assets "$fixtures/art" "$@"; }
edit_at() { review "$@" --actor ed-demo --at "2025-03-02T12:00:$tick"Z; }
distribute_at() { review "$@" --actor dist-demo --at "2025-03-02T12:00:$tick"Z; }
ref=private://synthetic/review/demo
cand=cand_synth-sparks
pack=pack_synth-sparks
a1=art_synth-sparks-r1
a2=art_synth-sparks-r2
digest() { python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$fixtures/art/$1"; }
tick=00; edit_at init "$fixtures/seed.json" --roles "$fixtures/roles.json"
tick=01; edit_at candidate accept "$cand" --version 1 --ref "$ref"
tick=02; edit_at art "$a1" "$cand" --version 1 --revision 1 --file sparks-r1.svg
tick=03; edit_at decide "$a1" editor approved --sha256 "$(digest sparks-r1.svg)" --ref "$ref"
tick=04; edit_at pack "$pack" --title 'Synthetic sparks' "$a1"
printf '\nExpected block: no distribution decision on r1.\n'
if review gate "$pack" --rights "$fixtures/mock-rights.json" --as-of 2025-03-03T00:00:00Z; then exit 1; fi

tick=05; edit_at candidate flag "$cand" --version 1 --ref "$ref"
tick=06; distribute_at candidate resolve "$cand" --version 1 --ref "$ref"
tick=07; edit_at candidate edit "$cand" --version 1 --title 'Spark badge' --ref "$ref"
tick=08; edit_at candidate accept "$cand" --version 2 --ref "$ref"
tick=09; edit_at art "$a2" "$cand" --version 2 --revision 2 --file sparks-r2.svg
tick=10; edit_at pack "$pack" --title 'Synthetic sparks' "$a2"
tick=11; edit_at decide "$a2" editor approved --sha256 "$(digest sparks-r2.svg)" --ref "$ref"
tick=12; distribute_at decide "$a2" distribution approved --sha256 "$(digest sparks-r2.svg)" --ref "$ref"

printf '\nVerified audit log (JSON Lines):\n'
review history
printf '\nSynthetic pack, ready for handoff:\n'
review gate "$pack" --rights "$fixtures/mock-rights.json" --as-of 2025-03-03T00:00:00Z
review export "$pack" --rights "$fixtures/mock-rights.json" > "$work/handoff.json"
if ! checked=$(python3 -m stickerdata --production --pack "$pack" "$work/handoff.json"); then
    printf '%s\n' "$checked" >&2
    exit 1
fi
printf 'stickerdata production check: OK\n'
cat "$work/handoff.json"
