#!/usr/bin/env node
// device_check.cjs: open a real URL on phone, tablet and desktop viewports and record what a user would hit.
// Usage: node device_check.cjs <url> [--header k:v] [--out dir] [--devices list] [--expect-text "..."] [--links]
// Writes <out>/results.json, one screenshot per device, and contact-sheet.png (all devices side by side).
// Exit codes: 0 = no device failed, 1 = at least one device failed, 2 = usage or environment error.
'use strict';

const fs = require('fs');
const path = require('path');

const VERSION = '0.1.10';
const PLAYWRIGHT_VERSION = '1.62.1';
const INSTALL_HELP =
  'Playwright is not installed.\n' +
  '  Install it:   npm i -D playwright@1.62.1 && npx playwright@1.62.1 install chromium\n' +
  '  Or point at an existing copy: PLAYWRIGHT_PATH=/path/to/node_modules/playwright node device_check.cjs <url>';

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
  --links             Also GET every same-origin link found on the page (max --max-links) and report 4xx/5xx.
  --external-links    With --links, include links to other sites too.
  --max-links N       Link check cap (default 25).
  --wait MS           Extra wait after load for intros and late scripts (default 3000).
  --no-scroll         Do not scroll the page once before measuring (default: scroll so lazy content renders).
  --timeout MS        Navigation timeout (default 30000).
  --run-id ID         Write this id into results.json (proof.py uses it to prove the results belong to its own run).
  --git-sha SHA       Record the code version the page was checked at (add --git-dirty if the tree had uncommitted changes).
                      proof.py --results refuses results that do not match the current commit.
  --strict            Tap targets under 44px and off-screen elements on desktop become FAIL (default: warn).
  --no-sheet          Skip the contact sheet image.
  --sheet-from FILE   Rebuild contact-sheet.png from an earlier results.json and its screenshots (no page is loaded).
  --json              Print results.json to stdout instead of the human summary.
  --version, --help

