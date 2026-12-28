// Test harness for tests/test_egress_proxy.py (not shipped in the skill). Runs the real checkDevice behind the real egress proxy
// with a stand-in for DNS and for the last step of the connection, so a "public-looking" page can be served by a local test server:
//   * lookup: names ending in .example.test answer PUBLIC addresses (public-site 93.184.216.34, other-site 93.184.216.35), except
//     rebind.example.test (answers 127.0.0.1), v6.example.test (::1), mapped.example.test (::ffff:127.0.0.1) and flip.example.test
//     (public on the first question, 127.0.0.1 on every later one: a DNS rebinding attempt);
//   * dial: a connection the proxy decided to make to a public address is sent to 127.0.0.1 (the test server), and is recorded.
//     A connection that was refused never reaches dial, so the list of dials proves what the proxy was willing to connect to.
// usage: node egress_harness.cjs '<json: {scenarios:[{name,url,headers?,externalLinks?,exempt?}]}>'
const path = require('path');
const fs = require('fs');
const os = require('os');
const scripts = path.join(__dirname, '..', 'skills', 'prove-it', 'scripts');
const { checkDevice } = require(path.join(scripts, 'lib', 'check.cjs'));
const { startEgressProxy } = require(path.join(scripts, 'lib', 'egressproxy.cjs'));
const { parseArgs } = require(path.join(scripts, 'lib', 'args.cjs'));
const pw = require(process.env.PLAYWRIGHT_PATH || 'playwright');

const ANSWERS = {
  'public-site.example.test': ['93.184.216.34'], 'other-site.example.test': ['93.184.216.35'],
  'rebind.example.test': ['127.0.0.1'], 'v6.example.test': ['::1'], 'mapped.example.test': ['::ffff:127.0.0.1'],
};

(async () => {
  const cfg = JSON.parse(process.argv[2]);
  const out = [];
  for (const sc of cfg.scenarios) {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'proveit-egress-'));
    const opts = parseArgs([sc.url, '--out', dir, '--devices', 'desktop', '--no-sheet', '--wait', '300', '--timeout', '15000']);
    opts.headers = sc.headers || {};
    const dials = []; const lookups = []; let flips = 0;
    const lookup = async (h) => {
      lookups.push(h);
      if (h === 'flip.example.test') return [{ address: flips++ === 0 ? '93.184.216.34' : '127.0.0.1', family: 4 }];
      if (ANSWERS[h]) return ANSWERS[h].map((a) => ({ address: a, family: a.includes(':') ? 6 : 4 }));
      const e = new Error('no such host'); e.code = 'ENOTFOUND'; throw e;
    };
    let egress = null; let browser;
    if (sc.exempt) browser = await pw.chromium.launch(); // a page named on a local address is not proxied (see the control)
    else {
      egress = await startEgressProxy({ target: sc.url, externalLinks: !!sc.externalLinks, lookup, dial: (a, p) => { dials.push([a, p]); return { host: '127.0.0.1', port: p }; } });
      browser = await pw.chromium.launch({ args: egress.launchArgs });
      opts._egress = egress; opts._lookup = lookup;
    }
    let rec; let error = null;
    try { rec = await checkDevice(pw, browser, 'desktop', sc.url, opts); } catch (e) { error = String(e.message || e); }
    await browser.close();
    if (egress) await egress.close();
    out.push({ name: sc.name, rec, error, dials, lookups });
    fs.rmSync(dir, { recursive: true, force: true });
  }
  console.log('RESULT ' + JSON.stringify(out));
  process.exit(0);
})().catch((e) => { console.error(e && e.stack || e); process.exit(2); });
