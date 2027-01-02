"""0.1.13/0.1.16: the link checker must not be usable to reach internal services (SSRF), and must never read response bodies.
Needs node only (no browser), except the last class, which runs the whole CLI and skips without Playwright."""
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "skills", "prove-it", "scripts")
NETGUARD = os.path.abspath(os.path.join(SCRIPTS, "lib", "netguard.cjs"))
DEVICE_CHECK = os.path.join(SCRIPTS, "device_check.cjs")
PROOF = os.path.join(SCRIPTS, "proof.py")
NODE = shutil.which("node")


def js(code, timeout=60):
    """Run `code` with `g` = the netguard module; the code must console.log one JSON value."""
    full = f"const g=require({json.dumps(NETGUARD)});(async()=>{{{code}}})().catch(e=>{{console.error(e);process.exit(1)}})"
    r = subprocess.run([NODE, "-e", full], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


class Recorder(http.server.BaseHTTPRequestHandler):
    """Records every request path in self.server.seen; behaviour per path comes from self.server.routes."""

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.server.seen.append(self.path)
        route = self.server.routes.get(self.path.split("?")[0], (200, {}))
        status, headers = route[:2]
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v(self) if callable(v) else v)
        if len(route) > 2:  # a body streamed slowly: must never be waited for
            self.send_header("Content-Length", "1000000")
            self.end_headers()
            try:
                for _ in range(100):
                    self.wfile.write(b"x" * 10000)
                    self.wfile.flush()
                    time.sleep(0.2)
            except OSError:
                self.server.dropped = True
            return
        self.send_header("Content-Length", "0")
        self.end_headers()


class Counting(http.server.ThreadingHTTPServer):
    """Counts every TCP connection made to it, not only well-formed requests."""
    connections = 0

    def get_request(self):
        r = super().get_request()
        self.connections += 1
        return r


def serve(routes):
    srv = Counting(("127.0.0.1", 0), Recorder)
    srv.seen, srv.routes, srv.dropped = [], routes, False
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@unittest.skipUnless(NODE, "node is not installed")
class AddressRules(unittest.TestCase):
    def test_blocked_and_allowed_addresses(self):
        blocked = ["127.0.0.1", "127.8.9.10", "10.1.2.3", "172.16.0.1", "172.31.255.255", "192.168.1.1", "169.254.169.254", "169.254.1.1",
                   "0.0.0.0", "100.64.0.1", "224.0.0.1", "255.255.255.255", "::1", "::", "fc00::1", "fd12:3456::1", "fe80::1", "ff02::1",
                   "::ffff:127.0.0.1", "::ffff:7f00:1", "::ffff:a9fe:a9fe", "::ffff:10.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::1", "[::1]"]
        allowed = ["8.8.8.8", "1.1.1.1", "172.15.0.1", "172.32.0.1", "93.184.216.34", "2606:4700:4700::1111", "::ffff:8.8.8.8"]
        got = js(f"console.log(JSON.stringify({{b:{json.dumps(blocked)}.map(a=>[a,!!g.blockedAddress(a)]),a:{json.dumps(allowed)}.map(a=>[a,!!g.blockedAddress(a)])}}))")
        self.assertEqual([a for a, b in got["b"] if not b], [], "should be refused")
        self.assertEqual([a for a, b in got["a"] if b], [], "should be allowed")

    def test_host_names(self):
        names = ["localhost", "LOCALHOST", "app.localhost", "printer.local", "db.internal", "x.corp", "nas.lan", "box.home.arpa", "host.localdomain",
                 "127.0.0.1", "2130706433", "0x7f.1", "017700000001", "[::1]", "[::ffff:127.0.0.1]", "metadata.google.internal", "169.254.169.254", "localhost."]
        urls = [f"http://{n}/" for n in names]
        got = js(f"console.log(JSON.stringify({json.dumps(urls)}.map(u=>[u,!!g.blockedHostName(new URL(u).hostname)])))")
        self.assertEqual([u for u, b in got if not b], [])
        ok = js("console.log(JSON.stringify(['example.com','www.istep.dev','a.b.example.org','localhost.example.com'].map(h=>[h,!!g.blockedHostName(h)])))")
        self.assertEqual([h for h, b in ok if b], [])

    def test_every_resolved_address_is_judged_before_connecting(self):
        # 0.1.16: the link checker uses the egress proxy's own judge (egressjudge.decide): one lookup, every address judged
        got = js("""
          const j=require(%s);
          const answers={public:[{address:'93.184.216.34',family:4}],rebind:[{address:'127.0.0.1',family:4}],mixed:[{address:'93.184.216.34',family:4},{address:'10.0.0.5',family:4}],meta:[{address:'169.254.169.254',family:4}],v6:[{address:'fd00::1',family:6}]};
          let asked=0;const lookup=async(h)=>{asked++;const a=answers[h.split('.')[0]];if(!a)throw new Error('nx');return a};
          const out={};for(const k of Object.keys(answers)) out[k]=await j.decide(k+'.example.com',{lookup});
          out.asked=asked;out.gone=await j.decide('gone.example.com',{lookup});
          console.log(JSON.stringify(out));""" % json.dumps(os.path.join(SCRIPTS, "lib", "egressjudge.cjs")))
        self.assertEqual(got["public"]["addrs"][0]["address"], "93.184.216.34")
        for k in ("rebind", "mixed", "meta", "v6"):
            self.assertIn("internal address", got[k]["refused"], (k, got[k]))
        self.assertEqual(got["asked"], 5)  # exactly one lookup per name
        self.assertTrue(got["gone"]["unresolved"])