Per device it records: HTTP status, final URL, title, load time, console errors, uncaught page errors, failed or
4xx/5xx requests (other sites' failures are warnings, yours are failures), horizontal overflow (page wider than the screen), elements cut off at the right edge, taps
smaller than 44px, a missing viewport meta tag, and a full-page screenshot.

Exit: 0 pass or warn only, 1 a device failed, 2 usage/environment error.`;

// Playwright built-in descriptors where they exist; fallback viewports otherwise.
const DEVICE_DEFS = {
  'iphone-15': { label: 'iPhone 15', kind: 'phone', pw: 'iPhone 15', fb: { viewport: { width: 393, height: 852 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true } },
  'iphone-15-pro-max': { label: 'iPhone 15 Pro Max', kind: 'phone', pw: 'iPhone 15 Pro Max', fb: { viewport: { width: 430, height: 932 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true } },
  'ipad-portrait': { label: 'iPad portrait', kind: 'tablet', pw: 'iPad Pro 11', fb: { viewport: { width: 834, height: 1194 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true } },
  'ipad-landscape': { label: 'iPad landscape', kind: 'tablet', pw: 'iPad Pro 11 landscape', fb: { viewport: { width: 1194, height: 834 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true } },
  'pixel-7': { label: 'Pixel 7', kind: 'phone', pw: 'Pixel 7', fb: { viewport: { width: 412, height: 915 }, deviceScaleFactor: 2.625, isMobile: true, hasTouch: true } },
  desktop: { label: 'Desktop 1440', kind: 'desktop', pw: null, fb: { viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1, isMobile: false, hasTouch: false } },
};
const DEVICE_IDS = Object.keys(DEVICE_DEFS);

function parseArgs(argv) {
  const o = { url: null, headers: {}, out: path.join('proof', 'device-check'), devices: DEVICE_IDS.slice(), expect: [], links: false, externalLinks: false, maxLinks: 25, wait: 3000, scroll: true, timeout: 30000, strict: false, sheet: true, json: false };
  const need = (i, flag) => { if (i + 1 >= argv.length) throw new Error(`${flag} needs a value`); return argv[i + 1]; };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--help' || a === '-h') { o.help = true; }
    else if (a === '--version') { o.version = true; }
    else if (a === '--header') { const v = need(i++, a); const k = v.indexOf(':'); if (k < 1) throw new Error('--header must look like name:value'); const hn = v.slice(0, k).trim(); if (isSecretHeader(hn)) throw new Error(secretHeaderMessage('--header', hn)); o.headers[hn] = v.slice(k + 1).trim(); }
    else if (a === '--header-env') { const [k, v] = headerFromEnv(need(i++, a)); o.headers[k] = v; }
    else if (a === '--out') { o.out = need(i++, a); }
    else if (a === '--devices') { o.devices = need(i++, a).split(',').map((s) => s.trim()).filter(Boolean); }
    else if (a === '--expect-text') { o.expect.push(need(i++, a)); }
    else if (a === '--links') { o.links = true; }
    else if (a === '--external-links') { o.links = true; o.externalLinks = true; }
    else if (a === '--max-links') { o.maxLinks = parseInt(need(i++, a), 10); }
    else if (a === '--wait') { o.wait = parseInt(need(i++, a), 10); }
    else if (a === '--timeout') { o.timeout = parseInt(need(i++, a), 10); }
    else if (a === '--strict') { o.strict = true; }
    else if (a === '--run-id') { o.runId = need(i++, a); }
    else if (a === '--git-sha') { o.gitSha = need(i++, a); }
    else if (a === '--git-dirty') { o.gitDirty = true; }
    else if (a === '--sheet-from') { o.sheetFrom = need(i++, a); }
    else if (a === '--no-scroll') { o.scroll = false; }
    else if (a === '--no-sheet') { o.sheet = false; }
    else if (a === '--json') { o.json = true; }
    else if (a.startsWith('--')) { throw new Error(`unknown option ${a}`); }
    else if (!o.url) { o.url = a; }
    else { throw new Error(`unexpected argument ${a}`); }
  }
  for (const d of o.devices) if (!DEVICE_DEFS[d]) throw new Error(`unknown device "${d}". Choices: ${DEVICE_IDS.join(', ')}`);
  for (const [n, v] of [['--max-links', o.maxLinks], ['--wait', o.wait], ['--timeout', o.timeout]]) if (!Number.isFinite(v) || v < 0) throw new Error(`${n} must be a non-negative number`);
  return o;
}

// Header names that normally carry a credential (case-insensitive). --header and PROVEIT_HEADERS refuse them:
// the value would sit in a command line or in the agent's context. --header-env is the way in.
const SECRET_HEADER_EXACT = ['authorization', 'proxy-authorization', 'cookie', 'x-api-key'];
const SECRET_HEADER_WORDS = ['token', 'secret', 'key', 'auth'];
function isSecretHeader(name) {
  const n = String(name).trim().toLowerCase();
  return SECRET_HEADER_EXACT.includes(n) || SECRET_HEADER_WORDS.some((w) => n.includes(w));
}
function secretHeaderMessage(source, name) {
  return `${source} ${JSON.stringify(String(name).trim())} looks like a credential header, and a value given here would sit in the command line, the process list and the agent's context. Ask the user to set an environment variable in their own shell and use --header-env instead, e.g. --header-env ${String(name).trim()}=MY_PREVIEW_TOKEN. The value is not shown here.`;
}

// --header-env NAME: the user sets an environment variable; the value is read here and never appears in a command.
//   NAME              the variable holds the whole header as name:value
//   Header-Name=NAME  the variable holds only the value
// Errors name the variable, never its value.
function headerFromEnv(spec, env) {
  env = env || process.env;
  const eq = spec.lastIndexOf('=');
  const header = eq >= 0 ? spec.slice(0, eq).trim() : null;
  const name = (eq >= 0 ? spec.slice(eq + 1) : spec).trim();
  if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) throw new Error('--header-env needs an environment variable NAME (letters, digits, underscore)');
  const raw = env[name];
  if (!raw || !raw.trim()) throw new Error(`--header-env ${name}: the environment variable ${name} is not set (or is empty). Ask the user to set it in their own shell.`);
  if (header === null) {
    const k = raw.indexOf(':');
    if (k < 1) throw new Error(`--header-env ${name}: the variable must hold name:value (or use --header-env Header-Name=${name} when it holds only the value)`);
    return [raw.slice(0, k).trim(), raw.slice(k + 1).trim()];
  }
  if (!header || header.includes(':')) throw new Error("--header-env Header-Name=ENVVAR needs a plain header name before the '='");
  return [header, raw.trim()];
}

