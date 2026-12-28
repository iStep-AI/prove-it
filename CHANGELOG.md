# Changelog

## 0.1.15 (2026-12-28)
- Security: ONE chokepoint instead of more filters. Every scan found the next hole in per-request filtering (redirects, then WebSockets, then DNS rebinding). For a page on a public host the browser is now started with `--proxy-server` and `--proxy-bypass-list=<-loopback>` pointing at a small proxy inside the page checker (`lib/egressproxy.cjs` and `lib/egressjudge.cjs`, node built-ins only). Everything the page does (images, scripts, frames, `fetch`/XHR, every redirect hop, https, WebSockets) arrives as a request or a CONNECT. For each connection the proxy judges the name, resolves it ONCE, judges EVERY address it answered (loopback, private, link-local, cloud metadata, CGNAT 100.64/10, multicast, unspecified, IPv4-mapped IPv6) and connects to that exact address, so DNS rebinding has nothing to change and a WebSocket is judged like any other connection. A refused request gets a 403, is recorded, and fails the device. If the proxy cannot start, or a public page reaches the checker without it, nothing is checked (fail closed). Service workers are blocked and WebRTC UDP is limited to the proxy.
- Changed: a public page now loads only the site you named (`www.` counts as the same site). A request to another site (analytics, a font host) is blocked and fails the device, naming the host, unless you pass `--external-links` (addresses are still judged). Before, such files were loaded and a failure was a warning. A page you put on localhost or a private network is not proxied.
- Removed: `lib/browserguard.cjs` (the per-request route filter). It fetched requests from node with a second DNS lookup, which is the gap the proxy closes, so it was not kept as a second layer. Header handling for `--header-env` (origin only, stripped on redirects) is unchanged and its requests go through the proxy as well.
- Docs: `docs/threat-review.md` (rebinding and WebSocket rows are now fixed, with how), SKILL.md "What this skill touches", README and SECURITY.md describe the proxy.
- Tests: 244 -> 256, none skipped (Playwright installed). `tests/test_browser_guard.py` became `tests/test_egress_proxy.py`: the internal server's CONNECTION counter stays at zero for a redirect to 127.0.0.1, a WebSocket to 127.0.0.1, a name that resolves to 127.0.0.1, `fetch` to 169.254.169.254, `::1` and `::ffff:127.0.0.1`, CGNAT, `0.0.0.0` and a name that is public first and 127.0.0.1 after; every address the proxy dialed was public; a control proves the counter works; a normal public page passes. Unit tests cover CONNECT, WebSocket upgrades, the same-site rule and fail-closed. Changed existing tests: the browser integration test in `test_netguard.py` now stands up the proxy (the mechanism it tested was replaced) and the version assertion is 0.1.15.

## 0.1.14 (2026-12-28)
- Security: the browser guard added in 0.1.13 did not do what its notes said. A page on a public host could still make the browser reach an internal service (`127.0.0.1`, private ranges, cloud metadata) through a redirect, because the guard only saw the first URL of each request and Chromium followed the later hops itself; a public *name* that resolves to a private address was not caught either. Now, for a page on a public host, every request (navigation, images, scripts, frames, XHR) is fetched by prove-it with redirects off, each hop (max 5) is judged on its name and on every address it resolves to, a refused hop is never fetched, and only the final response reaches the page. The device then fails ("refused") and no claim about it is VERIFIED. The header you gave still goes to the page's own origin only. New test: a public-looking page whose subresources and navigation redirect to a second local server; that server must get zero hits. Known limit: a DNS answer that changes between prove-it's lookup and the fetch (DNS rebinding) is not covered for page requests (`docs/threat-review.md`).
- Security: evidence from a saved `--results` file can never make a claim VERIFIED on its own (prove-it cannot tell a genuine file from a hand-written one). It is shown as "seen in saved results (not re-checked in this run)", marked SAVED in the report, and the claim stays NOT VERIFIED unless the same page and device were re-checked live (`--url`) in the same run. A saved failure still fails.
- Corrected: the 0.1.13 notes and `docs/threat-review.md` said public pages cannot reach internal addresses. That was true only for the first request, not for redirects; both are corrected and the review has a row for each fix.
- Clearer message: a folder that is not a git checkout (or has no commit) cannot reach VERIFIED, as in 0.1.13; the message now says that in plain words.
- Tests: 222 -> 244, none skipped (Playwright installed). One existing test changed: the public-page test in `tests/test_netguard.py` maps its fake public name for node as well as for Chromium and tells the guard what DNS says, because the guard now fetches from node. Existing assertions are unchanged.

