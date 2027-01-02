# iStep Prove It

**Your coding agent can't say "done" until it shows proof.** Free skill by [iStep](https://istep.dev) for Claude Code, OpenClaw and any agent that reads `SKILL.md`.

![One run on https://istep.dev: six device sizes side by side, each with HTTP status, JS errors, overflow and tap-target counts](assets/demo.png)

*A real run on istep.dev: iPhone 15, iPhone 15 Pro Max, iPad portrait and landscape, Pixel 7 and a 1440px desktop in one contact sheet. All six loaded, with warnings (small tap targets, one blocked third-party script).*

Agents constantly report success they never checked. "QA passed", while the main button went to the wrong step. "It works", on an app nobody opened below iPad size. This skill makes the agent collect evidence first and write `PROOF.md`:

- the tests it ran, with the real command, exit code and last lines (and a warning when the suite "passed" without running a single test)
- the live page opened on phone, tablet and desktop sizes, with screenshots
- HTTP status, console errors and warnings, failed requests, broken links (where each happened: file:line, method, status, path or host; never the page's own words)
- horizontal overflow (page wider than the screen = broken mobile layout), elements cut off at the edge, taps under 44px
- proof that the text you just changed is really on the page
- every claim marked **VERIFIED**, **NOT VERIFIED** or **FAILED**, and a list of what was never checked

## What the agent sees from a page, and what only you see

The page you check can write anything into its console, its error messages and its title. None of that reaches the agent or the report
(0.1.18). Per device the report keeps only where a problem was: `console error: /static/app.js:12:5`, `failed request: GET 404 /api/cart`,
`third-party: GET 404 fonts.example.com`, counts by console level, and elements by tag, role and `data-testid`
(`button[data-testid=buy]`). No title, no message text, no link or element text, no query strings.

To read the raw messages yourself, run this in your own terminal (not through an agent):

```
node skills/prove-it/scripts/device_check.cjs https://preview.example.com --raw-page-text
```

It prints the page's console and error messages and title on your terminal only, in a block marked as untrusted. It refuses to run without
a terminal (an agent tool call, a script, a pipe) and with `--json`, and it never writes that text to `results.json` or `PROOF.md`.

## Before / after

Same bakery page, with one 1200px-wide banner:

![contact sheet of a page that overflows on every phone and tablet but not desktop](docs/examples/buggy-page-contact-sheet.png)

Without the skill: "Done! The page is responsive." With it, [PROOF.md](docs/examples/PROOF-buggy-page.md) says:

```
FAILED   the bakery page fits on a phone and a tablet   [D1]
  page is 863px wider than the 393px screen (horizontal scroll)
  1 element(s) cut off at the right edge: div (1240px wide)
VERIFIED the Order now button is on the page            [X1]
FAILED   every link on the page works                   [L1]   (404 /missing-page.html)
```

A passing report looks like [this one for istep.dev](docs/examples/PROOF-istep-dev.md). Note the last claim in it ("fully accessible and has perfect SEO"): nothing in the evidence proves it, so it stays NOT VERIFIED.

## Install

**Claude Code**

```
/plugin marketplace add iStep-AI/prove-it
/plugin install prove-it@istep-prove-it
```

**Claude.ai** (Pro, Max, Team, Enterprise; code execution on): download `prove-it.zip` from the [latest release](https://github.com/iStep-AI/prove-it/releases/latest), then Settings, Capabilities, Skills, Upload skill.

**OpenClaw / ClawHub**

```
clawhub install @istep/prove-it
```

**Any agent that reads SKILL.md** (Cursor, Codex, Gemini CLI and others)

```
npx skills add iStep-AI/prove-it
```

Or copy `skills/prove-it/` into your skills folder by hand.

**Needs:** `python3` (3.9+) and `node` (18+). Device checks also need Playwright:

```
npm i -D playwright@1.62.1 && npx playwright@1.62.1 install chromium
```

(about 150 MB, once). Already have Playwright somewhere else? Set `PLAYWRIGHT_PATH=/path/to/node_modules/playwright`. Without it, the skill still runs tests and writes PROOF.md, and says plainly that device claims are NOT VERIFIED.

## Use it

Just work normally. The skill fires on "is it done", "verify", "did it work", "ship it", "check on mobile", and before the agent reports UI or web work complete. Try: *"I fixed the header on mobile. Is it done?"*

By hand:

```
python3 skills/prove-it/scripts/proof.py \
  --test "npm test" \
  --url https://preview.example.com --expect-text "Free delivery" --links \
  --claim "[tests] the discount maths is correct" \
  --claim "[devices] the checkout page fits on phones and tablets" \
  --claim "[text] the Free delivery banner is on the page" \
  --out PROOF.md
```

Or only the device check:

```
node skills/prove-it/scripts/device_check.cjs https://example.com --out ./proof --links
```

Exit codes (`proof.py`): `0` all verified, `1` something failed, `3` something still unproven, `2` bad usage. Put it in CI and a "done" with no evidence turns the build red.

## How it decides

- **Tagged claims** (`[tests]`, `[devices]`, `[text]`, `[links]`) need exactly that evidence.
- **Untagged claims** need the evidence their own words name ("mobile layout", "tests pass", "headline says", "links work"). A claim like "it works" or "fully accessible" names nothing, so it can never be VERIFIED. No evidence, no VERIFIED: the report refuses to print it.
- A test run with exit code 0 only counts when its output shows passing tests ("Ran 5 tests", "12 passed", `Tests run: 5, Failures: 0`). A green build (`BUILD SUCCESS`), zero tests, all tests skipped, or a custom runner with no recognizable pass summary counts as nothing: NOT VERIFIED.
- **A claim that names a device** (iPhone, iPad, Android, phone, tablet, mobile, desktop, or a profile like Pixel 7) is VERIFIED only by a passing check on that device. A pass on another device does not count; naming several devices needs each; a fail on a named device makes the claim FAILED; a device that was never checked leaves it NOT VERIFIED.
- **A claim about how the page looks** (looks right, visible, design, aligned, readable, overlap) is NOT VERIFIED until someone has looked at the screenshots and recorded what they saw with `--saw`. **A claim that names a URL** is backed only by a check of that exact URL, for text and links as well as devices.
- **Every part of a claim needs its own evidence.** A claim is split into everything it names: each device, each page (a URL, a path like `/checkout`, or "the checkout page"), each quoted or `--expect-text` string, the links, and any "looks right" judgment. It is VERIFIED only when every part has its own passing check; one failing part makes it FAILED even if the rest pass; a part with no check leaves it NOT VERIFIED and PROOF.md lists what is missing. A check of a page or device the claim does not name never helps. In one sentence, devices and pages are a cross product ("on iPhone and iPad, /a and /b load" needs four checks); use `;` to pair them ("/a loads on iPhone; /b loads on iPad" needs two). "All pages" or "the whole site" is never VERIFIED because no check can list a whole site: name the pages. "No broken links" needs a link check that reached every link (`--max-links N` raises the cap of 25). The full rule and 30+ test cases are in [docs/verdict-rules.md](docs/verdict-rules.md).
- A report with no `--claim` is NOT VERIFIED (exit 3): evidence nobody claimed anything about proves nothing.
- `--test` runs one plain command with no shell. For `&&`, pipes or `VAR=x cmd`, add `--shell`.
- `--results FILE` reuses an earlier page check only if it is under an hour old (`--max-age`), is for the page you name (`--target-url`), and was taken at the code's current git commit with the same uncommitted changes. If the git state is unknown it is refused too (fail closed). Otherwise it is refused and the page claims stay NOT VERIFIED. Even when accepted, saved results are marked SAVED ("seen in saved results, not re-checked in this run") and never make a claim VERIFIED on their own: prove-it cannot tell a genuine results file from a hand-written one, so a claim is verified only when the same page and device were re-checked live with `--url` in the same run. A fresh `--url` check is bound to its own run id, so a leftover results file from an earlier run is never used.
- Failures on your own origin fail a device. A public page may load public third-party files (analytics, ads, a font host, a CDN): they are loaded after their addresses were judged, and the hosts are listed in PROOF.md as information, not failures (0.1.16; 0.1.15 blocked them). A third-party file that was loaded and failed is a warning. Only an internal address (loopback, private, link-local, cloud metadata) is refused and fails the device, whatever the name. `--external-links` only widens the `--links` crawl to links on other sites.
- Mobile browsers widen the layout to fit wide content, so `window.innerWidth` hides overflow. The check compares the page to the device's real width instead.
- Elements in swipe rows and clipped marquees that fit the screen are not "cut off".

## Privacy

Everything runs on your machine. Tests run as you typed them (one command, no shell unless you pass `--shell`). `device_check` opens only the URLs you give it (plus, with `--links`, the same-origin links it finds there; add `--external-links` and it also sends a plain GET to links on other sites), in a local headless Chromium. Nothing is sent to iStep or any third party. For a page on a public host (0.1.15), the browser is started pointing at one small proxy inside the page checker (`scripts/lib/egressproxy.cjs`, listening on 127.0.0.1 for the length of the run), and loopback is sent through it too, so everything the page does goes through one chokepoint: images, scripts, frames, `fetch`/XHR, every redirect hop, plain http, https and WebSockets. For each connection the proxy resolves the name once, judges every address it answered (loopback, private, link-local, cloud metadata, CGNAT, multicast, unspecified, IPv4-mapped IPv6) and connects to exactly that address, so a DNS answer that changes cannot send it somewhere else. A refused request gets a 403, is never connected, and the device fails. Public third-party hosts (fonts, analytics, a CDN) are loaded like the page's own after the same judging and are listed in the report as information. The `--links` check uses the same step for every host it requests, the one you named included (unless you named a local address), so a public-looking name that points inside is refused (0.1.16). `--out` and `--json` replace only a file that carries a prove-it marker (the first line `<!-- prove-it report -->`, or JSON with `"generator": "prove-it"` and a `schemaVersion`); any other file is refused. If the proxy cannot start, nothing is checked. A page you put on localhost or a private network is not proxied. A header for a protected preview (`--header-env NAME`, read from an environment variable you set) is sent only to the origin of the URL you gave, never to other sites the page loads from or links to, including after redirects. `proof.py` hands header values to `device_check` through the `PROVEIT_HEADERS` environment variable, not the command line, so they do not show up in the process list. Test output in PROOF.md has obvious tokens and secrets redacted, but read it before pasting it publicly.
- **An invalid run proves nothing.** If the code changed while the checks ran, the git state is unknown (not a git repository, git missing, no commit yet), or any evidence could not be collected or was refused, every claim that would have been VERIFIED prints NOT VERIFIED with the reason (report, JSON, console and exit code 3). A FAILED claim stays FAILED.
- A URL that redirects to another site fails the device (the numbers would be about the other page). A `--test` command that only prints (`echo`, `printf`, `cat`, `true`) is not a test run.

## Honest limits

- Chromium emulation, not real iOS Safari or Android Chrome.
- Loads pages; it does not log in or click through flows. The skill tells the agent to click the thing it changed with a browser tool. Use `--header-env NAME` for token-protected previews (you set the variable; the secret never goes through the agent). `--header` and `PROVEIT_HEADERS` refuse credential-like header names (authorization, cookie, x-api-key, anything with token, secret, key or auth) and point to `--header-env`.
- It measures layout and errors. It cannot judge whether a design looks good: the agent has to look at the screenshots, and `--saw` records what it saw.
- Windows is best effort (untested).
- A test command can print anything: prove-it records the exact command and the last lines of output so you can read them, but it cannot tell a real test runner from a script that imitates one. `--saw` and saved `--results` files are as trustworthy as whoever wrote them; `--url` runs the checker itself.
- The line-by-line security review (every way to a false VERIFIED, every outbound request, file write and subprocess, fixed or why it is safe) is [docs/threat-review.md](docs/threat-review.md).
- Tap target and cut-off detection are heuristics; `--strict` makes small taps fail.

## Tests

```
python3 -m unittest discover tests
```

Offline unit tests for the evidence and claim logic. The browser integration tests run only when Playwright is available and skip cleanly otherwise (`PLAYWRIGHT_PATH=... python3 -m unittest discover tests` to include them).

Made by iStep (https://istep.dev). Free, MIT.