// Headers go to the target's origin only. Returns the headers to add for this request URL, or null.
function headersFor(requestUrl, targetOrigin, headers) {
  if (!headers || !Object.keys(headers).length) return null;
  let origin;
  try { origin = new URL(requestUrl).origin; } catch (e) { return null; }
  return origin === targetOrigin ? headers : null;
}

// Remove the configured header names from a header map (case-insensitive). Used on every request that is NOT to the
// target origin: after a redirect, the browser can carry the custom header over to the new origin, so we strip it.
function withoutHeaders(reqHeaders, headers) {
  const drop = new Set(Object.keys(headers || {}).map((k) => k.toLowerCase()));
  const out = {};
  for (const [k, v] of Object.entries(reqHeaders || {})) if (!drop.has(k.toLowerCase())) out[k] = v;
  return out;
}

// Local and private-network hosts. A page fulfilled by us loses its "local" address space, and Chromium then blocks
// it from calling other localhost services, so for these hosts we only probe for redirects and let the browser load.
function isLocalHost(hostname) {
  const h = String(hostname).toLowerCase().replace(/^\[|\]$/g, '');
  return h === 'localhost' || h.endsWith('.localhost') || h.endsWith('.local') || h === '::1' ||
    /^127\./.test(h) || /^10\./.test(h) || /^192\.168\./.test(h) || /^172\.(1[6-9]|2\d|3[01])\./.test(h) || /^169\.254\./.test(h);
}

// Playwright does not call the route handler again for a redirect hop, and Chromium keeps a header that was added with
// route.continue({headers}) on the redirected request, even when it goes to another origin. So for requests to the
// target origin we look at the response first: a 3xx is handed back to the browser as it is (never followed by us), and
// the browser then requests the new location as a fresh request that is judged by its own origin.
async function attachHeaders(ctx, targetOrigin, headers) {
  if (!headers || !Object.keys(headers).length) return;
  const targetLocal = isLocalHost(new URL(targetOrigin).hostname);
  await ctx.route('**/*', async (route) => {
    const req = route.request();
    const extra = headersFor(req.url(), targetOrigin, headers);
    if (!extra) {
      // Other origin: make sure the custom headers do not ride along.
      const clean = withoutHeaders(req.headers(), headers);
      const carried = Object.keys(clean).length !== Object.keys(req.headers()).length;
      return carried ? route.continue({ headers: clean }) : route.continue();
    }
    const merged = { ...withoutHeaders(req.headers(), headers), ...extra };
    const probeOnly = targetLocal && req.resourceType() === 'document' && (req.method() === 'GET' || req.method() === 'HEAD');
    try {
      // Fetch with redirects OFF for every method (a POST included), so the header can never follow a redirect.
      const resp = await route.fetch({ headers: merged, maxRedirects: 0 });
      const isRedirect = resp.status() >= 300 && resp.status() < 400 && resp.headers()['location'];
      // Only a local page document is loaded by the browser itself (see isLocalHost); that is a GET, so it is probed first.
      if (isRedirect || !probeOnly) return route.fulfill({ response: resp });
      return route.continue({ headers: merged });
    } catch (e) {
      return route.abort();
    }
  });
}

// PROVEIT_HEADERS: JSON object of header name -> value. Explicit --header values win.
function envHeaders(env) {
  const raw = (env || process.env).PROVEIT_HEADERS;
  if (!raw) return {};
  let parsed;
  try { parsed = JSON.parse(raw); } catch (e) { throw new Error('PROVEIT_HEADERS must be a JSON object'); }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('PROVEIT_HEADERS must be a JSON object');
  const out = {};
  for (const [k, v] of Object.entries(parsed)) {
    if (isSecretHeader(k)) throw new Error(secretHeaderMessage('PROVEIT_HEADERS', k));
    out[String(k)] = String(v);
  }
  return out;
}

function loadPlaywright() {
  const tried = [];
  const cands = [process.env.PLAYWRIGHT_PATH, 'playwright', 'playwright-core'].filter(Boolean);
  for (const c of cands) {
    try { return require(c); } catch (e) { tried.push(c); }
  }
  // Last try: resolve from the current project, not from this script's folder.
  try { return require(require.resolve('playwright', { paths: [process.cwd()] })); } catch (e) { /* fall through */ }
  const err = new Error(INSTALL_HELP + `\n  (tried: ${tried.join(', ')})`);
  err.code = 'NO_PLAYWRIGHT';
  throw err;
}

