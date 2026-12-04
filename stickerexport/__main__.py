"""Package a fresh stickerreview handoff as static Messages sticker assets."""
import argparse
from contextlib import ExitStack
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import unicodedata

from stickerdata.schema_lite import parse_ts
from stickerdata.validate import validate
from stickerreview.core import VERSION, by_id, decode, sha

from .png import MAX_BYTES, SIZE, validate_png

CATALOG = "Stickers.xcstickers"
INFO = {"author": "xcode", "version": 1}
DIGEST = re.compile(r"[0-9a-f]{64}")
LOCAL_PNG = re.compile(r"[a-z0-9][a-z0-9/_.-]*\.png")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def approved_pack(data, pack_id, now):
    # Unknown contract revisions have not been audited for packaging/release semantics.
    require(isinstance(data, dict) and data.get("schema_version") == "1.0",
            "expected a stickerdata 1.0 review handoff")
    issues = validate(data, mode="production", pack_ids=[pack_id], now=now)
    require(not issues, "production validation failed:\n  " + "\n  ".join(map(str, issues)))
    packs = data["packs"]
    require(len(packs) == 1 and packs[0]["id"] == pack_id,
            "expected exactly the requested pack from stickerreview export")
    pack = packs[0]
    require(pack["release"]["state"] == "ready_for_export",
            f"{pack_id}: release state must be ready_for_export")
    review = data.get("x_review")
    require(isinstance(review, dict) and review.get("format") == VERSION and
            isinstance(review.get("head"), str) and DIGEST.fullmatch(review["head"]),
            "expected stickerreview handoff metadata (x_review)")
    require(review.get("rights_sha256") == sha({k: data[k] for k in ("creators", "sources")}),
            "handoff rights SHA-256 does not match its records; run stickerreview export again")

    # Some date/state checks belong to review replay, not the shared production validator.
    candidates = by_id(data["candidates"])
    creator = by_id(data["creators"])[pack["creator_id"]]
    sources = by_id(data["sources"])
    artwork = by_id(data["artwork_revisions"])
    require(parse_ts(creator["opt_in"]["recorded_at"]) <= now,
            f"{creator['id']}: future creator opt-in")
    for item in pack["items"]:
        candidate = candidates[item["candidate_id"]]
        art = artwork[item["artwork_revision_id"]]
        require(candidate["status"] == "selected", f"{candidate['id']}: candidate is not selected")
        require(parse_ts(art["created_at"]) <= now, f"{art['id']}: future artwork revision")
        for ev in candidate["evidence"]:
            source = sources[ev["source_id"]]
            require(parse_ts(source["permission"]["granted_at"]) <= now,
                    f"{source['id']}: future source permission")
    for approval in data["approvals"]:
        require(parse_ts(approval["decided_at"]) <= now, f"{approval['id']}: future approval decision")
    return pack


def open_checked(name, *, directory, dir_fd=None):
    # Some filesystems do not honor O_NOFOLLOW for directories. Check the entry
    # explicitly as well and verify that the opened descriptor is the same inode.
    before = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    correct_type = stat.S_ISDIR if directory else stat.S_ISREG
    require(correct_type(before.st_mode),
            "expected a nonsymlink directory" if directory else "artwork is not a regular file")
    flags = os.O_RDONLY | os.O_NOFOLLOW | (os.O_DIRECTORY if directory else os.O_NONBLOCK)
    fd = os.open(name, flags, dir_fd=dir_fd)
    try:
        after = os.fstat(fd)
        require(correct_type(after.st_mode) and os.path.samestat(before, after),
                "input changed while opening it")
        return fd
    except BaseException:
        os.close(fd)
        raise


def artwork_bytes(root_fd, ref):
    require(isinstance(ref, str) and LOCAL_PNG.fullmatch(ref),
            "expected a local relative lowercase .png file_ref")
    pieces = ref.split("/")
    require(not {"", ".", ".."}.intersection(pieces), "invalid or escaping input path")
    with ExitStack() as cleanup:
        fd = root_fd
        for piece in pieces[:-1]:
            fd = open_checked(piece, directory=True, dir_fd=fd)
            cleanup.callback(os.close, fd)
        leaf = open_checked(pieces[-1], directory=False, dir_fd=fd)
        with os.fdopen(leaf, "rb") as stream:
            return stream.read(MAX_BYTES)


def safe_label(text):
    require(text.strip() and not any(unicodedata.category(c) in ("Cc", "Cs") for c in text),
            "pack title and sticker labels must be nonblank text without control characters")
    return text


def json_bytes(data):
    return (json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False,
                       allow_nan=False) + "\n").encode("utf-8")


