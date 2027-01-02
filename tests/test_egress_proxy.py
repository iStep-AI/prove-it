"""0.1.15/0.1.16: every byte the browser sends for a PUBLIC page goes through one chokepoint, the egress proxy (lib/egressproxy.cjs), which
resolves a name once, judges every address and connects to that exact address. The claim is asserted on the internal server's own
connection counter (it must stay ZERO) and on the list of addresses the proxy was willing to dial.
Browser tests run only when node, Playwright and Chromium are available. A page is made to look public by a stand-in for DNS
(*.example.test answers public addresses) and a stand-in for the last step of the connection (a 'public' address is served by a
local test server); see tests/egress_harness.cjs."""
import http.server
import json
import os
import subprocess
import sys
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "skills", "prove-it", "scripts"))
import proof  # noqa: E402
from test_device_check_integration import playwright_ready, NODE  # noqa: E402

HARNESS = os.path.join(HERE, "egress_harness.cjs")
PUBLIC_ADDRESSES = {"93.184.216.34", "93.184.216.35"}


class Recorder(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        path = self.path.split("?")[0]
        self.server.seen.append((path, {k.lower(): v for k, v in self.headers.items()}))
        route = self.server.routes(path) if callable(self.server.routes) else self.server.routes.get(path)
        status, headers, body = route if route else (200, {}, b"ok")
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Counting(http.server.ThreadingHTTPServer):
    """Counts every TCP connection that is made to it, not only well-formed requests."""
    connections = 0

    def get_request(self):
        r = super().get_request()
        self.connections += 1
        return r


def serve(routes):
    srv = Counting(("127.0.0.1", 0), Recorder)
    srv.seen, srv.routes = [], routes
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def html(body):
    return (200, {"Content-Type": "text/html"}, ('<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
                                                  "<title>t</title></head><body><h1>Public page</h1>" + body + "</body></html>").encode())


def redirect(to, status=302):
    return (status, {"Location": to}, b"")


@unittest.skipUnless(playwright_ready(), "Playwright + Chromium not available")
class BrowserCannotReachInternalServices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.internal = serve({})
        cls.control = serve({})
        GIF = bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b")
        cls.other = serve({"/landing": html("landed"), "/font.css": (200, {"Content-Type": "text/css"}, b"body{}"),
                           "/analytics.js": (200, {"Content-Type": "application/javascript"}, b"/* analytics */"),
                           "/pixel.gif": (200, {"Content-Type": "image/gif"}, GIF), "/cdn.png": (200, {"Content-Type": "image/gif"}, GIF)})
        ip, cp, op = cls.internal.server_address[1], cls.control.server_address[1], cls.other.server_address[1]
        I = f"{ip}"

        def routes(path):
            return {
                "/": html('<img src="/img-redirect"><script src="/js-redirect"></script><iframe src="/frame-redirect"></iframe><img src="/ok.png">'),
                "/img-redirect": redirect(f"http://127.0.0.1:{I}/sub-img"),
                "/js-redirect": redirect(f"http://localhost:{I}/sub-js"),
                "/frame-redirect": redirect(f"http://127.0.0.1:{I}/sub-frame"),
                # names and literal addresses, each aimed at the internal server's port
                "/names": html(f'<img src="http://rebind.example.test:{I}/pix"><img src="http://v6.example.test:{I}/pix">'
                               f'<img src="http://mapped.example.test:{I}/pix"><img src="http://[::1]:{I}/pix"><img src="http://[::ffff:127.0.0.1]:{I}/pix">'
                               f'<img src="http://[::ffff:7f00:1]:{I}/pix"><img src="http://0.0.0.0:{I}/pix"><img src="http://100.64.0.1:{I}/pix">'
                               f'<img src="http://2130706433:{I}/pix"><img src="http://0x7f.1:{I}/pix"><img src="http://127.1:{I}/pix"><img src="http://169.254.169.254/x">'),
                "/xhr": html(f"<script>fetch('http://169.254.169.254/latest/meta-data/').catch(()=>{{}});fetch('http://127.0.0.1:{I}/xhr',{{mode:'no-cors'}}).catch(()=>{{}});"
                             f"fetch('http://[::1]:{I}/xhr6',{{mode:'no-cors'}}).catch(()=>{{}});fetch('http://[::ffff:127.0.0.1]:{I}/xhr4m',{{mode:'no-cors'}}).catch(()=>{{}});"
                             f"var x=new XMLHttpRequest();x.open('GET','http://localhost:{I}/xhr-x');try{{x.send()}}catch(e){{}}</script>"),
                "/ws": html(f"<script>for (const u of ['ws://127.0.0.1:{I}/ws','ws://rebind.example.test:{I}/ws','ws://[::1]:{I}/ws','ws://localhost:{I}/ws','wss://127.0.0.1:{I}/wss'])"
                            "{try{const w=new WebSocket(u);w.onerror=()=>{}}catch(e){}}</script>"),
                # a name that is public on the first question and 127.0.0.1 after: the proxy asks once per connection and judges what it got
                "/flip": html(f'<img src="http://flip.example.test:{cls.pub.server_address[1]}/a"><img src="http://flip.example.test:{cls.pub.server_address[1]}/b">'),
                "/go": redirect(f"http://127.0.0.1:{I}/nav"),
                "/chain": redirect("/c1"), "/c1": redirect("/c2"), "/c2": redirect(f"http://[::1]:{I}/nav-chain"),
                "/rebind-nav": redirect(f"http://rebind.example.test:{I}/nav-rebind"),
                "/meta": redirect("http://169.254.169.254/latest/meta-data/"),
                "/old": redirect("/new", 301), "/new": html("the new page"),
                "/to-other": redirect(f"http://other-site.example.test:{op}/landing"),
                "/to-other-h": redirect(f"http://other-site.example.test:{op}/landing"),
                "/loop": redirect("/loop"),
                "/plain": html("plain public page"),
                "/third-party": html(f'<link rel="stylesheet" href="http://other-site.example.test:{op}/font.css"><script src="http://other-site.example.test:{op}/analytics.js"></script>'
                                     f'<img src="http://www.other-site.example.test:{op}/pixel.gif"><img src="/own.png">'),
                "/third-and-internal": html(f'<img src="http://other-site.example.test:{op}/cdn.png"><img src="http://127.0.0.1:{I}/pix">'),
                "/ctl": html('<img src="/ctl-img">'), "/ctl-img": redirect(f"http://127.0.0.1:{cp}/control-hit"),
            }.get(path)

        cls.pub = serve(routes)
        pp = cls.pub.server_address[1]
        site = f"http://public-site.example.test:{pp}"
        scenarios = [
            {"name": "subresources", "url": site + "/"},
            {"name": "names", "url": site + "/names"},
            {"name": "xhr", "url": site + "/xhr"},
            {"name": "ws", "url": site + "/ws"},
            {"name": "flip", "url": site + "/flip"},
            {"name": "navigation", "url": site + "/go"},
            {"name": "chain", "url": site + "/chain"},
            {"name": "rebind-nav", "url": site + "/rebind-nav"},
            {"name": "metadata", "url": site + "/meta"},
            {"name": "old", "url": site + "/old"},
            {"name": "to-other", "url": site + "/to-other-h", "headers": {"X-Bypass": "tok123"}},
            {"name": "to-other-refused", "url": site + "/to-other"},
            # 0.1.16: public third-party files (fonts, analytics, a CDN) are allowed on any host, with no flag, and listed as information
            {"name": "third-party", "url": site + "/third-party", "headers": {"X-Bypass": "tok123"}},
            {"name": "third-party-and-internal", "url": site + "/third-and-internal"},
            {"name": "plain-with-header", "url": site + "/plain", "headers": {"X-Bypass": "tok123"}},
            {"name": "loop", "url": site + "/loop"},
            # a page the user named on a local address is not proxied (they asked to test it): the control proves the counter can see a hit
            {"name": "control-local-exempt", "url": f"http://127.0.0.1:{pp}/ctl", "exempt": True},
        ]
        r = subprocess.run([NODE, HARNESS, json.dumps({"scenarios": scenarios})], capture_output=True, text=True, timeout=420, env={**os.environ})
        line = next((l for l in r.stdout.splitlines() if l.startswith("RESULT ")), None)
        if line is None:
            raise AssertionError(f"harness failed: {r.stderr[-2000:]}")
        cls.out = {x["name"]: x for x in json.loads(line[7:])}
        cls.res = {k: v["rec"] for k, v in cls.out.items()}
        cls.op = op

    @classmethod
    def tearDownClass(cls):
        for s in (cls.internal, cls.control, cls.other, cls.pub):
            s.shutdown()
            s.server_close()

    def claim(self, rec):
        data = {"url": rec["requestedUrl"], "generatedAt": "2026-12-28T00:00:00Z", "devices": [rec]}
        ev = proof.evidence_from_results(data, "D")
        proof.assign_ids(ev)
        return proof.judge_claim(f"[devices] {rec['requestedUrl']} fits on a desktop", ev)

    def reasons(self, name):
        return " | ".join(x["reason"] for x in self.res[name]["refusedRequests"])

    def test_the_internal_server_got_zero_connections_and_zero_hits(self):
        # every scenario above aimed at it: redirects, names, IPv6, IPv4-mapped, fetch/XHR, WebSockets, DNS rebinding
        self.assertEqual(self.internal.connections, 0, "an internal service was connected to through the browser")
        self.assertEqual(self.internal.seen, [])

    def test_the_proxy_only_ever_dialed_public_addresses(self):
        dialed = {a for o in self.out.values() for a, _ in o["dials"]}
        self.assertTrue(dialed, "nothing was dialed: the control cannot be trusted")
        self.assertLessEqual(dialed, PUBLIC_ADDRESSES)

    def test_no_scenario_failed_to_run(self):
        for name, o in self.out.items():
            self.assertIsNone(o["error"], name)

    def test_subresource_redirects_are_refused_and_the_claim_does_not_verify(self):
        rec = self.res["subresources"]
        self.assertGreaterEqual(len(rec["refusedRequests"]), 3, rec["refusedRequests"])
        self.assertIn("loopback", self.reasons("subresources"))
        self.assertEqual(rec["verdict"], "fail")
        self.assertTrue(any("refused" in p for p in rec["problems"]), rec["problems"])
        self.assertNotEqual(self.claim(rec)["verdict"], proof.VERIFIED)

    def test_names_and_literal_addresses_are_all_refused(self):
        rec = self.res["names"]
        # 12 <img> tags; Chromium asks once per distinct canonical URL (2130706433, 0x7f.1 and 127.1 all become 127.0.0.1, and the two mapped forms agree)
        urls = [x["url"] for x in rec["refusedRequests"]]
        self.assertEqual(len(urls), 9, urls)
        self.assertTrue([u for u in urls if u.startswith("127.0.0.1:")], urls)  # 0.1.18: a refused request is shown by host only
        reasons = self.reasons("names")
        self.assertIn("resolves to an internal address", reasons)  # rebind / v6 / mapped names, found by the proxy's own lookup
        for what in ("loopback", "169.254.169.254", "100.64.0.1"):
            self.assertIn(what, reasons)
        self.assertEqual(rec["verdict"], "fail")

    def test_fetch_and_xhr_to_internal_addresses_are_refused(self):
        rec = self.res["xhr"]
        urls = " ".join(x["url"] for x in rec["refusedRequests"])
        for what in ("169.254.169.254", "127.0.0.1", "localhost"):
            self.assertIn(what, urls)
        self.assertEqual(rec["verdict"], "fail")

    def test_websockets_to_internal_hosts_are_refused(self):
        rec = self.res["ws"]
        urls = " ".join(x["url"] for x in rec["refusedRequests"])
        for what in ("127.0.0.1", "rebind.example.test", "localhost"):
            self.assertIn(what, urls)
        self.assertEqual(rec["verdict"], "fail")

    def test_dns_rebinding_cannot_change_where_a_connection_goes(self):
        o = self.out["flip"]
        # the name was asked about once per request; the first answer (public) was connected to, the later one (127.0.0.1) was refused
        self.assertGreaterEqual(o["lookups"].count("flip.example.test"), 2)
        self.assertTrue(all(a in PUBLIC_ADDRESSES for a, _ in o["dials"]), o["dials"])
        self.assertIn("resolves to an internal address", self.reasons("flip"))

    def test_navigation_redirect_to_loopback_is_refused(self):
        for name in ("navigation", "chain", "rebind-nav", "metadata"):
            rec = self.res[name]
            self.assertTrue(rec["refusedRequests"], (name, rec))
            self.assertEqual(rec["verdict"], "fail", name)
            self.assertIn("refused", rec["navError"] or "", name)
            self.assertNotEqual(self.claim(rec)["verdict"], proof.VERIFIED, name)

    def test_ordinary_redirects_still_work_and_the_page_keeps_its_final_url(self):
        rec = self.res["old"]
        self.assertEqual((rec["status"], rec["navError"], rec["refusedRequests"]), (200, None, []))
        self.assertTrue(rec["finalUrl"].endswith("/new"), rec["finalUrl"])  # reported as the URL it landed on, not the first one
        self.assertIn("redirected", " ".join(rec["warnings"]))

    def test_a_redirect_to_another_public_site_is_allowed_by_the_proxy_but_fails_the_device_and_the_header_stays_home(self):
        # 0.1.16: the proxy no longer needs a flag to reach another PUBLIC site (nothing is refused), but a navigation that lands on
        # another site is still a failed device: the numbers would describe that other page.
        for name in ("to-other-refused", "to-other"):
            rec = self.res[name]
            self.assertEqual((rec["navError"], rec["refusedRequests"]), (None, []), name)
            self.assertTrue(rec["finalUrl"].startswith("http://other-site.example.test"), rec["finalUrl"])
            self.assertEqual(rec["verdict"], "fail", name)
            self.assertTrue(any("redirected to another site" in p for p in rec["problems"]), rec["problems"])
            self.assertNotEqual(self.claim(rec)["verdict"], proof.VERIFIED, name)
        sent = [h for p, h in self.pub.seen if p == "/to-other-h"]
        self.assertTrue(sent and all(h.get("x-bypass") == "tok123" for h in sent), sent)
        landed = [h for p, h in self.other.seen if p == "/landing"]
        self.assertTrue(landed, "the other site was not reached")
        self.assertFalse([h for h in landed if "x-bypass" in h], landed)  # the header you gave goes to the named site only
        self.assertEqual({x["kind"] for x in self.res["names"]["refusedRequests"]}, {"internal"})

    def test_public_third_party_files_load_on_any_host_without_a_flag_and_are_listed_as_information(self):
        rec = self.res["third-party"]
        self.assertEqual((rec["status"], rec["navError"], rec["refusedRequests"]), (200, None, []))
        self.assertEqual(rec["thirdPartyHosts"], ["other-site.example.test"])  # www. counts as the same host; our own site is not listed
        self.assertIn(rec["verdict"], ("pass", "warn"), rec["problems"])
        self.assertEqual(rec["problems"], [])  # not a failure
        for path in ("/font.css", "/analytics.js", "/pixel.gif"):
            self.assertIn(path, [p for p, _ in self.other.seen], path)  # really loaded
        self.assertFalse([h for p, h in self.other.seen if p in ("/font.css", "/analytics.js") and "x-bypass" in h])  # the header stays on the named site
        claim = self.claim(rec)
        self.assertEqual(claim["verdict"], proof.VERIFIED, claim)
        # ...and the report lists the host as information
        ev = proof.evidence_from_results({"url": rec["requestedUrl"], "generatedAt": "2026-12-28T00:00:00Z", "devices": [rec]}, "D")
        proof.assign_ids(ev)
        c = proof.judge_claim(f"[devices] {rec['requestedUrl']} fits on a desktop", ev)
        md = proof.render_markdown({"overall": proof.overall_verdict([c], ev), "generated": "2026-12-28 00:00", "git": None, "claims": [c], "evidence": ev,
                                    "saw": [], "errors": [], "not_verified": [], "invalid": []}, ".")
        info = [ln for ln in md.splitlines() if ln.startswith("- info")]
        self.assertEqual(len(info), 1, md)
        self.assertIn("other-site.example.test", info[0])
        self.assertIn("not a failure", info[0])

    def test_a_third_party_host_is_still_never_a_way_to_an_internal_address(self):
        rec = self.res["third-party-and-internal"]
        self.assertEqual(rec["verdict"], "fail")
        self.assertEqual({x["kind"] for x in rec["refusedRequests"]}, {"internal"})
        self.assertIn("other-site.example.test", rec["thirdPartyHosts"])
        self.assertNotIn("127.0.0.1", rec["thirdPartyHosts"])  # a refused request is a failure, not information

    def test_header_reaches_the_named_public_origin(self):
        rec = self.res["plain-with-header"]
        self.assertEqual((rec["status"], rec["navError"], rec["refusedRequests"]), (200, None, []))
        self.assertTrue([1 for p, h in self.pub.seen if p == "/plain" and h.get("x-bypass") == "tok123"])

    def test_a_normal_public_page_check_still_passes(self):
        rec = self.res["plain-with-header"]
        self.assertIn(rec["verdict"], ("pass", "warn"), rec.get("problems"))
        self.assertNotIn("title", rec)  # 0.1.18: the page title is page text and is not recorded

    def test_a_redirect_loop_is_an_error_not_a_hang(self):
        rec = self.res["loop"]
        self.assertIn("redirects", (rec["navError"] or "").lower())
        self.assertEqual(rec["verdict"], "fail")

    def test_control_a_page_named_on_a_local_address_is_not_proxied_and_the_counter_works(self):
        rec = self.res["control-local-exempt"]
        self.assertEqual(rec["refusedRequests"], [])
        self.assertTrue([p for p, _ in self.control.seen if p == "/control-hit"], "the control hit was not counted: the counter cannot be trusted")
        self.assertGreaterEqual(self.control.connections, 1)


SCRIPTS = os.path.join(HERE, "..", "skills", "prove-it", "scripts", "lib")
EGRESS = os.path.abspath(os.path.join(SCRIPTS, "egressproxy.cjs"))
CHECK = os.path.abspath(os.path.join(SCRIPTS, "check.cjs"))


def js(body):
    code = "(async()=>{%s})().catch(e=>{console.error(e);process.exit(1)})" % body
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


@unittest.skipUnless(NODE, "node is not installed")
class ProxyUnit(unittest.TestCase):
    """The proxy itself, with a fake DNS and a fake last step of the connection: no browser, no network."""

    PRE = """const g=require(%s);const http=require('http');const net=require('net');
      const answers={'good.example':['93.184.216.34'],'www.good.example':['93.184.216.34'],'cdn.example':['93.184.216.40'],'evil.example':['10.0.0.9'],
        'mixed.example':['93.184.216.34','127.0.0.1'],'v6.example':['fd00::1'],'meta.example':['169.254.169.254'],'cgnat.example':['100.64.1.1'],'mapped.example':['::ffff:127.0.0.1']};
      const mk=async(ext)=>{const hits=[];const up=http.createServer((q,r)=>{hits.push(q.url);r.end('upstream-ok')});await new Promise(r=>up.listen(0,'127.0.0.1',r));
        const dials=[],looks=[];
        const lookup=async(h)=>{looks.push(h);if(h==='flip.example')return [{address:looks.filter(x=>x==='flip.example').length===1?'93.184.216.34':'127.0.0.1',family:4}];
          if(answers[h])return answers[h].map(a=>({address:a,family:a.includes(':')?6:4}));throw new Error('nx')};
        const p=await g.startEgressProxy({target:'http://good.example/',externalLinks:!!ext,lookup,dial:(a,port)=>{dials.push([a,port]);return {host:'127.0.0.1',port:up.address().port}}});
        return {p,up,hits,dials,looks,done:async()=>{await p.close();up.close()}}};
      const get=(p,url,extra)=>new Promise((res)=>{const u=new URL(url);const q=http.request({host:'127.0.0.1',port:p.port,path:url,headers:{host:u.host,...(extra||{})}},(r)=>{let b='';r.on('data',d=>b+=d);r.on('end',()=>res({status:r.statusCode,body:b}))});q.on('error',e=>res({error:e.code}));q.end()});
      const raw=(p,text)=>new Promise((res)=>{const s=net.connect(p.port,'127.0.0.1',()=>s.write(text));let b='';s.on('data',d=>{b+=d;if(b.includes('\\r\\n\\r\\n')){res({head:b.split('\\r\\n')[0],s,b})}});s.on('error',e=>res({error:e.code}));setTimeout(()=>res({head:'timeout',s}),3000)});
      """ % json.dumps(EGRESS)

    def test_every_internal_kind_of_address_is_refused_and_never_dialed(self):
        got = js(self.PRE + """const {p,hits,dials,done}=await mk(true);const out={};
          for(const u of ['http://127.0.0.1/','http://localhost/','http://[::1]/','http://[::ffff:127.0.0.1]/','http://[::ffff:7f00:1]/','http://169.254.169.254/latest/',
            'http://100.64.0.1/','http://0.0.0.0/','http://224.0.0.1/','http://10.1.2.3/','http://192.168.1.1/','http://metadata.google.internal/','http://printer.local/',
            'http://evil.example/','http://mixed.example/','http://v6.example/','http://meta.example/','http://cgnat.example/','http://mapped.example/'])out[u]=(await get(p,u)).status;
          out.refusals=p.refusals.length;out.dials=dials.length;out.hits=hits.length;await done();console.log(JSON.stringify(out))""")
        for k, v in got.items():
            if k.startswith("http"):
                self.assertEqual(v, 403, k)
        self.assertEqual((got["refusals"], got["dials"], got["hits"]), (19, 0, 0))

    def test_a_public_name_is_resolved_once_and_that_address_is_dialed(self):
        got = js(self.PRE + """const {p,hits,dials,looks,done}=await mk(true);
          const r=await get(p,'http://good.example/x');const f=await get(p,'http://flip.example/a');const f2=await get(p,'http://flip.example/b');
          await done();console.log(JSON.stringify({r,f,f2,dials,looks,hits}))""")
        self.assertEqual((got["r"]["status"], got["r"]["body"]), (200, "upstream-ok"))
        self.assertEqual(got["looks"].count("good.example"), 1)  # one lookup for one request, and no second one at connect time
        self.assertEqual(got["f"]["status"], 200)   # flip answered a public address the first time: that exact address was dialed
        self.assertEqual(got["f2"]["status"], 403)  # ...and 127.0.0.1 the second time: refused
        self.assertEqual(got["looks"].count("flip.example"), 2)
        self.assertEqual([a for a, _ in got["dials"]], ["93.184.216.34", "93.184.216.34"])  # good.example, flip (first answer); never 127.0.0.1

    def test_connect_tunnels_are_judged_the_same_way(self):
        got = js(self.PRE + """const {p,hits,dials,done}=await mk(true);const out={};
          for(const hp of ['127.0.0.1:443','[::1]:443','localhost:80','169.254.169.254:80','evil.example:443','[::ffff:127.0.0.1]:80'])out[hp]=(await raw(p,'CONNECT '+hp+' HTTP/1.1\\r\\nHost: '+hp+'\\r\\n\\r\\n')).head;
          out.dialsAfterRefusals=dials.length;
          const ok=await raw(p,'CONNECT good.example:443 HTTP/1.1\\r\\nHost: good.example:443\\r\\n\\r\\n');out.ok=ok.head;
          const body=await new Promise((res)=>{ok.s.write('GET /tunnel HTTP/1.1\\r\\nHost: x\\r\\nConnection: close\\r\\n\\r\\n');let b='';ok.s.on('data',d=>{b+=d});ok.s.on('end',()=>res(b))});
          out.tunnel=body.includes('upstream-ok');out.hits=hits;out.dials=dials;await done();console.log(JSON.stringify(out))""")
        for hp in ("127.0.0.1:443", "[::1]:443", "localhost:80", "169.254.169.254:80", "evil.example:443", "[::ffff:127.0.0.1]:80"):
            self.assertIn("403", got[hp], hp)
        self.assertEqual(got["dialsAfterRefusals"], 0)
        self.assertIn("200", got["ok"])
        self.assertTrue(got["tunnel"])
        self.assertEqual(got["hits"], ["/tunnel"])

    def test_websocket_upgrade_requests_are_judged_too(self):
        got = js(self.PRE + """const {p,hits,dials,done}=await mk(true);
          const up=(h)=>'GET http://'+h+'/ws HTTP/1.1\\r\\nHost: '+h+'\\r\\nConnection: Upgrade\\r\\nUpgrade: websocket\\r\\nSec-WebSocket-Version: 13\\r\\nSec-WebSocket-Key: x3JJHMbDL1EzLkh9GBhXDw==\\r\\n\\r\\n';
          const a=await raw(p,up('127.0.0.1:9'));const b=await raw(p,up('good.example'));
          const d=dials.length;await done();console.log(JSON.stringify({a:a.head,b:b.head,hits,dials:d}))""")
        self.assertIn("403", got["a"])
        self.assertEqual(got["dials"], 1)  # only the public one was connected to

    def test_another_public_site_is_allowed_after_the_same_address_judging(self):
        got = js(self.PRE + """const out={};
          for(const ext of [false,true]){const m=await mk(ext);const k=ext?'ext':'noext';
            out[k+'Same']=(await get(m.p,'http://good.example/')).status;out[k+'Www']=(await get(m.p,'http://www.good.example/')).status;
            out[k+'Cdn']=(await get(m.p,'http://cdn.example/lib.js')).status;                      // another public site: allowed
            out[k+'Bad']=(await get(m.p,'http://evil.example/x')).status;                            // another site that points inside: refused
            out[k+'Loop']=(await get(m.p,'http://127.0.0.1/')).status;
            out[k+'Dials']=m.dials.length;out[k+'Refused']=m.p.refusals.map(r=>r.kind);await m.done();}
          console.log(JSON.stringify(out))""")
        for k in ("noext", "ext"):
            self.assertEqual((got[k + "Same"], got[k + "Www"], got[k + "Cdn"], got[k + "Bad"], got[k + "Loop"]), (200, 200, 200, 403, 403), k)
            self.assertEqual(got[k + "Dials"], 3, k)  # only the three public requests were dialed
            self.assertEqual(got[k + "Refused"], ["internal", "internal"], k)

    def test_which_pages_are_public(self):
        got = js(self.PRE + """const out={};const lookup=async(h)=>{if(answers[h])return answers[h].map(a=>({address:a}));throw new Error('nx')};
          for(const u of ['https://good.example/','http://nx.example/','http://8.8.8.8/','http://127.0.0.1:3000/','http://localhost:3000/','http://[::1]/','http://192.168.1.5/',
            'http://evil.example/','http://mixed.example/','http://printer.local/','ftp://good.example/','not a url','http://169.254.169.254/'])out[u]=await g.isPublicTarget(u,lookup);
          console.log(JSON.stringify(out))""")
        self.assertEqual([k for k, v in got.items() if v], ["https://good.example/", "http://nx.example/", "http://8.8.8.8/"])

    def test_fail_closed_when_the_proxy_cannot_start_or_is_missing(self):
        got = js("""const g=require(%s);const c=require(%s);const out={};
          try{await g.startEgressProxy({target:'not a url'});out.start='started'}catch(e){out.start='failed'}
          const lookup=async()=>[{address:'93.184.216.34'}];
          try{await c.checkDevice({devices:{}},{newContext:async()=>{throw new Error('opened a browser context')}},'desktop','http://good.example/',{_lookup:lookup,headers:{},expect:[],out:'.'});out.nocheck='ran'}
          catch(e){out.nocheck=String(e.message)}
          console.log(JSON.stringify(out))""" % (json.dumps(EGRESS), json.dumps(CHECK)))
        self.assertEqual(got["start"], "failed")
        self.assertIn("fail closed", got["nocheck"])

    def test_a_listen_error_is_reported_not_swallowed(self):
        got = js("""const g=require(%s);const net=require('net');
          const orig=net.Server.prototype.listen;net.Server.prototype.listen=function(){this.emit('error',new Error('EADDRINUSE'));return this};
          let r;try{await g.startEgressProxy({target:'http://good.example/'});r='started'}catch(e){r=String(e.message)}
          console.log(JSON.stringify({r}))""" % json.dumps(EGRESS))
        self.assertIn("could not start the egress proxy", got["r"])


@unittest.skipUnless(NODE, "node is not installed")
class NoLeftoverRoutePath(unittest.TestCase):
    def test_the_old_per_request_filter_is_gone(self):
        self.assertFalse(os.path.exists(os.path.join(SCRIPTS, "browserguard.cjs")))
        with open(CHECK) as f:
            src = f.read()
        self.assertNotIn("browserguard", src)
        self.assertIn("egressproxy", src)


if __name__ == "__main__":
    unittest.main()