function contextOptions(pw, def) {
  const base = def.pw && pw.devices && pw.devices[def.pw] ? { ...pw.devices[def.pw] } : { ...def.fb };
  delete base.defaultBrowserType; // we always run chromium
  return base;
}

// Runs inside the page. Keep it dependency free.
function pageProbe(arg) {
  const kind = arg.kind;
  // Compare against the DEVICE width, not innerWidth: mobile Chromium (like iOS Safari) widens the layout
  // viewport to fit wide content, so innerWidth would silently grow to match the bug.
  const W = arg.deviceW;
  const docW = Math.max(document.documentElement.scrollWidth, document.body ? document.body.scrollWidth : 0, window.innerWidth);
  const describe = (el) => {
    let s = el.tagName.toLowerCase();
    if (el.id) s += '#' + el.id;
    const cls = [...el.classList].slice(0, 2).join('.');
    if (cls) s += '.' + cls;
    return s;
  };
  // Sideways swipe rows (overflow auto/scroll) and marquees/carousels (overflow hidden/clip on a box that itself
  // fits the screen) extend past the edge on purpose. The page stays W wide, so they are not "cut off".
  const inScroller = (e) => {
    for (let n = e.parentElement; n && n !== document.body && n !== document.documentElement; n = n.parentElement) {
      const o = getComputedStyle(n).overflowX;
      if (o === 'auto' || o === 'scroll') return true;
      if ((o === 'hidden' || o === 'clip') && n.getBoundingClientRect().right <= W + 1) return true;
    }
    return false;
  };
  // A hidden panel (opacity 0, pointer-events none, visibility hidden) cannot be tapped or seen.
  const usable = (e) => {
    for (let n = e; n && n !== document.body; n = n.parentElement) {
      const s = getComputedStyle(n);
      if (s.opacity === '0' || s.pointerEvents === 'none' || s.visibility === 'hidden') return false;
    }
    return true;
  };
  const off = [];
  document.querySelectorAll('body *').forEach((el) => {
    if (el.offsetParent === null || inScroller(el) || !usable(el)) return;
    const b = el.getBoundingClientRect();
    if (b.width && b.right > W + 1 && b.left > -100) off.push({ el: describe(el), right: Math.round(b.right), width: Math.round(b.width) });
  });
  const seen = new Set();
  const offscreen = off.filter((o) => (seen.has(o.el) ? false : seen.add(o.el))).sort((a, b) => b.right - a.right).slice(0, 8);
  let small = [];
  if (kind !== 'desktop') {
    small = [...document.querySelectorAll('button, a[href], [role=button], input:not([type=hidden]), select, textarea')]
      .filter((e) => e.offsetParent !== null && usable(e))
      .filter((e) => { const b = e.getBoundingClientRect(); return b.width && (b.width < 44 || b.height < 44); })
      .map((e) => ((e.innerText || e.getAttribute('aria-label') || e.getAttribute('name') || e.tagName).trim().replace(/\s+/g, ' ').slice(0, 24) || e.tagName));
  }
  const vm = document.querySelector('meta[name=viewport]');
  const links = [...document.querySelectorAll('a[href]')].map((a) => a.href).filter((h) => /^https?:/i.test(h));
  return {
    W, docW,
    offscreen,
    small: { count: small.length, examples: [...new Set(small)].slice(0, 8) },
    viewportMeta: vm ? vm.getAttribute('content') : null,
    title: document.title || '',
    text: (document.body ? document.body.innerText : '').slice(0, 200000),
    links: [...new Set(links.map((h) => h.split('#')[0]))],
  };
}

