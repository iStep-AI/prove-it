'use strict';
// Test harness for tests/test_browser_guard.py (not shipped in the skill). Runs the real checkDevice with:
//   * Chromium told that the *.example.test names point at 127.0.0.1 (so a "public-looking" page can be served locally),
//   * node's dns.lookup answering the same (the guard's route.fetch connects from node),
//   * the guard's own DNS question answered with PUBLIC addresses for the page names and 127.0.0.1 for "rebind".
// usage: node browser_guard_harness.cjs '<json: {pub, other, internal, control, scenarios:[{name,url,headers?}]}>'
const path = require('path');
const dns = require('dns');
const fs = require('fs');
const os = require('os');
const scripts = path.join(__dirname, '..', 'skills', 'prove-it', 'scripts');
const { checkDevice } = require(path.join(scripts, 'lib', 'check.cjs'));
const { parseArgs } = require(path.join(scripts, 'lib', 'args.cjs'));

const realLookup = dns.lookup;
dns.lookup = (host, options, cb) => {
  if (typeof options === 'function') { cb = options; options = {}; }
  if (/\.example\.test$/.test(host)) return options && options.all ? cb(null, [{ address: '127.0.0.1', family: 4 }]) : cb(null, '127.0.0.1', 4);
  return realLookup(host, options, cb);
};
const realPromiseLookup = dns.promises.lookup;
dns.promises.lookup = async (host, options) => {
  if (/\.example\.test$/.test(host)) return options && options.all ? [{ address: '127.0.0.1', family: 4 }] : { address: '127.0.0.1', family: 4 };
  return realPromiseLookup(host, options);
};
// Playwright is loaded AFTER the patch: it keeps its own reference to dns.lookup.
const pw = require(process.env.PLAYWRIGHT_PATH || 'playwright');
const PUBLIC_ANSWERS = { 'public-site.example.test': ['93.184.216.34'], 'other-site.example.test': ['93.184.216.35'], 'rebind.example.test': ['127.0.0.1'] };
const resolve = async (h) => { if (PUBLIC_ANSWERS[h]) return PUBLIC_ANSWERS[h]; const e = new Error('no such host'); e.code = 'ENOTFOUND'; throw e; };

(async () => {
  const cfg = JSON.parse(process.argv[2]);
  const browser = await pw.chromium.launch({ args: ['--host-resolver-rules=MAP public-site.example.test 127.0.0.1, MAP other-site.example.test 127.0.0.1, MAP rebind.example.test 127.0.0.1'] });
  const out = [];
  try {
    for (const sc of cfg.scenarios) {
      const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'proveit-guard-'));
      const opts = parseArgs([sc.url, '--out', dir, '--devices', 'desktop', '--no-sheet', '--wait', '300', '--timeout', '15000']);
      opts.headers = sc.headers || {};
      if (!sc.exempt) opts._resolve = resolve;
      const rec = await checkDevice(pw, browser, 'desktop', sc.url, opts);
      out.push({ name: sc.name, rec });
      fs.rmSync(dir, { recursive: true, force: true });
    }
  } finally { await browser.close(); }
  console.log('RESULT ' + JSON.stringify(out));
  process.exit(0);
})().catch((e) => { console.error(e && e.stack || e); process.exit(2); });
