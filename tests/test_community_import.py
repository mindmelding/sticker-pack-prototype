import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

from communityimport import ImportFailure, import_community, load_input
from communityimport.core import canonical_url

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EX = os.path.join(ROOT, "examples", "community")
AS_OF = "2025-06-01T00:00:00Z"


def fixture():
    return load_input(os.path.join(EX, "synthetic.json"))


def run(auth, items):
    return import_community(auth, items, as_of=AS_OF)


def item(**kw):
    d = {"provider": "reddit", "url": "https://www.reddit.com/r/d/comments/t1/x/",
         "approval": {"status": "granted", "scope": ["preview_only"], "granted_at": "2025-02-01T00:00:00Z",
                      "evidence_ref": "private://consent/t-001", "approver_role": "creator"}}
    d.update(kw)
    return d


class Fixture(unittest.TestCase):
    def setUp(self):
        self.out = run(*fixture())

    def test_summary(self):
        self.assertEqual(self.out["report"]["errors"], [])
        self.assertEqual(len(self.out["sources"]), 3)
        self.assertEqual(len(self.out["report"]["held"]), 2)  # youtube pending, export without approval
        self.assertEqual(len(self.out["report"]["refused"]), 2)  # denied; provider not authorized

    def test_same_thread_merged_distinct_threads_not(self):
        reddit = [s for s in self.out["sources"] if s["x_community"]["provider"] == "reddit"]
        self.assertEqual(len(reddit), 2)
        merged = [s for s in reddit if s["x_community"]["topic_id"] == "abc123"][0]
        self.assertEqual(merged["x_community"]["reference_count"], 2)
        self.assertEqual(merged["x_community"]["post_ids"], ["def456"])
        self.assertEqual(self.out["report"]["duplicates_merged"], 1)
        self.assertNotEqual(*[s["id"] for s in reddit])

    def test_tracking_stripped_and_lineage(self):
        s = [s for s in self.out["sources"] if s["x_community"].get("topic_id") == "abc123"][0]
        self.assertEqual(s["url"], "https://reddit.com/r/demo/comments/abc123")
        self.assertEqual(s["x_community"]["independent_lineage_ids"], ["lin-1"])

    def test_moderator_flagged(self):
        s = [s for s in self.out["sources"] if s["x_community"].get("topic_id") == "zzz999"][0]
        self.assertIn("moderator_or_creator_approval_does_not_override_platform_terms", s["x_community"]["review_reasons"])

    def test_export_uses_private_ref_and_scope(self):
        s = [s for s in self.out["sources"] if s["x_community"]["provider"] == "discourse"][0]
        self.assertEqual(s["private_ref"], "private://exports/demo-forum-thread-7")
        self.assertEqual(s["permission"]["scope"], ["sticker_pack"])
        self.assertEqual(s["x_community"]["source_type"], "community_approved_export")
        self.assertEqual(s["x_community"]["topic_id"], "7")

    def test_no_content_echoed(self):
        blob = json.dumps(self.out)
        for bad in ("MUST NOT APPEAR", "den777", "demo-dm-1", "elsewhere.example.net"):
            self.assertNotIn(bad, blob)
        self.assertEqual(self.out["report"]["omitted"]["content_fields"], 2)

    def test_deterministic(self):
        a = json.dumps(run(*fixture()), sort_keys=True)
        auth, items = fixture()
        b = run(auth, list(reversed(items)))
        self.assertEqual([s["id"] for s in b["sources"]], [s["id"] for s in self.out["sources"]])

    def test_sources_fit_contract_shape(self):
        allowed = {"id", "creator_id", "kind", "url", "private_ref", "captured_at", "duration_s", "permission", "x_community"}
        for s in self.out["sources"]:
            self.assertLessEqual(set(s), allowed)
            self.assertEqual(s["kind"], "post")
            self.assertEqual(s["permission"]["status"], "granted")
            self.assertTrue(s["id"].startswith("src_") and 7 <= len(s["id"]) <= 44)

    def test_contract_validator(self):
        from stickerdata.validate import validate
        data = {"schema_version": "1.0", "creators": [{"id": "cr_demo-creator", "display_name": "Demo", "opt_in": {"status": "opted_in", "recorded_at": "2025-01-01T00:00:00Z", "evidence_ref": "private://consent/demo-auth-001"}}],
                "sources": self.out["sources"], "candidates": [], "artwork_revisions": [], "approvals": [], "packs": []}
        issues = [i for i in validate(data) if i.code in ("schema", "source_locator", "duplicate_id", "time_range")]
        self.assertEqual(issues, [], issues)


