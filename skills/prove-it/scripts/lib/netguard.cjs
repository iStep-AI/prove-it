'use strict';

// Link-check network safety. Part of device_check.cjs.
//
// The link checker asks one question per link: "does it answer, and with what status?". It must never become a way to
// poke at services on the machine or the network it runs on (SSRF), so:
//   * a hop to the origin the user named is allowed (they asked for that site);
//   * every other hop (an external link with --external-links, or a redirect target on another host) is refused when its
//     host is loopback, private, link-local, metadata, a reserved range, or a .local/.internal style name, judged on the
//     host name AND on every address it resolves to, at the moment of connecting (so a DNS answer that changes between
//     the check and the connection cannot slip through);
//   * a redirect leaves the origin only when --external-links was given;
//   * response bodies are never read: we look at the status line and headers, then drop the connection.

const dns = require('dns');
const net = require('net');
const http = require('http');
const https = require('https');

const BLOCKED_NAMES = /(^|\.)(localhost|local|internal|localdomain|home\.arpa|lan|intranet|corp|private)$/;

const BLOCKS = new net.BlockList();
for (const [a, bits] of [
  ['0.0.0.0', 8], ['10.0.0.0', 8], ['100.64.0.0', 10], ['127.0.0.0', 8], ['169.254.0.0', 16], ['172.16.0.0', 12],
  ['192.0.0.0', 24], ['192.0.2.0', 24], ['192.168.0.0', 16], ['198.18.0.0', 15], ['198.51.100.0', 24], ['203.0.113.0', 24],
  ['224.0.0.0', 4], ['240.0.0.0', 4], ['255.255.255.255', 32],
]) BLOCKS.addSubnet(a, bits, 'ipv4');
for (const [a, bits] of [
  ['::', 128], ['::1', 128], ['fc00::', 7], ['fe80::', 10], ['fec0::', 10], ['ff00::', 8], ['100::', 64], ['2001:db8::', 32],
  ['64:ff9b::', 96], ['64:ff9b:1::', 48], ['2002::', 16], ['2001::', 32],
]) BLOCKS.addSubnet(a, bits, 'ipv6');

function stripBrackets(h) { return String(h).toLowerCase().replace(/^\[|\]$/g, '').replace(/\.$/, ''); }

// Why an IP address must not be requested, or null. Handles IPv4-mapped and other embedded forms by blocking the whole range.
function blockedAddress(ip) {
  let a = stripBrackets(ip);
  let fam = net.isIP(a);
  if (!fam) return `not an IP address: ${a}`;
  if (fam === 6) { try { a = stripBrackets(new URL(`http://[${a}]/`).hostname); } catch (e) { return `not an IP address: ${a}`; } } // canonical form
  if (fam === 4) return BLOCKS.check(a, 'ipv4') ? `${a} is a private, loopback, link-local, metadata or reserved address` : null;
  // ::ffff:a.b.c.d (IPv4-mapped) is judged as the IPv4 address it wraps (a public one is allowed).
  const m = /^::ffff:(\d+\.\d+\.\d+\.\d+)$/.exec(a) || null;
  if (m) return BLOCKS.check(m[1], 'ipv4') ? `${a} wraps a private or reserved IPv4 address` : null;
  const hex = /^::ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/.exec(a);
  if (hex) {
    const n = (parseInt(hex[1], 16) << 16 | parseInt(hex[2], 16)) >>> 0;
    const v4 = [n >>> 24, (n >>> 16) & 255, (n >>> 8) & 255, n & 255].join('.');
    return BLOCKS.check(v4, 'ipv4') ? `${a} wraps a private or reserved IPv4 address` : null;
  }
  return BLOCKS.check(a, 'ipv6') ? `${a} is a private, loopback, link-local or reserved address` : null;
}

// Why a host NAME (or literal IP) must not be requested, judged without DNS, or null.
function blockedHostName(hostname) {
  const h = stripBrackets(hostname);
  if (!h) return 'empty host';
  if (net.isIP(h)) return blockedAddress(h);
  if (BLOCKED_NAMES.test(h)) return `${h} is a local or internal host name`;
  return null;
}

