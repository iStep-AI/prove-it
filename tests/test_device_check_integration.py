"""Integration test for device_check.cjs. Runs only when node and Playwright (with Chromium) are available.
Point PLAYWRIGHT_PATH at a playwright install if it is not resolvable from here."""
import functools
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "..", "skills", "prove-it", "scripts")
DEVICE_CHECK = os.path.join(SCRIPTS, "device_check.cjs")
PROOF = os.path.join(SCRIPTS, "proof.py")
NODE = shutil.which("node")

PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Fixture</title><style>body{margin:0;padding:16px;font-family:sans-serif}.wide{width:1200px;background:#fc9;padding:12px}
.btn{display:inline-block;min-height:48px;min-width:120px;background:#06c;color:#fff;padding:12px}</style></head>
<body><h1>Fixture page</h1><a class="btn" href="/ok.html">Order now</a>%s</body></html>"""


def playwright_ready():
    if not NODE:
        return False
    code = ("const p=require(process.env.PLAYWRIGHT_PATH||'playwright');"
            "p.chromium.launch().then(b=>b.close().then(()=>process.exit(0))).catch(()=>process.exit(1))")
    try:
        return subprocess.run([NODE, "-e", code], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def git_repo(path):
    """A scratch git repository with one commit. Since 0.1.13 a run in a folder with an unknown git state cannot be VERIFIED."""
    os.makedirs(path, exist_ok=True)
    for args in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "x"]):
        subprocess.run(["git", *args], cwd=path, check=True, env=GIT_ENV, capture_output=True)
    return path


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


@unittest.skipUnless(NODE, "node is not installed")
class CliWithoutBrowser(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([NODE, DEVICE_CHECK, *args], capture_output=True, text=True, timeout=30)

    def test_help_and_version(self):
        r = self.run_cli("--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--expect-text", r.stdout)
        self.assertEqual(self.run_cli("--version").stdout.strip(), "0.1.14")

    def js(self, body, env=None):
        code = "const d=require(%s);%s" % (json.dumps(DEVICE_CHECK), body)
        return subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=30, env={**os.environ, **(env or {})})

    SECRET_NAMES = ["Authorization", "authorization", "Proxy-Authorization", "Cookie", "X-Api-Key", "X-Auth-Token",
                    "X-Client-Secret", "Api-Key", "X-Token", "X-CUSTOM-AUTH"]

    def test_header_flag_rejects_credential_names(self):
        for n in self.SECRET_NAMES:
            with self.subTest(n):
                r = subprocess.run([NODE, DEVICE_CHECK, "http://127.0.0.1:9/", "--header", n + ": s3cret-value"],
                                   capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("--header-env", r.stderr)
                self.assertNotIn("s3cret-value", r.stdout + r.stderr)

    def test_proveit_headers_env_rejects_credential_names(self):
        for n in self.SECRET_NAMES:
            with self.subTest(n):
                r = subprocess.run([NODE, DEVICE_CHECK, "http://127.0.0.1:9/"], capture_output=True, text=True, timeout=30,
                                   env={**os.environ, "PROVEIT_HEADERS": json.dumps({n: "s3cret-value"})})
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("--header-env", r.stderr)
                self.assertIn("PROVEIT_HEADERS", r.stderr)
                self.assertNotIn("s3cret-value", r.stdout + r.stderr)

    def test_plain_header_names_still_parse(self):
        r = self.js("console.log(JSON.stringify(d.envHeaders()))", {"PROVEIT_HEADERS": '{"x-bypass":"a","Accept-Language":"en"}'})
        self.assertEqual(json.loads(r.stdout), {"x-bypass": "a", "Accept-Language": "en"})
        r = self.js("console.log(JSON.stringify(d.parseArgs(['http://a.test','--header','x-bypass: 1']).headers))")
        self.assertEqual(json.loads(r.stdout), {"x-bypass": "1"})

    def test_header_env_accepts_credential_names(self):
        r = self.js("console.log(JSON.stringify(d.parseArgs(['http://a.test','--header-env','Authorization=PROVEIT_PT_TOK']).headers))",
                    {"PROVEIT_PT_TOK": "Bearer s3cret-value"})
        self.assertEqual(json.loads(r.stdout), {"Authorization": "Bearer s3cret-value"})

    def test_usage_errors_exit_2(self):
        self.assertEqual(self.run_cli().returncode, 2)
        self.assertEqual(self.run_cli("ftp://x").returncode, 2)
        self.assertEqual(self.run_cli("http://x", "--devices", "toaster").returncode, 2)


@unittest.skipUnless(NODE, "node is not installed")
class HeaderOriginRule(unittest.TestCase):
    """Offline: the rule that decides where a --header may go."""
    def js(self, body, env=None):
        code = "const d=require(%s);%s" % (json.dumps(DEVICE_CHECK), body)
        return subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=30, env={**os.environ, **(env or {})})

    def test_only_the_target_origin_gets_headers(self):
        r = self.js("const H={'x-t':'v'},O='https://app.test';"
                    "console.log(JSON.stringify(["
                    "d.headersFor('https://app.test/a?b=1',O,H),"
                    "d.headersFor('https://app.test:8443/a',O,H),"
                    "d.headersFor('http://app.test/a',O,H),"
                    "d.headersFor('https://cdn.app.test/a',O,H),"
                    "d.headersFor('https://evil.test/a',O,H),"
                    "d.headersFor('not a url',O,H),"
                    "d.headersFor('https://app.test/a',O,{})]))")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [{"x-t": "v"}, None, None, None, None, None, None])

    def test_env_headers_are_read_and_bad_json_is_rejected(self):
        r = self.js("console.log(JSON.stringify(d.envHeaders()))", {"PROVEIT_HEADERS": '{"a":"b","n":1}'})
        self.assertEqual(json.loads(r.stdout), {"a": "b", "n": "1"})
        r = subprocess.run([NODE, DEVICE_CHECK, "http://127.0.0.1:9/"], capture_output=True, text=True, timeout=30,
                           env={**os.environ, "PROVEIT_HEADERS": "{oops"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("PROVEIT_HEADERS", r.stderr)


class _Recorder(http.server.BaseHTTPRequestHandler):
    seen = None   # set per server: list of (path, headers dict)

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
        if self.path.startswith("/main"):
            body = ('<!doctype html><title>m</title><meta name="viewport" content="width=device-width">'
                    '<h1>main</h1><img src="http://127.0.0.1:%d/pixel.gif"><a href="/ok.html">ok</a>' % self.server.other_port).encode()
            ctype = "text/html"
        else:
            body, ctype = b"ok", "text/plain"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@unittest.skipUnless(playwright_ready(), "Playwright + Chromium not available (npm i -D playwright@1.62.1 && npx playwright@1.62.1 install chromium)")
class HeaderOriginIntegration(unittest.TestCase):
    def test_header_reaches_target_origin_only(self):
        servers = []
        for _ in range(2):
            h = type("H", (_Recorder,), {"seen": []})
            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
            srv.handler = h
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            servers.append(srv)
        main_srv, other_srv = servers
        main_srv.other_port = other_srv.server_address[1]
        other_srv.other_port = main_srv.server_address[1]
        out = tempfile.mkdtemp(prefix="prove-it-hdr-")
        try:
            r = subprocess.run([NODE, DEVICE_CHECK, "http://127.0.0.1:%d/main" % main_srv.server_address[1],
                                "--out", out, "--devices", "desktop", "--no-sheet", "--wait", "200", "--links",
                                "--external-links"],
                               capture_output=True, text=True, timeout=120,
                               env={**os.environ, "PROVEIT_HEADERS": json.dumps({"X-Bypass": "tok123"})})
            self.assertIn(r.returncode, (0, 1), r.stdout + r.stderr)
            mine = main_srv.handler.seen
            theirs = other_srv.handler.seen
            self.assertTrue(mine and all(h.get("x-bypass") == "tok123" for _, h in mine), mine)
            self.assertTrue(any(p == "/pixel.gif" for p, _ in theirs), theirs)
            self.assertFalse([1 for _, h in theirs if "x-bypass" in h], theirs)
        finally:
            for s in servers:
                s.shutdown()
                s.server_close()
            shutil.rmtree(out, ignore_errors=True)


@unittest.skipUnless(playwright_ready(), "Playwright + Chromium not available (npm i -D playwright@1.62.1 && npx playwright@1.62.1 install chromium)")
class HeaderEnvIntegration(unittest.TestCase):
    def test_proof_py_header_env_reaches_page_and_stays_out_of_report(self):
        h = type("H", (_Recorder,), {"seen": []})
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
        srv.other_port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        out = tempfile.mkdtemp(prefix="prove-it-henv-")
        proof_py = os.path.join(SCRIPTS, "proof.py")
        try:
            secret = "envtok-9f3a"
            url = "http://127.0.0.1:%d/main" % srv.server_address[1]
            r = subprocess.run([sys.executable, proof_py, "--url", url, "--header-env", "X-Bypass=PROVEIT_TEST_AUTH",
                                "--devices", "desktop", "--claim", "[devices] the page fits", "--out", os.path.join(out, "PROOF.md")],
                               capture_output=True, text=True, timeout=180,
                               env={**os.environ, "PROVEIT_TEST_AUTH": secret})
            self.assertIn(r.returncode, (0, 1, 3), r.stdout + r.stderr)
            self.assertTrue(h.seen and all(hd.get("x-bypass") == secret for _, hd in h.seen), h.seen)
            for root, _, files in os.walk(out):
                for f in files:
                    if f.endswith((".md", ".json")):
                        with open(os.path.join(root, f), errors="replace") as fh:
                            self.assertNotIn(secret, fh.read(), f)
            self.assertNotIn(secret, r.stdout + r.stderr)
        finally:
            srv.shutdown()
            srv.server_close()
            shutil.rmtree(out, ignore_errors=True)


@unittest.skipUnless(playwright_ready(), "Playwright + Chromium not available (npm i -D playwright@1.62.1 && npx playwright@1.62.1 install chromium)")
class DeviceCheckIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="prove-it-")
        site = os.path.join(cls.tmp, "site")
        os.makedirs(site)
        with open(os.path.join(site, "buggy.html"), "w") as f:
            f.write(PAGE % '<div class="wide">a fixed 1200px banner</div>')
        with open(os.path.join(site, "good.html"), "w") as f:
            f.write(PAGE % "<p>Everything fits.</p>")
        with open(os.path.join(site, "ok.html"), "w") as f:
            f.write("<title>ok</title>ok")
        handler = functools.partial(QuietHandler, directory=site)
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def check(self, page, *extra):
        out = os.path.join(self.tmp, "out-" + page.replace(".", "-"))
        r = subprocess.run([NODE, DEVICE_CHECK, f"http://127.0.0.1:{self.port}/{page}", "--out", out, "--wait", "200", "--no-scroll", *extra],
                           capture_output=True, text=True, timeout=180)
        with open(os.path.join(out, "results.json")) as f:
            return r, json.load(f), out

    def test_overflow_caught_on_phones_not_desktop(self):
        r, res, out = self.check("buggy.html")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        by = {d["id"]: d for d in res["devices"]}
        for phone in ("iphone-15", "iphone-15-pro-max", "pixel-7"):
            self.assertGreater(by[phone]["overflow"]["px"], 100, phone)
            self.assertEqual(by[phone]["verdict"], "fail")
        self.assertEqual(by["desktop"]["overflow"]["px"], 0)
        self.assertEqual(by["desktop"]["verdict"], "pass")
        self.assertTrue(os.path.isfile(os.path.join(out, "contact-sheet.png")))
        self.assertTrue(os.path.isfile(os.path.join(out, "iphone-15.png")))

    def test_good_page_passes_and_expect_text(self):
        r, res, _ = self.check("good.html", "--expect-text", "Order now", "--devices", "iphone-15,desktop", "--links", "--no-sheet")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(res["summary"]["fail"], 0)
        self.assertTrue(all(e["found"] for d in res["devices"] for e in d["expectText"]))
        self.assertEqual(res["links"]["broken"], [])

    def test_missing_expected_text_fails(self):
        r, res, _ = self.check("good.html", "--expect-text", "Gluten free menu", "--devices", "desktop", "--no-sheet")
        self.assertEqual(r.returncode, 1)
        self.assertIn("expected text not on page", res["devices"][0]["problems"][0])

    def test_proof_py_end_to_end(self):
        out = os.path.join(self.tmp, "PROOF.md")
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "proof.py"), "--url", f"http://127.0.0.1:{self.port}/buggy.html",
                            "--devices", "iphone-15,desktop", "--claim", "[devices] the page fits on a phone", "--out", out],
                           capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        with open(out, encoding="utf-8") as f:
            md = f.read()
        self.assertIn("### FAILED: the page fits on a phone", md)
        self.assertIn("wider than", md)



@unittest.skipUnless(playwright_ready(), "Playwright + Chromium not available (npm i -D playwright@1.62.1 && npx playwright@1.62.1 install chromium)")
class RedirectHeaderIntegration(unittest.TestCase):
    """The custom header must not follow a redirect from the target origin to another origin."""

    def test_header_not_forwarded_on_cross_origin_redirect(self):
        seen_other = []

        class Other(_Recorder):
            seen = seen_other

        other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Other)
        other.other_port = 0
        threading.Thread(target=other.serve_forever, daemon=True).start()
        other_port = other.server_address[1]
        seen_main = []

        class Main(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                seen_main.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                if self.path == "/start":
                    self.send_response(302)
                    self.send_header("Location", "http://localhost:%d/landing" % other_port)  # other origin (host differs)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = b"ok"
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(body)

        main = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Main)
        threading.Thread(target=main.serve_forever, daemon=True).start()
        out = tempfile.mkdtemp(prefix="prove-it-redir-")
        try:
            subprocess.run([NODE, DEVICE_CHECK, "http://127.0.0.1:%d/start" % main.server_address[1], "--out", out,
                            "--devices", "desktop", "--no-sheet", "--wait", "200"],
                           capture_output=True, text=True, timeout=120,
                           env={**os.environ, "PROVEIT_HEADERS": json.dumps({"X-Bypass": "tok123"})})
            self.assertTrue(any(p == "/start" and h.get("x-bypass") == "tok123" for p, h in seen_main), seen_main)
            self.assertTrue(any(p == "/landing" for p, _ in seen_other), seen_other)
            self.assertFalse([1 for _, h in seen_other if "x-bypass" in h], seen_other)
        finally:
            main.shutdown()
            other.shutdown()
            shutil.rmtree(out, ignore_errors=True)


@unittest.skipUnless(playwright_ready(), "Playwright + Chromium not available")
class CrawlCompletenessIntegration(unittest.TestCase):
    """0.1.12: a crawl that stopped at --max-links reports it, and a claim about the page's links is then NOT VERIFIED."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="prove-it-crawl-")
        site = os.path.join(cls.tmp, "site")
        os.makedirs(site)
        links = "".join(f'<a href="/p{i}.html">p{i}</a> ' for i in range(1, 4)) + '<a href="http://other.invalid/x">elsewhere</a>'
        with open(os.path.join(site, "many.html"), "w") as f:
            f.write(PAGE % links)
        for name in ("ok", "p1", "p2", "p3"):  # PAGE itself links to /ok.html
            with open(os.path.join(site, f"{name}.html"), "w") as f:
                f.write("<title>p</title>p")
        handler = functools.partial(QuietHandler, directory=site)
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_proof(self, name, *extra):
        url = f"http://127.0.0.1:{self.port}/many.html"
        out = git_repo(os.path.join(self.tmp, name))
        r = subprocess.run([sys.executable, "-B", PROOF, "--url", url, "--devices", "desktop", "--links",
                            "--claim", f"[links] no broken links on {url}", "--out", os.path.join(out, "PROOF.md"), "--json", os.path.join(out, "r.json"), *extra],
                           capture_output=True, text=True, timeout=240, cwd=out)
        with open(os.path.join(out, "r.json")) as f:
            return r, json.load(f)

    def test_complete_crawl_verifies_and_a_cut_off_crawl_does_not(self):
        r, rep = self.run_proof("full", "--max-links", "10")
        links = [e for e in rep["evidence"] if e["kind"] == "links"][0]
        self.assertEqual((links["truncated"], links["external"]), (0, 1), r.stdout + r.stderr)
        self.assertEqual(rep["claims"][0]["verdict"], "VERIFIED", r.stdout + r.stderr)
        r, rep = self.run_proof("cut", "--max-links", "1")
        links = [e for e in rep["evidence"] if e["kind"] == "links"][0]
        self.assertEqual(links["truncated"], 3)
        self.assertEqual(rep["claims"][0]["verdict"], "NOT VERIFIED")
        self.assertIn("3 same-site link(s) were not checked", rep["claims"][0]["reason"])
        self.assertEqual(r.returncode, 3)


@unittest.skipUnless(playwright_ready(), "Playwright + Chromium not available")
class PostRedirectHeaderIntegration(unittest.TestCase):
    """A POST from the page that is redirected to another origin must not carry the header either."""

    def test_post_redirect_does_not_leak(self):
        seen_other = []

        class Other(_Recorder):
            seen = seen_other

            def do_POST(self):
                self.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                self.send_response(200)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", "0")
                self.end_headers()

        other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Other)
        threading.Thread(target=other.serve_forever, daemon=True).start()
        op = other.server_address[1]
        seen_main = []

        class Main(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                seen_main.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                body = (b'<!doctype html><title>p</title><meta name="viewport" content="width=device-width"><h1>p</h1>'
                        b'<script>fetch("/go",{method:"POST",body:"x"}).catch(()=>{})</script>')
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                seen_main.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                self.send_response(307)
                self.send_header("Location", "http://localhost:%d/landed" % op)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", "0")
                self.end_headers()

        main = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Main)
        threading.Thread(target=main.serve_forever, daemon=True).start()
        out = tempfile.mkdtemp(prefix="prove-it-post-")
        try:
            subprocess.run([NODE, DEVICE_CHECK, "http://127.0.0.1:%d/" % main.server_address[1], "--out", out,
                            "--devices", "desktop", "--no-sheet", "--wait", "500"],
                           capture_output=True, text=True, timeout=120,
                           env={**os.environ, "PROVEIT_HEADERS": json.dumps({"X-Bypass": "tok123"})})
            self.assertTrue(any(p == "/go" and h.get("x-bypass") == "tok123" for p, h in seen_main), seen_main)
            self.assertFalse([1 for _, h in seen_other if "x-bypass" in h], seen_other)
        finally:
            main.shutdown()
            other.shutdown()
            shutil.rmtree(out, ignore_errors=True)


@unittest.skipUnless(NODE, "node not available")
class HeaderEnvCli(unittest.TestCase):
    def run_cli(self, *args, env=None):
        e = {k: v for k, v in os.environ.items() if k != "PROVEIT_TEST_AUTH"}
        e.update(env or {})
        return subprocess.run([NODE, DEVICE_CHECK, *args], capture_output=True, text=True, timeout=30, env=e)

    def helper(self, spec, env):
        code = ("const d=require(process.argv[1]);"
                "try{console.log(JSON.stringify(d.headerFromEnv(process.argv[2])))}catch(e){console.log('ERR '+e.message)}")
        r = subprocess.run([NODE, "-e", code, DEVICE_CHECK, spec], capture_output=True, text=True, timeout=30,
                           env={**os.environ, **env})
        return r.stdout.strip()

    def test_full_header_and_value_only_forms(self):
        self.assertEqual(json.loads(self.helper("PROVEIT_TEST_AUTH", {"PROVEIT_TEST_AUTH": "x-bypass: s3cret"})), ["x-bypass", "s3cret"])
        self.assertEqual(json.loads(self.helper("X-Bypass=PROVEIT_TEST_AUTH", {"PROVEIT_TEST_AUTH": "s3cret"})), ["X-Bypass", "s3cret"])

    def test_unset_variable_exits_2_and_names_it(self):
        r = self.run_cli("http://127.0.0.1:9/", "--header-env", "PROVEIT_TEST_AUTH")
        self.assertEqual(r.returncode, 2)
        self.assertIn("PROVEIT_TEST_AUTH", r.stderr)

    def test_bad_value_error_does_not_leak_it(self):
        r = self.run_cli("http://127.0.0.1:9/", "--header-env", "PROVEIT_TEST_AUTH", env={"PROVEIT_TEST_AUTH": "s3cret-without-colon"})
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("s3cret", r.stderr + r.stdout)


@unittest.skipUnless(NODE, "node is not installed")
class UrlIdentityAndLayoutTests(unittest.TestCase):
    def js(self, body):
        code = "const d=require(process.argv[1]);" + body
        r = subprocess.run([NODE, "-e", code, DEVICE_CHECK], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_page_identity_matches_proof_py(self):
        out = self.js("const n=d.normUrl;console.log(JSON.stringify(["
                      "n('https://x.test/About')===n('https://x.test/about'),"
                      "n('https://x.test/#/a')===n('https://x.test/#/b'),"
                      "n('https://X.com/')===n('https://x.com'),"
                      "n('https://x.test/page#top')===n('https://x.test/page'),"
                      "n('https://x.test/docs/')===n('https://x.test/docs')]))")
        self.assertEqual(out, [False, False, True, True, False])

    def test_unique_pages_keeps_hash_routes_and_case(self):
        out = self.js("console.log(JSON.stringify(d.uniquePages(["
                      "'https://x.test/#/a','https://x.test/#/b','https://x.test/About','https://x.test/about',"
                      "'https://X.test/','https://x.test','https://x.test/p#one','https://x.test/p#two'])))")
        self.assertEqual(out, ["https://x.test/#/a", "https://x.test/#/b", "https://x.test/About", "https://x.test/about",
                               "https://X.test/", "https://x.test/p#one"])

    def test_each_script_file_stays_small(self):
        files = [DEVICE_CHECK] + [os.path.join(SCRIPTS, "lib", n) for n in os.listdir(os.path.join(SCRIPTS, "lib"))]
        for f in files:
            self.assertLess(os.path.getsize(f), 10 * 1024, f)

    def test_skill_allowed_tools_pattern_still_matches_the_entry_script(self):
        with open(os.path.join(HERE, "..", "skills", "prove-it", "SKILL.md"), encoding="utf-8") as f:
            line = next(l for l in f if l.startswith("allowed-tools:"))
        self.assertIn("Bash(node *scripts/device_check.cjs *)", line)
        self.assertTrue(os.path.isfile(os.path.join(SCRIPTS, "device_check.cjs")))

    def test_git_tree_flag_is_accepted(self):
        out = self.js("console.log(JSON.stringify(d.parseArgs(['http://x.test/','--git-sha','abc1234','--git-dirty','--git-tree','f'.repeat(64)])))")
        self.assertEqual((out["gitSha"], out["gitDirty"], out["gitTree"]), ("abc1234", True, "f" * 64))


class HeaderHelperTests(unittest.TestCase):
    @unittest.skipUnless(NODE, "node not available")
    def test_without_headers_strips_case_insensitively(self):
        code = ("const d=require(process.argv[1]);"
                "console.log(JSON.stringify(d.withoutHeaders({'x-bypass':'a','Accept':'b'},{'X-Bypass':'a'})))")
        r = subprocess.run([NODE, "-e", code, DEVICE_CHECK], capture_output=True, text=True, timeout=30)
        self.assertEqual(json.loads(r.stdout), {"Accept": "b"}, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
