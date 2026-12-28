# How prove-it decides VERIFIED, NOT VERIFIED and FAILED

Since 0.1.12 this is one rule, not a list of patches. Earlier releases fixed one hole at a time (a device, then a URL or a text,
then several of them in one claim). The rule below covers all of them at once, and every case in the table is a test
(`tests/test_verdict_parts.py`).

## The rule

1. **Split the claim into clauses.** A `;` or a new line starts a new clause. Each clause is judged on its own and the claim
   gets the worst result of its clauses (FAILED, then NOT VERIFIED, then VERIFIED). A `;` inside quotes or a URL does not split.
2. **Find every part a clause names.**
   - *Devices*: every device or device class (iPhone, iPad, phone, tablet, Android, mobile, desktop, a named profile such as
     iPhone 15 Pro Max). Plural words count (iPhones, tablets).
   - *Pages*: every URL and every path (`/a`, `/checkout?step=2`) in the clause, and every page named in words ("the checkout
     page", "the home page"). If it names none, the pages are the pages that were checked, each one.
   - *Texts*: every quoted string, and every `--expect-text` string the clause mentions outside quotes.
   - *Links*: a claim about links needs the page's whole same-site link list checked.
   - *Visual*: any "looks / visible / aligned / design" judgment.
   - *Site scope*: "all pages", "every page", "the whole site", "site-wide".
3. **Each part needs its own passing evidence of the right kind.**
   - Device part: a check of that page on that device (a class word needs a device of that class). Another device never counts.
   - Page part: evidence recorded for that exact page identity (`lib/urlid.cjs`: host and scheme are case-insensitive;
     path, query and `#/route` are exact; a lone `/` equals no path). Evidence with no recorded URL never backs a named page.
     A page named in words is backed by a checked URL whose path contains that word ("the checkout page" -> `/checkout`);
     "the home page" means the root page. Generic words (this, whole, mobile, iPhone ...) are not page names.
   - Text part: the exact string found on that page. If the clause also names devices, found on each of those devices.
     A quoted string is covered by a checked text that is the same or that contains it, never by a shorter one.
   - Link part: a crawl of that page that reached the end of its link list (`truncated` is 0) with nothing broken.
     The crawl runs once, not per device.
   - Visual part: a recorded `--saw` (not blank). Measured numbers cannot prove a judgment.
   - Site scope part: never proven. The crawl is one level deep and cannot list a site, so the report says which pages the
     crawl found that have no evidence, and asks you to name the pages instead.
4. **Combine parts.** In one clause, devices and pages are a cross product: "on iPhone and iPad, /a and /b load" needs
   four checks. To pair them, use a semicolon: "/a loads on iPhone; /b loads on iPad" needs two. Without a named device the
   device part is "whatever was checked passed". Without a named page, every checked page is a part.
5. **Verdict.** Any part with a failing check: FAILED (a failure is never averaged away by passing parts). Else any part
   with no evidence, or with evidence that is empty: NOT VERIFIED, and the reason lists the missing parts. Else VERIFIED.
   Evidence for a part the claim does not name never helps. Evidence that failed for a part the claim does not name does
   not fail that claim, but any failed evidence still makes the report as a whole FAILED.
6. **Untagged claims** still get their kinds from their words, and now also from what they name: a named device or page implies
   a page check. A clause that names nothing provable is NOT VERIFIED ("unscoped"). Tests are judged as before: every test run
   must pass.

## Adversarial cases (each is a test)

| # | Claim (evidence in brackets) | Result | Why |
|---|---|---|---|
| 1 | "/a and /b load on iPhone" [only /a checked on iPhone] | NOT VERIFIED | /b has no evidence (SDI-1) |
| 2 | same, [/a ok, /b ok on iPhone] | VERIFIED | each page has its own pass |
| 3 | "/a, /b and /c fit on iPhone" [a ok, b fails on iPhone, c ok] | FAILED | failing part hidden among passing ones |
| 4 | `says "Free delivery" and "Money back"` [only Free delivery checked] | NOT VERIFIED | the second text has no evidence |
| 5 | same, ["Money back" checked and missing] | FAILED | a failing text fails the claim |
| 6 | `says "Free delivery over $50"` [checked text is "Free delivery"] | NOT VERIFIED | a shorter text does not cover a longer quote |
| 7 | "on iPhone and iPad, /a and /b load" [iPhone/a, iPad/a, iPhone/b] | NOT VERIFIED | cross product: iPad on /b missing |
| 8 | "/a loads on iPhone; /b loads on iPad" [iPhone/a, iPad/b] | VERIFIED | a semicolon pairs them: two cells, not four |
| 9 | "fits on iPhones and iPads" [iPhone only] | NOT VERIFIED | plural wording still names iPad |
| 10 | "all pages fit on iPhone" [a complete `--links` crawl, every page checked] | NOT VERIFIED | a crawl cannot enumerate a site |
| 11 | "all pages fit on iPhone" [crawl cut off at the cap, only the root checked] | NOT VERIFIED | reason lists the crawled pages with no evidence |
| 12 | "no broken links" [crawl cut off at the cap, 10 links unchecked] | NOT VERIFIED | links were missed |
| 13 | "no broken links" [complete crawl, none broken / one broken] | VERIFIED / FAILED | |
| 14 | "/a loads on iPhone" [no evidence / empty device list / links checked 0] | NOT VERIFIED | empty evidence proves nothing |
| 15 | "/a loads on iPhone" [only /b checked, passing; or /b failing] | NOT VERIFIED | evidence for an unnamed page never helps, and never fails this claim |
| 16 | "/About fits" vs evidence for /about; "/a/" vs /a | NOT VERIFIED | path case and trailing slash are page identity |
| 17 | "HTTPS://EXAMPLE.test/a#top" vs /a | VERIFIED | host case and plain anchors are not identity |
| 18 | "/a and /b look right on iPhone" [both pass, no --saw] | NOT VERIFIED | visual part needs a look; with `--saw`: VERIFIED |
| 19 | `says "Free delivery" on iPhone` [found on desktop only] | NOT VERIFIED | text evidence from the wrong device |
| 20 | same, [missing on iPhone, found on desktop] | FAILED | |
| 21 | "iPhone layout fits" [page A: iPhone ok, page B: desktop only] | NOT VERIFIED | no page named, so both checked pages are parts |
| 22 | `the "Buy now" button fits on iPhone` [no text evidence] | NOT VERIFIED | a quoted string is a part |
| 23 | "https://example.test/a." (trailing full stop) vs /a | VERIFIED | punctuation is not part of the URL |
| 24 | "works on iOS/Android" | no page part | a slash between words is not a path |
| 25 | "/a fits on iPhone" [evidence has no recorded URL] | NOT VERIFIED | evidence that cannot say which page it is about |
| 26 | "[links] no broken links on /a on iPhone" [crawl ok] | NOT VERIFIED | link checks run once, not per device |
| 27 | `/a no longer says "Old price"` [Old price found] | NOT VERIFIED | a text check proves presence, never absence |
| 28 | "the checkout page works on iPhone" [only the home page checked] | NOT VERIFIED | a page named in words needs a checked URL with that word in its path |
| 29 | "the home page fits on iPhone" [only /checkout checked] | NOT VERIFIED | home page means the root page |
| 30 | `/a says "iPhone 15 deals"` [desktop only] | VERIFIED | a device word inside quotes is text, not a device |
| 31 | "/a loads on iPhone" (no UI word at all) | decided by evidence | a named page or device implies a page check; "it loads" names nothing and stays NOT VERIFIED |

## The run itself must be valid (0.1.13)

The verdicts above are about the evidence. They only stand if the run that produced the evidence is valid. A run is invalid when:

- the code changed while the checks ran (another commit, or different uncommitted or untracked files at the end than at the start);
- the git state of the code is unknown (not a git repository, git missing or failing, no commit yet), so nothing ties the evidence to a version;
- any evidence could not be collected or was refused (a page check that did not run, a stale, wrong-page or wrong-commit results file).

In an invalid run every claim that would be VERIFIED is NOT VERIFIED with the reason, and so is the overall result (exit code 3); a FAILED claim
stays FAILED. This is one function (`finalize_claims`), the only place a claim's final status is decided: the report, the JSON and the console all
read its result, and the renderer refuses to print VERIFIED for an invalid run. Tests: `tests/test_invalidation.py`.

## What the rule does not do

- A text is a part only when it is quoted or is an `--expect-text` string. An unquoted phrase in a claim ("says free delivery and money back")
  is not read as a text, so quote what you claim: `says "free delivery" and "money back"`.
- Wording is read with plain patterns (device words, "all pages", "the checkout page"). A claim worded in a way no pattern matches falls back
  to the parts it does name; a tag (`[devices]`, `[text]`, `[links]`) states what kind of evidence it needs, and the clause's other words are not interpreted.
- The check is only as good as the page checks behind it: emulated Chromium, the pages opened, the texts asked for.
- Evidence is matched to a claim by kind and page, not by meaning: any passing test run backs a `[tests]` claim, and a tag is taken at its word.
  The report prints the tag, the command and the output so a reader can judge. See docs/threat-review.md for every such limit.
