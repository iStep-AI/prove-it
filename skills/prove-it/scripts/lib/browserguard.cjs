'use strict';

// Browser network guard. Part of device_check.cjs (see ../device_check.cjs).
//
// When the user names a PUBLIC page, that page (and anything it loads) must not be able to make this machine call an internal
// service: loopback, private ranges, link-local, cloud metadata, .local/.internal names. A route handler sees only the FIRST
// request of a redirect chain (Chromium follows the later hops itself, unseen), so a check on the first URL is not enough.
// So for such a page EVERY request goes through the handler below, which fetches with redirects OFF and follows each hop by
// hand: every hop is judged by host name AND by every address the name resolves to, at most 5 hops, and only the final
// response is handed to the page. The header the user gave goes to the page's own origin only, on every hop.
//
// A page the user named on localhost or a private network is exempt (they asked to test it, and it calls its own API there).
//
// Known limit (docs/threat-review.md): the name is resolved here, then again by the fetch, so a DNS answer that changes in
// between could still pass. The link checker (netguard.cjs) has no such gap: it judges the address it connects to.

const dns = require('dns');
const net = require('net');
const { blockedHostName, blockedAddress } = require('./netguard.cjs');
const { headersFor, withoutHeaders } = require('./headers.cjs');

const MAX_HOPS = 5;
const REDIRECTS = [301, 302, 303, 307, 308];

function resolveAll(host) {
  return new Promise((resolve, reject) => dns.lookup(host, { all: true }, (e, a) => (e ? reject(e) : resolve(a.map((x) => x.address)))));
}

// Why this URL must not be requested on behalf of a public page, or null. Judged on the name, then on every resolved address.
async function refuseReason(url, resolve) {
  let u;
  try { u = new URL(url); } catch (e) { return 'not a URL'; }
  if (u.protocol !== 'http:' && u.protocol !== 'https:') return `${u.protocol} is not http(s)`;
  const byName = blockedHostName(u.hostname);
  if (byName) return byName;
  if (net.isIP(u.hostname.replace(/^\[|\]$/g, ''))) return null; // a literal address was judged above
  let addrs;
  try { addrs = await (resolve || resolveAll)(u.hostname); } catch (e) { return null; } // unresolvable: the request fails by itself
  const bad = addrs.map((a) => blockedAddress(a)).find(Boolean);
  return bad ? `${u.hostname} resolves to an internal address (${bad})` : null;
}

function dropHeaders(h, names) {
  const drop = new Set(names);
  return Object.fromEntries(Object.entries(h).filter(([k]) => !drop.has(k.toLowerCase())));
}

// Follow redirects by hand. fetchOne({url, method, headers, postData}) must NOT follow redirects and returns {status(), headers()}.
// Returns { resp, url } (the final response and its URL), { refused: {url, reason} } or { error }.
async function followHops(start, { fetchOne, resolve, requestHeaders, origin, headers }) {
  let { url, method, postData } = start;
  for (let hop = 0; ; hop++) {
    const why = await refuseReason(url, resolve);
    if (why) return { refused: { url, reason: why } };
    const extra = headersFor(url, origin, headers);
    let h = { ...withoutHeaders(dropHeaders(requestHeaders || {}, ['host']), headers), ...(extra || {}) };
    if (!postData && method === 'GET') h = dropHeaders(h, ['content-length', 'content-type']);
    let resp;
    try { resp = await fetchOne({ url, method, headers: h, postData }); } catch (e) { return { error: e }; }
    const st = resp.status();
    const loc = resp.headers()['location'];
    if (!REDIRECTS.includes(st) || !loc) return { resp, url };
    if (hop >= MAX_HOPS) return { error: new Error(`too many redirects (more than ${MAX_HOPS})`) };
    let next;
    try { next = new URL(loc, url).href; } catch (e) { return { resp, url }; }
    if (st === 303 || ((st === 301 || st === 302) && method === 'POST')) { method = 'GET'; postData = null; }
    url = next;
  }
}

// Every request of the context goes through followHops. onRefuse({url, reason}) records what was refused (the device then fails).
async function guardRoutes(ctx, { origin, headers, resolve, onRefuse }) {
  await ctx.route('**/*', async (route) => {
    try {
      const req = route.request();
      const r = await followHops({ url: req.url(), method: req.method(), postData: req.postDataBuffer() || null }, {
        fetchOne: (o) => route.fetch({ url: o.url, method: o.method, headers: o.headers, postData: o.postData || undefined, maxRedirects: 0 }),
        resolve, requestHeaders: req.headers(), origin, headers,
      });
      if (r.refused) { onRefuse(r.refused); return await route.abort('blockedbyclient'); }
      if (r.error) return await route.abort();
      return await route.fulfill({ response: r.resp });
    } catch (e) {
      try { await route.abort(); } catch (e2) { /* the page is gone */ }
    }
  });
  // WebSockets are not requests the handler above sees: refuse those aimed at an internal host name or address (by name only).
  try {
    await ctx.routeWebSocket((u) => !!blockedHostName(u.hostname), (ws) => {
      onRefuse({ url: ws.url(), reason: 'WebSocket to an internal host' });
      ws.close({ code: 1008, reason: 'refused by prove-it' });
    });
  } catch (e) { /* older Playwright: no WebSocket routing */ }
}

// Where the named URL really lands (hops followed by hand and judged the same way), so the page can be opened at its final URL
// and the results describe that URL, not the first one. Safety does not depend on this: the handler above judges every request.
async function resolveNavigation(ctx, url, { origin, headers, resolve }) {
  const r = await followHops({ url, method: 'GET', postData: null }, {
    fetchOne: (o) => ctx.request.fetch(o.url, { method: o.method, headers: o.headers, maxRedirects: 0, failOnStatusCode: false }),
    resolve, requestHeaders: {}, origin, headers,
  });
  if (r.resp) await r.resp.dispose().catch(() => {});
  if (r.refused) return { refused: r.refused };
  return { url: r.error ? url : r.url, error: r.error ? String(r.error.message || r.error) : null };
}

module.exports = { refuseReason, followHops, guardRoutes, resolveNavigation, MAX_HOPS };
