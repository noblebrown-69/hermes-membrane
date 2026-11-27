import json
import os
import threading
import unittest
from datetime import datetime, timezone

from helpers import CLEAN, FakeHindsight, TmpCase, bridge, config, scanner


def row(text, when="2030-01-02T10:00:00Z"):
    return {"text": text, "created_at": when}


class IngestTests(TmpCase):
    def test_clean_note_retained_and_moved(self):
        self.note("ops.md", CLEAN)
        fake = FakeHindsight()
        res = bridge.ingest(self.cfg, fake)
        self.assertEqual(res["counts"]["retained"], 1)
        self.assertIn("shared-memory", fake.banks)  # created on first ingest
        item = fake.retained[0]["items"][0]
        self.assertIn("source:membrane", item["tags"])
        self.assertEqual(item["metadata"]["author"], "test-assistant")
        self.assertTrue((self.base / "processed" / "ops.md").exists())
        self.assertFalse((self.base / "inbox" / "ops.md").exists())
        state = json.loads((self.base / "state" / "ingested.json").read_text())
        self.assertEqual(len(state["items"]), 1)

    def test_secret_rejected_with_sidecar_not_retained(self):
        self.note("leak.md", "deploy notes\napi_key: abcdef123456")
        fake = FakeHindsight()
        res = bridge.ingest(self.cfg, fake)
        self.assertEqual(res["counts"], {**res["counts"], "rejected": 1, "retained": 0})
        self.assertEqual(fake.retained, [])
        self.assertEqual((self.base / "rejected" / "leak.md.reason.txt").read_text().strip(), "secrets")

    def test_medical_and_pii_rejected(self):
        self.note("a.md", "Checkup: BP 130/85")
        self.note("b.md", "Reach me at person@example.org")
        fake = FakeHindsight()
        res = bridge.ingest(self.cfg, fake)
        reasons = sorted(e["reason"] for e in res["events"] if e["action"] == "rejected")
        self.assertEqual(reasons, ["medical", "pii-contact"])
        self.assertEqual(fake.retained, [])

    def test_duplicate_content_different_filename_skipped(self):
        self.note("one.md", CLEAN)
        fake = FakeHindsight()
        bridge.ingest(self.cfg, fake)
        self.note("two-copy.md", CLEAN.replace("\n", "\r\n"))
        res = bridge.ingest(self.cfg, fake)
        self.assertEqual(res["counts"]["duplicate"], 1)
        self.assertEqual(len(fake.retained), 1)
        self.assertTrue((self.base / "processed" / "two-copy.md").exists())

    def test_duplicate_within_one_run(self):
        self.note("a.md", CLEAN)
        self.note("b.md", CLEAN)
        fake = FakeHindsight()
        res = bridge.ingest(self.cfg, fake)
        self.assertEqual((res["counts"]["retained"], res["counts"]["duplicate"]), (1, 1))

    def test_dry_run_touches_nothing(self):
        self.note("ops.md", CLEAN)
        self.note("bad.md", "password: x")
        res = bridge.ingest(self.cfg, None, dry_run=True)
        self.assertEqual((res["counts"]["would_retain"], res["counts"]["rejected"]), (1, 1))
        self.assertTrue((self.base / "inbox" / "ops.md").exists())
        self.assertTrue((self.base / "inbox" / "bad.md").exists())
        self.assertFalse((self.base / "state" / "ingested.json").exists())
        self.assertFalse((self.base / "state" / "last_run.json").exists())
        self.assertFalse((self.base / "state" / ".membrane.lock").exists())

    def test_symlink_rejected_target_untouched(self):
        target = self.tmp / "outside.md"
        target.write_text(CLEAN)
        os.symlink(target, self.base / "inbox" / "link.md")
        fake = FakeHindsight()
        res = bridge.ingest(self.cfg, fake)
        self.assertEqual(res["events"][0]["reason"], "unsafe-path:symlink")
        self.assertTrue(target.exists())
        self.assertEqual(target.read_text(), CLEAN)
        self.assertTrue((self.base / "rejected" / "link.md").is_symlink())
        self.assertEqual(fake.retained, [])

    def test_too_large_and_non_utf8_rejected(self):
        cfg = config.load_config(overrides={"base_dir": str(self.base), "max_file_bytes": 100}, environ={})
        self.note("big.md", "x" * 500)
        (self.base / "inbox" / "bin.md").write_bytes(b"\xff\xfe\x00bad")
        res = bridge.ingest(cfg, FakeHindsight())
        reasons = sorted(e["reason"].split(" ")[0] for e in res["events"] if e["action"] == "rejected")
        self.assertEqual(reasons, ["not-utf8", "too-large"])

    def test_invalid_declared_sensitivity_rejected(self):
        self.note("p2.md", "---\nsensitivity: P2\n---\nfine text here")
        res = bridge.ingest(self.cfg, FakeHindsight())
        self.assertTrue(res["events"][0]["reason"].startswith("invalid-sensitivity"))

    def test_json_note_and_ignored_entries(self):
        (self.base / "inbox" / "n.json").write_text(json.dumps({"content": "Cache size set to 4 GB.",
                                                                "author": "cli-assistant"}))
        (self.base / "inbox" / ".hidden.md").write_text("x")
        (self.base / "inbox" / "photo.png").write_bytes(b"\x89PNG")
        (self.base / "inbox" / "sub").mkdir()
        fake = FakeHindsight()
        res = bridge.ingest(self.cfg, fake)
        self.assertEqual(res["counts"]["retained"], 1)
        self.assertEqual(res["counts"]["ignored"], 3)
        self.assertEqual(fake.retained[0]["items"][0]["metadata"]["author"], "cli-assistant")

    def test_symlinked_subfolder_escape_refused(self):
        (self.base / "processed").rmdir()
        os.symlink(self.tmp, self.base / "processed")
        with self.assertRaises(bridge.PathSafetyError):
            bridge.ingest(self.cfg, FakeHindsight())

    def test_retain_failure_keeps_note_in_inbox(self):
        self.note("ops.md", CLEAN)
        res = bridge.ingest(self.cfg, FakeHindsight(fail_retain=True))
        self.assertFalse(res["ok"])
        self.assertEqual(res["counts"]["failed"], 1)
        self.assertTrue((self.base / "inbox" / "ops.md").exists())

    def test_lock_blocks_concurrent_run(self):
        ready, release = threading.Event(), threading.Event()

        def hold():
            with bridge.run_lock(self.base / "state"):
                ready.set()
                release.wait(5)
        t = threading.Thread(target=hold)
        t.start()
        ready.wait(5)
        try:
            with self.assertRaises(bridge.MembraneError):
                bridge.ingest(self.cfg, FakeHindsight())
        finally:
            release.set()
            t.join()


