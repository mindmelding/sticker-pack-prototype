"""Stage or check the static site using only Python's standard library."""

import argparse
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "site"
OUTPUT = ROOT / "dist"
FILES = ("index.html", "styles.css")


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def read_source():
    require(SOURCE.is_dir() and not SOURCE.is_symlink(), "site/ must be a real directory")
    result = {}
    for name in FILES:
        path = SOURCE / name
        require(path.is_file() and not path.is_symlink(), f"Expected regular file: site/{name}")
        result[name] = path.read_bytes()
    return result


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def check(source):
    require(OUTPUT.is_dir() and not OUTPUT.is_symlink(), "Run build first (expected real dist/ directory)")
    require({p.name for p in OUTPUT.iterdir()} == set(FILES), "Unexpected or missing entries in dist/")
    for name, data in source.items():
        path = OUTPUT / name
        require(path.is_file() and not path.is_symlink(), f"Expected regular file: dist/{name}")
        require(path.read_bytes() == data, f"dist/{name} differs from site/{name}; rebuild")
        print(f"Matched site/{name} to dist/{name}: sha256 {sha256(data).hexdigest()}")

    page = Page()
    page.feed(source["index.html"].decode("utf-8"))
    page.close()
    tags = [tag for tag, _ in page.tags]
    for tag in ("title", "main", "h1"):
        require(tags.count(tag) == 1, f"Expected exactly one <{tag}>")
    resources = [(tag, key, value) for tag, attrs in page.tags
                 for key, value in attrs.items() if key in {"src", "srcset", "href"}]
    require(resources == [("link", "href", "styles.css")], "Expected only the local stylesheet reference")
    require(any(tag == "link" and attrs.get("rel") == "stylesheet" for tag, attrs in page.tags),
            "Missing stylesheet link")
    require(source["styles.css"].decode("utf-8").strip(), "Empty stylesheet")
    print("PASS: output allowlist, source parity and basic HTML structure")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build", "check"))
    args = parser.parse_args()
    source = read_source()
    if args.command == "check":
        check(source)
        return
    require(not OUTPUT.is_symlink(), "Refusing to replace a dist/ symlink")
    if OUTPUT.exists():
        shutil.rmtree(OUTPUT)
    OUTPUT.mkdir()
    for name, data in source.items():
        (OUTPUT / name).write_bytes(data)
    print("Built dist/ (index.html, styles.css)")


if __name__ == "__main__":
    main()
