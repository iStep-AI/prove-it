'use strict';

const { VERSION } = require('./version.cjs');

const HELP = `device_check.cjs ${VERSION}: check a live page on phone, tablet and desktop.

Usage:
  node device_check.cjs <url> [options]

Options:
  --header-env NAME   Send a request header whose value is read from the environment variable NAME, which the user
                      sets in their own shell (repeatable). NAME holds "header-name:value", or write
                      "Header-Name=NAME" when NAME holds only the value. Use this for secrets: the value never
                      appears in a command. Sent only to the origin of <url>.
  --header k:v        Send a request header (repeatable). Only for non-secret values: the value would be in the
                      command line. Credential-like names (authorization, proxy-authorization, cookie, x-api-key,
                      anything containing token, secret, key or auth) are refused: use --header-env. Sent only on requests to the origin of <url>, never to other sites the page
                      loads from. Headers can also come from the PROVEIT_HEADERS env var (JSON object, same name
                      rule); proof.py uses that for plain --header values so they stay out of the process list.
  --out DIR           Output folder (default: ./proof/device-check)
  --devices LIST      Comma list. Default: all. Choices: ${'${IDS}'}
  --expect-text TEXT  Text that must appear on the page (repeatable). Missing text on any device = FAIL.
  --links             Also GET every same-origin link found on the page (max --max-links) and report 4xx/5xx. Redirects are
                      followed (max 5) only while they stay on the same origin; a redirect to another origin is reported as
                      "not checked" (unverified), never followed. Response bodies are never read.
  --external-links    Let the check reach other sites than the one you named. Without it, the browser loads only the named
                      site (www. counts as the same site); a request to another host is blocked and the device FAILS with
                      the host names, so you know the page was not fully loaded. With --links, links to other sites are
                      checked too. With it, other sites are still refused when the host is loopback, private, link-local,
                      cloud metadata, CGNAT, multicast, a reserved range or a .local/.internal name, judged on the name and
                      on every address it resolves to. A public page's browser traffic all goes through a local proxy that
                      resolves each name once and connects to the address it judged. Refused links are reported, not counted as OK.
  --max-links N       Link check cap (default 25).
  --wait MS           Extra wait after load for intros and late scripts (default 3000).
  --no-scroll         Do not scroll the page once before measuring (default: scroll so lazy content renders).
  --timeout MS        Navigation timeout (default 30000).
  --run-id ID         Write this id into results.json (proof.py uses it to prove the results belong to its own run).
  --git-sha SHA       Record the code version the page was checked at (add --git-dirty if the tree had uncommitted changes).
                      proof.py --results refuses results that do not match the current commit.
  --git-tree HASH     Fingerprint of the uncommitted changes (proof.py computes it); results only vouch for that exact tree.
  --strict            Tap targets under 44px and off-screen elements on desktop become FAIL (default: warn).
  --no-sheet          Skip the contact sheet image.
  --sheet-from FILE   Rebuild contact-sheet.png from an earlier results.json and its screenshots (no page is loaded).
  --json              Print results.json to stdout instead of the human summary.
  --version, --help

Per device it records: HTTP status, final URL, title, load time, console errors, uncaught page errors, failed or
4xx/5xx requests (other sites' failures are warnings, yours are failures), horizontal overflow (page wider than the screen), elements cut off at the right edge, taps
smaller than 44px, a missing viewport meta tag, and a full-page screenshot.

Exit: 0 pass or warn only, 1 a device failed, 2 usage/environment error.`;

module.exports = { HELP };
