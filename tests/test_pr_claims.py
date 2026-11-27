"""Tests for check_pr_claims.py: one passing case and each failure case."""
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skills", "pr-walkthrough", "scripts"))
FIX = os.path.join(ROOT, "tests", "fixtures", "pr")

import check_pr_claims as cc  # noqa: E402
import pr_common as pc  # noqa: E402


def read(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return f.read()


SCRIPT = read("small_script.md")
CLAIMS = read("small_claims.md")
W1 = "[W1] Uploads failed on flaky networks, so this adds a retry with a doubling delay"


def add_claim(line):
    """Insert a claim line above the '## To verify' section."""
    return CLAIMS.replace("\n## To verify", line + "\n\n## To verify", 1)


def small():
    return pc.load_pr_data(os.path.join(FIX, "small.json"))


def run(script=SCRIPT, claims=CLAIMS, data=None):
    return cc.run_checks(script, claims, data or small())


class ClaimsCheckTests(unittest.TestCase):
    def assertError(self, errors, text):
        self.assertTrue(any(text in e for e in errors), "no error containing %r in %r" % (text, errors))

    def test_good_fixture_passes(self):
        errors, _ = run()
        self.assertEqual(errors, [])

    # ---- refs
    def test_ref_file_not_in_pr(self):
        e, _ = run(claims=CLAIMS.replace("src/upload.py:43-61", "src/nope.py:1-2"))
        self.assertError(e, "not in the PR")

    def test_range_outside_hunks(self):
        e, _ = run(claims=CLAIMS.replace("src/upload.py:43-61", "src/upload.py:200-210"))
        self.assertError(e, "outside the changed hunks")

    def test_range_partly_outside_hunk(self):
        e, _ = run(claims=CLAIMS.replace("src/upload.py:43-61", "src/upload.py:60-70"))
        self.assertError(e, "outside the changed hunks")

    def test_old_side_range_is_allowed(self):
        e, _ = run(claims=CLAIMS.replace("src/upload.py:43-61", "src/upload.py:40-47"))
        self.assertEqual(e, [])

    def test_commit_not_in_pr(self):
        e, _ = run(claims=CLAIMS.replace("commit: aaaaaaa", "commit: 1234567"))
        self.assertError(e, "not a commit in this PR")

    def test_commit_message_needs_commit(self):
        e, _ = run(claims=CLAIMS.replace(" | commit: aaaaaaa", ""))
        self.assertError(e, "needs '| commit:")

    def test_claim_without_ref(self):
        e, _ = run(claims=CLAIMS.replace(" | ref: src/upload.py:43-61", ""))
        self.assertError(e, "no ref")

    def test_duplicate_id(self):
        e, _ = run(claims=add_claim("- [C1] again | ref: description"))
        self.assertError(e, "used twice")

    def test_description_ref_when_pr_has_none(self):
        data = small()
        data["body"] = ""
        e, _ = run(data=data)
        self.assertError(e, "has no description")

    def test_issue_ref_must_be_mentioned(self):
        bad = add_claim("- [C9] Fixes the bug | ref: issue:#99")
        self.assertError(run(claims=bad)[0], "not mentioned")
        data = small()
        data["body"] += "\nCloses #99\n"
        self.assertEqual(run(claims=bad, data=data)[0], [])

    # ---- numbers
    def test_wrong_file_count(self):
        e, _ = run(script=SCRIPT.replace("three files", "five files"))
        self.assertError(e, "says 5 files")

    def test_wrong_additions_and_deletions(self):
        e, _ = run(script=SCRIPT.replace("forty three lines added and two removed",
                                         "fifty lines added and seven removed"))
        self.assertError(e, "says 50 additions")
        self.assertError(e, "says 7 deletions")

    def test_wrong_commits_digit_form(self):
        e, _ = run(script=SCRIPT.replace("two commits", "9 commits"))
        self.assertError(e, "says 9 commits")

    def test_number_words(self):
        self.assertEqual([cc.to_int(x) for x in ("forty three", "twenty-one", "one hundred and five",
                                                "twelve hundred", "3,590", "7")],
                         [43, 21, 105, 1200, 3590, 7])

    def test_unrelated_numbers_ignored(self):
        e, _ = run(script=SCRIPT.replace("up to three times", "up to nine times"))
        self.assertEqual(e, [])

    # ---- reasons
    def test_reason_without_claim(self):
        e, _ = run(script=SCRIPT + "\n## Extra\nThe timeout was raised because the old one was too short.\n")
        self.assertError(e, "matches no claim")

    def test_reason_claim_from_code_only(self):
        e, _ = run(claims=CLAIMS.replace(W1 + " | ref: description", W1 + " | ref: src/upload.py:43-61"))
        self.assertError(e, "from the description")

    def test_reason_sentence_whose_claim_has_no_reason_source(self):
        claims = ("- [C1] Uploads failed on flaky networks, so this adds a retry with a doubling delay"
                  " | ref: src/upload.py:43-61\n"
                  "- [W2] The delay doubles each time to avoid hammering the server"
                  " | ref: commit-message | commit: aaaaaaa\n\n## To verify\n")
        e, _ = run(claims=claims)
        self.assertError(e, "no reason source")

    def test_missing_why_stays_out(self):
        """No reason sentences in the script: nothing to verify, even with no description."""
        data = pc.load_pr_data(os.path.join(FIX, "medium.json"))
        script = ("# T\n\n## One\nThis changes twelve files, with four hundred forty eight lines added "
                  "and forty removed, in three commits.\n")
        claims = ("- [C1] Eight source files changed | ref: src/app/mod0.py\n\n## To verify\n"
                  "- The PR does not state why.\n")
        self.assertEqual(cc.run_checks(script, claims, data)[0], [])

    # ---- quotes
    def test_quote_not_in_pr(self):
        e, _ = run(script=SCRIPT + '\n## Q\nThe author calls it "the fastest uploader ever".\n')
        self.assertError(e, "not in the PR text")

    def test_quote_in_pr_passes(self):
        e, _ = run(script=SCRIPT + '\n## Q\nThe description says "doubling delay".\n')
        self.assertEqual(e, [])

    # ---- structure
    def test_no_claims(self):
        e, _ = run(claims="# empty\n")
        self.assertError(e, "no claim lines")

    def test_claim_under_to_verify_is_an_error(self):
        e, _ = run(claims=CLAIMS + "- [C7] stray | ref: description\n")
        self.assertError(e, "claims go above it")

    def test_missing_to_verify_is_a_warning(self):
        e, w = run(claims=CLAIMS.split("## To verify")[0])
        self.assertEqual(e, [])
        self.assertTrue(any("To verify" in x for x in w))

    def test_cli_exit_codes(self):
        script = os.path.join(FIX, "small_script.md")
        claims = os.path.join(FIX, "small_claims.md")
        cli = os.path.join(ROOT, "skills", "pr-walkthrough", "scripts", "check_pr_claims.py")
        ok = subprocess.run([sys.executable, "-I", cli, "--no-coverage", script, claims, os.path.join(FIX, "small.json")],
                            capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        bad = subprocess.run([sys.executable, "-I", cli, script, claims, os.path.join(FIX, "medium.json")],
                             capture_output=True, text=True)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("ERROR", bad.stdout)


if __name__ == "__main__":
    unittest.main()
