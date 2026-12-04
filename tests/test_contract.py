import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from stickerdata import validate  # noqa: E402

BASE = json.loads((ROOT / "examples" / "two-creators.json").read_text())


def find(data, coll, rid):
    return next(r for r in data[coll] if r["id"] == rid)


class Base(unittest.TestCase):
    def data(self):
        return copy.deepcopy(BASE)

    def codes(self, d, **kw):
        return [i.code for i in validate(d, **kw)]

    def assertFails(self, d, code, record, **kw):
        issues = validate(d, **kw)
        hit = [i for i in issues if i.code == code and record in i.record]
        self.assertTrue(hit, f"expected {code} on {record}; got {[str(i) for i in issues]}")
        return hit


class Accepts(Base):
    def test_fixture_valid_as_draft(self):
        self.assertEqual(validate(self.data()), [])

    def test_two_distinct_creators_each_exportable(self):
        d = self.data()
        self.assertEqual(len({p["creator_id"] for p in d["packs"]}), 3)
        self.assertEqual(validate(d, mode="production", pack_ids=["pack_ember-vol1", "pack_juniper-vol1"]), [])

    def test_draft_pack_may_have_incomplete_clearance(self):
        self.assertEqual(validate(self.data(), mode="draft"), [])

    def test_production_rejects_incomplete_draft_pack(self):
        self.assertFails(self.data(), "not_exportable", "pack_pal-draft", mode="production")

    def test_no_creator_specific_fields(self):
        text = (ROOT / "schema" / "sticker-data.schema.json").read_text().lower()
        self.assertNotIn("theo", text)

    def test_private_evidence_never_embedded(self):
        # evidence is only ever an opaque private:// pointer; no free-text evidence field names exist
        schema = json.loads((ROOT / "schema" / "sticker-data.schema.json").read_text())
        names = set()

        def walk(n):
            if isinstance(n, dict):
                names.update(n.get("properties", {}))
                for v in n.values():
                    walk(v)
            elif isinstance(n, list):
                for v in n:
                    walk(v)
        walk(schema)
        for banned in ("transcript", "email", "quote", "text", "legal_name"):
            self.assertFalse([k for k in names if banned in k], banned)


class Structure(Base):
    def test_bad_ids(self):
        for coll, rid, bad in [("creators", "cr_ember-fox", "Ember Fox"), ("sources", "src_ember-video-1", "src_UP"),
                               ("packs", "pack_ember-vol1", "cr_ember-vol1"), ("approvals", "apr_ember-wave-r1-ed", "apr_")]:
            d = self.data()
            find(d, coll, rid)["id"] = bad
            self.assertIn("schema", self.codes(d), bad)

    def test_bad_timestamp_formats(self):
        for bad in ("2025-02-30T10:00:00Z", "2025-02-01 10:00:00", "2025-02-01T10:00:00"):
            d = self.data()
            find(d, "approvals", "apr_ember-wave-r2-ed")["decided_at"] = bad
            self.assertFails(d, "schema", "decided_at")

    def test_unknown_field_rejected_but_x_extension_allowed(self):
        d = self.data()
        d["creators"][0]["x_note"] = "ok"
        self.assertEqual(validate(d), [])
        d["creators"][0]["nickname"] = "nope"
        self.assertFails(d, "schema", "creators[0]")

    def test_private_ref_must_be_pointer(self):
        d = self.data()
        find(d, "sources", "src_juniper-stream-1")["private_ref"] = "she said something private"
        self.assertIn("schema", self.codes(d))

    def test_enum_and_missing_field(self):
        d = self.data()
        find(d, "approvals", "apr_ember-wave-r2-ed")["type"] = "legal"
        del d["packs"][0]["release"]
        self.assertEqual(self.codes(d).count("schema"), 2)