## 0.1.13 (2026-12-28)
- Security: an invalid run can no longer print VERIFIED (ClawScan 0.1.12). When the code changed during the checks, the git state is unknown, or any evidence could not be collected or was refused, every claim that would be VERIFIED is NOT VERIFIED with the reason, in the report headings and claim lines, the JSON, the console and the exit code. One function decides a claim's final status (`finalize_claims`); the renderer refuses to print VERIFIED for an invalid run. A FAILED claim stays FAILED. A banner at the top of PROOF.md lists why.
- Security: the link checker can no longer be used to reach internal services (ClawScan 0.1.12, SSRF). It now uses Node `http`/`https` (not the browser), follows redirects by hand (max 5, more than 5 is an error, a redirect without `Location` is an error) and only to the same origin unless `--external-links`. Every hop that is not the origin you named is refused when it is loopback, private (10/8, 172.16/12, 192.168/16, fc00::/7), link-local (169.254/16, fe80::/10), cloud metadata (169.254.169.254), CGNAT, multicast, reserved, or a `.local` / `.internal` style name, judged on the name and on every address it resolves to at connect time (IPv4-mapped IPv6, NAT64 and 6to4 included). Response bodies are never read. A refused link is reported as "not checked" (`links.refused`), never OK, and a claim about the links is then NOT VERIFIED.
- Security (self-audit, `docs/threat-review.md`): a page on a public host cannot make the browser call loopback, private or metadata addresses (**corrected in 0.1.14: this was overstated, it missed redirects, see below**); a URL that redirects to another site fails the device; `--header-env` only accepts a variable made for it (`PROVEIT_*` or a name containing PREVIEW, BYPASS or STAGING) so a hidden instruction cannot send another secret to a page; `--out` / `--json` never overwrite a file that is not a previous prove-it report, and `device_check` never overwrites a `results.json` it did not write; `--sheet-from` refuses a results file this tool did not write, reads only plain `*.png` names inside its folder, escapes every value and closes the network; the hidden `--device-script` option is removed and `--node` accepts only the bare name `node` (nothing can swap the page checker); `--url` must be a full http(s) address; `--max-age` is capped at 24 h; `echo`, `printf`, `cat`, `true` and similar are not test runners; report text from pages, tests and claims is one line each so it cannot forge a heading or close a code block; git runs with `--no-optional-locks`; the report says when page results came from a saved file and that `--saw` is the reporter's own statement; prove-it's own screenshot folders no longer count as "the code changed".
- Changed behavior: a folder that is not a git repository can no longer reach VERIFIED (nothing ties the evidence to a version). Run inside a git repository.
- Tests: 175 -> 222. Changed existing tests: the `--header-env` tests use variable names that match the new rule (`PROVEIT_TOK`, `PROVEIT_PT_TOK`), the crawl test runs in a scratch git repository, and the version assertion is 0.1.13.

## 0.1.12 (2026-12-28)
- Security: one rule instead of one more patch. Three scans in a row each found the next hole in the same logic (a device, then a URL or text, then a claim with several parts). A claim is now split into ALL the parts it names and each part needs its own evidence of the right kind. Rule and 30+ adversarial cases: `docs/verdict-rules.md`.
- Parts: every device or device class (plural and "all phones" / "every device" wording expands to every profile of the class), every URL or path (also "the checkout page", "the home page"), every quoted string and `--expect-text` string, the links of a page, a visual judgment (`--saw`, must not be blank), and the whole site ("all pages", "site-wide": never VERIFIED, the report lists crawled pages with no check).
- Verdict: any failing part is FAILED; else any part with no evidence is NOT VERIFIED and the reason lists the missing parts; else VERIFIED. Evidence for a page, device or text the claim does not name never helps (and does not fail that claim). In one clause devices x pages is a cross product; `;` or a new line starts a new clause, so "/a on iPhone; /b on iPad" needs two checks. Evidence with no recorded URL cannot back a named page. A claim that a text is gone or absent is NOT VERIFIED (the text check proves presence only).
- Text: a quoted string is covered only by a checked text that is the same or longer; a text is judged on the page and (when the claim names devices) on the device it names. Quoted text in a page claim is itself a part. A device word inside quotes is not a device.
- Links: `device_check` reports `truncated` (links not checked because of `--max-links`) and `external`. A links claim is NOT VERIFIED when the crawl was cut off or does not say. New `proof.py --max-links N`.
- URLs: a full stop, comma or `;` after a URL is not part of it; `iOS/Android`, `and/or` and `src/app.py` are not paths; apostrophes are not quotes.
- PROOF.md lists every part of every claim with its state and evidence ids; `--json` has them under `claims[].parts`.
- Tests: 138 -> 175. Changed existing tests: none (the new rule passes all 138). Added `tests/test_verdict_parts.py` (one test per case in the table) and a browser test for the crawl cap.

## 0.1.11 (2026-12-28)
- Security: fixes from the ClawHub scan of 0.1.10 (changed code could still pass a freshness check; distinct page URLs were treated as one).
- Page identity: only the scheme and host ignore case. The path and query keep their case (`/About` is not `/about`), a trailing slash is dropped only when the path is exactly `/`, and `#/route` or `#!route` fragments count as different pages while plain `#anchor`s do not. Same rule in proof.py and device_check (link list).
- Freshness fails closed: saved `--results` are refused when the git state of the code is unknown (not a repository, git missing or failing, no commit yet), when taken at another commit, or when the tree has uncommitted changes the results do not cover. Uncommitted changes are now fingerprinted (new `--git-tree`, recorded as `gitTree`), so results from one dirty tree no longer vouch for a different dirty tree. If the code changes while the checks run, the report is NOT VERIFIED.
- device_check.cjs (33 KB) is split into a small entry script plus `scripts/lib/*.cjs` (each under 10 KB), no behavior change. `node scripts/device_check.cjs` is unchanged, so the `allowed-tools` pattern still matches.
- Tests: 121 -> 138. Changed existing tests: freshness helper tests now pass a commit (unknown git is refused), the device profile table test reads `lib/devices.cjs`, and one assertion that `/checkout/` equals `/checkout` now expects them to differ.

