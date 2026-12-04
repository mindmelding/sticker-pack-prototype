"""Exercise review from the same CLI used by reviewers."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from stickerdata.validate import validate

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples" / "review"
SEED = FIXTURES / "seed.json"
ROSTER = FIXTURES / "roles.json"
RIGHTS = FIXTURES / "mock-rights.json"
CAND = "cand_synth-sparks"
PACK = "pack_synth-sparks"
R1, R2 = "art_synth-sparks-r1", "art_synth-sparks-r2"
REF = "private://synthetic/tests/review"
AT = "2025-03-03T00:00:00Z"


class ReviewCLI(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.assets = self.root / "art"
        shutil.copytree(FIXTURES / "art", self.assets)
        self.log = self.root / "review.jsonl"
        self.tick = 0
        self.write("init", SEED, "--roles", ROSTER)

    def call(self, *args, rc=0):
        p = subprocess.run([sys.executable, "-m", "stickerreview", "--log", str(self.log),
                            "--assets", str(self.assets), *map(str, args)], cwd=ROOT,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, rc, p.stdout + p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        return p

    def write(self, *args, actor="ed-demo", rc=0, at=None):
        when = at or f"2025-03-02T12:00:{self.tick:02d}Z"
        self.tick += 1
        before = self.log.read_bytes() if self.log.exists() else b""
        p = self.call(*args, "--actor", actor, "--at", when, rc=rc)
        after = self.log.read_bytes()
        if rc:
            self.assertEqual(before, after)
        else:
            self.assertTrue(after.startswith(before))
            self.assertEqual(after.count(b"\n"), before.count(b"\n") + 1)
        return p

    def candidate(self, action, *args, version=1, **kwargs):
        return self.write("candidate", action, CAND, "--version", version, "--ref", REF, *args, **kwargs)

    def art(self, n, *, version=1, aid=None, ref=None, **kwargs):
        return self.write("art", aid or (R1 if n == 1 else R2), CAND, "--version", version,
                          "--revision", n, "--file", ref or f"sparks-r{n}.svg", **kwargs)

    def decide(self, role, *, revision=1, decision="approved", actor=None, digest=None, **kwargs):
        return self.write("decide", R1 if revision == 1 else R2, role, decision,
                          "--ref", REF, "--sha256", digest or self.digest(revision),
                          actor=actor or ("ed-demo" if role == "editor" else "dist-demo"), **kwargs)

    def digest(self, revision):
        return hashlib.sha256((self.assets / f"sparks-r{revision}.svg").read_bytes()).hexdigest()

    def pack(self, aid=R1):
        return self.write("pack", PACK, "--title", "Synthetic sparks", aid)

    def gate(self, rc=0, rights=RIGHTS, as_of=AT):
        result = self.call("gate", PACK, "--rights", rights, "--as-of", as_of, rc=rc)
        doc = json.loads(result.stdout)
        self.assertEqual(doc["eligible"], not rc)
        return doc

    def arrange(self, approve=True):
        self.candidate("accept")
        self.art(1)
        self.pack()
        if approve:
            self.decide("editor")
            self.decide("distribution")

    def test_selected_pack_validates_and_has_audit_head(self):
        self.arrange()
        report = self.gate()
        p = self.call("export", PACK, "--rights", RIGHTS)
        handoff = json.loads(p.stdout)
        self.assertEqual(validate(handoff, mode="production", pack_ids=[PACK]), [])
        self.assertEqual(handoff["packs"][0]["release"], {"state": "ready_for_export"})
        self.assertEqual(handoff["x_review"]["head"], report["head"])
        self.assertEqual(handoff["artwork_revisions"][0]["sha256"], self.digest(1))
        self.assertEqual(self.call("history").stdout.encode(), self.log.read_bytes())
        self.assertEqual(self.call("export", PACK, "--rights", RIGHTS).stdout, p.stdout)

    def test_rejection_blocks_and_reaccept_cannot_resurrect_decisions(self):
        self.arrange()
        self.candidate("reject")
        self.assertIn("rejected", self.gate(rc=1)["review"][0])
        self.assertIn("select the candidate", self.decide("editor", rc=1).stderr)
        self.candidate("accept")
        self.assertEqual(len(self.gate(rc=1)["stickerdata"]), 2)

    def test_clearance_hold_is_sticky_and_does_not_grant_rights(self):
        self.arrange()
        self.candidate("flag")
        self.assertIn("clearance_hold", " ".join(self.gate(rc=1)["review"]))
        self.assertIn("role cannot", self.candidate("resolve", rc=1).stderr)
        self.assertIn("flagged for clearance", self.candidate("accept", rc=1).stderr)
        self.candidate("resolve", actor="dist-demo")
        self.candidate("accept")
        self.assertEqual(len(self.gate(rc=1)["stickerdata"]), 2)
        self.decide("editor")
        self.decide("distribution")
        problems = " ".join(self.gate(rc=1, rights=SEED)["stickerdata"])
        self.assertIn("not opted in", problems)
        self.assertIn("permission is pending", problems)

    def test_only_exact_revision_counts_and_ids_cannot_be_reused(self):
        self.arrange()
        self.assertIn("already exists", self.art(2, aid=R1, rc=1).stderr)
        self.assertIn("immutable", self.art(1, aid="art_same-number", rc=1).stderr)
        self.art(2)
        self.pack(R2)
        issues = self.gate(rc=1)["stickerdata"]
        self.assertEqual(len(issues), 2)
        self.assertTrue(all(R2 in issue for issue in issues))
        self.assertIn("digest", self.decide("editor", revision=2, digest=self.digest(1), rc=1).stderr)
        self.decide("editor", revision=2)
        self.assertIn("distribution", self.gate(rc=1)["stickerdata"][0])

    def test_edit_requires_a_fresh_candidate_and_artwork_review(self):
        self.arrange()
        self.candidate("edit", "--title", "New synthetic title")
        self.assertIn("current version is 2", self.candidate("accept", rc=1).stderr)
        self.candidate("accept", version=2)
        self.assertIn("stale_artwork", self.gate(rc=1)["review"][0])
        self.assertIn("superseded", self.decide("editor", rc=1).stderr)
        self.art(2, version=2)
        self.pack(R2)
        self.decide("editor", revision=2)
        self.decide("distribution", revision=2)
        handoff = json.loads(self.call("export", PACK, "--rights", RIGHTS).stdout)
        self.assertEqual([a["id"] for a in handoff["artwork_revisions"]], [R2])
        self.assertEqual({a["artwork_revision_id"] for a in handoff["approvals"]}, {R2})

    def test_wrong_role_unknown_actor_revoke_and_same_instant_conflict(self):
        self.arrange(approve=False)
        self.assertIn("not assigned", self.decide("distribution", actor="ed-demo", rc=1).stderr)
        self.assertIn("unknown reviewer", self.decide("distribution", actor="unlisted", rc=1).stderr)
        self.decide("editor", at="2025-03-02T12:00:20Z")
        self.assertIn("distinct timestamps", self.decide("editor", decision="rejected", rc=1,
                                                        at="2025-03-02T13:00:20+01:00").stderr)
        self.decide("distribution", at="2025-03-02T12:00:20Z")
        self.gate()
        self.decide("distribution", decision="revoked", at="2025-03-02T12:00:21Z")
        self.assertIn("latest: revoked", self.gate(rc=1)["stickerdata"][0])
        failed = self.call("export", PACK, "--rights", RIGHTS, rc=1)
        self.assertEqual(failed.stdout, "")
        self.assertFalse(json.loads(failed.stderr)["eligible"])

    def test_asset_modification_and_escape_are_blocked(self):
        self.arrange()
        original = self.digest(1)
        asset = self.assets / "sparks-r1.svg"
        asset.write_text("changed")
        self.assertIn("asset_changed", self.gate(rc=1)["review"][0])
        self.assertIn("bytes changed", self.decide("editor", digest=original, rc=1).stderr)
        (self.assets / "escape.svg").symlink_to(FIXTURES / "art" / "sparks-r2.svg")
        self.assertIn("outside asset root", self.art(2, ref="escape.svg", rc=1).stderr)
        asset.unlink()
        self.assertIn("asset_unavailable", self.gate(rc=1)["review"][0])

    def test_current_permissions_override_seed_and_expire_at_boundary(self):
        self.arrange()
        current = json.loads(RIGHTS.read_text())
        path = self.root / "rights.json"
        permission = current["sources"][0]["permission"]
        permission["expires_at"] = AT
        path.write_text(json.dumps(current))
        self.gate(rights=path, as_of="2025-03-02T12:01:00Z")
        self.assertIn("permission expired", self.gate(rc=1, rights=path)["stickerdata"][0])
        permission["status"] = "revoked"
        path.write_text(json.dumps(current))
        self.assertIn("permission is revoked", self.gate(rc=1, rights=path)["stickerdata"][0])
        permission.update(status="granted", granted_at="2030-01-01T00:00:00Z")
        del permission["expires_at"]
        path.write_text(json.dumps(current))
        self.assertIn("future_grant", self.gate(rc=1, rights=path)["review"][0])
        current["sources"][0]["private_ref"] += "-different"
        path.write_text(json.dumps(current))
        self.assertIn("changed non-rights fields", self.call("gate", PACK, "--rights", path, rc=1).stderr)

    def test_rejects_invalid_evidence_and_noop_edits(self):
        self.assertIn("must change", self.candidate("edit", "--title", "Spark stack", rc=1).stderr)
        evidence = self.root / "bad-evidence.json"
        evidence.write_text('[{"source_id":"src_missing"}]')
        self.assertIn("dangling_ref", self.candidate("edit", "--evidence", evidence, rc=1).stderr)

    def test_chain_detects_line_edit_and_torn_append(self):
        self.arrange()
        original = self.log.read_bytes()
        self.log.write_bytes(original.replace(b'"action":"accept"', b'"action":"reject"', 1))
        p = self.call("history", rc=1)
        self.assertEqual(p.stdout, "")
        self.assertIn("log line 2: event hash mismatch", p.stderr)
        self.log.write_bytes(original + b'{"format":')
        self.assertIn("incomplete event", self.call("status", rc=1).stderr)

    def test_lock_serializes_concurrent_writers(self):
        self.arrange(approve=False)

        def decide(role, actor):
            return self.call("decide", R1, role, "approved", "--actor", actor, "--at", AT,
                             "--sha256", self.digest(1), "--ref", REF)

        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(decide, "editor", "ed-demo")
            b = pool.submit(decide, "distribution", "dist-demo")
        self.assertEqual({json.loads(a.result().stdout)["seq"], json.loads(b.result().stdout)["seq"]}, {5, 6})
        self.gate()
        self.assertIn("future_history", self.gate(rc=1, as_of="2025-03-02T12:01:00Z")["review"][0])