class Relations(Base):
    def test_duplicate_id(self):
        d = self.data()
        d["creators"].append(copy.deepcopy(d["creators"][0]))
        self.assertFails(d, "duplicate_id", "cr_ember-fox")

    def test_dangling_references(self):
        cases = [("sources", "src_ember-video-1", "creator_id", "cr_ghost"),
                 ("candidates", "cand_ember-wave", "creator_id", "cr_ghost"),
                 ("artwork_revisions", "art_ember-wave-r1", "candidate_id", "cand_ghost"),
                 ("approvals", "apr_ember-wave-r1-ed", "artwork_revision_id", "art_ghost"),
                 ("packs", "pack_ember-vol1", "creator_id", "cr_ghost")]
        for coll, rid, field, val in cases:
            d = self.data()
            find(d, coll, rid)[field] = val
            self.assertFails(d, "dangling_ref", rid)

    def test_dangling_evidence_and_pack_item(self):
        d = self.data()
        find(d, "candidates", "cand_ember-wave")["evidence"][0]["source_id"] = "src_ghost"
        self.assertFails(d, "dangling_ref", "cand_ember-wave.evidence[0]")
        d = self.data()
        d["packs"][0]["items"][0]["artwork_revision_id"] = "art_ghost"
        self.assertFails(d, "dangling_ref", "pack_ember-vol1.items[position=1]")

    def test_cross_creator_candidate_source(self):
        d = self.data()
        find(d, "candidates", "cand_ember-wave")["evidence"][0]["source_id"] = "src_juniper-post-1"
        self.assertFails(d, "cross_creator", "cand_ember-wave.evidence[0]")

    def test_cross_creator_pack_item(self):
        d = self.data()
        d["packs"][1]["items"].append({"position": 2, "candidate_id": "cand_ember-laugh", "artwork_revision_id": "art_ember-laugh-r1"})
        hit = self.assertFails(d, "cross_creator", "pack_juniper-vol1")
        self.assertIn("cr_ember-fox", hit[0].message)

    def test_artwork_must_belong_to_item_candidate(self):
        d = self.data()
        d["packs"][0]["items"][1]["artwork_revision_id"] = "art_ember-wave-r1"
        self.assertFails(d, "revision_mismatch", "pack_ember-vol1")

    def test_duplicate_ordering(self):
        d = self.data()
        d["packs"][0]["items"][1]["position"] = 1
        self.assertFails(d, "duplicate_position", "pack_ember-vol1")

    def test_position_gap(self):
        d = self.data()
        d["packs"][0]["items"][1]["position"] = 3
        self.assertFails(d, "position_gap", "pack_ember-vol1")

    def test_duplicate_candidate_in_pack(self):
        d = self.data()
        d["packs"][0]["items"][1].update(candidate_id="cand_ember-wave", artwork_revision_id="art_ember-wave-r1")
        self.assertFails(d, "duplicate_item", "pack_ember-vol1")

    def test_duplicate_revision_number(self):
        d = self.data()
        find(d, "artwork_revisions", "art_ember-wave-r2")["revision"] = 1
        self.assertFails(d, "duplicate_revision", "art_ember-wave-r2")

    def test_invalid_time_ranges(self):
        def ev(d):
            return find(d, "candidates", "cand_ember-wave")["evidence"][0]
        for patch in ({"start_s": 15, "end_s": 15}, {"start_s": 20, "end_s": 10}, {"end_s": 9999}):
            d = self.data()
            ev(d).update(patch)
            self.assertFails(d, "time_range", "cand_ember-wave.evidence[0]")
        d = self.data()
        del ev(d)["end_s"]
        self.assertFails(d, "time_range", "cand_ember-wave.evidence[0]")

    def test_approval_before_artwork_exists(self):
        d = self.data()
        find(d, "approvals", "apr_ember-wave-r2-ed")["decided_at"] = "2025-01-01T00:00:00Z"
        self.assertFails(d, "time_range", "apr_ember-wave-r2-ed")

    def test_permission_expiry_before_grant(self):
        d = self.data()
        find(d, "sources", "src_ember-video-1")["permission"]["expires_at"] = "2024-01-01T00:00:00Z"
        self.assertFails(d, "time_range", "src_ember-video-1")

    def test_source_needs_locator(self):
        d = self.data()
        del find(d, "sources", "src_ember-video-1")["url"]
        self.assertFails(d, "source_locator", "src_ember-video-1")

    def test_export_fields(self):
        d = self.data()
        del d["packs"][0]["release"]["export_id"]
        self.assertFails(d, "export_fields", "pack_ember-vol1")
        d = self.data()
        d["packs"][1]["release"]["export_id"] = "exp_early-1"
        self.assertFails(d, "export_fields", "pack_juniper-vol1")