// dns.lookup replacement used for guarded hops: every address the name resolves to must be allowed, judged at connect time.
function guardedLookup(hostname, options, cb) {
  if (typeof options === 'function') { cb = options; options = {}; }
  dns.lookup(hostname, { ...options, all: true }, (err, addrs) => {
    if (err) return cb(err);
    const bad = addrs.map((x) => blockedAddress(x.address)).find(Boolean);
    if (bad) { const e = new Error(`refused: ${hostname} resolves to an internal address (${bad})`); e.code = 'PROVEIT_REFUSED'; return cb(e); }
    if (options && options.all) return cb(null, addrs);
    return cb(null, addrs[0].address, addrs[0].family);
  });
}

function sameOrigin(a, b) {
  try { return new URL(a).origin === new URL(b).origin; } catch (e) { return false; }
}

// One request: status line and headers only. The body is never read; the connection is dropped on the response.
// guard=true applies the internal-address rules (name check now, address check at connect time).
function probeOnce(target, { guard, headers, timeout }) {
  return new Promise((resolve, reject) => {
    let u;
    try { u = new URL(target); } catch (e) { return reject(new Error('not a URL')); }
    if (u.protocol !== 'http:' && u.protocol !== 'https:') {
      const e = new Error(`refused: ${u.protocol} is not http(s)`); e.code = 'PROVEIT_REFUSED'; return reject(e);
    }
    if (guard) {
      const why = blockedHostName(u.hostname);
      if (why) { const e = new Error(`refused: ${why}`); e.code = 'PROVEIT_REFUSED'; return reject(e); }
    }
    const lib = u.protocol === 'https:' ? https : http;
    const req = lib.request(u, {
      method: 'GET', agent: false, timeout,
      headers: { 'user-agent': 'Mozilla/5.0 (compatible; prove-it-link-check)', accept: '*/*', ...(headers || {}) },
      ...(guard ? { lookup: guardedLookup } : {}),
    }, (res) => {
      const out = { status: res.statusCode, location: res.headers.location || null };
      res.destroy(); // never read the body
      resolve(out);
    });
    req.on('timeout', () => req.destroy(Object.assign(new Error('timeout'), { code: 'ETIMEDOUT' })));
    req.on('error', reject);
    req.end();
  });
}

// Check one link, following redirects by hand (max 5). Returns { status, error, refused } where refused is a reason string when
// the link was NOT fully checked on purpose (it is unverified, not broken).
//   origin: the origin of the page the user named. extraHeadersFor(url): headers allowed for that URL (origin only).
async function checkLink(link, origin, opts, extraHeadersFor, probe = probeOnce) {
  let target = link; let status = null;
  for (let hop = 0; ; hop++) {
    const named = sameOrigin(target, origin);
    if (!named && hop > 0 && !opts.externalLinks) {
      return { status, error: null, refused: `redirects to another origin (${new URL(target).origin}); not followed without --external-links` };
    }
    let r;
    try {
      r = await probe(target, { guard: !named, headers: named ? extraHeadersFor(target) : null, timeout: 15000 });
    } catch (e) {
      if (e && e.code === 'PROVEIT_REFUSED') return { status, error: null, refused: String(e.message).replace(/^refused: /, '') };
      return { status, error: String((e && e.message) || e).split('\n')[0] || 'request failed', refused: null };
    }
    status = r.status;
    if (status >= 300 && status < 400 && [301, 302, 303, 307, 308].includes(status)) {
      if (!r.location) return { status, error: `HTTP ${status} without a Location header`, refused: null };
      if (hop >= 5) return { status, error: 'too many redirects (more than 5)', refused: null };
      try { target = new URL(r.location, target).href; } catch (e) { return { status, error: 'redirect to an invalid URL', refused: null }; }
      continue;
    }
    return { status, error: null, refused: null };
  }
}

module.exports = { blockedAddress, blockedHostName, guardedLookup, probeOnce, checkLink, sameOrigin };