@unittest.skipUnless(NODE, "node is not installed")
class RedirectsAndBodies(unittest.TestCase):
    def check(self, url, origin, external=False, probe=None):
        return js(f"""
          const probe={probe or 'undefined'};
          const r=await g.checkLink({json.dumps(url)},{json.dumps(origin)},{{externalLinks:{str(external).lower()}}},()=>null,probe);
          console.log(JSON.stringify(r));""")

    def test_redirect_to_loopback_is_never_followed(self):
        secret = serve({"/secret": (200, {})})
        site = serve({})
        site.routes["/go"] = (302, {"Location": f"http://127.0.0.1:{secret.server_address[1]}/secret"})
        site.routes["/go-name"] = (302, {"Location": f"http://localhost:{secret.server_address[1]}/secret"})
        site.routes["/go-meta"] = (302, {"Location": "http://169.254.169.254/latest/meta-data/"})
        site.routes["/go-private"] = (301, {"Location": "http://10.0.0.7:8080/admin"})
        site.routes["/go-v6"] = (302, {"Location": f"http://[::1]:{secret.server_address[1]}/secret"})
        site.routes["/go-dot-internal"] = (302, {"Location": "http://vault.internal/secrets"})
        origin = f"http://127.0.0.1:{site.server_address[1]}"
        try:
            for external in (False, True):
                for path in ("/go", "/go-name", "/go-meta", "/go-private", "/go-v6", "/go-dot-internal"):
                    r = self.check(origin + path, origin, external)
                    self.assertIsNotNone(r["refused"], (external, path, r))
                    self.assertIsNone(r["error"], (external, path, r))
            self.assertEqual(secret.seen, [], "the internal service was contacted")
            r = self.check(origin + "/go", origin, True)
            self.assertIn("loopback", r["refused"])
        finally:
            site.shutdown()
            secret.shutdown()

    def test_redirect_to_another_origin_needs_external_links(self):
        other = serve({"/landing": (200, {})})
        site = serve({})
        site.routes["/away"] = (301, {"Location": f"http://127.0.0.1:{other.server_address[1]}/landing"})
        site.routes["/same"] = (301, {"Location": "/page"})
        site.routes["/page"] = (200, {})
        origin = f"http://127.0.0.1:{site.server_address[1]}"
        try:
            r = self.check(origin + "/away", origin, False)
            self.assertIn("another origin", r["refused"])
            self.assertEqual(other.seen, [])
            r = self.check(origin + "/same", origin, False)  # same-origin redirect: followed, and it is fine
            self.assertEqual((r["status"], r["error"], r["refused"]), (200, None, None))
            self.assertIn("/page", site.seen)
        finally:
            site.shutdown()
            other.shutdown()

    def test_external_hops_that_are_public_pass_the_guard(self):
        # No network here: a fake probe stands in for the request, so only the decisions are tested.
        probe = "async(t,o)=>{(global.calls=global.calls||[]).push([t,o.guard]);return t.includes('/start')?{status:302,location:'https://cdn.example.org/final'}:{status:200,location:null}}"
        r = js(f"""
          const probe={probe};
          const a=await g.checkLink('https://other.example.net/start','http://127.0.0.1:1',{{externalLinks:true}},()=>null,probe);
          const b=await g.checkLink('https://other.example.net/start','http://127.0.0.1:1',{{externalLinks:false}},()=>null,probe);
          console.log(JSON.stringify({{a,b,calls:global.calls}}));""")
        self.assertEqual((r["a"]["status"], r["a"]["refused"]), (200, None))
        self.assertTrue(all(guard is True for _, guard in r["calls"]), r["calls"])  # every non-user-named hop is guarded
        self.assertIn("another origin", r["b"]["refused"])

    def test_named_origin_hop_is_not_guarded_and_gets_its_headers(self):
        r = js("""
          const seen=[];
          const probe=async(t,o)=>{seen.push([t,o.guard,o.headers]);return {status:200,location:null}};
          await g.checkLink('http://127.0.0.1:3000/a','http://127.0.0.1:3000',{externalLinks:false},(t)=>({'x-bypass':'1'}),probe);
          console.log(JSON.stringify(seen));""")
        self.assertEqual(r, [["http://127.0.0.1:3000/a", False, {"x-bypass": "1"}]])

    def test_too_many_redirects_and_missing_location_and_odd_schemes(self):
        site = serve({})
        origin = f"http://127.0.0.1:{site.server_address[1]}"
        site.routes["/loop"] = (302, {"Location": "/loop"})
        site.routes["/nowhere"] = (301, {})
        site.routes["/file"] = (302, {"Location": "file:///etc/passwd"})
        site.routes["/ftp"] = (302, {"Location": "ftp://example.com/x"})
        try:
            self.assertIn("too many redirects", self.check(origin + "/loop", origin)["error"])
            self.assertIn("without a Location", self.check(origin + "/nowhere", origin)["error"])
            for p in ("/file", "/ftp"):
                r = self.check(origin + p, origin, True)
                self.assertIsNotNone(r["refused"], r)  # never requested, and not counted as fine
        finally:
            site.shutdown()

    def test_a_dns_name_that_resolves_to_loopback_is_refused_at_connect_time(self):
        secret = serve({"/secret": (200, {})})
        port = secret.server_address[1]
        try:
            r = js(f"""
              const dns=require('dns');
              dns.lookup=(h,o,cb)=>cb(null,o&&o.all?[{{address:'127.0.0.1',family:4}}]:'127.0.0.1',4);
              const r=await g.checkLink('http://rebind.example.com:{port}/secret','http://site.example.org',{{externalLinks:true}});
              console.log(JSON.stringify(r));""")
            self.assertIn("internal address", r["refused"])
            self.assertEqual(secret.seen, [])
        finally:
            secret.shutdown()

    HOOKS = """const dials=[],looks=[];const hooks={_lookup:async(h)=>{looks.push(h);return ANS[h]||(()=>{throw new Error('nx')})()},
        _dial:(a,p)=>{dials.push(a);return {host:'127.0.0.1',port:p}}};"""

    def test_a_named_public_host_that_resolves_inside_is_refused_and_nothing_is_contacted(self):
        # 0.1.16: the origin you named is judged like every other host. The test resolver says site.example.test is 127.0.0.1.
        secret = serve({"/x": (200, {})})
        port = secret.server_address[1]
        try:
            r = js(f"""
              const ANS={{'site.example.test':[{{address:'127.0.0.1',family:4}}],'mixed.example.test':[{{address:'93.184.216.34',family:4}},{{address:'10.0.0.5',family:4}}],
                          'meta.example.test':[{{address:'169.254.169.254',family:4}}],'v6.example.test':[{{address:'::ffff:127.0.0.1',family:6}}]}};
              {self.HOOKS}
              const out={{}};
              for(const h of ['site','mixed','meta','v6']){{
                const o='http://'+h+'.example.test:{port}';
                out[h]=await g.checkLink(o+'/x',o,{{externalLinks:false,...hooks}},()=>null);   // the NAMED origin
              }}
              out.dials=dials.length;out.looks=looks.length;
              console.log(JSON.stringify(out));""")
            for h in ("site", "mixed", "meta", "v6"):
                self.assertIn("internal address", r[h]["refused"] or "", (h, r[h]))
                self.assertIsNone(r[h]["error"], h)
            self.assertEqual((r["dials"], r["looks"]), (0, 4))
            self.assertEqual(secret.connections, 0, "an internal service was connected to")
            self.assertEqual(secret.seen, [])
        finally:
            secret.shutdown()

    def test_a_named_public_host_is_resolved_once_connected_to_that_address_and_gets_its_headers(self):
        # control for the test above (the counter can see a hit) and the no-second-lookup rule
        site = serve({"/ok": (200, {})})
        port = site.server_address[1]
        try:
            r = js(f"""
              const ANS={{'site.example.test':[{{address:'93.184.216.34',family:4}}]}};
              {self.HOOKS}
              const o='http://site.example.test:{port}';
              const r=await g.checkLink(o+'/ok',o,{{externalLinks:false,...hooks}},(t)=>({{'x-bypass':'1'}}));
              console.log(JSON.stringify({{r,dials,looks}}));""")
            self.assertEqual((r["r"]["status"], r["r"]["error"], r["r"]["refused"]), (200, None, None))
            self.assertEqual(r["dials"], ["93.184.216.34"])  # the judged address, and only that one
            self.assertEqual(r["looks"], ["site.example.test"])  # ONE lookup: no second one at connect time
            self.assertEqual(site.connections, 1)
            self.assertEqual(site.seen, ["/ok"])
        finally:
            site.shutdown()

    def test_a_public_name_that_redirects_to_a_public_name_that_points_inside_is_refused(self):
        secret = serve({"/x": (200, {})})
        site = serve({})
        sp, ip = site.server_address[1], secret.server_address[1]
        site.routes["/go"] = (302, {"Location": f"http://evil.example.test:{ip}/x"})
        try:
            r = js(f"""
              const ANS={{'site.example.test':[{{address:'93.184.216.34',family:4}}],'evil.example.test':[{{address:'127.0.0.1',family:4}}]}};
              {self.HOOKS}
              const o='http://site.example.test:{sp}';
              const r=await g.checkLink(o+'/go',o,{{externalLinks:true,...hooks}},()=>null);
              console.log(JSON.stringify({{r,dials}}));""")
            self.assertIn("internal address", r["r"]["refused"])
            self.assertEqual(r["dials"], ["93.184.216.34"])  # only the first hop was connected to
            self.assertEqual(secret.connections, 0)
        finally:
            site.shutdown()
            secret.shutdown()

    def test_an_unresolvable_name_is_an_error_not_a_refusal(self):
        r = js("""
          const ANS={};
          """ + self.HOOKS + """
          const o='http://site.example.test';
          console.log(JSON.stringify(await g.checkLink(o+'/x',o,{externalLinks:false,...hooks},()=>null)));""")
        self.assertIsNone(r["refused"])
        self.assertIn("cannot resolve", r["error"])

    def test_a_page_named_on_a_local_address_still_checks_its_own_links(self):
        # the user asked to test a local page: its own origin is not judged (other hosts still are: see the redirect tests)
        site = serve({"/a": (200, {})})
        origin = f"http://127.0.0.1:{site.server_address[1]}"
        try:
            r = self.check(origin + "/a", origin)
            self.assertEqual((r["status"], r["refused"], r["error"]), (200, None, None))
            r = self.check(origin.replace("127.0.0.1", "localhost") + "/a", origin.replace("127.0.0.1", "localhost"))
            self.assertEqual(r["refused"], None)
        finally:
            site.shutdown()

    def test_response_bodies_are_never_read(self):
        slow = serve({"/big": (200, {}, "slow body")})
        origin = f"http://127.0.0.1:{slow.server_address[1]}"
        try:
            t0 = time.time()
            r = self.check(origin + "/big", origin)
            self.assertEqual(r["status"], 200)
            self.assertLess(time.time() - t0, 5, "waited for the body")  # the body would take 20 s
            time.sleep(1)
            self.assertTrue(slow.dropped, "the connection was not dropped")
        finally:
            slow.shutdown()
        with open(NETGUARD) as f:
            src = f.read()
        for needle in (".on('data'", ".body(", ".text()", ".json()", "res.setEncoding", ".pipe("):
            self.assertNotIn(needle, src)


