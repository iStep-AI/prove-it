# Threat review (0.1.14)

A line-by-line read of `skills/prove-it/scripts/proof.py` and every file in `skills/prove-it/scripts/lib/*.cjs` plus `device_check.cjs`,
done as an adversary. For each thing the tool can do it says what an attacker could try, and whether that is **fixed** (with the
test that proves it) or **safe / a stated limit** (and why). Every "fixed" row has a test; the test file is named in the row.

## Who the attacker is

prove-it protects a person from an agent that says "done" when it is not, and from text the agent reads (a web page, a log, a test
output, a results file, a README) that tries to steer it. The attacker therefore controls **content** (pages, logs, files, link
targets, redirect targets, DNS answers for names they own) and possibly **what the agent is told to type**. prove-it does not defend
against an agent that already has an unrestricted shell and wants to lie: that agent can edit PROOF.md by hand. The report shows the
commit, the exact commands and the evidence ids so that a person can check; it is not a signature.

## 1. Every path to a false VERIFIED

| # | Path | Status |
|---|---|---|
| 1 | Code changes while the checks run (a test edits files, a commit lands, a file is added) and claims still print VERIFIED. ClawScan 0.1.12 SDI-1. | **Fixed.** `finalize_claims` is the single place a claim can end up VERIFIED. Any invalid run turns every VERIFIED claim into NOT VERIFIED with the reason, in the report heading, the claim line, the JSON, the console and the exit code. `render_markdown` refuses to print VERIFIED for an invalid run as a second guard. `tests/test_invalidation.py` (mocked states, real git edit / new file / commit during the run). |
| 2 | Git state unknown (not a repository, git missing or failing, no commit yet): the tool cannot show the code stayed the same, but used to print VERIFIED for tests and fresh page checks. | **Fixed.** Unknown git state invalidates the run. A folder that is not a git repository cannot reach VERIFIED. |
| 3 | Any evidence collection error (a `--url` check that failed to run, a stale or refused `--results`) next to claims about other evidence. | **Fixed.** Every entry in `errors` invalidates the run (same function as 1). |
| 4 | prove-it's own screenshot folder (`proof/device-check-*`) counted as "the code changed", or a repo that does not ignore it. | **Fixed (false invalidation, not a false pass).** Only `device-check-*` folders created by this run are left out of the fingerprint; anything else under `proof/` still counts. |
| 5 | `--test "echo 5 passed"` (or `printf`, `cat`, `true`, `yes`...): exit 0 and a printed pass line. | **Fixed for programs that only print** (`NOT_A_TEST_PROGRAMS`). **Limit:** any program can print "Ran 5 tests" (`python -c print(...)`, a shell script). prove-it cannot tell a real runner from a script that imitates one. The report prints the exact command and the last lines of output so a reader can see it. |
| 6 | A URL that redirects to another site (a login, a parking page, an error page) answers 200 there, so every number describes the wrong page. | **Fixed.** A redirect to another host fails the device ("redirected to another site"); a same-site redirect to a different path is a warning that names the final URL. `tests/test_invalidation.py::RedirectToAnotherSite`. **Limit:** a login wall rendered at the same URL with no redirect looks like a page. |
| 7 | A link check that says OK without having checked: more than 5 redirects ended on a 3xx and counted as fine; a 3xx without `Location` counted as fine. | **Fixed.** Both are errors (broken). A link that was refused on purpose (internal address, redirect to another origin) is reported as "not checked", never OK, and a claim about the links is then NOT VERIFIED. `tests/test_netguard.py`. |
| 8 | A custom page checker (the hidden `--device-script` option) or another program passed as `--node`, writing any results it likes. | **Fixed.** `--device-script` is removed (the packaged script is always used) and `--node` accepts only the bare names `node`, `nodejs`, `node.exe` (found on PATH). No override variable exists. |
| 9 | A hand-written `results.json` passed to `--results`. | **Fixed in 0.1.14 (was a limit).** Evidence loaded from a saved file can never make a claim VERIFIED on its own: it is shown as "seen in saved results (not re-checked in this run)", marked SAVED in the report, and the claim stays NOT VERIFIED unless the same page and device were re-checked live (`--url`) in the same run. A saved failure still fails. There is no secret to sign a file with, so prove-it does not try to tell a genuine one from a forged one; it just never counts it as proof (`tests/test_saved_results.py`). `--url` runs the checker itself with a one-time run id and is the safe path. |
| 10 | `--max-age 999999` to reuse results from before a deploy. | **Fixed.** `--max-age` must be 0 to 1440 minutes. |
| 11 | Test output, console errors, claim text or file names containing line breaks that start a `### VERIFIED: ...` heading, or a "```" that closes the code block. | **Fixed.** Report text is one line (control characters become spaces), fences in output are neutralised, screenshot paths in links are percent-encoded. `tests/test_invalidation.py::ReportInjection`. |
| 12 | `--saw "looks fine"` satisfying "looks right". | **Limit.** It is the reporter's own statement. The report now says so next to the verdict. A person is expected to read the screenshots. |
| 13 | A claim tagged `[tests]` that is really about a page, or any passing test run backing "the payment tests pass". | **Limit, by design.** A tag states what kind of evidence the claim needs; the claim's other words are not reinterpreted, and evidence is matched by kind and page, not by meaning. The report prints "Needs: tests (tagged)" and the command that ran. |
| 14 | Expected text that is present but invisible (opacity 0, off-screen). | **Limit.** The text check reads the page's rendered text. Visibility is a visual judgment and needs `--saw`. |
| 15 | Blind spots of the "code did not change" check: files ignored by `.gitignore`, files outside the repository, the inside of submodules, a `--shell` test that `cd`s into another repository. | **Limit, stated.** The check covers the commit, tracked changes and untracked files that are not ignored, in `--cwd` (default: the current folder). A run that creates untracked files in the repository is invalid: add them to `.gitignore`. |
| 16 | Emulated devices instead of real iOS Safari / Android Chrome; logged-in screens; multi-step flows; third-party failures that only warn. | **Limit, stated** in every report under "NOT verified". |
| 17 | The report is plain text and can be edited afterwards. | **Limit.** It records the commit and the evidence ids; it is not signed. |