class ExportTests(TmpCase):
    def fake(self, **kw):
        mems = {"shared-memory": [row("Plugin series promoted to 2.0.0 across all agents."),
                                  row("Temporary key: api_key=abcdef0123456789")]}
        mems.update(kw.pop("memories", {}))
        return FakeHindsight(memories=mems, banks={"shared-memory": 2}, **kw)

    def test_export_writes_tagged_digest_and_redacts(self):
        res = bridge.export_digest(self.cfg, self.fake())
        self.assertTrue(res["ok"], res)
        text = (self.base / "hermes-digest" / "latest.md").read_text()
        self.assertIn("source: hindsight", text)
        self.assertIn("tag: membrane-digest", text)
        self.assertIn("promoted to 2.0.0", text)
        self.assertNotIn("abcdef0123456789", text)
        self.assertIn("1 redacted", text)
        self.assertEqual(scanner.scan_sensitivity(text), "echo-loop")
        self.assertFalse(any(p.name.endswith(".tmp") for p in (self.base / "hermes-digest").iterdir()))

    def test_export_dry_run_writes_nothing(self):
        res = bridge.export_digest(self.cfg, self.fake(), dry_run=True)
        self.assertIn("membrane-digest", res["preview"])
        self.assertFalse((self.base / "hermes-digest" / "latest.md").exists())

    def test_digest_dropped_back_into_inbox_is_rejected(self):
        bridge.export_digest(self.cfg, self.fake())
        self.note("latest.md", (self.base / "hermes-digest" / "latest.md").read_text())
        fake = FakeHindsight()
        res = bridge.ingest(self.cfg, fake)
        self.assertEqual(res["events"][0]["reason"], "echo-loop")
        self.assertEqual(fake.retained, [])

    def test_single_copied_digest_line_is_rejected(self):
        bridge.export_digest(self.cfg, self.fake())
        self.note("copied.md", "- Plugin series promoted to 2.0.0 across all agents.\n")
        res = bridge.ingest(self.cfg, FakeHindsight())
        self.assertEqual(res["events"][0]["reason"], "echo-loop")

    def test_read_only_banks_and_failures(self):
        cfg = config.load_config(overrides={"base_dir": str(self.base), "export_banks": ["team-a", "team-b"]},
                                 environ={})
        fake = self.fake(read_banks=("team-a", "team-b"),
                         memories={"team-a": [row("Team A switched the build cache to 8 GB.")]})
        orig = fake.list_memories

        def flaky(bank, **kw):
            if bank == "team-b":
                raise bridge.HindsightError("GET list HTTP 500")
            return orig(bank, **kw)
        fake.list_memories = flaky
        res = bridge.export_digest(cfg, fake)
        text = (self.base / "hermes-digest" / "latest.md").read_text()
        self.assertIn("## team-a [read-only] (1 shown)", text)
        self.assertEqual(len(res["warnings"]), 1)
        self.assertFalse(any(m == "PUT" or m == "POST" for m, _ in fake.calls))

    def test_digest_line_cap(self):
        cfg = config.load_config(overrides={"base_dir": str(self.base), "digest_max_lines": 20,
                                            "per_bank_limit": 50, "export_banks": ["b1", "b2"]}, environ={})
        many = [row(f"Fact number {i} about the build cache sizing.") for i in range(40)]
        fake = FakeHindsight(memories={"shared-memory": many, "b1": many, "b2": many}, read_banks=("b1", "b2"))
        bridge.export_digest(cfg, fake)
        lines = (self.base / "hermes-digest" / "latest.md").read_text().splitlines()
        self.assertLessEqual(len(lines), 20)
        self.assertIn("truncated", lines[-1])