function judge(d, opts) {
  const problems = [];
  const warns = [];
  const phoneish = d.kind !== 'desktop';
  if (d.navError) problems.push(`page did not load: ${d.navError}`);
  else if (d.status === null) problems.push('no HTTP response');
  else if (d.status >= 400) problems.push(`HTTP ${d.status}`);
  if (d.consoleErrors.length) problems.push(`${d.consoleErrors.length} console error(s): ${d.consoleErrors[0].slice(0, 140)}`);
  if (d.pageErrors.length) problems.push(`${d.pageErrors.length} uncaught page error(s): ${d.pageErrors[0].slice(0, 140)}`);
  if (d.failedRequests.length) problems.push(`${d.failedRequests.length} failed/4xx/5xx request(s): ${d.failedRequests[0].slice(0, 140)}`);
  if (d.thirdPartyIssues && d.thirdPartyIssues.length) {
    const reqs = d.thirdPartyIssues.filter((x) => !x.startsWith('console:'));
    warns.push(`${reqs.length || d.thirdPartyIssues.length} third-party request(s) failed (could be a local blocker): ${(reqs[0] || d.thirdPartyIssues[0]).slice(0, 140)}`);
  }
  if (d.overflow && d.overflow.px > 1) problems.push(`page is ${d.overflow.px}px wider than the ${d.overflow.viewportW}px screen (horizontal scroll)`);
  if (d.offscreen && d.offscreen.length) {
    const msg = `${d.offscreen.length} element(s) cut off at the right edge: ${d.offscreen.slice(0, 3).map((o) => `${o.el} (${o.width}px wide)`).join(', ')}`;
    if (phoneish || opts.strict) problems.push(msg); else warns.push(msg);
  }
  if (phoneish && d.tapTargets && d.tapTargets.count) {
    const msg = `${d.tapTargets.count} tap target(s) under 44px: ${d.tapTargets.examples.slice(0, 4).join(', ')}`;
    if (opts.strict) problems.push(msg); else warns.push(msg);
  }
  if (phoneish && d.status && d.status < 400 && !d.navError && d.viewportMeta === null) warns.push('no <meta name="viewport">: phones render the desktop layout zoomed out');
  for (const e of d.expectText) if (!e.found) problems.push(`expected text not on page: "${e.text}"`);
  d.problems = problems;
  d.warnings = warns;
  d.verdict = problems.length ? 'fail' : warns.length ? 'warn' : 'pass';
  return d;
}

// Scroll the whole page once so lazy images and scroll-reveal sections render, then return to the top.
async function autoScroll(page) {
  try {
    await page.evaluate(async () => {
      const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
      const start = Date.now();
      let y = 0;
      while (y < document.documentElement.scrollHeight && y < 40000 && Date.now() - start < 12000) {
        window.scrollTo(0, y);
        y += Math.max(300, Math.round(window.innerHeight * 0.8));
        await sleep(100);
      }
      window.scrollTo(0, 0);
      await sleep(400);
    });
  } catch (e) { /* page navigated away or blocked scripts: screenshots still work */ }
}