## 2. Every outbound request

| Request | Who decides the target | Controls |
|---|---|---|
| Headless Chromium opens the page, once per device (6 profiles) | The user (`--url`), nothing else | A fresh browser context per device: no cookies, no stored logins. The page loads what it loads (scripts, images, XHR); this is the same exposure as opening the URL in a private window. **0.1.13 overstated this and was wrong:** it checked only the first URL of each request, and Chromium follows redirect hops itself, unseen, so a public page could still make the browser reach an internal service through a redirect (a `302` to `127.0.0.1`), and a public *name* that resolves to a private address was not caught. **Fixed in 0.1.14** (`lib/browserguard.cjs`, `tests/test_browser_guard.py`): when the URL's host is public, every request of the page (navigation, images, scripts, frames, XHR) is fetched by prove-it with redirects off and the hops are followed by hand, at most 5. Each hop is judged on its host name (loopback, private, link-local, cloud metadata, `.local`/`.internal`, non-http(s)) and on every address the name resolves to; a refused hop is never fetched, the request is blocked, the device fails ("refused") and no claim about it is VERIFIED. Only the final response reaches the page. The navigation itself is resolved the same way, and the page is reported at the URL it lands on. The header you gave goes to the page's own origin only, on every hop. The test serves a public-looking page whose images, scripts, frames and navigation redirect to a second local server and asserts that server's hit counter stays at zero (and a control proves the counter can see a hit). A page the user put on localhost or a private network is exempt: it is supposed to call its own services. WebSockets to an internal *name* or literal address are refused; a WebSocket to a public name that resolves inside is not. **Limit:** the name is resolved by prove-it and again by the fetch, so a DNS answer that changes in between (DNS rebinding) could still pass for page requests; the link checker below judges the address it connects to and has no such gap. |
| Request header for a protected preview (`--header-env NAME`) | The user created the variable | Sent only to the origin of `--url`; removed from any request to another origin, including after redirects (Playwright route handler, existing tests). **New in 0.1.13:** the variable name must start with `PROVEIT_` or contain `PREVIEW`, `BYPASS` or `STAGING`, so text in a page or log cannot make the agent send `GITHUB_TOKEN` or a cloud key to a URL of its choosing (`header_env_name_ok`, same rule in `headers.cjs`). The value is never written to a report, results file or log. |
| Link check (`--links`): one GET per link, up to `--max-links` | Links found on the page | **Fixed in 0.1.13 (ClawScan 0.1.12 environment_proportionality / SSRF).** Node `http`/`https`, not the browser, with redirects followed by hand (max 5). A redirect is followed only to the same origin unless `--external-links` is set. Every hop that is not the origin the user named is refused when its host is loopback, private (10/8, 172.16/12, 192.168/16, fc00::/7), link-local (169.254/16, fe80::/10), cloud metadata (169.254.169.254), CGNAT, multicast, reserved, or named `.local`, `.internal`, `.localhost`, `.lan`, `.home.arpa`, `.corp`, `.intranet`, `.private`, `.localdomain`. The host name is judged first (IPv4 in decimal/hex/octal form is normalised by the URL parser; IPv4-mapped IPv6, NAT64 and 6to4 are judged), and then **every address the name resolves to is judged again at connect time** (custom `lookup`), so a DNS answer that changes between check and connect cannot slip through. Only `http:` and `https:` are requested. **The response body is never read**: the connection is dropped as soon as the status line and headers arrive (`tests/test_netguard.py::test_response_bodies_are_never_read`). Headers go to the named origin only. Tests: a local server redirecting to `127.0.0.1`, `localhost`, `[::1]`, `169.254.169.254`, `10.x`, `.internal`, a DNS name that resolves to loopback, and to another origin. Old code contacted the internal server in this scenario; new code does not. |
| Contact sheet page | Local data | **New in 0.1.13:** every request from that page is aborted. |
| `proof.py` itself | None | No sockets, no `urllib.request`, no HTTP library. It only starts subprocesses (section 4). |
| Installing Playwright or Chromium | The user | prove-it never installs anything; it prints the install line and asks. |
| Nothing is sent to iStep or to any third party. | | |