class Fail(unittest.TestCase):
    def codes(self, items, auth=None):
        a = auth or fixture()[0]
        return [e["code"] for e in run(a, items)["report"]["errors"]]

    def test_bad_urls(self):
        bad = {"http://www.reddit.com/r/d/comments/t1/x": "url_not_https",
               "https://user:pw@www.reddit.com/r/d/comments/t1/": "url_userinfo_or_host",
               "https://127.0.0.1/x": "url_host_private_or_ip", "https://localhost/x": "url_host_private_or_ip",
               "https://bit.ly/abc": "url_shortener_ambiguous",
               "https://elsewhere.example.net/a?access_token=1": "url_secret_param",
               "https://example.net:8443/a": "url_port", "https://example.net/a b": "url_invalid",
               "https://example.net/a": "url_provider_mismatch", "": "url_invalid"}
        for u, c in bad.items():
            kw = {"provider": "other"} if c == "url_secret_param" else {}
            self.assertEqual(self.codes([item(url=u, **kw)]), [c], u)

    def test_errors_emit_nothing_and_no_values(self):
        out = run(fixture()[0], [item(), item(url="http://SECRETHOST.example/x")])
        self.assertEqual(out["sources"], [])
        self.assertNotIn("SECRETHOST", json.dumps(out))

    def test_ambiguous_permission(self):
        for ap in ({"status": "maybe"}, {"status": "granted", "scope": ["everything"]},
                   {"status": "granted", "granted_at": "yesterday"}, {"status": "granted", "evidence_ref": "https://x"},
                   {"status": "granted", "surprise": 1}, "granted", {"status": "granted", "approver_role": "fan"}):
            self.assertTrue(self.codes([item(approval=ap)]), ap)

    def test_unknown_fields_and_origin(self):
        self.assertEqual(self.codes([item(oops=1)]), ["unknown_field"])
        self.assertEqual(self.codes([item(origin="crawl")]), ["origin_invalid"])
        self.assertEqual(self.codes([item(origin="approved_export")]), ["private_ref_required"])
        self.assertEqual(self.codes([item(private_ref="private://a/b/c")]), ["external_needs_url_only"])
        self.assertEqual(self.codes(["str"]), ["item_not_object"])

    def test_lineage_conflict(self):
        self.assertEqual(self.codes([item(lineage={"topic_id": "other"})]), ["lineage_url_conflict"])

    def test_bad_authorization_fails_whole_run(self):
        base = fixture()[0]
        for k, v in (("status", "pending"), ("scope", []), ("evidence_ref", "http://x"), ("allowed_providers", []),
                     ("expires_at", "2025-01-02T00:00:00Z"), ("creator_id", "bob")):
            a = copy.deepcopy(base)
            a[k] = v
            with self.assertRaises(ImportFailure, msg=k):
                run(a, [item()])
        with self.assertRaises(ImportFailure):
            run(None, [item()])
        with self.assertRaises(ImportFailure):
            import_community(base, [], as_of="soon")


