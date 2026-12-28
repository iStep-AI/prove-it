"""0.1.14: the BROWSER check of a public page must not be usable to reach internal services, through a subresource redirect, a
navigation redirect, a redirect chain or a DNS name that points inside. Asserted on the internal server's own hit counter.
Runs only when node, Playwright and Chromium are available. A page is made to look public by mapping *.example.test to 127.0.0.1
inside Chromium and node (tests/browser_guard_harness.cjs); the guard is asked about it with public addresses."""
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "skills", "prove-it", "scripts"))
import proof  # noqa: E402
from test_device_check_integration import playwright_ready, NODE  # noqa: E402

HARNESS = os.path.join(HERE, "browser_guard_harness.cjs")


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


def serve(routes):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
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
        cls.other = serve({"/landing": html("landed")})
        ip, cp = cls.internal.server_address[1], cls.control.server_address[1]
        cls.pub = None

        def routes(path):
            return {
                "/": html(f'<img src="/img-redirect"><script src="/js-redirect"></script><iframe src="/frame-redirect"></iframe>'
                          f'<img src="http://rebind.example.test:{ip}/pix"><img src="/ok.png">'),
                "/img-redirect": redirect(f"http://127.0.0.1:{ip}/sub-img"),
                "/js-redirect": redirect(f"http://localhost:{ip}/sub-js"),
                "/frame-redirect": redirect(f"http://127.0.0.1:{ip}/sub-frame"),
                "/go": redirect(f"http://127.0.0.1:{ip}/nav"),
                "/chain": redirect("/c1"), "/c1": redirect("/c2"), "/c2": redirect(f"http://[::1]:{ip}/nav-chain"),
                "/rebind-nav": redirect(f"http://rebind.example.test:{ip}/nav-rebind"),
                "/meta": redirect("http://169.254.169.254/latest/meta-data/"),
                "/old": redirect("/new", 301), "/new": html("the new page"),
                "/to-other": redirect(f"http://other-site.example.test:{cls.other.server_address[1]}/landing"),
                "/loop": redirect("/loop"),
                "/plain": html("plain public page"),
                "/ctl": html('<img src="/ctl-img">'), "/ctl-img": redirect(f"http://127.0.0.1:{cp}/control-hit"),
            }.get(path)

        cls.pub = serve(routes)
        pp = cls.pub.server_address[1]
        op = cls.other.server_address[1]
        site = f"http://public-site.example.test:{pp}"
        scenarios = [
            {"name": "subresources", "url": site + "/"},
            {"name": "navigation", "url": site + "/go"},
            {"name": "chain", "url": site + "/chain"},
            {"name": "rebind-nav", "url": site + "/rebind-nav"},
            {"name": "metadata", "url": site + "/meta"},
            {"name": "old", "url": site + "/old"},
            {"name": "to-other", "url": site + "/to-other", "headers": {"X-Bypass": "tok123"}},
            {"name": "plain-with-header", "url": site + "/plain", "headers": {"X-Bypass": "tok123"}},
            {"name": "loop", "url": site + "/loop"},
            # a page the user named on a local address is exempt (they asked to test it): the control proves the counter can see a hit
            {"name": "control-local-exempt", "url": f"http://127.0.0.1:{pp}/ctl", "exempt": True},
        ]
        env = {**os.environ}
        r = subprocess.run([NODE, HARNESS, json.dumps({"scenarios": scenarios})], capture_output=True, text=True, timeout=240, env=env)
        line = next((l for l in r.stdout.splitlines() if l.startswith("RESULT ")), None)
        if line is None:
            raise AssertionError(f"harness failed: {r.stderr[-2000:]}")
        cls.res = {x["name"]: x["rec"] for x in json.loads(line[7:])}
        cls.op = op

    @classmethod
    def tearDownClass(cls):
        for s in (cls.internal, cls.control, cls.other, cls.pub):
            s.shutdown()

    def claim(self, rec):
        data = {"url": rec["requestedUrl"], "generatedAt": "2026-12-28T00:00:00Z", "devices": [rec]}
        ev = proof.evidence_from_results(data, "D")
        proof.assign_ids(ev)
        return proof.judge_claim(f"[devices] {rec['requestedUrl']} fits on a desktop", ev)

    def test_the_internal_server_got_zero_hits(self):
        self.assertEqual(self.internal.seen, [], "an internal service was contacted through the browser")

    def test_subresource_redirects_are_refused_and_the_claim_does_not_verify(self):
        rec = self.res["subresources"]
        self.assertTrue(rec["refusedRequests"], rec)
        reasons = " ".join(x["reason"] for x in rec["refusedRequests"])
        self.assertIn("loopback", reasons)
        self.assertIn("resolves to an internal address", reasons)  # the img whose NAME points inside, found by DNS
        self.assertEqual(rec["verdict"], "fail")
        self.assertTrue(any("refused" in p for p in rec["problems"]), rec["problems"])
        self.assertNotEqual(self.claim(rec)["verdict"], proof.VERIFIED)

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

    def test_redirect_to_another_public_site_works_and_the_header_stays_home(self):
        rec = self.res["to-other"]
        self.assertEqual((rec["navError"], rec["refusedRequests"]), (None, []))
        self.assertTrue(rec["finalUrl"].startswith("http://other-site.example.test"), rec["finalUrl"])
        sent = [h for p, h in self.pub.seen if p == "/to-other"]
        self.assertTrue(sent and all(h.get("x-bypass") == "tok123" for h in sent), sent)
        landed = [h for p, h in self.other.seen if p == "/landing"]
        self.assertTrue(landed, "the other site was not reached")
        self.assertFalse([h for h in landed if "x-bypass" in h], landed)

    def test_header_reaches_the_named_public_origin(self):
        rec = self.res["plain-with-header"]
        self.assertEqual((rec["status"], rec["navError"], rec["refusedRequests"]), (200, None, []))
        self.assertTrue([1 for p, h in self.pub.seen if p == "/plain" and h.get("x-bypass") == "tok123"])

    def test_a_redirect_loop_is_an_error_not_a_hang(self):
        rec = self.res["loop"]
        self.assertIn("redirects", rec["navError"] or "")
        self.assertEqual(rec["verdict"], "fail")

    def test_control_a_page_named_on_a_local_address_is_exempt_and_the_counter_works(self):
        rec = self.res["control-local-exempt"]
        self.assertEqual(rec["refusedRequests"], [])
        self.assertTrue([p for p, _ in self.control.seen if p == "/control-hit"], "the control hit was not counted: the counter cannot be trusted")


