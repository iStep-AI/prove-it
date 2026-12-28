"""Offline unit tests for proof.py (no network, no browser). Run: python3 -m unittest discover tests"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "prove-it", "scripts"))
import proof  # noqa: E402


def _kind_of(id_):
    return "desktop" if id_ == "desktop" else "tablet" if "ipad" in id_ else "phone"


def device(id_, verdict="pass", problems=None, warnings=None, expect=None, overflow=0, taps=0):
    return {
        "id": id_, "label": id_.title(), "kind": _kind_of(id_),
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


def fresh(r, minutes_ago=1, sha=None, dirty=False):
    """Stamp a results dict as just taken (the shape device_check.cjs 0.1.5 writes)."""
    t = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes_ago)
    r["generatedAt"] = t.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    r["gitSha"], r["gitDirty"] = sha, dirty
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
        # Same shape evidence_from_results builds: which devices were checked travels with the evidence.
        return {"kind": "devices", "status": status, "reason": status,
                "devices": [device("iphone-15", verdict="fail" if status == "failed" else "pass",
                                   problems=["horizontal overflow"] if status == "failed" else None),
                            device("ipad-portrait"), device("desktop")]}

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
        # 0.1.11: only a path that is exactly "/" loses its trailing slash, so /checkout/ is not /checkout
        self.assertEqual(proof.judge_claim("[devices] https://example.test/checkout/ fits on a phone", ev2)["verdict"], proof.NOT_VERIFIED)
        self.assertEqual(proof.judge_claim("[devices] https://example.test/checkout fits on a phone", ev2)["verdict"], proof.VERIFIED)

    def _named(self, devs, url="https://example.test/"):
        return with_ids(proof.evidence_from_results(results(devs, url=url), "D"))

    def test_desktop_only_evidence_cannot_verify_an_iphone_claim(self):
        ev = self._named([device("desktop")])
        for text in ["[devices] the checkout fits on an iPhone", "the iPhone layout works", "[devices] it looks right on mobile",
                     "[devices] the page fits on a phone", "[devices] it works on Android", "[devices] fine on the iPad"]:
            c = proof.judge_claim(text, ev)
            self.assertEqual(c["verdict"], proof.NOT_VERIFIED, text)
            self.assertEqual(c["evidence"], [], text)
            self.assertIn("not checked", c["reason"], text)

    def test_matching_device_evidence_verifies_the_claim(self):
        ev = self._named([device("iphone-15"), device("desktop")])
        c = proof.judge_claim("[devices] the checkout fits on an iPhone", ev)
        self.assertEqual(c["verdict"], proof.VERIFIED)
        self.assertEqual(c["evidence"], ["D1"])
        self.assertEqual(proof.judge_claim("[devices] the page fits on desktop", ev)["verdict"], proof.VERIFIED)
        self.assertEqual(proof.judge_claim("[devices] iPhone 15 fits without sideways scrolling", ev)["verdict"], proof.VERIFIED)

    def test_failing_named_device_fails_the_claim_and_the_report(self):
        devs = [device("iphone-15", verdict="fail", problems=["horizontal overflow 40px"], overflow=40), device("desktop")]
        ev = self._named(devs)
        c = proof.judge_claim("[devices] the checkout fits on an iPhone", ev)
        self.assertEqual(c["verdict"], proof.FAILED)
        self.assertIn("failed", c["reason"])
        self.assertEqual(proof.overall_verdict([c], ev), proof.FAILED)
        # the desktop claim is not rescued or sunk by the iPhone, but the report as a whole is still FAILED
        d = proof.judge_claim("[devices] the page fits on desktop", ev)
        self.assertEqual(proof.overall_verdict([d], ev), proof.FAILED)

    def test_phone_and_tablet_claim_needs_both(self):
        phone_only = self._named([device("iphone-15"), device("desktop")])
        c = proof.judge_claim("[devices] the page works on phone and tablet", phone_only)
        self.assertEqual(c["verdict"], proof.NOT_VERIFIED)
        self.assertIn("tablet", c["reason"])
        both = self._named([device("iphone-15"), device("ipad-portrait")])
        self.assertEqual(proof.judge_claim("[devices] the page works on phone and tablet", both)["verdict"], proof.VERIFIED)
        tablet_fails = self._named([device("iphone-15"), device("ipad-portrait", verdict="fail", problems=["horizontal overflow"], overflow=9)])
        self.assertEqual(proof.judge_claim("[devices] the page works on phone and tablet", tablet_fails)["verdict"], proof.FAILED)

    def test_specific_profile_name_needs_that_profile(self):
        ev = self._named([device("iphone-15"), device("desktop")])
        self.assertEqual(proof.judge_claim("[devices] fits on iPhone 15 Pro Max", ev)["verdict"], proof.NOT_VERIFIED)
        self.assertEqual(proof.judge_claim("[devices] fits on the Pixel 7", ev)["verdict"], proof.NOT_VERIFIED)
        self.assertEqual(proof.judge_claim("[devices] fits on iPad landscape", self._named([device("ipad-portrait")]))["verdict"], proof.NOT_VERIFIED)
        pro = self._named([device("iphone-15-pro-max")])
        self.assertEqual(proof.judge_claim("[devices] fits on iPhone 15 Pro Max", pro)["verdict"], proof.VERIFIED)
        self.assertEqual(proof.judge_claim("[devices] fits on iPhone 15", pro)["verdict"], proof.NOT_VERIFIED)

    def test_device_words_in_a_url_do_not_count_as_devices(self):
        ev = self._named([device("desktop")], url="https://example.test/mobile-menu")
        c = proof.judge_claim("[devices] https://example.test/mobile-menu renders", ev)
        self.assertEqual(c["verdict"], proof.VERIFIED)

    def test_evidence_without_a_device_list_cannot_back_a_named_device(self):
        ev = with_ids([{"kind": "devices", "status": "passed", "reason": "ok"}])
        self.assertEqual(proof.judge_claim("[devices] fits on an iPhone", ev)["verdict"], proof.NOT_VERIFIED)
        bad = with_ids([{"kind": "devices", "status": "failed", "reason": "x"}])
        self.assertEqual(proof.judge_claim("[devices] fits on an iPhone", bad)["verdict"], proof.FAILED)

    def test_device_mentions(self):
        names = lambda t: [n for n, _ in proof.device_mentions(t)]
        self.assertEqual(names("works on iPhone 15 Pro Max and iPad"), ["iPhone 15 Pro Max", "iPad"])
        self.assertEqual(names("phone and tablet"), ["phone", "tablet"])
        self.assertEqual(names("the button changes colour"), [])
        self.assertEqual(names("https://x.test/iphone-page loads"), [])

    def test_known_profiles_match_device_check(self):
        import re
        src = read(os.path.join(HERE, "..", "skills", "prove-it", "scripts", "lib", "devices.cjs"))
        defs = re.findall(r"^\s*'?([a-z0-9-]+)'?: \{ label: '([^']+)', kind: '([a-z]+)'", src, re.M)
        self.assertEqual(sorted(defs), sorted(proof.KNOWN_PROFILES))

    def test_visual_claim_needs_a_recorded_look(self):
        ev = self._named([device("iphone-15"), device("desktop")])
        for text in ["[devices] the iPhone page looks right", "[devices] the hero is visible on the phone",
                     "[devices] the design matches on desktop"]:
            c = proof.judge_claim(text, ev)
            self.assertEqual(c["verdict"], proof.NOT_VERIFIED, text)
            self.assertIn("--saw", c["reason"], text)
            self.assertEqual(proof.judge_claim(text, ev, saw=["hero fully visible, nothing overlaps"])["verdict"], proof.VERIFIED, text)
        # measured claims need no look
        self.assertEqual(proof.judge_claim("[devices] the page fits on an iPhone", ev)["verdict"], proof.VERIFIED)

    def test_visual_claim_that_failed_stays_failed_with_or_without_a_look(self):
        ev = self._named([device("iphone-15", verdict="fail", problems=["horizontal overflow"], overflow=30)])
        self.assertEqual(proof.judge_claim("[devices] the iPhone page looks right", ev, saw=["fine"])["verdict"], proof.FAILED)

    def test_text_found_on_one_page_cannot_verify_a_claim_about_another(self):
        d = device("iphone-15", expect=[{"text": "Free delivery", "found": True}])
        ev = with_ids(proof.evidence_from_results(results([d], url="https://example.test/"), "D"))
        ok = proof.judge_claim("[text] https://example.test/ says Free delivery", ev)
        self.assertEqual(ok["verdict"], proof.VERIFIED)
        other = proof.judge_claim("[text] https://example.test/checkout says Free delivery", ev)
        self.assertEqual(other["verdict"], proof.NOT_VERIFIED)
        self.assertEqual(other["evidence"], [])
        self.assertIn("different page", other["reason"])
        two = with_ids(proof.evidence_from_results(results([d], url="https://example.test/"), "D")
                       + proof.evidence_from_results(results([device("iphone-15", expect=[{"text": "Free delivery", "found": False}])],
                                                             url="https://example.test/checkout"), "D"))
        self.assertEqual(proof.judge_claim("[text] https://example.test/ says Free delivery", two)["verdict"], proof.VERIFIED)
        self.assertEqual(proof.judge_claim("[text] https://example.test/checkout says Free delivery", two)["verdict"], proof.FAILED)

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
        # evidence with no claim is never VERIFIED (0.1.5): nothing was claimed, so nothing is proven
        self.assertEqual(proof.overall_verdict([], passed), proof.NOT_VERIFIED)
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


SECRET_HEADER_NAMES = ["Authorization", "authorization", "AUTHORIZATION", "Proxy-Authorization", "Cookie", "X-Api-Key",
                       "x-api-key", "X-Auth-Token", "X-Access-Token", "X-Client-Secret", "Api-Key", "apikey", "X-Custom-Auth",
                       "Private-Key", "X-Token"]
PLAIN_HEADER_NAMES = ["x-bypass", "Accept-Language", "X-Preview-Branch", "User-Agent", "X-Request-Id"]


class SecretHeaderRejectTests(unittest.TestCase):
    def test_classifier(self):
        for n in SECRET_HEADER_NAMES:
            self.assertTrue(proof.secret_like_header(n), n)
        for n in PLAIN_HEADER_NAMES:
            self.assertFalse(proof.secret_like_header(n), n)

    def test_header_flag_rejected_at_parse_time_with_pointer_to_header_env(self):
        for n in SECRET_HEADER_NAMES:
            with self.subTest(n), mock.patch("sys.stderr", new_callable=io.StringIO) as err, self.assertRaises(SystemExit) as cm:
                proof.build_parser().parse_args(["--url", "https://a.test", "--header", f"{n}: s3cret-value"])
            self.assertEqual(cm.exception.code, 2)
            self.assertIn("--header-env", err.getvalue())
            self.assertNotIn("s3cret-value", err.getvalue())

    def test_plain_header_still_accepted(self):
        for n in PLAIN_HEADER_NAMES:
            ns = proof.build_parser().parse_args(["--url", "https://a.test", "--header", f"{n}: v"])
            self.assertEqual(ns.urls[0]["headers"], [f"{n}: v"])

    def test_run_device_check_also_refuses_and_runs_nothing(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(proof.subprocess, "run") as run, \
                mock.patch.object(proof.os.path, "isfile", return_value=True):
            ev, err = proof.run_device_check({"url": "https://a.test", "headers": ["Authorization: Bearer s3cret-value"],
                                              "expect": []}, d, "device_check.cjs", "node")
        self.assertEqual(ev, [])
        self.assertIn("--header-env", err)
        self.assertNotIn("s3cret-value", err)
        run.assert_not_called()

    def test_header_env_may_still_carry_a_credential_header(self):
        spec = {"url": "https://a.test", "headers": [], "header_envs": ["Authorization=PREVIEW_TOKEN"], "expect": []}
        seen = {}

        def fake_run(cmd, **kw):
            seen["cmd"], seen["env"] = cmd, kw.get("env", {})
            raise RuntimeError("stop")

        with tempfile.TemporaryDirectory() as d, mock.patch.dict(proof.os.environ, {"PREVIEW_TOKEN": "Bearer s3cret-value"}), \
                mock.patch.object(proof.subprocess, "run", side_effect=fake_run), \
                mock.patch.object(proof.os.path, "isfile", return_value=True):
            try:
                proof.run_device_check(spec, d, "device_check.cjs", "node")
            except RuntimeError:
                pass
        self.assertIn("Authorization=PREVIEW_TOKEN", seen["cmd"])
        self.assertNotIn("s3cret-value", " ".join(seen["cmd"]))
        self.assertEqual(seen["env"]["PREVIEW_TOKEN"], "Bearer s3cret-value")


class HeaderEnvTests(unittest.TestCase):
    """--header-env: the secret comes from an env var the user set; only the NAME is in the command."""

    def test_full_header_in_variable(self):
        self.assertEqual(proof.resolve_header_env("PREVIEW_AUTH", {"PREVIEW_AUTH": "x-bypass: s3cret"}), ("x-bypass", "s3cret"))

    def test_value_only_in_variable(self):
        self.assertEqual(proof.resolve_header_env("X-Bypass=PROVEIT_TOK", {"PROVEIT_TOK": "s3cret"}), ("X-Bypass", "s3cret"))

    def test_missing_or_bad_variable_errors_without_leaking_value(self):
        with self.assertRaises(proof.ProofError) as cm:
            proof.resolve_header_env("NOPE", {})
        self.assertIn("NOPE", str(cm.exception))
        with self.assertRaises(proof.ProofError) as cm:
            proof.resolve_header_env("PROVEIT_TOK", {"PROVEIT_TOK": "s3cret-no-colon"})
        self.assertNotIn("s3cret", str(cm.exception))
        with self.assertRaises(proof.ProofError):
            proof.resolve_header_env("not a name; rm", {})

    def test_parser_collects_header_env_per_url(self):
        ns = proof.build_parser().parse_args(["--url", "https://a.test", "--header-env", "PREVIEW_AUTH"])
        self.assertEqual(ns.urls[0]["header_envs"], ["PREVIEW_AUTH"])

    def test_header_env_value_goes_by_env_not_argv(self):
        seen = {}

        def fake_run(cmd, **kw):
            seen["cmd"], seen["env"] = cmd, kw.get("env", {})
            raise RuntimeError("stop")

        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(proof.os.environ, {"PREVIEW_AUTH": "x-bypass: env-s3cret"}), \
                mock.patch.object(proof.subprocess, "run", side_effect=fake_run), \
                mock.patch.object(proof.os.path, "isfile", return_value=True):
            try:
                proof.run_device_check({"url": "https://a.test", "headers": [], "header_envs": ["PREVIEW_AUTH"], "expect": []},
                                       d, "device_check.cjs", "node")
            except RuntimeError:
                pass
        # The value never enters argv. node gets only the variable NAME (--header-env) and reads the value from its own
        # environment, so credential headers never travel through PROVEIT_HEADERS (which now refuses them).
        self.assertNotIn("env-s3cret", " ".join(seen["cmd"]))
        i = seen["cmd"].index("--header-env")
        self.assertEqual(seen["cmd"][i + 1], "PREVIEW_AUTH")
        self.assertEqual(seen["env"]["PREVIEW_AUTH"], "x-bypass: env-s3cret")
        self.assertNotIn("PROVEIT_HEADERS", seen["env"])

    def test_unset_variable_is_reported_as_error(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(proof.os.environ, {}, clear=False), \
                mock.patch.object(proof.os.path, "isfile", return_value=True):
            proof.os.environ.pop("PROVEIT_TEST_UNSET", None)
            ev, err = proof.run_device_check({"url": "https://a.test", "headers": [], "header_envs": ["PROVEIT_TEST_UNSET"], "expect": []},
                                             d, "device_check.cjs", "node")
        self.assertEqual(ev, [])
        self.assertIn("PROVEIT_TEST_UNSET", err)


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
                json.dump(fresh(results(), sha="a" * 40), f)
            out = os.path.join(d, "PROOF.md")
            ok = f'"{sys.executable}" -c "print(\'Ran 2 tests\')"'
            with mock.patch.object(proof, "git_state", return_value=("a" * 40, False)):
                code, stdout, _ = self.run_main(["--test", ok, "--results", rp, "--target-url", "https://example.test/", "--claim", "the mobile layout works and the tests pass", "--saw", "hero fine", "--out", out])
            # 0.1.14: evidence from a saved file never verifies a page claim on its own (the tests half is live and fine)
            self.assertEqual(code, 3, stdout)
            md = read(out)
            self.assertIn("NOT VERIFIED: the mobile layout works and the tests pass", md)
            self.assertIn("SAVED: ", md)
            self.assertIn("seen in saved results (not re-checked in this run)", md)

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


class BuildOnlySuccessTests(unittest.TestCase):
    """0.1.5: a green build is not a passing test. Each runner must show a count of tests that really passed."""

    def test_build_success_without_tests_is_not_proof(self):
        for out in ["[INFO] BUILD SUCCESS\n[INFO] Total time: 2 s", "BUILD SUCCESSFUL in 3s\n2 actionable tasks: 2 executed",
                    "[INFO] Tests run: 0, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS",
                    "[INFO] Tests run: 5, Failures: 0, Errors: 0, Skipped: 5\n[INFO] BUILD SUCCESS",
                    "test result: ok. 0 passed; 0 failed; 0 ignored", "Done in 1.2s", "all good"]:
            self.assertEqual(proof.classify_test(0, out)[0], "empty", out)

    def test_runners_that_show_passing_tests_still_pass(self):
        for out in ["[INFO] Tests run: 5, Failures: 0, Errors: 0, Skipped: 1\n[INFO] BUILD SUCCESS",
                    "test result: ok. 4 passed; 0 failed; 0 ignored", "Tests:       2 skipped, 8 passed, 10 total",
                    "ok  \texample.com/pkg\t0.123s", " PASS  src/a.test.js", "# pass 3"]:
            self.assertEqual(proof.classify_test(0, out)[0], "passed", out)

    def test_custom_runner_with_no_recognizable_summary_is_not_verified(self):
        r = proof.run_test(f'"{sys.executable}" -c "print(\'all checks complete, looks fine\')"')
        self.assertEqual((r["status"], r["exit_code"]), ("empty", 0))
        ev = with_ids([r])
        c = proof.judge_claim("[tests] the suite passes", ev)
        self.assertEqual(c["verdict"], proof.NOT_VERIFIED)
        self.assertEqual(proof.overall_verdict([c], ev), proof.NOT_VERIFIED)
        self.assertEqual(proof.exit_code_for(proof.overall_verdict([c], ev)), 3)


class NoClaimIsNotVerifiedTests(unittest.TestCase):
    def test_report_with_no_claim_is_never_verified(self):
        ev = with_ids([{"kind": "tests", "status": "passed", "reason": "r"}] + proof.evidence_from_results(fresh(results()), "D"))
        self.assertEqual(proof.overall_verdict([], ev), proof.NOT_VERIFIED)

    def test_cli_without_claim_exits_3_and_says_so(self):
        with tempfile.TemporaryDirectory() as d:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = proof.main(["--test", f'"{sys.executable}" -c "print(\'Ran 2 tests\')"', "--out", os.path.join(d, "P.md")])
            self.assertEqual(code, 3)
            md = read(os.path.join(d, "P.md"))
            self.assertIn("# PROOF: NOT VERIFIED", md)
            self.assertIn("nothing is VERIFIED", md)


class StaleResultsTests(unittest.TestCase):
    URL = "https://example.test/"
    HEAD = "a" * 40

    def fr(self, r, **kw):
        kw.setdefault("sha", self.HEAD)
        return fresh(r, **kw)

    def ok(self, data, **kw):
        kw.setdefault("targets", [self.URL])
        kw.setdefault("head", self.HEAD)
        proof.check_results_fresh(data, **kw)

    def refused(self, data, text, **kw):
        with self.assertRaises(proof.ProofError) as cm:
            self.ok(data, **kw)
        self.assertIn(text, str(cm.exception))

    def test_recent_results_for_the_target_pass(self):
        self.ok(self.fr(results()))

    def test_old_results_are_refused(self):
        self.refused(self.fr(results(), minutes_ago=61), "61 minutes old")
        self.ok(self.fr(results(), minutes_ago=61), max_age_min=120)

    def test_missing_or_garbled_or_future_timestamp_is_refused(self):
        r = self.fr(results())
        del r["generatedAt"]
        self.refused(r, "no readable generatedAt")
        r["generatedAt"] = "yesterday"
        self.refused(r, "no readable generatedAt")
        self.refused(self.fr(results(), minutes_ago=-120), "future")

    def test_results_for_another_page_are_refused(self):
        self.refused(self.fr(results(url="https://other.test/")), "not the target page")

    def test_results_need_a_stated_target(self):
        self.refused(self.fr(results()), "say which page", targets=[])

    def test_results_must_match_current_commit(self):
        self.ok(self.fr(results(), sha=self.HEAD), head=self.HEAD)
        self.ok(self.fr(results(), sha=self.HEAD[:10]), head=self.HEAD)
        self.refused(self.fr(results(), sha="b" * 40), "taken at commit", head=self.HEAD)
        self.refused(self.fr(results(), sha=None), "do not record the code version", head=self.HEAD)

    TREE = "c" * 64

    def test_clean_results_do_not_vouch_for_a_dirty_tree(self):
        self.refused(self.fr(results(), dirty=False), "uncommitted changes", head=self.HEAD, dirty=self.TREE)

    def test_dirty_results_only_vouch_for_the_same_uncommitted_changes(self):
        r = self.fr(results(), dirty=True)
        r["gitTree"] = self.TREE
        self.ok(r, head=self.HEAD, dirty=self.TREE)
        self.refused(r, "do not cover", head=self.HEAD, dirty="d" * 64)
        no_tree = self.fr(results(), dirty=True)  # dirty, but no fingerprint of what was dirty
        self.refused(no_tree, "do not cover", head=self.HEAD, dirty=self.TREE)

    def test_uncommitted_changes_that_cannot_be_fingerprinted_are_refused(self):
        r = self.fr(results(), dirty=True)
        r["gitTree"] = self.TREE
        self.refused(r, "cannot be fingerprinted", head=self.HEAD, dirty=True)

    def test_results_from_a_dirty_tree_do_not_vouch_for_a_clean_one(self):
        r = self.fr(results(), dirty=True)
        r["gitTree"] = self.TREE
        self.refused(r, "no longer in the code", head=self.HEAD, dirty=False)

    def test_unknown_git_state_fails_closed(self):
        self.refused(self.fr(results()), "not a git checkout", head=None)
        self.refused(self.fr(results(), sha=None), "not a git checkout", head=None)
        self.refused(self.fr(results()), "not a git checkout", head="")

    def test_unknown_git_state_reasons_from_a_real_checkout_state(self):
        with tempfile.TemporaryDirectory() as top, mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": top}):
            d = os.path.join(top, "work")  # the ceiling keeps git from finding a repository above the scratch folder
            os.makedirs(d)
            self.assertEqual(proof.git_state(d), (None, False))  # not a repository
            subprocess.run(["git", "init", "-q"], cwd=d, check=True)
            self.assertEqual(proof.git_state(d), (None, False))  # no commit yet
        with mock.patch.object(proof.subprocess, "run", side_effect=FileNotFoundError("git")):
            self.assertEqual(proof.git_state("."), (None, False))  # git missing
        with mock.patch.object(proof.subprocess, "run", return_value=mock.Mock(returncode=0, stdout=b"not-a-sha\n")):
            self.assertEqual(proof.git_state("."), (None, False))  # detached/garbled: no usable sha
        bad = [mock.Mock(returncode=0, stdout=b"a" * 40 + b"\n"), mock.Mock(returncode=128, stdout=b"")]
        with mock.patch.object(proof.subprocess, "run", side_effect=bad):
            self.assertEqual(proof.git_state("."), (None, False))  # git status failed

    def test_git_state_fingerprints_uncommitted_changes(self):
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        with tempfile.TemporaryDirectory() as d:
            def git(*a):
                subprocess.run(["git", *a], cwd=d, check=True, env=env, capture_output=True)
            git("init", "-q")
            write(os.path.join(d, "a.txt"), "one")
            git("add", "."); git("commit", "-qm", "x")
            sha, dirty = proof.git_state(d)
            self.assertEqual((len(sha), dirty), (40, False))
            write(os.path.join(d, "a.txt"), "two")
            _, d1 = proof.git_state(d)
            self.assertTrue(isinstance(d1, str) and len(d1) == 64)
            self.assertEqual(proof.git_state(d)[1], d1)  # stable while nothing changes
            write(os.path.join(d, "a.txt"), "three")
            self.assertNotEqual(proof.git_state(d)[1], d1)  # a further edit is a different tree
            git("checkout", "a.txt")
            write(os.path.join(d, "new.txt"), "untracked")
            self.assertTrue(isinstance(proof.git_state(d)[1], str))  # untracked files count as changes

    def test_cli_refuses_stale_results_and_the_claim_stays_not_verified(self):
        with tempfile.TemporaryDirectory() as d:
            rp = os.path.join(d, "results.json")
            write(rp, json.dumps(self.fr(results(), minutes_ago=300)))
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(proof, "git_state", return_value=(None, False)), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = proof.main(["--results", rp, "--target-url", self.URL, "--claim", "[devices] the page fits on a phone", "--out", os.path.join(d, "P.md")])
            self.assertEqual(code, 3)
            md = read(os.path.join(d, "P.md"))
            self.assertIn("refused: the results are 300 minutes old", md)
            self.assertIn("NOT VERIFIED", md)
            self.assertNotIn("### VERIFIED", md)

    def test_cli_refuses_results_from_another_commit(self):
        with tempfile.TemporaryDirectory() as d:
            rp = os.path.join(d, "results.json")
            write(rp, json.dumps(self.fr(results(), sha="b" * 40)))
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(proof, "git_state", return_value=(self.HEAD, False)), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = proof.main(["--results", rp, "--target-url", self.URL, "--claim", "[devices] the page fits on a phone", "--out", os.path.join(d, "P.md")])
            self.assertEqual(code, 3)
            self.assertIn("refused: the results were taken at commit", read(os.path.join(d, "P.md")))

    def test_cli_results_in_an_unknown_git_state_stay_not_verified(self):
        with tempfile.TemporaryDirectory() as d:
            rp = os.path.join(d, "results.json")
            write(rp, json.dumps(fresh(results(), sha="a" * 40)))
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(proof, "git_state", return_value=(None, False)), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = proof.main(["--results", rp, "--target-url", self.URL, "--claim", "[devices] the page fits on a phone", "--out", os.path.join(d, "P.md")])
            self.assertEqual(code, 3)
            md = read(os.path.join(d, "P.md"))
            self.assertIn("not a git checkout", md)
            self.assertNotIn("### VERIFIED", md)

    def test_cli_code_that_changes_during_the_run_is_not_verified(self):
        with tempfile.TemporaryDirectory() as d:
            ok = f'"{sys.executable}" -c "print(\'Ran 2 tests\')"'
            states = [("a" * 40, False), ("b" * 40, False)]
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(proof, "git_state", side_effect=states), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = proof.main(["--test", ok, "--claim", "[tests] the tests pass", "--out", os.path.join(d, "P.md")])
            self.assertEqual(code, 3)
            self.assertIn("the code changed while the checks were running", read(os.path.join(d, "P.md")))


class UrlIdentityTests(unittest.TestCase):
    def test_only_scheme_and_host_are_case_insensitive(self):
        n = proof._norm_url
        self.assertNotEqual(n("https://x.test/About"), n("https://x.test/about"))
        self.assertNotEqual(n("https://x.test/p?Q=A"), n("https://x.test/p?q=a"))
        self.assertEqual(n("HTTPS://X.Com/"), n("https://x.com"))
        self.assertEqual(n("https://X.com/"), n("https://x.com"))

    def test_trailing_slash_only_when_the_path_is_exactly_slash(self):
        n = proof._norm_url
        self.assertEqual(n("https://x.test/"), n("https://x.test"))
        self.assertNotEqual(n("https://x.test/docs/"), n("https://x.test/docs"))

    def test_hash_routes_are_distinct_pages_and_plain_anchors_are_not(self):
        n = proof._norm_url
        self.assertNotEqual(n("https://x.test/#/a"), n("https://x.test/#/b"))
        self.assertNotEqual(n("https://x.test/#!a"), n("https://x.test/#!b"))
        self.assertEqual(n("https://x.test/page#top"), n("https://x.test/page"))
        self.assertEqual(n("https://x.test/page#top"), n("https://x.test/page#bottom"))

    def test_claim_naming_a_different_case_or_route_does_not_match_the_checked_page(self):
        e = {"kind": "devices", "id": "D1", "url": "https://x.test/About"}
        ok, _ = proof.evidence_matches_claim("devices", e, "[devices] https://x.test/About works on iPhone")
        self.assertTrue(ok)
        ok, _ = proof.evidence_matches_claim("devices", e, "[devices] https://x.test/about works on iPhone")
        self.assertFalse(ok)
        e2 = {"kind": "devices", "id": "D1", "url": "https://x.test/#/a"}
        ok, _ = proof.evidence_matches_claim("devices", e2, "[devices] https://x.test/#/b works on iPhone")
        self.assertFalse(ok)


class FreshRunBindingTests(unittest.TestCase):
    """A fresh device check only counts if its results carry this run's id, the requested URL and a new timestamp."""

    def run_with(self, results_for_run, returncode=0, url="https://a.test/"):
        node = sys.executable  # shutil.which needs a real executable; the fake run below never starts it
        seen = {}

        def fake_run(cmd, **kw):
            seen["cmd"] = cmd
            run_id = cmd[cmd.index("--run-id") + 1]
            out = cmd[cmd.index("--out") + 1]
            r = results_for_run(run_id)
            if r is not None:
                write(os.path.join(out, "results.json"), json.dumps(r))
            return mock.Mock(returncode=returncode, stdout="")

        with tempfile.TemporaryDirectory() as d, mock.patch.object(proof.subprocess, "run", side_effect=fake_run), \
                mock.patch.object(proof.os.path, "isfile", side_effect=lambda p: True if p.endswith(".cjs") else os.path.exists(p)):
            ev, err = proof.run_device_check({"url": url, "headers": [], "expect": []}, os.path.join(d, "dc"), "device_check.cjs", node)
        return ev, err, seen

    def good(self, run_id, **over):
        r = fresh(results(url="https://a.test/"), minutes_ago=0)
        r["runId"] = run_id
        r.update(over)
        return r

    def test_matching_run_is_accepted_and_uses_a_new_folder_each_time(self):
        ev, err, seen = self.run_with(lambda rid: self.good(rid))
        self.assertIsNone(err)
        self.assertEqual(ev[0]["kind"], "devices")
        ev2, _, seen2 = self.run_with(lambda rid: self.good(rid))
        self.assertNotEqual(seen["cmd"][seen["cmd"].index("--out") + 1], seen2["cmd"][seen2["cmd"].index("--out") + 1])

    def test_results_left_over_from_an_earlier_run_are_not_used(self):
        ev, err, _ = self.run_with(lambda rid: self.good("0" * 32))
        self.assertEqual(ev, [])
        self.assertIn("run id mismatch", err)
        ev, err, _ = self.run_with(lambda rid: self.good(rid, runId=None))
        self.assertIn("run id mismatch", err)

    def test_old_timestamp_or_wrong_url_is_not_used(self):
        old = lambda rid: self.good(rid, generatedAt="2020-01-01T00:00:00.000Z")
        self.assertIn("older than this run", self.run_with(old)[1])
        other = lambda rid: self.good(rid, url="https://b.test/")
        self.assertIn("not https://a.test/", self.run_with(other)[1])

    def test_only_exit_codes_0_and_1_produce_evidence(self):
        for code in (2, 3, -9, 137):
            ev, err, _ = self.run_with(lambda rid: self.good(rid), returncode=code)
            self.assertEqual(ev, [], code)
            self.assertIn("could not run", err)
        ev, err, _ = self.run_with(lambda rid: self.good(rid), returncode=1)
        self.assertIsNone(err)
        ev, err, _ = self.run_with(lambda rid: None)  # no results file at all
        self.assertIn("could not run", err)