class Gating(unittest.TestCase):
    def one(self, it, auth=None):
        out = run(auth or fixture()[0], [it])
        return out

    def test_pending_denied_revoked(self):
        self.assertEqual(self.one(item(approval={"status": "pending"}))["report"]["held"][0]["reasons"], ["permission_pending"])
        for st in ("denied", "revoked"):
            o = self.one(item(approval={"status": st}))
            self.assertEqual(o["report"]["refused"][0]["reasons"], ["permission_" + st])
            self.assertEqual(o["sources"], [])

    def test_missing_approval_held_not_inherited(self):
        o = self.one({"provider": "reddit", "url": "https://reddit.com/r/d/comments/t1/x"})
        self.assertEqual(o["report"]["held"][0]["reasons"], ["approval_missing"])

    def test_missing_evidence_held(self):
        ap = item()["approval"]
        del ap["evidence_ref"]
        self.assertIn("approval_evidence_missing", self.one(item(approval=ap))["report"]["held"][0]["reasons"])

    def test_platform_terms_required_even_if_moderator_approves(self):
        a = copy.deepcopy(fixture()[0])
        a["platform_terms_refs"] = {}
        ap = item()["approval"]
        ap["approver_role"] = "moderator"
        o = self.one(item(approval=ap), a)
        self.assertEqual(o["report"]["held"][0]["reasons"], ["platform_terms_unreviewed"])
        o = self.one(item(approval=ap, platform_terms_ref="private://terms/item-1"), a)
        self.assertEqual(len(o["sources"]), 1)

    def test_provider_not_authorized_refused(self):
        a = copy.deepcopy(fixture()[0])
        a["allowed_providers"] = ["youtube"]
        self.assertEqual(self.one(item(), a)["report"]["refused"][0]["reasons"], ["provider_not_authorized"])

    def test_scope_cannot_exceed_authorization(self):
        a = copy.deepcopy(fixture()[0])
        a["scope"] = ["preview_only"]
        ap = item()["approval"]
        ap["scope"] = ["sticker_pack"]
        self.assertEqual(self.one(item(approval=ap), a)["report"]["refused"][0]["reasons"], ["scope_outside_authorization"])

    def test_creator_mismatch_refused(self):
        o = self.one(item(creator_id="cr_someone-else"))
        self.assertEqual(o["report"]["refused"][0]["reasons"], ["creator_outside_authorization"])

    def test_expired_item_refused(self):
        ap = item()["approval"]
        ap["expires_at"] = "2025-03-01T00:00:00Z"
        self.assertEqual(self.one(item(approval=ap))["report"]["refused"][0]["reasons"], ["approval_expired"])

    def test_future_grant_held(self):
        ap = item()["approval"]
        ap["granted_at"] = "2026-01-01T00:00:00Z"
        self.assertEqual(self.one(item(approval=ap))["report"]["held"][0]["reasons"], ["approval_not_yet_valid"])

    def test_duplicate_conflict_most_restrictive(self):
        denied = item(url="https://reddit.com/r/d/comments/t1/x/c9", approval={"status": "revoked"})
        o = self.one_list([item(), denied])
        self.assertEqual(o["sources"], [])
        self.assertIn("duplicate_permission_conflict", o["report"]["refused"][0]["reasons"])

    def one_list(self, items):
        return run(fixture()[0], items)

    def test_same_text_different_provider_or_creator_not_merged(self):
        a = copy.deepcopy(fixture()[0])
        a["allowed_providers"].append("other")
        o = run(a, [item(), item(provider="discourse", url="https://forum.example.org/t/x/t1")])
        self.assertEqual(len(o["sources"]), 2)

    def test_shared_lineage_across_threads_kept_separate(self):
        lin = {"independent_lineage_id": "lin-x"}
        o = self.one_list([item(lineage=lin), item(url="https://reddit.com/r/e/comments/t2/y", lineage=lin)])
        self.assertEqual(len(o["sources"]), 2)
        self.assertEqual({s["x_community"]["independent_lineage_ids"][0] for s in o["sources"]}, {"lin-x"})


class Urls(unittest.TestCase):
    def test_canonical(self):
        self.assertEqual(canonical_url("https://WWW.Example.org:443/a//b/?utm_x=1&z=2&a=1")[0], "https://example.org/a/b?a=1&z=2")
        self.assertEqual(canonical_url("https://youtube.com/watch?v=V1&feature=x&lc=C", "youtube"),
                         ("https://youtube.com/watch?v=V1", "V1", "C"))
        self.assertEqual(canonical_url("https://forum.example.org/t/slug/12/4", "discourse")[1:], ("12", "4"))


class Cli(unittest.TestCase):
    def cli(self, *args):
        return subprocess.run([sys.executable, "-m", "communityimport", *args, "--as-of", AS_OF], cwd=ROOT,
                              capture_output=True, text=True)

    def test_json_and_deterministic(self):
        a = self.cli(os.path.join(EX, "synthetic.json"))
        b = self.cli(os.path.join(EX, "synthetic.json"))
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertEqual(a.stdout, b.stdout)
        self.assertEqual(len(json.loads(a.stdout)["sources"]), 3)

    def test_permalink_list(self):
        r = self.cli(os.path.join(EX, "permalinks.txt"), "--authorization", os.path.join(EX, "permalinks.authorization.json"))
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(len(out["sources"]), 1)  # reddit; youtube has no platform-terms review
        self.assertEqual(out["report"]["held"][0]["reasons"], ["platform_terms_unreviewed"])

    def test_permalink_list_without_authorization_fails_closed(self):
        r = self.cli(os.path.join(EX, "permalinks.txt"))
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")
        self.assertIn("authorization_missing", r.stderr)

    def test_jsonl_and_safe_errors(self):
        auth, items = fixture()
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.jsonl")
            with open(p, "w") as f:
                f.write(json.dumps({"authorization": auth}) + "\n")
                f.write(json.dumps(item(url="http://LEAKME.example/x")) + "\n")
            r = self.cli(p)
            self.assertEqual(r.returncode, 1)
            self.assertNotIn("LEAKME", r.stdout + r.stderr)
            with open(p, "w") as f:
                f.write("{not json LEAKME\n")
            r = self.cli(p)
            self.assertEqual(r.returncode, 2)
            self.assertNotIn("LEAKME", r.stdout + r.stderr)

    def test_missing_file(self):
        r = self.cli("/nonexistent/file.json")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("nonexistent", r.stderr)


if __name__ == "__main__":
    unittest.main()
