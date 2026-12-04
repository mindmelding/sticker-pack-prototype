"""CLI: python3 -m communityimport INPUT [--authorization FILE] [--as-of TS] [-o OUT]

Exit 0: ran (held/refused items are reported, not errors). 1: item errors, no sources
emitted. 2: unusable input or authorization. Messages never contain input values."""
import argparse
import json
import sys

from .core import ImportFailure, import_community, load_input


def main(argv=None):
    p = argparse.ArgumentParser(prog="communityimport", description=__doc__)
    p.add_argument("input", help="local .json, .jsonl or .txt (permalink list) file")
    p.add_argument("--authorization", help="authorization JSON file (required for .txt)")
    p.add_argument("--as-of", help="RFC 3339 time for expiry checks (default: now, UTC)")
    p.add_argument("-o", "--output", help="write JSON here instead of stdout")
    a = p.parse_args(argv)
    try:
        auth, items = load_input(a.input, a.authorization)
        out = import_community(auth, items, as_of=a.as_of)
    except ImportFailure as e:
        print(json.dumps({"schema": "community-import/1", "fatal": e.errors}, indent=2, sort_keys=True), file=sys.stderr)
        return 2
    text = json.dumps(out, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    if a.output:
        with open(a.output, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        sys.stdout.write(text)
    if out["report"]["errors"]:
        print("%d item error(s); no sources emitted" % len(out["report"]["errors"]), file=sys.stderr)
        return 1
    return 0