async function checkDevice(pw, browser, id, url, opts) {
  const def = DEVICE_DEFS[id];
  const ctxOpts = contextOptions(pw, def);
  const ctx = await browser.newContext({ ...ctxOpts, ignoreHTTPSErrors: false });
  await attachHeaders(ctx, new URL(url).origin, opts.headers);
  const page = await ctx.newPage();
  const rec = {
    id, label: def.label, kind: def.kind,
    viewport: ctxOpts.viewport, status: null, finalUrl: null, title: '', loadMs: null, navError: null,
    consoleErrors: [], pageErrors: [], failedRequests: [], overflow: null, offscreen: [], tapTargets: null,
    viewportMeta: null, expectText: [], screenshot: null, fold: null,
  };
  const pageOrigin = new URL(url).origin;
  const shortUrl = (u) => { try { const o = new URL(u); return (o.host + o.pathname).slice(0, 60); } catch (e) { return String(u).slice(0, 60); } };
  const thirdParty = (u) => { try { const o = new URL(u); return /^https?:$/.test(o.protocol) && o.origin !== pageOrigin; } catch (e) { return false; } };
  rec.thirdPartyIssues = [];
  page.on('console', (m) => {
    if (m.type() !== 'error') return;
    const loc = m.location() && m.location().url;
    // "Failed to load resource" for another site's file (analytics beacon, ad, font) is a warning, not a page bug.
    if (/^Failed to load resource/i.test(m.text()) && loc && thirdParty(loc)) rec.thirdPartyIssues.push(`console: ${m.text().slice(0, 60)} (${shortUrl(loc)})`);
    else rec.consoleErrors.push(m.text());
  });
  page.on('pageerror', (e) => rec.pageErrors.push(String(e && e.message ? e.message : e)));
  page.on('requestfailed', (r) => {
    const f = (r.failure() && r.failure().errorText) || 'failed';
    if (/ERR_ABORTED/.test(f)) return; // navigations and cancelled prefetches
    (thirdParty(r.url()) ? rec.thirdPartyIssues : rec.failedRequests).push(`${r.method()} ${thirdParty(r.url()) ? shortUrl(r.url()) : r.url().slice(0, 160)} (${f})`);
  });
  page.on('response', (r) => {
    if (r.status() >= 400 && r.request().resourceType() !== 'document') (thirdParty(r.url()) ? rec.thirdPartyIssues : rec.failedRequests).push(`${r.status()} ${thirdParty(r.url()) ? shortUrl(r.url()) : r.url().slice(0, 160)}`);
  });

  let probe = null;
  const t0 = Date.now();
  try {
    const resp = await page.goto(url, { waitUntil: 'load', timeout: opts.timeout });
    rec.loadMs = Date.now() - t0;
    rec.status = resp ? resp.status() : null;
    rec.finalUrl = page.url();
  } catch (e) {
    rec.loadMs = Date.now() - t0;
    rec.navError = String(e.message || e).split('\n')[0];
  }
  if (!rec.navError) {
    await page.waitForLoadState('networkidle', { timeout: 6000 }).catch(() => {}); // best effort: chatty pages never idle
    await page.waitForTimeout(opts.wait);
    if (opts.scroll) await autoScroll(page);
    try { probe = await page.evaluate(pageProbe, { kind: def.kind, deviceW: ctxOpts.viewport.width }); } catch (e) { rec.pageErrors.push('probe failed: ' + String(e.message).split('\n')[0]); }
  }
  if (probe) {
    rec.title = probe.title;
    rec.overflow = { viewportW: probe.W, docW: probe.docW, px: Math.max(0, probe.docW - probe.W) };
    rec.offscreen = probe.offscreen;
    rec.tapTargets = def.kind === 'desktop' ? null : probe.small;
    rec.viewportMeta = probe.viewportMeta;
    rec.expectText = opts.expect.map((t) => ({ text: t, found: probe.text.toLowerCase().includes(t.toLowerCase()) }));
    rec._links = probe.links;
  } else {
    rec.expectText = opts.expect.map((t) => ({ text: t, found: false }));
  }
  const dir = opts.out;
  try {
    rec.screenshot = `${id}.png`;
    await page.screenshot({ path: path.join(dir, rec.screenshot), fullPage: true, scale: 'css' });
  } catch (e) { rec.screenshot = null; }
  try {
    rec.fold = `${id}-fold.png`;
    await page.screenshot({ path: path.join(dir, rec.fold), fullPage: false, scale: 'css' });
  } catch (e) { rec.fold = null; }
  await ctx.close();
  return judge(rec, opts);
}

async function checkLinks(pw, browser, url, linkList, opts) {
  const origin = new URL(url).origin;
  const todo = linkList.filter((l) => opts.externalLinks || new URL(l).origin === origin).slice(0, opts.maxLinks);
  const ctx = await browser.newContext();
  const out = { checked: todo.length, skipped: Math.max(0, linkList.length - todo.length), broken: [], results: [] };
  for (const l of todo) {
    let status = null; let error = null;
    try {
      // Follow redirects by hand so the headers are re-decided for every hop (never sent to another origin).
      let target = l;
      for (let hop = 0; ; hop++) {
        const extra = headersFor(target, origin, opts.headers);
        const r = await ctx.request.get(target, { timeout: 15000, maxRedirects: 0, ...(extra ? { headers: extra } : {}) });
        status = r.status();
        const loc = r.headers()['location'];
        if (status >= 300 && status < 400 && loc && hop < 5) { target = new URL(loc, target).href; continue; }
        break;
      }
    } catch (e) { error = String(e.message).split('\n')[0]; }
    out.results.push({ url: l, status, error });
    if (error || status >= 400) out.broken.push({ url: l, status, error });
  }
  await ctx.close();
  return out;
}

function esc(s) { return String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }

