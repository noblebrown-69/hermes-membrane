import unittest

from helpers import CLEAN, scanner


class ScannerBlocks(unittest.TestCase):
    def assertBlocked(self, text, category):
        self.assertEqual(scanner.scan_sensitivity(text), category, text)

    def test_clean_operational_note_passes(self):
        self.assertIsNone(scanner.scan_sensitivity(CLEAN))

    def test_empty_is_blocked(self):
        self.assertEqual(scanner.scan_sensitivity("   \n"), "empty")
        self.assertEqual(scanner.scan_sensitivity(None), "empty")

    def test_secret_assignments(self):
        for t in ("api_key: abc123", "client-secret = x", "password: hunter2", "Authorization: Basic xyz",
                  "refresh_token=abc"):
            self.assertBlocked(t, "secrets")

    def test_secret_token_shapes(self):
        for t in ("use sk-" + "a" * 24, "ghp_" + "b" * 30, "AKIA" + "C" * 16, "xoxb-" + "1" * 12,
                  "glpat-" + "d" * 22):
            self.assertBlocked(t, "secrets")

    def test_private_key_block(self):
        self.assertBlocked("-----BEGIN OPENSSH PRIVATE KEY-----\nabc", "secrets")

    def test_jwt(self):
        self.assertBlocked("token eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0NTY3.abcdefghijklmnop", "secrets")

    def test_medical(self):
        self.assertBlocked("BP: 120/80 this morning", "medical")
        self.assertBlocked("weight is 182 lbs", "medical")
        self.assertBlocked("new medication started", "medical")

    def test_financial(self):
        self.assertBlocked("card 4111 1111 1111 1111", "financial")
        self.assertBlocked("moved money to my savings account", "financial")
        self.assertBlocked("ssn 123-45-6789", "financial")

    def test_contact_pii(self):
        self.assertBlocked("mail me at someone@example.com", "pii-contact")
        self.assertBlocked("call (555) 123-4567", "pii-contact")
        self.assertBlocked("ship to 742 Evergreen Terrace Way", "pii-contact")

    def test_job_search(self):
        self.assertBlocked("talked to a recruiter today", "job-search")
        self.assertBlocked("I applied to a role at a startup", "job-search")

    def test_private_draft(self):
        self.assertBlocked("draft: true\nchapter one", "private-draft")
        self.assertBlocked("This is an unpublished essay", "private-draft")

    def test_echo_loop(self):
        self.assertBlocked("source: hindsight\nstuff", "echo-loop")
        self.assertBlocked("tag: membrane-digest", "echo-loop")


class ScannerNearMisses(unittest.TestCase):
    def test_words_without_values_pass(self):
        for t in ("We discussed the password policy and token budgets.",
                  "The key insight: recall first, retain second.",
                  "Bearer auth is configured upstream."):
            self.assertIsNone(scanner.scan_sensitivity(t), t)

    def test_versions_dates_hashes_pass(self):
        t = ("Upgraded to 0.23.4 on 2030-01-02 at 16:00; commit 060c63a7e9d1f00b; "
             "port 8888; sha256 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08")
        self.assertIsNone(scanner.scan_sensitivity(t))

    def test_common_phrases_pass(self):
        for t in ("23 agents on the way to 2.0.0", "patch applied to all profiles",
                  "diagnosed the gateway hang", "Ran 72 tests in 1.2s"):
            self.assertIsNone(scanner.scan_sensitivity(t), t)


class ScannerConfig(unittest.TestCase):
    def test_extra_pattern_blocks(self):
        s = scanner.build_scanner(["codename=project\\s+bluebird"])
        self.assertEqual(s.scan("status of Project Bluebird"), "codename")

    def test_bare_extra_pattern_is_custom(self):
        s = scanner.build_scanner(["zebra"])
        self.assertEqual(s.scan("a ZEBRA"), "custom")

    def test_bad_regex_fails_closed(self):
        with self.assertRaises(scanner.ScannerConfigError):
            scanner.build_scanner(["bad=("])

    def test_core_categories_cannot_be_disabled(self):
        for cat in ("secrets", "echo-loop"):
            with self.assertRaises(scanner.ScannerConfigError):
                scanner.build_scanner(disabled_categories=[cat])

    def test_unknown_category_rejected(self):
        with self.assertRaises(scanner.ScannerConfigError):
            scanner.build_scanner(disabled_categories=["nope"])

    def test_optional_category_can_be_disabled(self):
        s = scanner.build_scanner(disabled_categories=["job-search"])
        self.assertIsNone(s.scan("talked to a recruiter today"))


class Classification(unittest.TestCase):
    def test_p0_default(self):
        self.assertEqual(scanner.classify_sensitivity("plain fact"), "P0")

    def test_internal_hints_are_p1(self):
        self.assertEqual(scanner.classify_sensitivity("server on localhost"), "P1")
        self.assertEqual(scanner.classify_sensitivity("files in /home/someone/x"), "P1")

    def test_declared_p0_never_downgrades_internal(self):
        self.assertEqual(scanner.classify_sensitivity("runs on 127.0.0.1", "P0"), "P1")
        self.assertEqual(scanner.classify_sensitivity("plain", "p1"), "P1")

    def test_invalid_declared_label(self):
        with self.assertRaises(ValueError):
            scanner.classify_sensitivity("x", "P2")

    def test_content_hash_normalizes(self):
        a = scanner.content_hash("line one  \r\nline two\r\n")
        b = scanner.content_hash("\nline one\nline two")
        self.assertEqual(a, b)
        self.assertNotEqual(a, scanner.content_hash("line one\nline 2"))


if __name__ == "__main__":
    unittest.main()
