"""0.1.14: evidence loaded from a saved --results file can never make a claim VERIFIED on its own. It is shown as "seen in saved
results (not re-checked in this run)" and the claim stays NOT VERIFIED, unless the same page and device were re-checked live in
the same run. A saved FAILURE still fails. Offline: no browser."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "skills", "prove-it", "scripts"))
import proof  # noqa: E402
from test_proof import device, results, fresh, with_ids, read, write  # noqa: E402

URL = "https://example.test/"
PASSING = f'"{sys.executable}" -c "print(\'Ran 2 tests\')"'


def ev(devs=None, saved=False, links=None):
    return proof.evidence_from_results(results(devs, links=links, url=URL), "D", saved=saved)


class SavedEvidenceNeverVerifies(unittest.TestCase):
    def test_saved_evidence_is_flagged_and_live_is_not(self):
        self.assertTrue(all(e["saved"] for e in ev(saved=True)))
        self.assertTrue(all(e["saved"] is False for e in ev()))

    def test_saved_device_evidence_alone_is_not_verified(self):
        evidence = with_ids(ev(saved=True))
        for claim in ("[devices] the page fits on a phone", "the iPhone layout works", f"[devices] {URL} loads on desktop"):
            r = proof.judge_claim(claim, evidence)
            self.assertEqual(r["verdict"], proof.NOT_VERIFIED, (claim, r))
            self.assertIn("seen in saved results (not re-checked in this run)", r["reason"])
            self.assertTrue(all(p["state"] != "ok" for p in r["parts"]), r["parts"])
            self.assertTrue(r["evidence"], "the saved evidence is still listed as what was seen")

    def test_saved_text_and_links_alone_are_not_verified(self):
        devs = [device("iphone", expect=[{"text": "Free delivery", "found": True}]), device("desktop", expect=[{"text": "Free delivery", "found": True}])]
        links = {"checked": 3, "skipped": 0, "truncated": 0, "external": 0, "broken": [], "refused": [], "results": []}
        evidence = with_ids(ev(devs, saved=True, links=links))
        for claim in ('[text] "Free delivery" is on the page', "[links] every link on the page works"):
            r = proof.judge_claim(claim, evidence)
            self.assertEqual(r["verdict"], proof.NOT_VERIFIED, (claim, r))
            self.assertIn("saved results", r["reason"])
        # the same claims DO verify when the evidence is live: the flag is the only difference
        live = with_ids(ev(devs, saved=False, links=links))
        for claim in ('[text] "Free delivery" is on the page', "[links] every link on the page works"):
            self.assertEqual(proof.judge_claim(claim, live)["verdict"], proof.VERIFIED, claim)

    def test_the_same_part_re_checked_live_does_verify(self):
        evidence = with_ids(ev(saved=True) + ev(saved=False))
        r = proof.judge_claim("[devices] the page fits on a phone", evidence)
        self.assertEqual(r["verdict"], proof.VERIFIED, r)

    def test_live_check_of_another_device_does_not_vouch_for_a_saved_one(self):
        saved = ev([device("iphone"), device("desktop")], saved=True)
        live = ev([device("desktop")], saved=False)
        evidence = with_ids(saved + live)
        self.assertEqual(proof.judge_claim("the iPhone layout works", evidence)["verdict"], proof.NOT_VERIFIED)
        self.assertEqual(proof.judge_claim("[devices] it renders on desktop", evidence)["verdict"], proof.VERIFIED)

    def test_live_check_of_another_page_does_not_vouch_for_a_saved_one(self):
        saved = proof.evidence_from_results(results(url="https://example.test/checkout"), "D", saved=True)
        live = proof.evidence_from_results(results(url="https://example.test/"), "D", saved=False)
        evidence = with_ids(saved + live)
        self.assertEqual(proof.judge_claim("[devices] https://example.test/checkout fits on a phone", evidence)["verdict"], proof.NOT_VERIFIED)
        self.assertEqual(proof.judge_claim("[devices] https://example.test/ fits on a phone", evidence)["verdict"], proof.VERIFIED)

    def test_a_saved_failure_still_fails(self):
        evidence = with_ids(ev([device("iphone", "fail", problems=["page is 300px wider than the 393px screen"], overflow=300), device("desktop")], saved=True))
        self.assertEqual(proof.judge_claim("[devices] the page fits on a phone", evidence)["verdict"], proof.FAILED)

    def test_tests_evidence_is_never_demoted(self):
        t = {"kind": "tests", "command": "x", "exit_code": 0, "status": "passed", "reason": "ok", "seconds": 1, "tail": [], "cwd": "."}
        evidence = with_ids([t] + ev(saved=True))
        self.assertEqual(proof.judge_claim("[tests] the tests pass", evidence)["verdict"], proof.VERIFIED)


class SavedResultsCli(unittest.TestCase):
    def run_main(self, argv, git=("a" * 40, False)):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(proof, "git_state", return_value=git), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = proof.main(argv)
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def test_cli_says_saved_and_exits_3(self):
        with tempfile.TemporaryDirectory() as d:
            rp, out = os.path.join(d, "results.json"), os.path.join(d, "P.md")
            write(rp, json.dumps(fresh(results(url=URL), sha="a" * 40)))
            code, stdout = self.run_main(["--results", rp, "--target-url", URL, "--claim", "[devices] the page fits on a phone", "--out", out])
            md = read(out)
            self.assertEqual(code, 3, stdout)
            self.assertIn("### NOT VERIFIED:", md)
            self.assertIn("SAVED RESULTS, not re-checked in this run", md)
            self.assertIn("never makes a claim count as verified", md)
            self.assertNotIn("### VERIFIED", md)

    def test_non_git_folder_message_is_plain_and_nothing_verifies(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "P.md")
            code, stdout = self.run_main(["--test", PASSING, "--claim", "[tests] the tests pass", "--out", out], git=(None, False))
            md = read(out)
            self.assertEqual(code, 3, stdout)
            self.assertIn("this folder is not a git checkout", md)
            self.assertIn("No claim can be called verified here", md)
            self.assertNotIn("### VERIFIED", md)


if __name__ == "__main__":
    unittest.main()