async function contactSheet(pw, browser, results, dir) {
  const H = 520;
  const color = { pass: '#1a9d5a', warn: '#d98a00', fail: '#d6342c' };
  const mark = { pass: 'PASS', warn: 'WARN', fail: 'FAIL' };
  let tiles = '';
  for (const d of results.devices) {
    let img = '<div class="noimg">no screenshot</div>';
    if (d.fold && fs.existsSync(path.join(dir, d.fold))) {
      img = `<img height="${H}" src="data:image/png;base64,${fs.readFileSync(path.join(dir, d.fold)).toString('base64')}">`;
    }
    const facts = [
      d.status ? `HTTP ${d.status}` : 'no response',
      d.loadMs != null ? `${d.loadMs} ms` : '',
      `${d.consoleErrors.length + d.pageErrors.length} JS errors`,
      d.overflow ? (d.overflow.px > 1 ? `overflow +${d.overflow.px}px` : 'no overflow') : '',
      d.tapTargets ? `${d.tapTargets.count} small taps` : '',
    ].filter(Boolean).join(' · ');
    const first = d.problems[0] || d.warnings[0] || '';
    const tw = Math.round(H * d.viewport.width / d.viewport.height);
    tiles += `<div class="tile" style="border-color:${color[d.verdict]};width:${tw}px">
      <div class="img">${img}</div>
      <div class="cap"><b>${esc(d.label)}</b> <span class="vp">${d.viewport.width}×${d.viewport.height}</span>
        <span class="badge" style="background:${color[d.verdict]}">${mark[d.verdict]}</span></div>
      <div class="facts">${esc(facts)}</div>
      <div class="why">${esc(first.slice(0, 110))}</div></div>`;
  }
  const s = results.summary;
  const html = `<!doctype html><meta charset="utf-8"><style>
    body{margin:0;background:#0f1419;color:#e8edf2;font:14px/1.35 -apple-system,system-ui,Segoe UI,Helvetica,Arial,sans-serif;padding:22px}
    h1{font-size:20px;margin:0 0 4px} .sub{color:#8fa1b3;margin-bottom:16px;font-size:13px}
    .row{display:flex;gap:14px;align-items:flex-start}
    .tile{background:#18202a;border:2px solid;border-radius:10px;padding:10px;flex:0 0 auto}
    .img{background:#fff;border-radius:6px;overflow:hidden;display:block;line-height:0;height:${H}px}
    .noimg{color:#555;line-height:${H}px;text-align:center;width:200px}
    .cap{margin-top:8px;font-size:13px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
    .vp{color:#8fa1b3;font-size:12px} .badge{color:#fff;font-size:11px;font-weight:700;padding:1px 7px;border-radius:9px;margin-left:auto}
    .facts{color:#b8c4d0;font-size:11px;margin-top:4px;max-width:100%} .why{color:#ff9d96;font-size:11px;margin-top:3px;min-height:15px}
    .tile{box-sizing:content-box;overflow-wrap:anywhere}
    .img img{display:block}
  </style>
  <h1>${esc(results.url)}</h1>
  <div class="sub">device_check ${VERSION} · ${esc(results.generatedAt)} · ${s.pass} pass, ${s.warn} warn, ${s.fail} fail of ${results.devices.length} devices</div>
  <div class="row">${tiles}</div>`;
  const ctx = await browser.newContext({ viewport: { width: 1000, height: 700 }, deviceScaleFactor: 1 });
  const page = await ctx.newPage();
  await page.setContent(html, { waitUntil: 'load' });
  const width = await page.evaluate(() => Math.ceil(document.querySelector('.row').scrollWidth + 44));
  await page.setViewportSize({ width: Math.max(1000, width), height: 700 });
  await page.screenshot({ path: path.join(dir, 'contact-sheet.png'), fullPage: true });
  await ctx.close();
  return 'contact-sheet.png';
}