def playwright_ready():
    if not NODE:
        return False
    code = ("const p=require(process.env.PLAYWRIGHT_PATH||'playwright');"
            "p.chromium.launch().then(b=>b.close().then(()=>process.exit(0))).catch(()=>process.exit(1))")
    try:
        return subprocess.run([NODE, "-e", code], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@unittest.skipUnless(playwright_ready(), "Playwright + Chromium not available")
class WholeToolSsrf(unittest.TestCase):
    """The page links to /bounce, which redirects to another local service: the CLI must not touch it, and proof.py must not call the links proven."""

    def test_bounce_to_internal_service(self):
        secret = serve({"/secret": (200, {})})
        site = serve({})
        site.routes["/"] = (200, {"Content-Type": "text/html"})
        page = ('<!doctype html><title>t</title><meta name="viewport" content="width=device-width"><h1>Hi</h1>'
                '<a href="/bounce">b</a> <a href="/fine">f</a>').encode()

        def do_get(handler):  # serve the page for "/" and plain 200 for /fine
            handler.server.seen.append(handler.path)
            if handler.path == "/bounce":
                handler.send_response(302)
                handler.send_header("Location", "http://127.0.0.1:%d/secret" % secret.server_address[1])
                handler.send_header("Content-Length", "0")
                handler.end_headers()
                return
            body = page if handler.path == "/" else b"ok"
            handler.send_response(200)
            handler.send_header("Content-Type", "text/html")
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)
        site.RequestHandlerClass = type("H", (Recorder,), {"do_GET": do_get})
        url = "http://127.0.0.1:%d/" % site.server_address[1]
        out = tempfile.mkdtemp(prefix="prove-it-ssrf-")
        try:
            r = subprocess.run([NODE, DEVICE_CHECK, url, "--out", out, "--devices", "desktop", "--no-sheet", "--wait", "200", "--links", "--external-links"],
                               capture_output=True, text=True, timeout=120)
            with open(os.path.join(out, "results.json")) as f:
                res = json.load(f)
            self.assertEqual(secret.seen, [], "the internal service was contacted through a redirect")
            self.assertEqual([x["url"] for x in res["links"]["refused"]], ["/bounce"])  # 0.1.18: a same-origin link is shown by path only
            self.assertEqual(res["links"]["broken"], [])
            self.assertIn("NOT checked on purpose", r.stdout)
        finally:
            site.shutdown()
            secret.shutdown()
            shutil.rmtree(out, ignore_errors=True)
        sys.path.insert(0, os.path.dirname(PROOF))
        import proof  # noqa: E402
        ev = proof.evidence_from_results(res, "D")
        links = [e for e in ev if e["kind"] == "links"][0]
        links["id"] = "L1"
        c = proof.judge_claim(f"[links] no broken links on {url}", [dict(links, id="L1")])
        self.assertEqual(c["verdict"], "NOT VERIFIED")
        self.assertIn("deliberately not checked", c["reason"])