class StatusTests(TmpCase):
    def test_status_counts_and_freshness(self):
        self.note("a.md", CLEAN)
        (self.base / "rejected" / "x.md").write_text("x")
        (self.base / "rejected" / "x.md.reason.txt").write_text("secrets")
        fake = FakeHindsight(banks={"shared-memory": 7})
        s = bridge.status(self.cfg, fake)
        self.assertEqual(s["counts"], {"inbox": 1, "processed": 0, "rejected": 1})
        self.assertEqual(s["bank"]["fact_count"], 7)
        self.assertFalse(s["digest"]["fresh"])
        bridge.export_digest(self.cfg, FakeHindsight())
        self.assertTrue(bridge.status(self.cfg, fake)["digest"]["fresh"])

    def test_status_when_server_down(self):
        s = bridge.status(self.cfg, FakeHindsight(down=True))
        self.assertFalse(s["bank"]["reachable"])


class CheckTests(TmpCase):
    def write_hs(self, home, data):
        p = home / "hindsight" / "config.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data))
        return p

    def test_wired_config_ok(self):
        home = self.tmp / "hermes"
        self.write_hs(home, {"bank_id": "agent-one", "recall_additional_banks": ["shared-memory"],
                             "api_key": "SECRET-VALUE-123"})
        res = bridge.check_hindsight(self.cfg, FakeHindsight(banks={"shared-memory": 4}), hermes_home=home)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["shared_bank_fact_count"], 4)
        self.assertNotIn("SECRET-VALUE-123", json.dumps(res))

    def test_missing_wiring_prints_fix(self):
        home = self.tmp / "hermes"
        self.write_hs(home, {"bank_id": "agent-one"})
        res = bridge.check_hindsight(self.cfg, FakeHindsight(), hermes_home=home)
        self.assertFalse(res["ok"])
        fix = json.loads(res["fix"]["merge_json"])
        self.assertEqual(fix["recall_additional_banks"], ["shared-memory"])
        self.assertEqual(fix["recall_max_tokens_mode"], "split")

    def test_camelcase_and_string_lists_accepted(self):
        home = self.tmp / "hermes"
        self.write_hs(home, {"recallAdditionalBanks": "other, shared-memory"})
        res = bridge.check_hindsight(self.cfg, FakeHindsight(), hermes_home=home)
        self.assertTrue(res["hermes_hindsight_config"]["wired"])

    def test_agent_writing_into_shared_bank_flagged(self):
        home = self.tmp / "hermes"
        self.write_hs(home, {"bank_id": "shared-memory", "recall_additional_banks": ["shared-memory"]})
        res = bridge.check_hindsight(self.cfg, FakeHindsight(), hermes_home=home)
        self.assertFalse(res["ok"])
        self.assertTrue(any("own bank_id" in p for p in res["problems"]))

    def test_unreachable_server_reported(self):
        home = self.tmp / "hermes"
        self.write_hs(home, {"recall_additional_banks": ["shared-memory"]})
        res = bridge.check_hindsight(self.cfg, FakeHindsight(down=True), hermes_home=home)
        self.assertFalse(res["server"]["reachable"])
        self.assertFalse(res["ok"])

    def test_all_profiles_report(self):
        root = self.tmp / "hermes"
        self.write_hs(root, {"recall_additional_banks": ["shared-memory"]})
        self.write_hs(root / "profiles" / "writer", {"bank_id": "writer"})
        self.write_hs(root / "profiles" / "coder", {"recall_additional_banks": ["shared-memory"]})
        res = bridge.check_hindsight(self.cfg, FakeHindsight(), hermes_home=root, all_profiles=True)
        self.assertEqual(res["profiles"]["writer"]["wired"], False)
        self.assertEqual(res["profiles"]["coder"]["wired"], True)
        self.assertTrue(any("writer" in p for p in res["problems"]))