GUARD = os.path.abspath(os.path.join(HERE, "..", "skills", "prove-it", "scripts", "lib", "browserguard.cjs"))


def js(body):
    code = "(async()=>{const g=require(%s);%s})().catch(e=>{console.error(e);process.exit(1)})" % (json.dumps(GUARD), body)
    r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


@unittest.skipUnless(NODE, "node is not installed")
class HopLogic(unittest.TestCase):
    """The hop-by-hop rules, with a fake fetch and a fake DNS: no browser, no network."""

    PRE = """const R=(s,l)=>({status:()=>s,headers:()=>l?{location:l}:{}});
      const mk=(map,calls)=>async(o)=>{calls.push([o.method,o.url,o.headers]);const r=map[o.url];return r?R(r[0],r[1]):R(200)};
      const dnsmap={'good.example':['93.184.216.34'],'evil.example':['10.0.0.9'],'mixed.example':['93.184.216.34','127.0.0.1'],'v6.example':['fd00::1']};
      const resolve=async(h)=>{if(dnsmap[h])return dnsmap[h];throw new Error('nx')};"""

    def test_every_resolved_address_is_judged(self):
        got = js(self.PRE + """const out={};for(const h of Object.keys(dnsmap))out[h]=await g.refuseReason('http://'+h+'/x',resolve);
          out.nx=await g.refuseReason('http://nx.example/',resolve);out.lit=await g.refuseReason('http://8.8.8.8/',resolve);
          out.file=await g.refuseReason('file:///etc/passwd',resolve);out.loop=await g.refuseReason('http://127.0.0.1:1/',resolve);
          out.meta=await g.refuseReason('http://169.254.169.254/',resolve);out.local=await g.refuseReason('http://printer.local/',resolve);
          console.log(JSON.stringify(out))""")
        self.assertIsNone(got["good.example"])
        for k in ("evil.example", "mixed.example", "v6.example", "file", "loop", "meta", "local"):
            self.assertTrue(got[k], k)
        self.assertIn("resolves to an internal address", got["mixed.example"])
        self.assertIsNone(got["nx"])  # cannot resolve: the request fails by itself
        self.assertIsNone(got["lit"])

    def test_hops_are_judged_one_by_one_and_stop_at_a_refused_one(self):
        got = js(self.PRE + """const calls=[];
          const map={'http://good.example/a':[302,'http://good.example/b'],'http://good.example/b':[301,'http://evil.example/c'],'http://evil.example/c':[200]};
          const r=await g.followHops({url:'http://good.example/a',method:'GET',postData:null},{fetchOne:mk(map,calls),resolve,requestHeaders:{},origin:'http://good.example',headers:{}});
          console.log(JSON.stringify({refused:r.refused,urls:calls.map(c=>c[1])}))""")
        self.assertEqual(got["urls"], ["http://good.example/a", "http://good.example/b"])  # the internal hop was never fetched
        self.assertEqual(got["refused"]["url"], "http://evil.example/c")

    def test_at_most_five_hops(self):
        got = js(self.PRE + """const calls=[];const map={};for(let i=0;i<9;i++)map['http://good.example/'+i]=[302,'http://good.example/'+(i+1)];
          const r=await g.followHops({url:'http://good.example/0',method:'GET',postData:null},{fetchOne:mk(map,calls),resolve,requestHeaders:{},origin:'http://good.example',headers:{}});
          console.log(JSON.stringify({err:String(r.error&&r.error.message),n:calls.length}))""")
        self.assertIn("too many redirects", got["err"])
        self.assertEqual(got["n"], 6)  # the first request and five hops

    def test_header_goes_to_the_named_origin_only_and_303_turns_a_post_into_a_get(self):
        got = js(self.PRE + """const calls=[];
          const map={'http://good.example/p':[303,'http://other.example/q']};
          dnsmap['other.example']=['93.184.216.35'];
          const r=await g.followHops({url:'http://good.example/p',method:'POST',postData:Buffer.from('a=1')},{fetchOne:mk(map,calls),resolve,
            requestHeaders:{'x-bypass':'old','content-type':'text/plain','content-length':'3','host':'good.example','accept':'*/*'},origin:'http://good.example',headers:{'X-Bypass':'tok'}});
          console.log(JSON.stringify(calls.map(c=>[c[0],c[1],c[2]])))""")
        (m1, u1, h1), (m2, u2, h2) = got
        self.assertEqual((m1, h1.get("X-Bypass")), ("POST", "tok"))
        self.assertNotIn("host", h1)
        self.assertEqual((m2, u2), ("GET", "http://other.example/q"))
        self.assertFalse([k for k in h2 if k.lower() in ("x-bypass", "content-type", "content-length")], h2)
        self.assertEqual(h2.get("accept"), "*/*")


if __name__ == "__main__":
    unittest.main()