async function main() {
  let opts;
  try { opts = parseArgs(process.argv.slice(2)); } catch (e) { console.error('error: ' + e.message + '\n(see --help)'); return 2; }
  if (opts.help) { console.log(HELP.replace('${IDS}', DEVICE_IDS.join(', '))); return 0; }
  if (opts.version) { console.log(VERSION); return 0; }
  if (opts.sheetFrom) {
    let pwl; try { pwl = loadPlaywright(); } catch (e) { console.error(e.message); return 2; }
    let res; try { res = JSON.parse(fs.readFileSync(opts.sheetFrom, 'utf8')); } catch (e) { console.error(`error: cannot read ${opts.sheetFrom}: ${e.message}`); return 2; }
    const b = await pwl.chromium.launch();
    try { res.contactSheet = await contactSheet(pwl, b, res, path.dirname(path.resolve(opts.sheetFrom))); } finally { await b.close(); }
    fs.writeFileSync(opts.sheetFrom, JSON.stringify(res, null, 2));
    console.log('contact sheet: ' + path.join(path.dirname(opts.sheetFrom), res.contactSheet));
    return 0;
  }
  if (!opts.url) { console.error('error: a URL is required\n(see --help)'); return 2; }
  try { opts.headers = { ...envHeaders(), ...opts.headers }; } catch (e) { console.error('error: ' + e.message); return 2; }
  try { const u = new URL(opts.url); if (!/^https?:$/.test(u.protocol)) throw new Error('x'); } catch (e) { console.error(`error: "${opts.url}" is not an http(s) URL`); return 2; }

  let pw;
  try { pw = loadPlaywright(); } catch (e) { console.error(e.message); return 2; }
  fs.mkdirSync(opts.out, { recursive: true });

  let browser;
  try { browser = await pw.chromium.launch(); } catch (e) {
    console.error('Could not start Chromium: ' + String(e.message).split('\n')[0] + '\n  Run: npx playwright@1.62.1 install chromium');
    return 2;
  }
  const results = { tool: 'prove-it/device_check', version: VERSION, url: opts.url, generatedAt: new Date().toISOString(), runId: opts.runId || null, gitSha: opts.gitSha || null, gitDirty: !!opts.gitDirty, devices: [], links: null, summary: null, contactSheet: null };
  try {
    for (const id of opts.devices) {
      results.devices.push(await checkDevice(pw, browser, id, opts.url, opts));
    }
    if (opts.links) {
      const all = new Set();
      for (const d of results.devices) (d._links || []).forEach((l) => all.add(l));
      results.links = await checkLinks(pw, browser, opts.url, [...all], opts);
    }
    for (const d of results.devices) delete d._links;
    const count = (v) => results.devices.filter((d) => d.verdict === v).length;
    results.summary = { pass: count('pass'), warn: count('warn'), fail: count('fail') };
    if (results.links && results.links.broken.length) results.summary.brokenLinks = results.links.broken.length;
    if (opts.sheet) results.contactSheet = await contactSheet(pw, browser, results, opts.out);
  } finally {
    await browser.close();
  }
  fs.writeFileSync(path.join(opts.out, 'results.json'), JSON.stringify(results, null, 2));

  if (opts.json) {
    console.log(JSON.stringify(results, null, 2));
  } else {
    for (const d of results.devices) {
      const tag = { pass: 'ok  ', warn: 'WARN', fail: 'FAIL' }[d.verdict];
      console.log(`${tag} ${d.label.padEnd(18)} ${String(d.viewport.width + 'x' + d.viewport.height).padEnd(9)} HTTP ${d.status ?? '-'}  ${d.loadMs ?? '-'}ms  jsErrors=${d.consoleErrors.length + d.pageErrors.length}  overflow=${d.overflow ? d.overflow.px : '-'}px  smallTaps=${d.tapTargets ? d.tapTargets.count : 'n/a'}`);
      for (const p of d.problems) console.log(`       x ${p}`);
      for (const w of d.warnings) console.log(`       ! ${w}`);
    }
    if (results.links) console.log(`links: ${results.links.checked} checked, ${results.links.broken.length} broken${results.links.broken.length ? ' -> ' + results.links.broken.slice(0, 5).map((b) => `${b.status || b.error} ${b.url}`).join('; ') : ''}`);
    console.log(`summary: ${results.summary.pass} pass, ${results.summary.warn} warn, ${results.summary.fail} fail`);
    console.log(`results: ${path.join(opts.out, 'results.json')}${results.contactSheet ? '\ncontact sheet: ' + path.join(opts.out, results.contactSheet) : ''}`);
  }
  return results.summary.fail || (results.links && results.links.broken.length) ? 1 : 0;
}

if (require.main === module) {
  main().then((c) => process.exit(c), (e) => { console.error('device_check crashed: ' + (e && e.stack ? e.stack : e)); process.exit(2); });
}

module.exports = { parseArgs, judge, DEVICE_DEFS, headersFor, envHeaders, headerFromEnv, withoutHeaders, isLocalHost };
