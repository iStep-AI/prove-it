# Changelog

## 0.1.4 (2026-12-27)
- Fixed the SKILL.md frontmatter (a colon in the description made the metadata line invalid). No other change.

## 0.1.3 (2026-12-27)
- Auth headers are never forwarded on a redirect for any request method (POST included); every request to the target origin is fetched with redirects off.
- A claim that names a URL is backed only by a check of exactly that URL (not a parent or child page).
- The page checker now gets a short allow-list of environment variables instead of your whole environment.
- The skill description is limited to software and web work.

## 0.1.2 (2026-12-27)
- Republished 0.1.1 without Python bytecode files (ClawHub cannot scan `.pyc`). No other change.

## 0.1.1 (2026-12-27)
- Removed the promotional sign-off from agent output (SKILL.md, README, evals now assert it is absent).
- A test run counts as passed only when its output shows passing tests; exit 0 with no output or with failures in the output no longer passes.
- VERIFIED needs evidence that matches the claim: `[text]` claims must contain a checked text, and a claim naming a URL needs a check of that URL.
- Any device with a failing verdict, HTTP error or no response now fails the whole report.
- Custom headers are stripped from requests to other origins, including after a redirect from the target origin.
- SKILL.md: live pages are read-only by default (no submitting, buying or deleting without explicit OK); declared what the skill touches; Playwright pinned to 1.62.1 in install lines.

## 0.1.0 (2026-12-27)
- First release: the `prove-it` skill.
- `proof.py` runs your tests and writes PROOF.md. Every claim is VERIFIED, NOT VERIFIED or FAILED. A green run that ran zero tests counts as nothing.
- `device_check.cjs` opens a page on iPhone, iPhone Max, iPad (both ways), Pixel and desktop. It records status, console errors, failed requests, overflow, cut-off elements, small taps and broken links, and builds a contact sheet.
- Header values for protected previews go only to the target origin.