## 3. Every file write

| Write | Where | Controls |
|---|---|---|
| `PROOF.md` | `--out` (default `./PROOF.md`) | **Fixed in 0.1.13:** an existing file is replaced only if it is empty or starts with `# PROOF:` (a previous report). Any other file, or a folder, is refused before anything runs. |
| JSON report | `--json FILE` | Same rule: replaced only if it is a previous prove-it report. |
| Page-check folder | `<work dir>/device-check-N-<run id>/` (new, unique per run) | Created by `proof.py`; holds `results.json`, `<device>.png`, `<device>-fold.png`, `contact-sheet.png`. |
| Same files | `device_check.cjs --out DIR` run directly | **Fixed in 0.1.13:** an existing `results.json` in DIR that this tool did not write makes it stop with exit 2. |
| `--sheet-from FILE` | Rewrites FILE (adds `contactSheet`) and writes `contact-sheet.png` next to it | **Fixed in 0.1.13:** refused unless FILE was written by `device_check`. Screenshot names read from FILE must be plain `*.png` names inside its folder (no `..`, no folders); every value placed in the sheet is escaped or turned into a number; network is closed (`tests/test_invalidation.py::SheetFromIsUntrusted`). Before 0.1.13 a crafted results file could make the sheet read any file as a picture and inject HTML. |
| Git | `git --no-optional-locks` (0.1.13) | Read-only: `rev-parse`, `status`, `diff`, `ls-files`; no index refresh, no writes. |
| Nothing else | | No deletes, moves or copies anywhere in the scripts. `--test` commands write what the user's own command writes. |