class ProductionGate(Base):
    P = "pack_juniper-vol1"

    def gate(self, d, needle):
        hit = self.assertFails(d, "not_exportable", self.P, mode="production", pack_ids=[self.P])
        self.assertTrue(any(needle in h.message for h in hit), [h.message for h in hit])

    def test_ready_state_alone_does_not_bypass_gate_in_draft_mode(self):
        d = self.data()
        find(d, "sources", "src_juniper-post-1")["permission"]["status"] = "revoked"
        self.assertFails(d, "not_exportable", self.P)  # default draft mode

    def test_source_permission_states(self):
        for st in ("pending", "denied", "revoked"):
            d = self.data()
            find(d, "sources", "src_juniper-post-1")["permission"]["status"] = st
            self.gate(d, f"permission is {st}")

    def test_every_evidence_source_is_checked(self):
        d = self.data()
        find(d, "sources", "src_juniper-stream-1")["permission"]["status"] = "pending"
        self.gate(d, "src_juniper-stream-1")

    def test_permission_scope_expiry_and_evidence(self):
        d = self.data()
        find(d, "sources", "src_juniper-post-1")["permission"]["scope"] = ["preview_only"]
        self.gate(d, "scope")
        d = self.data()
        find(d, "sources", "src_juniper-post-1")["permission"]["expires_at"] = "2025-06-01T00:00:00Z"
        self.gate(d, "expired")
        d = self.data()
        del find(d, "sources", "src_juniper-post-1")["permission"]["evidence_ref"]
        self.gate(d, "evidence_ref")

    def test_creator_not_opted_in(self):
        for st in ("pending", "withdrawn"):
            d = self.data()
            find(d, "creators", "cr_juniper-lane")["opt_in"] = {"status": st}
            self.gate(d, "not opted in")

    def test_missing_approval_types(self):
        for typ, gone in (("editor", "apr_juniper-shrug-r1-ed"), ("distribution", "apr_juniper-shrug-r1-di")):
            d = self.data()
            d["approvals"] = [a for a in d["approvals"] if a["id"] != gone]
            self.gate(d, f"no current {typ} approval")

    def test_approval_for_other_revision_does_not_count(self):
        d = self.data()
        # Ember wave r2 is in the pack; r1 only has an editor approval, and r2 loses its own
        d["packs"][0]["items"][0]["artwork_revision_id"] = "art_ember-wave-r1"
        hit = self.assertFails(d, "not_exportable", "pack_ember-vol1")
        self.assertTrue(any("art_ember-wave-r1" in h.message and "distribution" in h.message for h in hit))

    def test_new_revision_invalidates_approval(self):
        d = self.data()
        d["artwork_revisions"].append({"id": "art_juniper-shrug-r2", "candidate_id": "cand_juniper-shrug", "revision": 2,
                                       "sha256": "0" * 64, "created_at": "2025-04-01T00:00:00Z"})
        find(d, "packs", self.P)["items"][0]["artwork_revision_id"] = "art_juniper-shrug-r2"
        self.gate(d, "art_juniper-shrug-r2")

    def test_latest_decision_wins(self):
        for dec in ("revoked", "rejected", "changes_requested"):
            d = self.data()
            d["approvals"].append({"id": "apr_late-1", "artwork_revision_id": "art_juniper-shrug-r1", "type": "distribution",
                                   "decision": dec, "approver": "rel-bo", "decided_at": "2025-03-01T00:00:00Z"})
            self.gate(d, dec)
        d = self.data()  # an older rejection is superseded by a newer approval
        d["approvals"].append({"id": "apr_early-1", "artwork_revision_id": "art_juniper-shrug-r1", "type": "distribution",
                               "decision": "rejected", "approver": "rel-bo", "decided_at": "2025-02-02T00:00:00Z"})
        self.assertEqual(validate(d, mode="production", pack_ids=[self.P]), [])

    def test_same_timestamp_conflict_is_not_approved(self):
        d = self.data()
        d["approvals"].append({"id": "apr_tie-1", "artwork_revision_id": "art_juniper-shrug-r1", "type": "editor",
                               "decision": "rejected", "approver": "ed-cy", "decided_at": "2025-02-02T10:00:00Z"})
        self.gate(d, "editor")

    def test_editor_and_distribution_must_be_separate_people(self):
        d = self.data()
        find(d, "approvals", "apr_juniper-shrug-r1-di")["approver"] = "ed-cy"
        self.gate(d, "share an approver")

    def test_empty_pack_not_exportable(self):
        d = self.data()
        find(d, "packs", self.P)["items"] = []
        self.gate(d, "no items")

    def test_exported_pack_uses_export_time_for_expiry(self):
        d = self.data()
        find(d, "sources", "src_ember-video-1")["permission"]["expires_at"] = "2025-02-15T00:00:00Z"
        self.assertFails(d, "not_exportable", "pack_ember-vol1")  # expired before 2025-03-01 export

    def test_failure_messages_name_records(self):
        d = self.data()
        find(d, "sources", "src_juniper-post-1")["permission"]["status"] = "pending"
        msg = str(validate(d, mode="production", pack_ids=[self.P])[0])
        for token in (self.P, "item 1", "cand_juniper-shrug", "src_juniper-post-1"):
            self.assertIn(token, msg)

    def test_unknown_requested_pack(self):
        self.assertFails(self.data(), "dangling_ref", "pack_nope", mode="production", pack_ids=["pack_nope"])