if __name__ == "__main__":
    unittest.main()


class DryRunIsReadOnly(unittest.TestCase):
    """Regression: a dry run on a missing base_dir creates nothing at all."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.base = self.tmp / "not-yet" / "Shared-Memory"
        self.cfg = config.load_config(overrides={"base_dir": str(self.base)}, environ={})

    def tearDown(self):
        self._td.cleanup()

    def assertNothingCreated(self):
        self.assertIs(self.base.exists(), False)
        self.assertIs(self.base.parent.exists(), False)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_ingest_dry_run_on_missing_base_dir(self):
        res = bridge.ingest(self.cfg, None, dry_run=True)
        self.assertTrue(res["ok"] and res["dry_run"])
        self.assertEqual(sum(v for k, v in res["counts"].items()), 0)
        self.assertNothingCreated()

    def test_export_dry_run_on_missing_base_dir(self):
        fake = FakeHindsight(memories={"shared-memory": [row("Release 1.3.0 shipped on all agents.")]})
        res = bridge.export_digest(self.cfg, fake, dry_run=True)
        self.assertTrue(res["ok"] and res["dry_run"])
        self.assertIn("membrane-digest", res["preview"])
        self.assertNothingCreated()

    def test_read_only_helpers_on_missing_base_dir(self):
        st = bridge.status(self.cfg, None)
        self.assertFalse(st["folders_exist"])
        bridge.metrics(self.cfg)
        bridge.check_hindsight(self.cfg, FakeHindsight(), hermes_home=self.tmp / "no-hermes")
        self.assertIs(self.base.exists(), False)
        self.assertFalse((self.tmp / "no-hermes").exists())

    def test_ingest_dry_run_with_partial_layout(self):
        self.base.mkdir(parents=True)
        res = bridge.ingest(self.cfg, None, dry_run=True)
        self.assertTrue(res["ok"])
        self.assertEqual(list(self.base.iterdir()), [])

    def test_real_ingest_still_creates_layout(self):
        res = bridge.ingest(self.cfg, FakeHindsight())
        self.assertTrue(res["ok"])
        self.assertTrue((self.base / "inbox").is_dir())
        self.assertTrue((self.base / "state" / "last_run.json").is_file())
