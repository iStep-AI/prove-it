'use strict';

// The page's own words never reach the report (0.1.18). Console messages, uncaught error messages, the title, link text and element
// text are NOT recorded. What is recorded about a problem is only WHERE it happened, in a fixed shape:
//   console error / page error : a location   "/static/app.js:12:5", "cdn.example.com", "(inline)" or "(unknown)"
//   failed request            : "GET 404 /api/cart" or "GET net::ERR_FAILED /api/cart" (same-origin path, no query)
//   third-party               : "GET 404 cdn.example.com" or "console error cdn.example.com" (another site: host only)
//   refused                   : host + prove-it's own reason
//   elements (cut off, taps)  : tag, ARIA role and data-testid only, e.g. button[role=tab][data-testid=buy]
// sanitizeRecord() re-checks every entry against that shape (a saved results.json may come from anywhere): anything else becomes
// "(hidden: not a location)". cleanMessage() stays for prove-it's own short texts (navigation errors, refusal reasons).
// A person can see the raw page text on their own terminal with device_check.cjs --raw-page-text (README); it is never written
// to results.json or PROOF.md. Part of device_check.cjs.

const MAX_LEN = 300;
const MAX_ITEMS = 20;
// Line breaks and tabs separate words, so they become a space. Everything else invisible is dropped: other C0/C1 control characters,
// soft hyphen, Arabic letter mark, Mongolian vowel separator, zero-width and bidi marks/overrides, word joiners, BOM, interlinear marks.
const BREAKS = /[\t\n\v\f\r\u0085\u2028\u2029]+/g;
const INVISIBLE = /[\u0000-\u001f\u007f-\u009f\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb]/g;

function cleanMessage(value, max = MAX_LEN) {
  let s = value === null || value === undefined ? '' : String(value);
  s = s.replace(BREAKS, ' ').replace(INVISIBLE, '').replace(/\s+/g, ' ').trim();
  s = s.replace(/`{3,}/g, "'''"); // text cannot close the fenced block it is shown in
  const chars = [...s]; // code points, so an emoji is never cut in half
  return chars.length > max ? chars.slice(0, max - 1).join('') + '…' : s;
}

// -> { items: first MAX_ITEMS cleaned messages, more: how many were not kept }
function cleanList(list, cap = MAX_ITEMS, max = MAX_LEN) {
  const all = Array.isArray(list) ? list : [];
  return { items: all.slice(0, cap).map((x) => cleanMessage(x, max)), more: Math.max(0, all.length - cap) };
}

// ---- locations (the only thing recorded about a problem) ----
const PATH_MAX = 120;
// A URL path as the browser encodes it: no spaces, no quotes, no backticks. Words in it stay %-encoded.
const PATH = "/[A-Za-z0-9/._~%\\-+@!$&*,;=:]{0,119}";
const HOST = '(?:\\[[0-9a-fA-F:.]{2,45}\\]|localhost|[a-z0-9-]{1,63}(?:\\.[a-z0-9-]{1,63})+)(?::\\d{1,5})?';
const LINE = '(?::\\d{1,7}(?::\\d{1,7})?)?';
const LOC = `(?:${PATH}|${HOST}|\\(inline\\)|\\(unknown\\))${LINE}`;
const METHOD = '[A-Z]{3,7}';
const OUTCOME = '(?:\\d{3}|net::ERR_[A-Z_]{1,60}|failed)';
const ENTRY = {
  consoleErrors: new RegExp(`^${LOC}$`),
  pageErrors: new RegExp(`^${LOC}$`),
  failedRequests: new RegExp(`^${METHOD} ${OUTCOME} ${LOC}$`),
  thirdPartyIssues: new RegExp(`^(?:${METHOD} ${OUTCOME}|console error) ${HOST}$`),
};
const HOST_RE = new RegExp(`^${HOST}$`);
const HIDDEN = '(hidden: not a location)';
const ELEMENT_RE = /^[a-z][a-z0-9-]{0,20}(?:\[role=[a-z]{1,20}\])?(?:\[data-testid=[A-Za-z0-9_-]{1,40}\])?$/;
const REASON_RE = /^[A-Za-z0-9 .,:;/()[\]_-]{1,199}\u2026?$/;

function hostOf(u) {
  try { const o = new URL(u); return o.host.toLowerCase(); } catch (e) { return ''; }
}

// Where a URL points, without any words from it: same origin -> its path (no query, no fragment), another http(s) site -> its host.
function locOf(u, origin) {
  let o;
  try { o = new URL(u); } catch (e) { return '(unknown)'; }
  if (!/^https?:$/.test(o.protocol)) return '(unknown)';
  if (origin && o.origin === origin) {
    const p = o.pathname.replace(/[^A-Za-z0-9/._~%\-+@!$&*,;=:]/g, (c) => encodeURIComponent(c));
    return (p.length > PATH_MAX ? p.slice(0, PATH_MAX) : p) || '/';
  }
  const h = o.host.toLowerCase();
  return HOST_RE.test(h) ? h : '(unknown)';
}

// A location plus a line and column, when the browser gave them.
function locWithLine(u, origin, line, col) {
  const base = u ? locOf(u, origin) : '(inline)';
  const n = (x) => (Number.isInteger(x) && x >= 0 && x < 1e7 ? x : null);
  const l = n(line); const c = n(col);
  return base + (l !== null ? `:${l + 1}` + (c !== null ? `:${c + 1}` : '') : '');
}

// The first "url:line:col" in an error stack (function names and the message are dropped).
function locFromStack(stack, origin) {
  const m = /(https?:\/\/[^\s)'"`]+?):(\d+):(\d+)/.exec(String(stack || ''));
  return m ? locWithLine(m[1], origin, Number(m[2]) - 1, Number(m[3]) - 1) : '(unknown)';
}

