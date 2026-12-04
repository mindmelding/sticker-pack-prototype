"""python -m stickerdata [--production] [--pack ID ...] FILE..."""
import argparse
import sys

from .validate import validate_file

ap = argparse.ArgumentParser(prog="stickerdata", description=__doc__)
ap.add_argument("files", nargs="+")
ap.add_argument("--production", action="store_true", help="require export eligibility")
ap.add_argument("--pack", action="append", help="limit production check to these pack ids")
a = ap.parse_args()
bad = 0
for f in a.files:
    issues = validate_file(f, mode="production" if a.production else "draft", pack_ids=a.pack)
    print(f"{f}: {'OK' if not issues else f'{len(issues)} problem(s)'}")
    for i in issues:
        print("  " + str(i))
    bad += bool(issues)
sys.exit(1 if bad else 0)