@unittest.skipUnless(playwright_ready(), "Playwright + Chromium not available")
class PublicPageCannotProbeInternalAddresses(unittest.TestCase):
    """A page on a public host must not be able to make this machine call loopback / private / metadata addresses; a page the user
    put on localhost is exempt. `public.test` answers a public address (a stand-in for DNS) and its connection is sent to a local test server, so no network is needed. Since 0.1.15 the protection is the egress proxy."""

    def run_check(self, page_url, out):
        eg = os.path.join(SCRIPTS, "lib", "egressproxy.cjs")
        code = f"""
          const pw=require(process.env.PLAYWRIGHT_PATH||'playwright');
          const {{checkDevice}}=require({json.dumps(os.path.join(SCRIPTS, "lib", "check.cjs"))});
          const {{startEgressProxy,isPublicTarget}}=require({json.dumps(eg)});
          (async()=>{{
            // what DNS says: public.test is a public address, and the last step of the connection is sent to this machine's test server
            const lookup=async(h)=>{{if(h==='public.test')return [{{address:'93.184.216.34',family:4}}];const e=new Error('nx');e.code='ENOTFOUND';throw e;}};
            const url={json.dumps(page_url)};
            const egress=await isPublicTarget(url,lookup)?await startEgressProxy({{target:url,lookup,dial:(a,p)=>({{host:'127.0.0.1',port:p}})}}):null;
            const b=await pw.chromium.launch(egress?{{args:egress.launchArgs}}:{{}});
            const r=await checkDevice(pw,b,'desktop',url,{{headers:{{}},expect:[],scroll:false,wait:300,timeout:30000,out:{json.dumps(out)},strict:false,_lookup:lookup,_egress:egress}});
            await b.close();if(egress)await egress.close();
            console.log(JSON.stringify({{third:r.thirdPartyIssues,failed:r.failedRequests,status:r.status,navError:r.navError,refused:r.refusedRequests}}));
          }})().catch(e=>{{console.error(e);process.exit(1)}})"""
        r = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_public_page_is_blocked_and_a_local_page_is_not(self):
        internal = serve({"/pixel": (200, {"Content-Type": "image/gif"})})
        site = serve({})
        iport = internal.server_address[1]
        page = (f'<!doctype html><title>t</title><meta name="viewport" content="width=device-width"><h1>Hi</h1>'
                f'<img src="http://127.0.0.1:{iport}/pixel"><script>fetch("http://127.0.0.1:{iport}/pixel",{{mode:"no-cors"}});'
                f'fetch("http://169.254.169.254/latest/meta-data/",{{mode:"no-cors"}}).catch(()=>{{}})</script>').encode()

        def do_get(h):
            h.server.seen.append(h.path)
            h.send_response(200)
            h.send_header("Content-Type", "text/html")
            h.send_header("Content-Length", str(len(page)))
            h.end_headers()
            h.wfile.write(page)
        site.RequestHandlerClass = type("H", (Recorder,), {"do_GET": do_get})
        out = tempfile.mkdtemp(prefix="prove-it-pub-")
        try:
            res = self.run_check(f"http://public.test:{site.server_address[1]}/", out)
            self.assertEqual(res["status"], 200)
            self.assertEqual(internal.seen, [], "a public page reached an internal address")
            self.assertTrue(res["third"], res)  # reported as failed third-party requests, not silently dropped
            res = self.run_check(f"http://127.0.0.1:{site.server_address[1]}/", out)  # control: a page the user put on localhost
            self.assertIn("/pixel", internal.seen)
        finally:
            site.shutdown()
            internal.shutdown()
            shutil.rmtree(out, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