// One outcome word the browser or server gave: a status code or a net::ERR_ name.
function outcome(x) {
  const s = String(x === null || x === undefined ? '' : x);
  if (/^\d{3}$/.test(s)) return s;
  const m = /net::ERR_[A-Z_]{1,60}/.exec(s);
  return m ? m[0] : 'failed';
}

// tag[role=..][data-testid=..] for an element; never its text, id or classes.
function safeElement(x) {
  const s = String(x === null || x === undefined ? '' : x);
  return ELEMENT_RE.test(s) ? s : 'element';
}

function safeEntry(field, x) {
  const s = typeof x === 'string' ? x : '';
  return ENTRY[field].test(s) ? s : HIDDEN;
}

const LISTS = ['consoleErrors', 'pageErrors', 'failedRequests', 'thirdPartyIssues'];

// Checks one device record in place. Safe to run twice: counts already dropped stay in <name>More.
function sanitizeRecord(d) {
  for (const f of LISTS) {
    const all = Array.isArray(d[f]) ? d[f] : [];
    d[f] = all.slice(0, MAX_ITEMS).map((x) => safeEntry(f, x));
    d[f + 'More'] = (Number(d[f + 'More']) || 0) + Math.max(0, all.length - MAX_ITEMS);
  }
  if (Array.isArray(d.refusedRequests)) {
    const all = d.refusedRequests;
    d.refusedRequests = all.slice(0, MAX_ITEMS).map((x) => {
      const o = x && typeof x === 'object' ? x : {};
      const raw = String(o.url || '');
      const h = hostOf(raw) || raw.toLowerCase(); // a refused URL -> its host; a refused CONNECT is already host:port
      const where = HOST_RE.test(h) ? h : '(unknown)';
      const reason = cleanMessage(o.reason, 200);
      const kind = /^[a-z-]{1,20}$/.test(String(o.kind || '')) ? o.kind : 'internal';
      return { url: where, reason: REASON_RE.test(reason) ? reason : 'refused', kind };
    });
    d.refusedRequestsMore = (Number(d.refusedRequestsMore) || 0) + Math.max(0, all.length - MAX_ITEMS);
  }
  delete d.title; // the page title is page text: not recorded since 0.1.18
  if (d.viewportMeta !== null && d.viewportMeta !== undefined) d.viewportMeta = 'present'; // only whether the tag exists
  if (d.navError) d.navError = cleanMessage(d.navError);
  if (Array.isArray(d.offscreen)) d.offscreen = d.offscreen.slice(0, MAX_ITEMS).map((o) => (o && typeof o === 'object' ? { el: safeElement(o.el), right: Number(o.right) || 0, width: Number(o.width) || 0 } : { el: 'element', right: 0, width: 0 }));
  if (d.tapTargets && Array.isArray(d.tapTargets.examples)) d.tapTargets.examples = d.tapTargets.examples.slice(0, 8).map(safeElement);
  return d;
}

function total(d, f) { return (Array.isArray(d[f]) ? d[f].length : 0) + (Number(d[f + 'More']) || 0); }

// Where the page had problems, for one device, as labelled lines (at most MAX_ITEMS, then "+N more"). Locations only, never the
// page's words. The report and the terminal print these in a fenced block headed PAGE_OUTPUT_HEADING.
function pageOutput(d) {
  const labelled = [];
  const add = (label, list) => { for (const x of list || []) labelled.push(`${label}: ${x}`); };
  add('console error', d.consoleErrors);
  add('page error', d.pageErrors);
  add('failed request', d.failedRequests);
  add('third-party', d.thirdPartyIssues);
  add('refused', (d.refusedRequests || []).map((x) => `${x.url} (${x.reason})`));
  const totalCount = total(d, 'consoleErrors') + total(d, 'pageErrors') + total(d, 'failedRequests') + total(d, 'thirdPartyIssues') + total(d, 'refusedRequests');
  const shown = labelled.slice(0, MAX_ITEMS);
  const more = Math.max(0, totalCount - shown.length);
  if (more) shown.push(`+${more} more`);
  return shown;
}

const PAGE_OUTPUT_HEADING = 'Where the page had problems (locations only, no page text)';

module.exports = { MAX_LEN, MAX_ITEMS, PAGE_OUTPUT_HEADING, HIDDEN, cleanMessage, cleanList, sanitizeRecord, pageOutput, total,
  locOf, locWithLine, locFromStack, outcome, safeElement, safeEntry };
