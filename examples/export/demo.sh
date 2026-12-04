#!/bin/sh
# Run from the repository root. Every input and decision below is fictional.
set -eu
if [ "$#" -ne 1 ]; then
    printf 'Usage: sh examples/export/demo.sh NEW_WORK_DIRECTORY\n' >&2
    exit 2
fi
work=$1
mkdir -- "$work"
mkdir -- "$work/art"
fixtures=examples/review
python3 - "$work" <<'PY'
import json
from pathlib import Path
import struct
import sys
import zlib

work = Path(sys.argv[1])
seed = json.loads(Path('examples/review/seed.json').read_text())
seed['candidates'].append({**seed['candidates'][0], 'id': 'cand_synth-moon', 'title': 'Moon badge'})
seed['candidates'][1].pop('x_lead_id')
(work / 'seed.json').write_text(json.dumps(seed), encoding='utf-8')


def chunk(kind, payload=b''):
    return (struct.pack('>I', len(payload)) + kind + payload +
            struct.pack('>I', zlib.crc32(kind + payload)))


for name, color, start, end in [('spark', (237, 118, 44, 255), 130, 278),
                                 ('moon', (62, 160, 218, 255), 100, 308)]:
    clear = b'\0' * 4
    blank = b'\0' + clear * 408
    badge = b'\0' + clear * start + bytes(color) * (end - start) + clear * (408 - end)
    scanlines = blank * start + badge * (end - start) + blank * (408 - end)
    png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 408, 408, 8, 6, 0, 0, 0))
           + chunk(b'IDAT', zlib.compress(scanlines)) + chunk(b'IEND'))
    (work / 'art' / f'{name}.png').write_bytes(png)
PY
review() { python3 -m stickerreview --log "$work/review.jsonl" --assets "$work/art" "$@"; }
write() { review "$@" --actor "$actor" --at "2025-03-02T12:00:${tick}Z" >/dev/null; }
digest() { python3 -c 'import hashlib, pathlib, sys; print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())' "$work/art/$1.png"; }
ref=private://synthetic/review/export-demo
pack=pack_synth-badges
actor=ed-demo
spark=$(digest spark)
moon=$(digest moon)
tick=00; write init "$work/seed.json" --roles "$fixtures/roles.json"
tick=01; write candidate accept cand_synth-sparks --version 1 --ref "$ref"
tick=02; write candidate accept cand_synth-moon --version 1 --ref "$ref"
tick=03; write art art_synth-spark-r1 cand_synth-sparks --version 1 --revision 1 --file spark.png
tick=04; write art art_synth-moon-r1 cand_synth-moon --version 1 --revision 1 --file moon.png
tick=05; write decide art_synth-spark-r1 editor approved --sha256 "$spark" --ref "$ref"
tick=06; write decide art_synth-moon-r1 editor approved --sha256 "$moon" --ref "$ref"
tick=07; write pack "$pack" --title 'Synthetic badges' art_synth-moon-r1 art_synth-spark-r1
actor=dist-demo
tick=08; write decide art_synth-moon-r1 distribution approved --sha256 "$moon" --ref "$ref"
tick=09; write decide art_synth-spark-r1 distribution approved --sha256 "$spark" --ref "$ref"
review export "$pack" --rights "$fixtures/mock-rights.json" > "$work/handoff.json"
python3 -m stickerexport "$work/handoff.json" --pack "$pack" --assets "$work/art" --out "$work/output"
printf 'Synthetic payload: %s/output\n' "$work"