class Versioning(Base):
    def test_newer_minor_tolerates_unknown_fields(self):
        d = self.data()
        d["schema_version"] = "1.7"
        d["creators"][0]["future_field"] = 1
        self.assertEqual(validate(d), [])

    def test_newer_minor_still_enforces_known_rules(self):
        d = self.data()
        d["schema_version"] = "1.7"
        d["packs"][0]["items"][1]["position"] = 1
        self.assertIn("duplicate_position", self.codes(d))

    def test_same_minor_rejects_unknown_fields(self):
        d = self.data()
        d["creators"][0]["future_field"] = 1
        self.assertIn("schema", self.codes(d))

    def test_unsupported_major_and_malformed(self):
        for v in ("2.0", "abc", None):
            d = self.data()
            d["schema_version"] = v
            self.assertIn(self.codes(d)[0], ("version", "schema"))
        d = self.data()
        d["schema_version"] = "2.0"
        self.assertEqual(self.codes(d), ["version"])

    def test_older_minor_accepted(self):
        d = self.data()
        d["schema_version"] = "1.0"
        self.assertEqual(validate(d), [])


class Cli(Base):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-m", "stickerdata", *args], cwd=ROOT, capture_output=True, text=True)

    def test_exit_codes(self):
        ex = "examples/two-creators.json"
        self.assertEqual(self.run_cli(ex).returncode, 0)
        r = self.run_cli("--production", ex)
        self.assertEqual(r.returncode, 1)
        self.assertIn("pack_pal-draft", r.stdout)
        self.assertEqual(self.run_cli("--production", "--pack", "pack_ember-vol1", ex).returncode, 0)


class JsonSchemaParity(Base):
    """If the optional `jsonschema` package exists, the real validator agrees on the fixture."""
    def test_parity(self):
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema not installed (optional)")
        schema = json.loads((ROOT / "schema" / "sticker-data.schema.json").read_text())
        jsonschema.validate(self.data(), schema)
        d = self.data()
        d["creators"][0]["id"] = "BAD"
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(d, schema)


if __name__ == "__main__":
    unittest.main()