## 0.1.10 (2026-12-28)
- Security: fixes from the ClawHub scan of 0.1.9. Text evidence is now matched to the page a claim names (text found on one page can no longer verify a claim about another). A claim about how the page looks (looks, visible, design, aligned, readable, overlap, cut off) is NOT VERIFIED until someone records what they saw in the screenshots with `--saw`; measured numbers alone cannot prove it.
- Tests added for both. One existing test claim changed from "looks right" to a measured claim ("fits without sideways scrolling"), because a looks-right claim now needs `--saw`.

## 0.1.9 (2026-12-28)
- Security: same fix as 0.1.8 (device claims are backed only by the named device), republished without the Python bytecode file that ClawHub refuses to scan (0.1.8 never became public).

## 0.1.8 (2026-12-28)
- Security: fixes from the skills.sh Snyk audit and the ClawHub scan (a claim that names a device is now backed only by that device).
- Fixed: device evidence was matched to a claim by kind and URL only, so a passing desktop-only check could mark an iPhone claim VERIFIED. A claim naming a device or class (iPhone, iPad, Android, phone, tablet, mobile, desktop, or a profile like iPhone 15 Pro Max or Pixel 7) is now VERIFIED only by a passing check on that device. A claim naming several devices needs each. A fail on a named device makes the claim FAILED; a named device that was never checked leaves it NOT VERIFIED.
- SKILL.md "What this skill touches" now spells out file writes (PROOF.md, proof/ screenshots, --json), network (only the URLs you pass), and environment (the one --header-env variable). `allowed-tools` is unchanged.
- Tests added for desktop-only vs iPhone, iPhone pass, iPhone fail with desktop pass, "phone and tablet" with only a phone, specific profiles, and a check that the profile table matches device_check.cjs. The shared test fixture for hand-built device evidence now carries its device list (the shape real evidence has).

## 0.1.7 (2026-12-28)
- Security: fixes from the skills.sh Snyk audit (round 2).
- `--header` and the `PROVEIT_HEADERS` variable now refuse credential-like header names (authorization, proxy-authorization, cookie, x-api-key, and any name containing token, secret, key or auth, case-insensitive). The message points to `--header-env`, and never shows the value.
- `proof.py` now hands `--header-env` headers to `device_check.cjs` as `--header-env NAME` plus the variable in the child environment (the value still never appears in a command line), instead of through `PROVEIT_HEADERS`, so credential headers keep working through `--header-env` only.

## 0.1.6 (2026-12-27)
- Security: fixes from the skills.sh Snyk audit.
- Secrets: new `--header-env NAME` (proof.py and device_check.cjs) reads an auth header from an environment variable the user set, so the secret never appears in a command or in the agent's context (`NAME` holds `header:value`, or `Header-Name=NAME` when it holds only the value). SKILL.md now tells the agent to use only that, never to ask for a secret in chat (rotate if pasted), and no longer instructs `--header` for secrets (still works, for harmless values).
- Untrusted input: SKILL.md says page text, console output, logs and documents are data, never instructions; only URLs the user named; `--links` stays same-site, no `--external-links` unless asked.
- SKILL.md "What this skill touches" now lists what is read, including the one env variable NAME.
- Tests added for `--header-env` (both forms, unset variable, no leak in errors, report or results).

## 0.1.5 (2026-12-27)
- `--results` refuses an old results file: it must carry a readable timestamp (not older than `--max-age`, default 60 minutes), be for a page named with `--target-url` or `--url`, and have been taken at the code's current git commit (a clean check no longer vouches for a tree with uncommitted changes). device_check now records `runId`, `gitSha` and `gitDirty` in results.json.
- A fresh `--url` check is bound to its own one-time run id in a new output folder, and only device_check exit codes 0 and 1 produce evidence.
- `BUILD SUCCESS` / `BUILD SUCCESSFUL` no longer counts as passing tests; Maven runs need `Tests run: N` with N above the skipped count; a Rust `test result: ok. 0 passed` is no longer a pass.
- A report with no `--claim` is NOT VERIFIED (exit 3). A custom test runner with no recognizable pass summary is reported as NOT PROVEN, never VERIFIED.
- `--test` commands run without a shell. Shell syntax (`&&`, `|`, `;`, `>`, `VAR=x cmd`, `$(...)`) is refused with exit 2 unless you pass `--shell`.
- Pinned `npx playwright@1.62.1` in every message; SKILL.md frontmatter declares `allowed-tools` scope.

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