## 4. Every subprocess

| Subprocess | Arguments | Safe because |
|---|---|---|
| The test command (`run_test`) | The user's `--test` string | The one command the user chose. Run as an argument list, **without a shell** (shell syntax is refused). `--shell` is an explicit opt-in. The report prints the command. This is the product's purpose; it is not injection because nothing in a page, log or results file ever becomes part of the command. **Limit:** SKILL.md pre-approves `python3 scripts/proof.py *` (`allowed-tools`), so a host that honours it will not prompt before running whatever `--test` (and `--shell`) says. That is the cost of a test runner. Do not keep the pre-approval in a session that reads content you do not trust; the full command line is in the report. |
| `git` (`_git`) | Fixed argument lists (`rev-parse`, `status`, `diff HEAD --binary`, `ls-files -o -z`); the only variable parts are pathspecs built from folders prove-it created itself | `git` from PATH, `shell=False`, timeout 30 s, any failure means "unknown" (which invalidates the run). |
| Page checker | `node <packaged device_check.cjs> <url> --out ... --run-id ... [--git-sha ...] [--header-env NAME] [--expect-text T] [--devices D] [--links]` | List arguments, no shell. `--url` must be a full `http(s)://` address (0.1.13), so it cannot be read as an option. The script and the `node` binary cannot be replaced (0.1.13, see row 8 above). The child receives only an allow-list of environment variables plus the one header variable the user named. |
| Chromium | Started by Playwright | Headless, no user profile. |
| `device_check.cjs` | | No `child_process` use at all. |

## 5. Reads, environment and code loading

- Reads: the `--results` / `--sheet-from` file the user names, the project files the user's own test command reads, `git` output,
  environment variables `PATH` and friends (allow-list), `PROVEIT_HEADERS` (set by `proof.py`, refuses credential names), the one
  `--header-env` variable. Nothing else.
- Code loading: `device_check.cjs` loads Playwright with `require`: first `PLAYWRIGHT_PATH` (set by the user), then `playwright`
  resolved from the skill's own folder tree, then from the current project. A hostile `node_modules/playwright` in one of those
  places would run. Those are folders the user controls, and the user's own test command already runs code from the project; but
  do not run prove-it on a repository you do not trust.
- The environment variable allow-list passed to the page checker includes `NODE_OPTIONS` and `PLAYWRIGHT_*` because Node and Playwright
  need them; they come from the user's shell.

## 6. Scanner findings (ClawScan 0.1.12) and what was done

| Finding | Verdict |
|---|---|
| Claims stay VERIFIED after the evidence is invalidated (SDI-1) | **Real. Fixed** (1.1 to 1.3). |
| Page requests follow redirects to internal services (found by self-audit after 0.1.13 claimed otherwise) | **Real. Fixed in 0.1.14** (section 2, `browserguard.cjs`). The 0.1.13 text that said public pages cannot reach internal addresses was wrong for redirects and for names that resolve inside. |
| Saved `--results` accepted as proof | **Real. Fixed in 0.1.14** (1, row 9): shown, never counted as verified. |
| Link checker follows redirects to internal services (SSRF) | **Real. Fixed** (section 2). Reproduced against 0.1.12 with a local server, then closed. |
| `scripts/device_check.cjs (partial)`: referenced artifact not completely inspected | Scanner limit: the file is plain, human-readable JavaScript (split into `lib/*.cjs`, each under 150 lines). Nothing is minified or encoded. |
| `env`, `network`, `file_write` capability not covered by `allowed-tools` | Declared and expected for this skill; every use is listed above and in SKILL.md "What this skill touches". `allowed-tools` pre-approves the two scripts; those capabilities live inside them. |
| `subprocess` calls in proof.py (AST4) | Listed in section 4: the user's test command (no shell), fixed `git` argument lists, the packaged page checker. No value from a page, log or results file reaches any command line. |