class ShellSyntaxTests(unittest.TestCase):
    def test_plain_commands_run_without_a_shell(self):
        self.assertEqual(proof.split_command("pytest -q tests/", False), (["pytest", "-q", "tests/"], False))
        argv, sh = proof.split_command('python3 -c "print(1 + 2)"', False)
        self.assertEqual((argv, sh), (["python3", "-c", "print(1 + 2)"], False))

    def test_shell_syntax_is_refused_unless_shell_flag(self):
        for cmd in ["npm test && npm run lint", "pytest | tee out.txt", "pytest; echo done", "pytest > out.txt", "CI=1 npm test",
                    "pytest $(echo x)", "pytest `echo x`"]:
            with self.assertRaises(proof.ProofError, msg=cmd):
                proof.split_command(cmd, False)
            self.assertEqual(proof.split_command(cmd, True), (cmd, True))

    def test_quoted_metacharacters_are_just_text(self):
        argv, _ = proof.split_command("pytest -k 'a and b' -m \"x|y\"", False)
        self.assertEqual(argv, ["pytest", "-k", "a and b", "-m", "x|y"])

    def test_empty_and_unbalanced_are_usage_errors(self):
        for cmd in ["", "   ", 'echo "unbalanced']:
            with self.assertRaises(proof.ProofError):
                proof.split_command(cmd, False)

    def test_command_never_reaches_a_shell_by_default(self):
        with mock.patch.object(proof.subprocess, "Popen", side_effect=OSError("stop")) as popen:
            proof.run_test("echo hi")
        self.assertIs(popen.call_args.kwargs["shell"], False)
        self.assertEqual(popen.call_args.args[0], ["echo", "hi"])

    def test_cli_refuses_shell_syntax_with_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = proof.main(["--test", "true && echo Ran 3 tests", "--out", os.path.join(d, "P.md")])
            self.assertEqual(code, 2)
            self.assertIn("--shell", err.getvalue())
            self.assertFalse(os.path.exists(os.path.join(d, "P.md")))


if __name__ == "__main__":
    unittest.main()