def render(data, pack, root_fd, handoff_digest, output):
    candidates = by_id(data["candidates"])
    artwork = by_id(data["artwork_revisions"])
    require(re.fullmatch(r"pack_[a-z0-9][a-z0-9-]{2,39}", pack["id"]), "invalid pack filename ID")
    pack_dir = f"{pack['id']}.stickerpack"
    folder = output / CATALOG / pack_dir
    manifest = {"format": "stickerexport/1", "catalog": CATALOG, "pack_directory": pack_dir,
                "pack_id": pack["id"], "title": safe_label(pack["title"]), "grid_size": "regular",
                "handoff_sha256": handoff_digest, "review_head": data["x_review"]["head"], "stickers": []}
    stickers = []
    for item in sorted(pack["items"], key=lambda row: row["position"]):
        art = artwork[item["artwork_revision_id"]]
        candidate = candidates[item["candidate_id"]]
        label = safe_label(candidate["title"])
        ref = art.get("file_ref")
        try:
            image = artwork_bytes(root_fd, ref)
            require(len(image) < MAX_BYTES, f"PNG must be under {MAX_BYTES} bytes")
            digest = hashlib.sha256(image).hexdigest()
            require(digest == art["sha256"], f"SHA-256 mismatch: expected {art['sha256']}, got {digest}")
            validate_png(image)
        except (OSError, ValueError) as exc:
            raise ValueError(f"{art['id']} ({ref!r}): {exc}") from exc

        require(re.fullmatch(r"art_[a-z0-9][a-z0-9-]{2,39}", art["id"]), "invalid artwork filename ID")
        basename = f"{item['position']:04d}-{art['id']}"
        sticker_dir = basename + ".sticker"
        filename = basename + ".png"
        dest = folder / sticker_dir
        dest.mkdir(parents=True)
        (dest / filename).write_bytes(image)
        (dest / "Contents.json").write_bytes(json_bytes({"info": INFO, "properties": {
            "filename": filename, "accessibility-label": label}}))
        stickers.append({"filename": sticker_dir})
        manifest["stickers"].append({**item, "label": label,
            "file": f"{CATALOG}/{pack_dir}/{sticker_dir}/{filename}", "sha256": digest,
            "bytes": len(image), "width_px": SIZE, "height_px": SIZE})

    (folder / "Contents.json").write_bytes(json_bytes({"info": INFO, "properties": {"grid-size": "regular"},
                                                       "stickers": stickers}))
    (folder.parent / "Contents.json").write_bytes(json_bytes({"info": INFO}))
    (output / "manifest.json").write_bytes(json_bytes(manifest))


def publish(source, destination):
    """Atomic directory publication; never fall back to a replacing rename."""
    libc = ctypes.CDLL(None, use_errno=True)
    a, b = os.fsencode(source), os.fsencode(destination)
    if sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        result = libc.renameat2(-100, a, -100, b, 1)  # AT_FDCWD, RENAME_NOREPLACE
    elif sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        result = libc.renamex_np(a, b, 4)  # RENAME_EXCL
    else:
        raise ValueError("atomic no-replace publication requires supported Linux or macOS")
    if result != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), destination)


def export(handoff, pack_id, assets, output):
    # Reject aliases like `name/..` for the leaf. The parent must already exist.
    require(output.name not in ("", ".", ".."), "expected a new output directory name")
    output = output.parent.resolve(strict=True) / output.name
    require(not os.path.lexists(output), f"output already exists: {output}")
    raw = handoff.read_bytes()
    data = decode(raw)
    pack = approved_pack(data, pack_id, datetime.now(timezone.utc))
    with ExitStack() as cleanup:
        root_fd = open_checked(assets, directory=True)
        cleanup.callback(os.close, root_fd)
        workspace = cleanup.enter_context(tempfile.TemporaryDirectory(prefix=".stickerexport-", dir=output.parent))
        staged = Path(workspace) / "payload"
        render(data, pack, root_fd, hashlib.sha256(raw).hexdigest(), staged)
        publish(staged, output)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m stickerexport", description=__doc__)
    parser.add_argument("handoff", type=Path, help="JSON from a successful stickerreview export")
    parser.add_argument("--pack", required=True, help="ID of the selected pack")
    parser.add_argument("--assets", type=Path, required=True, help="explicit local artwork root")
    parser.add_argument("--out", type=Path, required=True, help="new output directory; parent must exist")
    args = parser.parse_args(argv)
    try:
        export(args.handoff, args.pack, args.assets, args.out)
    except (OSError, ValueError, RuntimeError, OverflowError) as exc:
        print(f"stickerexport: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
