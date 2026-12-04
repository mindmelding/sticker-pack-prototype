"""End-to-end BUO-100 → BUO-104 tests; all decisions and artwork are synthetic."""
from contextlib import redirect_stderr
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zlib

from stickerexport.__main__ import main, publish
from stickerexport.png import SIGNATURE, SIZE, validate_png
from stickerreview.core import sha

REPO = Path(__file__).resolve().parents[1]
PACK = "pack_synth-badges"


def files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def chunk(kind, payload=b""):
    return (struct.pack(">I", len(payload)) + kind + payload +
            struct.pack(">I", zlib.crc32(kind + payload)))


def png(compressed, size=SIZE, other=b""):
    return (SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + other + chunk(b"IDAT", compressed) + chunk(b"IEND"))


class StickerExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.sample = Path(tmp.name) / "sample"
        subprocess.run(["sh", "examples/export/demo.sh", str(cls.sample)], cwd=REPO,
                       check=True, capture_output=True, text=True)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.assets = self.root / "art"
        shutil.copytree(self.sample / "art", self.assets)
        self.handoff = self.root / "handoff.json"
        shutil.copyfile(self.sample / "handoff.json", self.handoff)
        self.output = self.root / "target"
        self.data = json.loads(self.handoff.read_bytes())

    def args(self, out=None):
        return [str(self.handoff), "--pack", PACK, "--assets", str(self.assets),
                "--out", str(out or self.output)]

    def run_cli(self):
        return subprocess.run(["python3", "-m", "stickerexport", *self.args()], cwd=REPO,
                              capture_output=True, text=True)

    def save(self):
        self.handoff.write_text(json.dumps(self.data), encoding="utf-8")

    def fail(self, message):
        err = StringIO()
        with redirect_stderr(err):
            self.assertEqual(main(self.args()), 1)
        self.assertIn(message, err.getvalue())
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob(".stickerexport-*")), [])

    def test_catalog_metadata_and_deterministic_output(self):
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        tree = files(self.output)
        self.assertEqual(tree, files(self.sample / "output"))
        manifest = json.loads(tree.pop("manifest.json"))
        self.assertEqual(manifest["handoff_sha256"], hashlib.sha256(self.handoff.read_bytes()).hexdigest())
        self.assertEqual(manifest["review_head"], self.data["x_review"]["head"])
        self.assertEqual(manifest["catalog"], "Stickers.xcstickers")
        self.assertEqual(manifest["pack_directory"], PACK + ".stickerpack")
        info = {"author": "xcode", "version": 1}
        prefix = "Stickers.xcstickers/" + PACK + ".stickerpack/"
        self.assertEqual(json.loads(tree.pop("Stickers.xcstickers/Contents.json")), {"info": info})
        pack_meta = json.loads(tree.pop(prefix + "Contents.json"))
        self.assertEqual(pack_meta, {"info": info, "properties": {"grid-size": "regular"}, "stickers": [
            {"filename": "0001-art_synth-moon-r1.sticker"}, {"filename": "0002-art_synth-spark-r1.sticker"}]})
        for expected_position, (row, sticker, source, label) in enumerate(zip(
                manifest["stickers"], pack_meta["stickers"], ["moon.png", "spark.png"],
                ["Moon badge", "Spark stack"], strict=True), 1):
            directory = prefix + sticker["filename"] + "/"
            png_name = sticker["filename"].removesuffix(".sticker") + ".png"
            self.assertEqual(json.loads(tree.pop(directory + "Contents.json")), {"info": info,
                "properties": {"filename": png_name, "accessibility-label": label}})
            self.assertEqual(row["file"], directory + png_name)
            self.assertEqual(row["label"], label)
            self.assertEqual(row["position"], expected_position)
            raw = tree.pop(row["file"])
            self.assertEqual(raw, (self.assets / source).read_bytes())
            self.assertEqual(row["sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual((row["bytes"], row["width_px"], row["height_px"]), (len(raw), 408, 408))
        self.assertEqual(tree, {})

    def test_unordered_items_do_not_change_catalog(self):
        self.data["packs"][0]["items"].reverse()
        self.data["artwork_revisions"].reverse()
        self.save()
        self.assertEqual(main(self.args()), 0)
        self.assertEqual(files(self.output / "Stickers.xcstickers"),
                         files(self.sample / "output" / "Stickers.xcstickers"))
        left = json.loads((self.output / "manifest.json").read_bytes())
        right = json.loads((self.sample / "output" / "manifest.json").read_bytes())
        self.assertNotEqual(left.pop("handoff_sha256"), right.pop("handoff_sha256"))
        self.assertEqual(left, right)

    def test_existing_output_preserved(self):
        self.output.mkdir()
        existing = self.output / "marker"
        existing.write_bytes(b"do not touch")
        result = self.run_cli()
        self.assertEqual(result.returncode, 1)
        self.assertIn("output already exists", result.stderr)
        self.assertEqual(files(self.output), {"marker": b"do not touch"})

    def test_competing_output_preserved_even_if_empty(self):
        def race(staged, output):
            output.mkdir()
            publish(staged, output)

        err = StringIO()
        with patch("stickerexport.__main__.publish", race), redirect_stderr(err):
            self.assertEqual(main(self.args()), 1)
        self.assertTrue(self.output.is_dir())
        self.assertEqual(list(self.output.iterdir()), [])
        self.assertEqual(list(self.root.glob(".stickerexport-*")), [])

    def test_draft_blocks(self):
        self.data["packs"][0]["release"]["state"] = "draft"
        self.save()
        self.fail("release state must be ready_for_export")

    def test_already_exported_blocks(self):
        self.data["packs"][0]["release"] = {"state": "exported", "export_id": "exp_synth-badges",
                                             "exported_at": "2025-03-03T00:00:00Z"}
        self.save()
        self.fail("release state must be ready_for_export")

    def test_withdrawn_blocks(self):
        self.data["creators"][0]["opt_in"]["status"] = "withdrawn"
        self.save()
        self.fail("is not opted in")

    def test_expired_permission_blocks(self):
        self.data["sources"][0]["permission"]["expires_at"] = "2025-03-02T00:00:00Z"
        self.data["x_review"]["rights_sha256"] = sha({k: self.data[k] for k in ("creators", "sources")})
        self.save()
        self.fail("permission expired")

    def test_missing_approval_blocks(self):
        self.data["approvals"] = [x for x in self.data["approvals"] if x["type"] != "distribution"]
        self.save()
        self.fail("no current distribution approval")

    def test_latest_revocation_blocks_old_approval(self):
        approval = next(x for x in self.data["approvals"] if x["type"] == "distribution")
        self.data["approvals"].append({**approval, "id": "apr_synthetic-revocation",
                                      "decided_at": "2025-03-03T00:00:00Z", "decision": "revoked"})
        self.save()
        self.fail("latest: revoked")

    def test_future_approval_blocks(self):
        self.data["approvals"][0]["decided_at"] = "2099-03-03T00:00:00Z"
        self.save()
        self.fail("future approval decision")

    def test_dangling_ref(self):
        self.data["packs"][0]["items"][0]["artwork_revision_id"] = "art_nonexistent"
        self.save()
        self.fail("dangling_ref")

    def test_hash_mismatch_in_last_sticker(self):
        (self.assets / "spark.png").write_bytes((self.assets / "moon.png").read_bytes())
        self.fail("art_synth-spark-r1 ('spark.png'): SHA-256 mismatch")

    def test_missing_art(self):
        (self.assets / "spark.png").unlink()
        self.fail("No such file")

    def test_absolute_and_parent_paths(self):
        for unsafe, msg in [("/tmp/spark.png", "schema"), ("sub/../../spark.png", "escaping input path")]:
            with self.subTest(unsafe=unsafe):
                self.data["artwork_revisions"][0]["file_ref"] = unsafe
                self.save()
                self.fail(msg)

    def test_matching_bytes_in_symlink_outside_root_block(self):
        leaf = self.assets / "spark.png"
        outside = self.root / "outside.png"
        leaf.rename(outside)
        leaf.symlink_to(outside)
        self.fail("spark.png")

    def test_symlink_directory_blocks(self):
        outside = self.root / "outside"
        outside.mkdir()
        (self.assets / "spark.png").rename(outside / "spark.png")
        (self.assets / "sub").symlink_to(outside, target_is_directory=True)
        self.data["artwork_revisions"][0]["file_ref"] = "sub/spark.png"
        self.save()
        self.fail("sub/spark.png")

    def test_nonregular_input_blocks(self):
        leaf = self.assets / "spark.png"
        leaf.unlink()
        os.mkfifo(leaf)
        self.fail("not a regular file")

    def test_bad_png_with_matching_hash(self):
        leaf = self.assets / "spark.png"
        for bad, msg in [(b"data", "invalid PNG signature"), (b"\0" * 500_000, "under 500000 bytes"),
                         (png(zlib.compress(b""), size=407), "408×408"),
                         (png(zlib.compress(b""), other=chunk(b"acTL", b"\0" * 8)), "b'acTL'")]:
            with self.subTest(msg=msg):
                leaf.write_bytes(bad)
                self.data["artwork_revisions"][0]["sha256"] = hashlib.sha256(bad).hexdigest()
                self.save()
                self.fail(msg)

    def test_disallows_missing_provenance_and_modified_rights(self):
        review = self.data.pop("x_review")
        self.save()
        self.fail("handoff metadata")
        self.data["x_review"] = review
        self.data["creators"][0]["display_name"] = "Modified synthetic name"
        self.save()
        self.fail("rights SHA-256")


class PngTests(unittest.TestCase):
    def test_filtering_does_not_make_opaque_png_transparent(self):
        opaque = b"\0\0\0\xff" * SIZE
        up = b"\2" + b"\0" * (SIZE * 4)
        with self.assertRaisesRegex(ValueError, "transparency"):
            validate_png(png(zlib.compress(b"\0" + opaque + up * (SIZE - 1))))
        mixed = b"\0" * 4 + opaque[4:]
        validate_png(png(zlib.compress(b"\0" + mixed + up * (SIZE - 1))))

    def test_crc_trailing_and_decompression_errors(self):
        raw = (b"\0" + b"\0\0\0\xff" * (SIZE - 1) + b"\0" * 4) * SIZE
        good = png(zlib.compress(raw))
        self.assertIsNone(validate_png(good))
        bad = [(good[:-1] + bytes([good[-1] ^ 1]), "CRC"),
               (good + b"extra", "trailing"), (png(zlib.compress(raw + b"\0")), "oversized"),
               (png(zlib.compress(raw[:-1])), "truncated"),
               (png(zlib.compress(b"\5" + raw[1:])), "row filter"),
               (png(zlib.compress(b"\0" * len(raw))), "visible")]
        for image, msg in bad:
            with self.subTest(msg=msg), self.assertRaisesRegex(ValueError, msg):
                validate_png(image)
