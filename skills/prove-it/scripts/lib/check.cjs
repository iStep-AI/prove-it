'use strict';

// One device (checkDevice) and the same-site link check (checkLinks). Part of device_check.cjs.

const path = require('path');
const { DEVICE_DEFS, contextOptions } = require('./devices.cjs');
const { attachHeaders, headersFor } = require('./headers.cjs');
const { pageProbe, judge, autoScroll } = require('./probe.cjs');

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
  const eligible = linkList.filter((l) => opts.externalLinks || new URL(l).origin === origin);
  const todo = eligible.slice(0, opts.maxLinks);
  const ctx = await browser.newContext();
  // truncated: links that were eligible but not checked because of the cap (--max-links). A claim about "all links" is only
  // provable when this is 0. external: other-site links that were not checked because --external-links was not given.
  const out = { checked: todo.length, skipped: Math.max(0, linkList.length - todo.length), truncated: eligible.length - todo.length,
    external: linkList.length - eligible.length, broken: [], results: [] };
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

module.exports = { checkDevice, checkLinks };
