"""Offline unit tests for proof.py (no network, no browser). Run: python3 -m unittest discover tests"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "prove-it", "scripts"))
import proof  # noqa: E402


def device(id_, verdict="pass", problems=None, warnings=None, expect=None, overflow=0, taps=0):
    return {
        "id": id_, "label": id_.title(), "kind": "desktop" if id_ == "desktop" else "phone",
        "viewport": {"width": 393, "height": 852}, "status": 200, "loadMs": 120, "consoleErrors": [], "pageErrors": [],
        "failedRequests": [], "overflow": {"viewportW": 393, "docW": 393 + overflow, "px": overflow},
        "tapTargets": None if id_ == "desktop" else {"count": taps, "examples": []},
        "expectText": expect or [], "problems": problems or [], "warnings": warnings or [], "verdict": verdict,
        "screenshot": f"{id_}.png",
    }


def results(devs=None, links=None, url="https://example.test/"):
    r = {"url": url, "generatedAt": "2026-12-26T00:00:00Z", "devices": devs if devs is not None else [device("iphone"), device("desktop")],
         "summary": {}, "contactSheet": "contact-sheet.png"}
    if links is not None:
        r["links"] = links
    return r


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def with_ids(evidence):
    proof.assign_ids(evidence)
    return evidence


class ClassifyTests(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(proof.classify_test(0, "Ran 12 tests\nOK")[0], "passed")

    def test_fail_exit(self):
        s, why = proof.classify_test(1, "boom")
        self.assertEqual(s, "failed")
        self.assertIn("1", why)

    def test_exit_zero_but_nothing_ran(self):
        for out in ["Ran 0 tests in 0.000s\n\nNO TESTS RAN", "collected 0 items", "No tests found", "Tests:       0 total",
                    "# tests 0", "  0 passing (1ms)"]:
            self.assertEqual(proof.classify_test(0, out)[0], "empty", out)

    def test_timeout(self):
        self.assertEqual(proof.classify_test(None, "", timed_out=True)[0], "timeout")

    def test_does_not_flag_normal_output(self):
        self.assertEqual(proof.classify_test(0, "10 passing\n0 failing")[0], "passed")


class RunTestTests(unittest.TestCase):
    def test_real_commands(self):
        py = sys.executable
        ok = proof.run_test(f'"{py}" -c "print(\'Ran 3 tests\')"')
        self.assertEqual((ok["status"], ok["exit_code"]), ("passed", 0))
        self.assertIn("Ran 3 tests", ok["tail"][-1])
        bad = proof.run_test(f'"{py}" -c "import sys; print(\'oops\'); sys.exit(4)"')
        self.assertEqual((bad["status"], bad["exit_code"]), ("failed", 4))
        empty = proof.run_test(f'"{py}" -c "print(\'collected 0 items\')"')
        self.assertEqual(empty["status"], "empty")

    def test_timeout_kills_command(self):
        r = proof.run_test(f'"{sys.executable}" -c "import time; time.sleep(30)"', timeout=1)
        self.assertEqual(r["status"], "timeout")

    def test_missing_command_is_failed_not_crash(self):
        r = proof.run_test("definitely-not-a-real-command-xyz")
        self.assertEqual(r["status"], "failed")

    def test_tail_is_short_and_redacted(self):
        fake = "ghp_" + "A" * 30
        r = proof.run_test(f'"{sys.executable}" -c "print(\'\\n\'.join(str(i) for i in range(100))); print(\'{fake}\')"')
        self.assertLessEqual(len(r["tail"]), 15)
        self.assertNotIn(fake, "\n".join(r["tail"]))
        self.assertIn("[redacted]", "\n".join(r["tail"]))


class RedactTests(unittest.TestCase):
    def test_redacts_bearer_and_assignments(self):
        self.assertNotIn("abcdefghijklmnop1234", proof.redact("Authorization: Bearer abcdefghijklmnop1234"))
        self.assertNotIn("hunter2", proof.redact("token=hunter2 next"))
        self.assertEqual(proof.redact("all tests passed"), "all tests passed")


class ParseResultsTests(unittest.TestCase):
    def test_valid(self):
        r = proof.parse_device_results(results())
        self.assertEqual(r["url"], "https://example.test/")
        self.assertEqual(len(r["devices"]), 2)

    def test_malformed(self):
        for bad in [None, [], {}, {"url": "x"}, {"url": "x", "devices": [{"id": "a"}]},
                    {"url": "x", "devices": [{"id": "a", "verdict": "maybe"}]}]:
            with self.assertRaises(proof.ProofError, msg=str(bad)):
                proof.parse_device_results(bad)

    def test_evidence_pass_with_warnings_counts_as_passed(self):
        ev = proof.evidence_from_results(results([device("iphone", "warn", warnings=["5 tap targets under 44px"])]), "D")
        self.assertEqual(ev[0]["status"], "passed")
        self.assertEqual(ev[0]["warn_count"], 1)

    def test_evidence_fail(self):
        ev = proof.evidence_from_results(results([device("iphone", "fail", problems=["page is 800px wider than the screen"]), device("desktop")]), "D")
        self.assertEqual(ev[0]["status"], "failed")
        self.assertIn("1 of 2", ev[0]["reason"])

    def test_empty_devices_is_not_evidence(self):
        self.assertEqual(proof.evidence_from_results(results([]), "D")[0]["status"], "empty")

    def test_expect_text_becomes_its_own_evidence(self):
        d1 = device("iphone", "fail", problems=['expected text not on page: "Gluten free"'], expect=[{"text": "Gluten free", "found": False}])
        d2 = device("desktop", expect=[{"text": "Gluten free", "found": True}])
        ev = proof.evidence_from_results(results([d1, d2]), "D")
        kinds = {e["kind"]: e for e in ev}
        self.assertEqual(kinds["devices"]["status"], "passed")  # layout is fine; the text problem is judged on its own
        self.assertEqual(kinds["text"]["status"], "failed")
        self.assertIn("Iphone", kinds["text"]["reason"])

    def test_links(self):
        ev = proof.evidence_from_results(results(links={"checked": 4, "broken": [{"url": "https://x/404", "status": 404}]}), "D")
        lk = [e for e in ev if e["kind"] == "links"][0]
        self.assertEqual(lk["status"], "failed")
        ok = proof.evidence_from_results(results(links={"checked": 4, "broken": []}), "D")
        self.assertEqual([e for e in ok if e["kind"] == "links"][0]["status"], "passed")
        none = proof.evidence_from_results(results(links={"checked": 0, "broken": []}), "D")
        self.assertEqual([e for e in none if e["kind"] == "links"][0]["status"], "empty")


class ClaimTests(unittest.TestCase):
    def test_parse_tags(self):
        self.assertEqual(proof.parse_claim("[tests] parser handles empty input"), (["tests"], "parser handles empty input"))
        self.assertEqual(proof.parse_claim("[ui, tests] x")[0], ["devices", "tests"])
        self.assertEqual(proof.parse_claim("no tag"), ([], "no tag"))

    def test_bad_tag_and_empty(self):
        with self.assertRaises(proof.ProofError):
            proof.parse_claim("[bogus] x")
        with self.assertRaises(proof.ProofError):
            proof.parse_claim("[tests]   ")

    def _tests_ev(self, status="passed"):
        return {"kind": "tests", "status": status, "reason": status}

    def _dev_ev(self, status="passed"):
        return {"kind": "devices", "status": status, "reason": status}

    def test_verified_needs_evidence(self):
        c = proof.judge_claim("it works", [])
        self.assertEqual(c["verdict"], proof.NOT_VERIFIED)
        self.assertEqual(c["evidence"], [])

    def test_untagged_claim_needs_what_its_words_imply(self):
        ev = with_ids([self._tests_ev(), self._dev_ev("failed")])
        self.assertEqual(proof.judge_claim("the mobile layout works and the tests pass", ev)["verdict"], proof.FAILED)
        ev = with_ids([self._tests_ev(), self._dev_ev()])
        c = proof.judge_claim("the mobile layout works and the tests pass", ev)
        self.assertEqual(c["verdict"], proof.VERIFIED)
        self.assertEqual(c["evidence"], ["T1", "D1"])

    def test_unscoped_claim_is_never_verified_even_when_all_evidence_passes(self):
        ev = with_ids([self._tests_ev(), self._dev_ev()])
        for text in ["the fix works", "it is fully accessible and has perfect SEO", "done"]:
            c = proof.judge_claim(text, ev)
            self.assertEqual(c["verdict"], proof.NOT_VERIFIED, text)
            self.assertEqual(c["evidence"], [], text)
            self.assertIn("unscoped", c["reason"])

    def test_copy_and_link_words_imply_their_evidence(self):
        self.assertEqual(proof.required_kinds([], "the headline says Hello", [])[0], ["text"])
        self.assertEqual(proof.required_kinds([], "no broken links", [])[0], ["links"])

    def test_ui_claim_with_only_tests_is_not_verified(self):
        c = proof.judge_claim("it looks right on mobile", with_ids([self._tests_ev()]))
        self.assertEqual(c["verdict"], proof.NOT_VERIFIED)
        self.assertIn("no devices evidence", c["reason"])

    def test_test_claim_with_only_devices_is_not_verified(self):
        c = proof.judge_claim("all tests pass", with_ids([self._dev_ev()]))
        self.assertEqual(c["verdict"], proof.NOT_VERIFIED)

    def test_tag_scopes_the_claim(self):
        ev = with_ids([self._tests_ev(), self._dev_ev("failed")])
        self.assertEqual(proof.judge_claim("[tests] parser fixed", ev)["verdict"], proof.VERIFIED)
        self.assertEqual(proof.judge_claim("[devices] layout fixed", ev)["verdict"], proof.FAILED)

    def test_empty_test_run_is_not_proof(self):
        c = proof.judge_claim("[tests] it works", with_ids([self._tests_ev("empty")]))
        self.assertEqual(c["verdict"], proof.NOT_VERIFIED)

    def test_text_tag_without_expect_text(self):
        self.assertEqual(proof.judge_claim("[text] the new copy is live", with_ids([self._dev_ev()]))["verdict"], proof.NOT_VERIFIED)

    def test_timeout_counts_as_failed(self):
        self.assertEqual(proof.judge_claim("[tests] x", with_ids([self._tests_ev("timeout")]))["verdict"], proof.FAILED)

    def test_warning_notes_but_still_verified(self):
        ev = with_ids([{"kind": "devices", "status": "passed", "reason": "ok", "warn_count": 2}])
        c = proof.judge_claim("[devices] page loads", ev)
        self.assertEqual(c["verdict"], proof.VERIFIED)
        self.assertIn("2 device warning", c["reason"])


class EvidenceStrictnessTests(unittest.TestCase):
    """v0.1.1: VERIFIED needs evidence that matches the claim; any failed device fails the whole report."""

    def test_exit_zero_without_test_output_is_not_a_pass(self):
        for out in ["", "ok", "done", "build finished"]:
            self.assertEqual(proof.classify_test(0, out)[0], "empty", out)

    def test_pass_signals_from_common_runners(self):
        for out in ["Ran 12 tests in 0.1s\n\nOK", "5 passed in 0.2s", "Tests:       3 passed, 3 total", "test result: ok. 4 passed",
                    "ok  \texample.com/pkg\t0.2s", "10 passing", "# tests 4\n# pass 4\n# fail 0"]:
            self.assertEqual(proof.classify_test(0, out)[0], "passed", out)

    def test_exit_zero_with_failures_in_output_is_failed(self):
        for out in ["3 passed, 2 failed in 0.3s", "FAILED (failures=1)\nRan 4 tests", "Tests: 1 failed, 3 passed, 4 total"]:
            self.assertEqual(proof.classify_test(0, out)[0], "failed", out)
        self.assertEqual(proof.classify_test(0, "10 passing\n0 failing")[0], "passed")

    def test_real_command_that_prints_nothing_is_not_verified(self):
        r = proof.run_test(f'"{sys.executable}" -c "pass"')
        self.assertEqual(r["status"], "empty")
        c = proof.judge_claim("[tests] it works", with_ids([r]))
        self.assertEqual(c["verdict"], proof.NOT_VERIFIED)

    def test_device_with_fail_verdict_and_no_problems_is_failed(self):
        ev = proof.evidence_from_results(results([device("iphone", "fail"), device("desktop")]), "D")
        self.assertEqual(ev[0]["status"], "failed")

    def test_device_with_http_error_or_no_response_cannot_pass(self):
        for status in (500, None):
            d = device("iphone")
            d["status"] = status
            ev = proof.evidence_from_results(results([d]), "D")
            self.assertEqual(ev[0]["status"], "failed", status)

    def test_any_failed_device_makes_overall_failed(self):
        ev = with_ids(proof.evidence_from_results(results([device("iphone", "fail", problems=["HTTP 500"]), device("desktop")]), "D"))
        # even if someone hands in evidence whose summary says passed, the failed device still fails the report
        ev[0]["status"] = "passed"
        self.assertEqual(proof.overall_verdict([], ev), proof.FAILED)

    def test_text_claim_must_match_a_checked_text(self):
        d = device("desktop", expect=[{"text": "Free delivery", "found": True}])
        ev = with_ids(proof.evidence_from_results(results([d]), "D"))
        ok = proof.judge_claim("[text] the Free delivery banner is on the page", ev)
        self.assertEqual(ok["verdict"], proof.VERIFIED)
        other = proof.judge_claim("[text] the refund policy is on the page", ev)
        self.assertEqual(other["verdict"], proof.NOT_VERIFIED)
        self.assertEqual(other["evidence"], [])
        self.assertIn("does not contain any checked text", other["reason"])

    def test_claim_naming_a_child_or_parent_page_is_not_verified(self):
        ev = with_ids(proof.evidence_from_results(results(url="https://example.test/"), "D"))
        self.assertEqual(proof.judge_claim("[devices] https://example.test/checkout fits on a phone", ev)["verdict"], proof.NOT_VERIFIED)
        ev2 = with_ids(proof.evidence_from_results(results(url="https://example.test/checkout"), "D"))
        self.assertEqual(proof.judge_claim("[devices] https://example.test/ fits on a phone", ev2)["verdict"], proof.NOT_VERIFIED)
        self.assertEqual(proof.judge_claim("[devices] https://example.test/checkout/ fits on a phone", ev2)["verdict"], proof.VERIFIED)

    def test_child_env_drops_secrets(self):
        env = proof.child_env({"PATH": "/bin", "HOME": "/h", "PLAYWRIGHT_PATH": "/p", "OPENAI_API_KEY": "x", "GITHUB_TOKEN": "y", "AWS_SECRET_ACCESS_KEY": "z"})
        self.assertEqual(set(env), {"PATH", "HOME", "PLAYWRIGHT_PATH"})

    def test_page_claim_naming_another_url_is_not_verified(self):
        ev = with_ids(proof.evidence_from_results(results(url="https://example.test/"), "D"))
        wrong = proof.judge_claim("[devices] https://other.test/checkout fits on a phone", ev)
        self.assertEqual(wrong["verdict"], proof.NOT_VERIFIED)
        right = proof.judge_claim("[devices] https://example.test/ fits on a phone", ev)
        self.assertEqual(right["verdict"], proof.VERIFIED)


class OverallAndRenderTests(unittest.TestCase):
    def report(self, claims, evidence, saw=None):
        return {"overall": proof.overall_verdict(claims, evidence), "generated": "2026-12-26 12:00", "git": None, "claims": claims,
                "evidence": evidence, "saw": saw or [], "errors": [], "not_verified": proof.auto_not_verified(evidence, saw or [], False)}

    def test_overall(self):
        passed = with_ids([{"kind": "tests", "status": "passed", "reason": "r"}])
        failed = with_ids([{"kind": "tests", "status": "failed", "reason": "r"}])
        self.assertEqual(proof.overall_verdict([], passed), proof.VERIFIED)
        self.assertEqual(proof.overall_verdict([], failed), proof.FAILED)
        self.assertEqual(proof.overall_verdict([], []), proof.NOT_VERIFIED)
        # a FAILED evidence item fails the report even when the claim was scoped to something else
        both = with_ids([{"kind": "tests", "status": "failed", "reason": "r"}, {"kind": "devices", "status": "passed", "reason": "r"}])
        c = [proof.judge_claim("[devices] page ok", both)]
        self.assertEqual(c[0]["verdict"], proof.VERIFIED)
        self.assertEqual(proof.overall_verdict(c, both), proof.FAILED)

    def test_exit_codes(self):
        self.assertEqual([proof.exit_code_for(v) for v in (proof.VERIFIED, proof.FAILED, proof.NOT_VERIFIED)], [0, 1, 3])

    def test_render_refuses_verified_without_evidence(self):
        bad = self.report([{"claim": "x", "verdict": proof.VERIFIED, "needs": [], "why_needs": "", "evidence": [], "reason": ""}], [])
        with self.assertRaises(proof.ProofError):
            proof.render_markdown(bad, ".")

    def test_render_contains_sections_and_honesty(self):
        ev = with_ids(proof.evidence_from_results(results([device("iphone", "fail", problems=["page is 800px wider than the 393px screen"], overflow=800), device("desktop")]), "D", "out"))
        ev[0]["sheet_path"] = "out/contact-sheet.png"
        ev.append({"kind": "tests", "command": "pytest -q", "exit_code": 0, "status": "passed", "reason": "exit code 0", "seconds": 1.2,
                   "tail": ["3 passed"], "cwd": "/repo"})
        proof.assign_ids(ev)
        claims = [proof.judge_claim("[tests] logic ok", ev), proof.judge_claim("[devices] mobile layout fixed", ev)]
        md = proof.render_markdown(self.report(claims, ev), ".")
        self.assertIn("# PROOF: FAILED", md)
        self.assertIn("### VERIFIED: logic ok", md)
        self.assertIn("### FAILED: mobile layout fixed", md)
        self.assertIn("`pytest -q`", md)
        self.assertIn("+800px", md)
        self.assertIn("## NOT verified", md)
        self.assertIn("mock external services", md)
        self.assertIn("looks right", md)  # nobody recorded looking at the screenshots

    def test_saw_replaces_screenshot_warning(self):
        ev = with_ids(proof.evidence_from_results(results(), "D"))
        nv = proof.auto_not_verified(ev, ["checked the hero and the Order button on every size"], False)
        self.assertFalse(any("screenshots yet" in n for n in nv))


class HeaderHandoffTests(unittest.TestCase):
    def test_header_value_goes_by_env_not_argv(self):
        from unittest import mock
        seen = {}

        def fake_run(cmd, **kw):
            seen["cmd"], seen["env"] = cmd, kw.get("env", {})
            raise RuntimeError("stop")

        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(proof.subprocess, "run", side_effect=fake_run), \
                mock.patch.object(proof.os.path, "isfile", return_value=True):
            try:
                proof.run_device_check({"url": "https://a.test", "headers": ["x-bypass: s3cret-value"], "expect": []},
                                       d, "device_check.cjs", "node")
            except RuntimeError:
                pass
        self.assertNotIn("s3cret-value", " ".join(seen["cmd"]))
        self.assertNotIn("--header", seen["cmd"])
        self.assertEqual(json.loads(seen["env"]["PROVEIT_HEADERS"]), {"x-bypass": "s3cret-value"})


class CliTests(unittest.TestCase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = proof.main(argv)
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def test_end_to_end_with_results_file(self):
        with tempfile.TemporaryDirectory() as d:
            rp = os.path.join(d, "results.json")
            with open(rp, "w") as f:
                json.dump(results(), f)
            out = os.path.join(d, "PROOF.md")
            ok = f'"{sys.executable}" -c "print(\'Ran 2 tests\')"'
            code, stdout, _ = self.run_main(["--test", ok, "--results", rp, "--claim", "the mobile layout works and the tests pass", "--saw", "hero fine", "--out", out])
            self.assertEqual(code, 0, stdout)
            md = read(out)
            self.assertIn("VERIFIED: the mobile layout works and the tests pass", md)
            self.assertIn("[T1, D1]", stdout)

    def test_unscoped_claim_exit_3_even_with_passing_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            code, stdout, _ = self.run_main(["--test", f'"{sys.executable}" -c "print(\'Ran 2 tests\')"', "--claim", "it all works", "--out", os.path.join(d, "P.md")])
            self.assertEqual(code, 3)
            self.assertIn("NOT VERIFIED", stdout)

    def test_failing_test_exit_1(self):
        with tempfile.TemporaryDirectory() as d:
            code, _, _ = self.run_main(["--test", f'"{sys.executable}" -c "raise SystemExit(3)"', "--claim", "works", "--out", os.path.join(d, "P.md")])
            self.assertEqual(code, 1)
            self.assertIn("FAILED", read(os.path.join(d, "P.md")))

    def test_claim_without_evidence_exit_3(self):
        with tempfile.TemporaryDirectory() as d:
            code, stdout, _ = self.run_main(["--claim", "it is done", "--out", os.path.join(d, "P.md")])
            self.assertEqual(code, 3)
            self.assertIn("NOT VERIFIED", stdout)
            self.assertNotIn("VERIFIED  ", stdout.replace("NOT VERIFIED", ""))

    def test_bad_results_file_is_reported_not_fatal(self):
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, "bad.json")
            write(bad, "{nope")
            code, _, _ = self.run_main(["--results", bad, "--claim", "[devices] x", "--out", os.path.join(d, "P.md")])
            self.assertEqual(code, 3)
            self.assertIn("Could not collect evidence", read(os.path.join(d, "P.md")))

    def test_option_order_and_bad_tag(self):
        code, _, err = self.run_main(["--expect-text", "x"])
        self.assertEqual(code, 2)
        self.assertIn("--url", err)
        code, _, err = self.run_main(["--claim", "[bogus] x"])
        self.assertEqual(code, 2)

    def test_url_options_bind_to_the_preceding_url(self):
        ns = proof.build_parser().parse_args(["--url", "https://a.test", "--expect-text", "A", "--url", "https://b.test", "--expect-text", "B", "--header", "x:y"])
        self.assertEqual([(u["url"], u["expect"], u["headers"]) for u in ns.urls], [("https://a.test", ["A"], []), ("https://b.test", ["B"], ["x:y"])])


if __name__ == "__main__":
    unittest.main()
