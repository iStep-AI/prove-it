"""Verdict rule 0.1.12: a claim is parsed into ALL its parts and each part needs its own evidence.
Every case here is a row of docs/verdict-rules.md. Offline (no network, no browser). Run: python3 -m unittest discover tests"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "prove-it", "scripts"))
sys.path.insert(0, HERE)
import proof  # noqa: E402
import test_proof as tp  # noqa: E402

V, NV, F = proof.VERIFIED, proof.NOT_VERIFIED, proof.FAILED
A, B, C = "https://example.test/a", "https://example.test/b", "https://example.test/c"


def pages(*specs):
    """Evidence for several pages. Each spec: (url, [device records]) or (url, [device records], links dict)."""
    ev = []
    for spec in specs:
        url, devs = spec[0], spec[1]
        links = spec[2] if len(spec) > 2 else None
        ev += proof.evidence_from_results(tp.results(devs, url=url, links=links), "D")
    return tp.with_ids(ev)


def bad(id_, **kw):
    return tp.device(id_, verdict="fail", problems=["horizontal overflow 40px"], overflow=40, **kw)


def txt(text, found=True):
    return {"text": text, "found": found}


def verdict(claim, evidence, saw=None):
    return proof.judge_claim(claim, evidence, saw=saw)


class PartsTests(unittest.TestCase):
    # ---- 1-3: several pages
    def test_01_two_pages_named_only_one_checked_is_not_verified(self):  # SDI-1
        ev = pages((A, [tp.device("iphone-15")]))
        for claim in [f"[devices] {A} and {B} load on iPhone", "[devices] /a and /b load on iPhone", "/a and /b load on iPhone",
                      f"[devices] {A} and {B} load", f"[devices] {A}, {B}", "[devices] pages /a and /b fit on a phone"]:
            c = verdict(claim, ev)
            self.assertEqual(c["verdict"], NV, claim)
            self.assertIn("/b", c["reason"], claim)
            self.assertNotIn("/a", c["reason"].replace("example.test/a", ""), claim)  # /a is fine: only /b is named as missing
            self.assertEqual(c["evidence"], ["D1"], claim)  # D1 backs the part for /a, nothing backs /b

    def test_02_two_pages_both_checked_is_verified(self):
        ev = pages((A, [tp.device("iphone-15")]), (B, [tp.device("iphone-15")]))
        for claim in [f"[devices] {A} and {B} load on iPhone", "[devices] /a and /b load on iPhone"]:
            c = verdict(claim, ev)
            self.assertEqual(c["verdict"], V, claim)
            self.assertEqual(c["evidence"], ["D1", "D2"])

    def test_03_failing_page_hidden_among_passing_ones_fails_the_claim(self):
        ev = pages((A, [tp.device("iphone-15")]), (B, [bad("iphone-15")]), (C, [tp.device("iphone-15")]))
        c = verdict("[devices] /a, /b and /c fit on iPhone", ev)
        self.assertEqual(c["verdict"], F)
        self.assertIn("D2 devices", c["reason"])
        self.assertIn("failed", c["reason"])
        self.assertEqual(c["evidence"], ["D1", "D2", "D3"])
        self.assertEqual([p["state"] for p in c["parts"]], ["ok", "failed", "ok"])

    # ---- 4-6: several texts
    def test_04_two_texts_named_only_one_checked_is_not_verified(self):
        ev = pages((A, [tp.device("iphone-15", expect=[txt("Free delivery")])]))
        c = verdict('[text] /a says "Free delivery" and "Money back"', ev)
        self.assertEqual(c["verdict"], NV)
        self.assertIn('"Money back"', c["reason"])
        self.assertEqual(verdict('[text] /a says "Free delivery"', ev)["verdict"], V)

    def test_05_a_named_text_that_was_not_found_fails_the_claim(self):
        ev = pages((A, [tp.device("iphone-15", expect=[txt("Free delivery"), txt("Money back", False)])]))
        c = verdict('[text] /a says "Free delivery" and "Money back"', ev)
        self.assertEqual(c["verdict"], F)
        self.assertIn("Money back", c["reason"])
        # a text the claim does not name does not fail it (the report as a whole still does)
        only = verdict('[text] /a says "Free delivery"', ev)
        self.assertEqual(only["verdict"], V)
        self.assertEqual(proof.overall_verdict([only], ev), F)

    def test_06_a_shorter_checked_text_does_not_cover_a_longer_quote(self):
        ev = pages((A, [tp.device("iphone-15", expect=[txt("Free delivery")])]))
        self.assertEqual(verdict('[text] /a says "Free delivery over $50"', ev)["verdict"], NV)
        longer = pages((A, [tp.device("iphone-15", expect=[txt("Free delivery over $50 on all orders")])]))
        self.assertEqual(verdict('[text] /a says "Free delivery over $50"', longer)["verdict"], V)  # finding the longer text finds the quote

    # ---- 7-9: devices x pages
    def test_07_devices_and_pages_in_one_clause_are_a_cross_product(self):
        three_of_four = pages((A, [tp.device("iphone-15"), tp.device("ipad-portrait")]), (B, [tp.device("iphone-15")]))
        c = verdict("[devices] on iPhone and iPad, /a and /b load", three_of_four)
        self.assertEqual(c["verdict"], NV)
        self.assertIn("iPad", c["reason"])
        self.assertEqual(len(c["parts"]), 4)
        all_four = pages((A, [tp.device("iphone-15"), tp.device("ipad-portrait")]), (B, [tp.device("iphone-15"), tp.device("ipad-landscape")]))
        self.assertEqual(verdict("[devices] on iPhone and iPad, /a and /b load", all_four)["verdict"], V)

    def test_08_a_semicolon_pairs_devices_with_pages(self):
        ev = pages((A, [tp.device("iphone-15")]), (B, [tp.device("ipad-portrait")]))
        c = verdict("[devices] /a loads on iPhone; /b loads on iPad", ev)
        self.assertEqual(c["verdict"], V)
        self.assertEqual(len(c["parts"]), 2)
        self.assertEqual(verdict("[devices] /a and /b load on iPhone and iPad", ev)["verdict"], NV)  # same words, one clause: all four
        wrong = verdict("[devices] /a loads on iPad; /b loads on iPhone", ev)
        self.assertEqual(wrong["verdict"], NV)

    def test_09_plural_and_all_wording_names_every_device_of_the_class(self):
        iphone_only = pages((A, [tp.device("iphone-15")]))
        self.assertEqual(verdict("[devices] /a fits on iPhones and iPads", iphone_only)["verdict"], NV)
        c = verdict("[devices] /a fits on all phones", iphone_only)
        self.assertEqual(c["verdict"], NV)
        self.assertIn("Pixel 7", c["reason"])
        self.assertIn("iPhone 15 Pro Max", c["reason"])
        phones = pages((A, [tp.device("iphone-15"), tp.device("iphone-15-pro-max"), tp.device("pixel-7")]))
        self.assertEqual(verdict("[devices] /a fits on all phones", phones)["verdict"], V)
        self.assertEqual(verdict("[devices] /a fits on every device", phones)["verdict"], NV)  # tablets and desktop were not checked
        everything = pages((A, [tp.device(i) for i in ("iphone-15", "iphone-15-pro-max", "pixel-7", "ipad-portrait", "ipad-landscape", "desktop")]))
        self.assertEqual(verdict("[devices] /a fits on every device", everything)["verdict"], V)
        self.assertEqual(verdict("[devices] /a fits on all screen sizes", iphone_only)["verdict"], V)  # not a device class: nothing to expand

    # ---- 10-13: "all pages" and links
    def test_10_all_pages_is_never_proven_even_with_a_complete_crawl(self):
        crawl = {"checked": 2, "skipped": 0, "truncated": 0, "external": 0, "broken": [],
                 "results": [{"url": A, "status": 200}, {"url": B, "status": 200}]}
        ev = pages(("https://example.test/", [tp.device("iphone-15")], crawl), (A, [tp.device("iphone-15")]), (B, [tp.device("iphone-15")]))
        for claim in ["[devices] all pages fit on iPhone", "[devices] every page loads on iPhone", "[devices] the whole site works on a phone",
                      "[devices] it is site-wide", "[devices] each of the pages fits on iPhone"]:
            c = verdict(claim, ev)
            self.assertEqual(c["verdict"], NV, claim)
            self.assertIn("Name the pages", c["reason"], claim)

    def test_11_all_pages_with_a_crawl_that_missed_some_lists_what_has_no_evidence(self):
        crawl = {"checked": 2, "skipped": 3, "truncated": 3, "external": 0, "broken": [],
                 "results": [{"url": A, "status": 200}, {"url": B, "status": 200}]}
        ev = pages(("https://example.test/", [tp.device("iphone-15")], crawl))
        c = verdict("[devices] all pages fit on iPhone", ev)
        self.assertEqual(c["verdict"], NV)
        self.assertIn(A, c["reason"])
        self.assertIn(B, c["reason"])
        self.assertIn("3 link(s) unchecked", c["reason"])

    def test_12_links_claim_with_a_cut_off_crawl_is_not_verified(self):
        cut = {"checked": 25, "skipped": 10, "truncated": 10, "external": 0, "broken": [], "results": []}
        ev = pages((A, [tp.device("iphone-15")], cut))
        c = verdict("[links] there are no broken links on /a", ev)
        self.assertEqual(c["verdict"], NV)
        self.assertIn("10 same-site link(s) were not checked", c["reason"])
        unknown = pages((A, [tp.device("iphone-15")], {"checked": 5, "broken": []}))  # older results: no completeness information
        self.assertEqual(verdict("[links] no broken links on /a", unknown)["verdict"], NV)

    def test_13_links_claim_with_a_complete_crawl(self):
        ok = pages((A, [tp.device("iphone-15")], {"checked": 5, "skipped": 0, "truncated": 0, "external": 0, "broken": []}))
        self.assertEqual(verdict("[links] no broken links on /a", ok)["verdict"], V)
        broken = pages((A, [tp.device("iphone-15")], {"checked": 5, "skipped": 0, "truncated": 0, "external": 0,
                                                       "broken": [{"url": "https://example.test/x", "status": 404}]}))
        self.assertEqual(verdict("[links] no broken links on /a", broken)["verdict"], F)
        cut_and_broken = pages((A, [tp.device("iphone-15")], {"checked": 5, "truncated": 4, "broken": [{"url": "https://example.test/x", "status": 404}]}))
        self.assertEqual(verdict("[links] no broken links on /a", cut_and_broken)["verdict"], F)

    # ---- 14-17: empty evidence, unnamed pages, URL variants
    def test_14_empty_evidence_proves_nothing(self):
        self.assertEqual(verdict("[devices] /a loads on iPhone", [])["verdict"], NV)
        self.assertEqual(verdict("[text] /a says \"Free delivery\"", [])["verdict"], NV)
        self.assertEqual(verdict("[links] no broken links on /a", [])["verdict"], NV)
        no_devices = pages((A, []))
        self.assertEqual(verdict("[devices] /a loads on iPhone", no_devices)["verdict"], NV)
        no_links = pages((A, [tp.device("iphone-15")], {"checked": 0, "truncated": 0, "broken": []}))
        self.assertEqual(verdict("[links] no broken links on /a", no_links)["verdict"], NV)
        self.assertEqual(verdict("[devices] /a loads on iPhone", pages((A, [])) + [])["evidence"], [])

    def test_15_evidence_for_an_unnamed_page_never_helps_or_fails(self):
        passing_b = pages((B, [tp.device("iphone-15")]))
        c = verdict("[devices] /a loads on iPhone", passing_b)
        self.assertEqual((c["verdict"], c["evidence"]), (NV, []))
        self.assertIn("different page", c["reason"])
        failing_b = pages((B, [bad("iphone-15")]))
        c2 = verdict("[devices] /a loads on iPhone", failing_b)
        self.assertEqual((c2["verdict"], c2["evidence"]), (NV, []))  # B's failure is not part of this claim, but the report is still FAILED
        self.assertEqual(proof.overall_verdict([c2], failing_b), F)

    def test_16_case_and_trailing_slash_are_page_identity(self):
        ev = pages(("https://example.test/about", [tp.device("iphone-15")]))
        self.assertEqual(verdict("[devices] /About fits on iPhone", ev)["verdict"], NV)
        self.assertEqual(verdict("[devices] https://example.test/About fits on iPhone", ev)["verdict"], NV)
        self.assertEqual(verdict("[devices] /about/ fits on iPhone", ev)["verdict"], NV)
        self.assertEqual(verdict("[devices] /about fits on iPhone", ev)["verdict"], V)
        route = pages(("https://example.test/app#/cart", [tp.device("iphone-15")]))
        self.assertEqual(verdict("[devices] https://example.test/app#/checkout fits on iPhone", route)["verdict"], NV)
        self.assertEqual(verdict("[devices] /app#/cart fits on iPhone", route)["verdict"], V)
        query = pages(("https://example.test/p?id=1", [tp.device("iphone-15")]))
        self.assertEqual(verdict("[devices] /p?id=2 fits on iPhone", query)["verdict"], NV)
        self.assertEqual(verdict("[devices] /p?id=1 fits on iPhone", query)["verdict"], V)
        self.assertEqual(verdict("[devices] /p fits on iPhone", query)["verdict"], NV)

    def test_17_host_case_and_plain_anchors_are_not_identity(self):
        ev = pages((A, [tp.device("iphone-15")]))
        self.assertEqual(verdict("[devices] HTTPS://EXAMPLE.test/a#top fits on iPhone", ev)["verdict"], V)
        home = pages(("https://example.test/", [tp.device("iphone-15")]))
        self.assertEqual(verdict("[devices] https://example.test fits on iPhone", home)["verdict"], V)

    # ---- 18-22: visual, text on a device, unnamed pages, quotes
    def test_18_visual_part_needs_a_recorded_look(self):
        ev = pages((A, [tp.device("iphone-15")]), (B, [tp.device("iphone-15")]))
        claim = "[devices] /a and /b look right on iPhone"
        c = verdict(claim, ev)
        self.assertEqual(c["verdict"], NV)
        self.assertIn("--saw", c["reason"])
        self.assertEqual(verdict(claim, ev, saw=["   "])["verdict"], NV)  # a blank look is not a look
        self.assertEqual(verdict(claim, ev, saw=["both pages fine, nothing overlaps"])["verdict"], V)
        self.assertEqual(verdict("[text] /a says \"Free\" and is visible", pages((A, [tp.device("iphone-15", expect=[txt("Free")])])))["verdict"], NV)
        broken = pages((A, [bad("iphone-15")]), (B, [tp.device("iphone-15")]))
        self.assertEqual(verdict(claim, broken, saw=["fine"])["verdict"], F)
        # words inside a URL or a quoted text are not claim wording
        plain = pages(("https://example.test/design-system", [tp.device("iphone-15")]))
        self.assertEqual(verdict("[devices] /design-system fits on iPhone", plain)["verdict"], V)

    def test_19_text_found_only_on_another_device_does_not_cover_the_named_device(self):
        ev = pages((A, [tp.device("desktop", expect=[txt("Free delivery")])]))
        c = verdict('[text] /a says "Free delivery" on iPhone', ev)
        self.assertEqual(c["verdict"], NV)
        self.assertIn("not checked on iPhone", c["reason"])
        self.assertEqual(verdict('[text] /a says "Free delivery" on desktop', ev)["verdict"], V)

    def test_20_text_missing_on_the_named_device_fails(self):
        ev = pages((A, [tp.device("iphone-15", expect=[txt("Free delivery", False)]), tp.device("desktop", expect=[txt("Free delivery")])]))
        self.assertEqual(verdict('[text] /a says "Free delivery" on iPhone', ev)["verdict"], F)
        self.assertEqual(verdict('[text] /a says "Free delivery" on desktop', ev)["verdict"], V)
        self.assertEqual(verdict('[text] /a says "Free delivery"', ev)["verdict"], F)  # no device named: every device that checked it

    def test_21_no_page_named_means_every_checked_page_is_a_part(self):
        ev = pages((A, [tp.device("iphone-15"), tp.device("desktop")]), (B, [tp.device("desktop")]))
        c = verdict("[devices] the layout fits on iPhone", ev)
        self.assertEqual(c["verdict"], NV)
        self.assertIn("iPhone", c["reason"])
        self.assertIn(B, c["reason"])
        both = pages((A, [tp.device("iphone-15")]), (B, [tp.device("iphone-15")]))
        self.assertEqual(verdict("[devices] the layout fits on iPhone", both)["verdict"], V)
        one_bad = pages((A, [tp.device("iphone-15")]), (B, [bad("iphone-15")]))
        self.assertEqual(verdict("[devices] the layout fits on iPhone", one_bad)["verdict"], F)

    def test_22_a_quoted_string_in_a_page_claim_is_a_part(self):
        ev = pages((A, [tp.device("iphone-15")]))
        c = verdict('[devices] the "Buy now" button fits on iPhone', ev)
        self.assertEqual(c["verdict"], NV)
        self.assertIn("Buy now", c["reason"])
        with_text = pages((A, [tp.device("iphone-15", expect=[txt("Buy now")])]))
        self.assertEqual(verdict('[devices] the "Buy now" button fits on iPhone', with_text)["verdict"], V)
        missing = pages((A, [tp.device("iphone-15", expect=[txt("Buy now", False)])]))
        self.assertEqual(verdict('[devices] the "Buy now" button fits on iPhone', missing)["verdict"], F)
        # quotes in a tests claim are only words
        t = tp.with_ids([{"kind": "tests", "status": "passed", "reason": "r"}])
        self.assertEqual(verdict('[tests] the "login" flow passes', t)["verdict"], V)

    # ---- 23-26: wording that is not a part
    def test_23_sentence_punctuation_is_not_part_of_a_url(self):
        ev = pages((A, [tp.device("iphone-15")]))
        for claim in [f"[devices] {A}. Fits on iPhone", f"[devices] I opened {A}, it fits on iPhone", f"[devices] ({A}) fits on iPhone"]:
            self.assertEqual(verdict(claim, ev)["verdict"], V, claim)
        self.assertEqual([p["label"] for p in proof.named_pages(f"see {A}; and /b.")], [A, "/b"])

    def test_24_a_slash_between_words_is_not_a_path(self):
        ev = pages((A, [tp.device("iphone-15"), tp.device("pixel-7")]))
        self.assertEqual(proof.named_pages("works on iOS/Android and/or tablets, see src/app.py or 1/2"), [])
        self.assertEqual(verdict("[devices] /a works on iPhone/Android", ev)["verdict"], V)

    def test_25_evidence_without_a_recorded_url_cannot_back_a_named_page(self):
        ev = tp.with_ids([{"kind": "devices", "status": "passed", "reason": "ok", "devices": [tp.device("iphone-15")]}])
        self.assertEqual(verdict("[devices] /a fits on iPhone", ev)["verdict"], NV)
        self.assertEqual(verdict("[devices] it fits on iPhone", ev)["verdict"], V)  # no page named: the page that was checked

    def test_26_link_checks_are_not_per_device(self):
        ev = pages((A, [tp.device("iphone-15")], {"checked": 5, "truncated": 0, "broken": []}))
        c = verdict("[links] no broken links on /a on iPhone", ev)
        self.assertEqual(c["verdict"], NV)
        self.assertIn("not on iPhone", c["reason"])
        self.assertEqual(verdict("[devices, links] /a fits on iPhone and has no broken links", ev)["verdict"], V)

    # ---- 27-31: more ways a part can hide
    def test_27_a_claim_that_a_text_is_gone_cannot_be_proven_by_a_presence_check(self):
        ev = pages((A, [tp.device("iphone-15", expect=[txt("Old price")])]))
        for claim in ['[text] /a no longer says "Old price"', '[text] "Old price" is not on /a', '[text] /a says "Old price" without the banner']:
            c = verdict(claim, ev)
            self.assertEqual(c["verdict"], NV, claim)
            self.assertIn("cannot prove absence", c["reason"], claim)
        self.assertEqual(verdict('[text] /a says "Old price"', ev)["verdict"], V)

    def test_28_a_page_named_in_words_needs_a_checked_page_that_matches(self):
        home_only = pages(("https://example.test/", [tp.device("iphone-15")]))
        c = verdict("[devices] the checkout page works on iPhone", home_only)
        self.assertEqual(c["verdict"], NV)
        self.assertIn('the "checkout" page', c["reason"])
        checkout = pages(("https://example.test/checkout", [tp.device("iphone-15")]))
        self.assertEqual(verdict("[devices] the checkout page works on iPhone", checkout)["verdict"], V)
        both = pages(("https://example.test/checkout", [tp.device("iphone-15")]), ("https://example.test/pricing", [bad("iphone-15")]))
        self.assertEqual(verdict("[devices] the checkout and pricing pages work on iPhone", both)["verdict"], F)
        self.assertEqual(verdict("[devices] the checkout, cart and pricing pages work on iPhone", pages(("https://example.test/checkout", [tp.device("iphone-15")]),
                         ("https://example.test/pricing", [tp.device("iphone-15")])))["verdict"], NV)  # cart was never checked
        self.assertEqual(verdict("[devices] the checkout page and the pricing page work on iPhone", both)["verdict"], F)
        # generic words are not page names
        self.assertEqual(verdict("[devices] this page and the whole page fit on iPhone", home_only)["verdict"], V)

    def test_29_home_page_wording_means_the_root_page(self):
        sub = pages(("https://example.test/checkout", [tp.device("iphone-15")]))
        self.assertEqual(verdict("[devices] the home page fits on iPhone", sub)["verdict"], NV)
        root = pages(("https://example.test/", [tp.device("iphone-15")]))
        for claim in ["[devices] the home page fits on iPhone", "[devices] the landing page fits on iPhone", "[devices] homepage fits on iPhone"]:
            self.assertEqual(verdict(claim, root)["verdict"], V, claim)

    def test_30_device_words_inside_a_quoted_text_are_not_devices(self):
        ev = pages((A, [tp.device("desktop", expect=[txt("iPhone 15 deals")])]))
        self.assertEqual(verdict('[text] /a says "iPhone 15 deals"', ev)["verdict"], V)
        self.assertEqual(verdict('[text] /a says "iPhone 15 deals" on iPhone', ev)["verdict"], NV)

    def test_31_untagged_claims_get_their_kinds_from_what_they_name(self):
        ev = pages((A, [tp.device("iphone-15")]))
        c = verdict("/a loads on iPhone", ev)  # no UI word at all: the named page and device imply a page check
        self.assertEqual(c["verdict"], V)
        self.assertEqual(c["needs"], ["devices"])
        self.assertEqual(verdict("it loads", ev)["verdict"], NV)  # names nothing: unscoped

    # ---- the pieces
    def test_clauses_are_judged_separately_and_the_worst_wins(self):
        ev = pages((A, [tp.device("iphone-15")]), (B, [bad("ipad-portrait")]))
        self.assertEqual(verdict("[devices] /a loads on iPhone; /b loads on iPad", ev)["verdict"], F)
        self.assertEqual(verdict("/a loads on iPhone; it feels fast", ev)["verdict"], NV)  # a clause that names nothing provable
        self.assertEqual(proof.split_clauses('says "a; b" at https://x.test/p;q; and more\nnext'), ['says "a; b" at https://x.test/p;q', "and more", "next"])
        c = verdict("/a loads on iPhone; it feels fast", ev)
        self.assertIn("clause 2", c["reason"])

    def test_apostrophes_are_not_quotes(self):
        self.assertEqual(proof.text_parts("it's fine and that's all, isn't it", ["fine"]), [("fine", "fine")])
        self.assertEqual(proof.text_parts("the 'Buy now' button", []), [("Buy now", "buy now")])

    def test_tests_claims_ignore_pages_and_devices(self):
        t = tp.with_ids([{"kind": "tests", "status": "passed", "reason": "r"}])
        self.assertEqual(verdict("[tests] /api/users returns 200 on iPhone clients", t)["verdict"], V)
        self.assertEqual(verdict("tests pass for /api/users", t)["verdict"], V)

    def test_report_lists_every_part(self):
        ev = pages((A, [tp.device("iphone-15")]))
        c = verdict("[devices] /a and /b load on iPhone", ev)
        md = proof.render_markdown({"overall": proof.overall_verdict([c], ev), "generated": "2026-12-28 00:00", "git": None, "claims": [c],
                                    "evidence": ev, "saw": [], "errors": [], "not_verified": []}, ".")
        self.assertIn("OK: iPhone on /a (D1)", md)
        self.assertIn("MISSING: iPhone on /b", md)

    def test_every_part_label_has_a_state_and_evidence_ids_belong_to_it(self):
        ev = pages((A, [tp.device("iphone-15")]), (B, [bad("iphone-15")]))
        c = verdict("[devices] /a and /b fit on iPhone", ev)
        for p in c["parts"]:
            self.assertIn(p["state"], ("ok", "failed", "missing"))
        self.assertEqual({p["part"]: p["evidence"] for p in c["parts"]}, {"iPhone on /a": ["D1"], "iPhone on /b": ["D2"]})


if __name__ == "__main__":
    unittest.main()
