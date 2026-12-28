#!/usr/bin/env python3
"""proof.py: turn "it works" into evidence. Runs tests, checks pages on devices, writes PROOF.md.

Every claim ends up as VERIFIED, NOT VERIFIED or FAILED. VERIFIED is only ever printed next to evidence
(a test run that really ran tests, a device check that really loaded the page). No evidence, no VERIFIED.

Exit codes: 0 everything verified, 1 something FAILED, 2 usage/environment error, 3 incomplete (NOT VERIFIED left).
Standard library only (Python 3.9+). Page checks need node + Playwright (see device_check.cjs).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import urllib.parse
import uuid

VERSION = "0.1.11"
DEFAULT_MAX_AGE_MIN = 60
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DEVICE_SCRIPT = os.path.join(HERE, "device_check.cjs")

VERIFIED, NOT_VERIFIED, FAILED = "VERIFIED", "NOT VERIFIED", "FAILED"
KINDS = ("tests", "devices", "text", "links")
TAG_ALIASES = {"tests": "tests", "test": "tests", "devices": "devices", "device": "devices", "ui": "devices",
               "mobile": "devices", "page": "devices", "text": "text", "links": "links", "link": "links"}
UI_WORDS = re.compile(r"\b(mobile|phone|iphone|android|ipad|tablet|responsive|layout|viewport|screen|page|site|"
                      r"website|button|menu|modal|ui|css|renders?|displays?|visible|looks?)\b", re.I)
TEXT_WORDS = re.compile(r"\b(text|copy|wording|headline|heading|says?|reads?|label(?:led|ed)?|caption|title)\b", re.I)
LINK_WORDS = re.compile(r"\b(links?|hrefs?|404s?|redirects?)\b", re.I)
TEST_WORDS = re.compile(r"\b(tests?|suite|passes|passing|green|regression|unit|ci)\b", re.I)

# A command that exits 0 after running nothing proves nothing.
EMPTY_TEST_PATTERNS = [
    r"\bRan 0 tests?\b", r"\bcollected 0 items\b", r"\bno tests? (found|ran|to run|specified)\b",
    r"\bTests?:\s+0 total\b", r"^#\s*tests\s+0\b", r"\b0 passing\b", r"\bNo test files found\b",
    r"\bno tests collected\b", r"\b0 tests? (passed|run|ran)\b", r"\bNo tests were run\b",
]
_EMPTY_RE = [re.compile(p, re.I | re.M) for p in EMPTY_TEST_PATTERNS]
# Exit code 0 is not enough: the output must also SHOW that tests ran and passed. A command like `true` or `echo ok`
# exits 0 and proves nothing.
# A build that succeeds says nothing about tests ("BUILD SUCCESS" also prints when tests were skipped or absent), so
# build-only markers are NOT pass signals. Each runner must print a count of tests that really passed.
PASS_SIGNAL_PATTERNS = [
    r"\bRan [1-9]\d* tests?\b", r"\b[1-9]\d*\s+(?:tests?\s+|specs?\s+|examples?\s+|checks?\s+|assertions?\s+)?(?:passed|passing)\b",
    r"\btest result:\s*ok\.\s*[1-9]\d* passed", r"^ok\s+\S+\s+[\d.]+s\b", r"^#\s*pass\s+[1-9]", r"\bTests?:\s+.*\b[1-9]\d*\s+passed\b",
    r"^\s*PASS\s+\S+", r"\bAll\s+[1-9]\d*\s+tests?\s+passed\b"
]
_PASS_RE = [re.compile(p, re.M) for p in PASS_SIGNAL_PATTERNS]
# Maven/Surefire: "Tests run: 5, Failures: 0, Errors: 0, Skipped: 5" ran nothing. Counts only when run > skipped.
_MAVEN_RE = re.compile(r"Tests run:\s*(\d+),\s*Failures:\s*0,\s*Errors:\s*0(?:,\s*Skipped:\s*(\d+))?")
# Exit code 0 but the output reports failures (for example `pytest || true`): that is a failed run.
FAIL_SIGNAL_PATTERNS = [r"\b[1-9]\d*\s+(?:tests?\s+)?(?:failed|failing|failures?)\b", r"\bFAILED\s*\((?:failures|errors)=",
                        r"\bfailures=[1-9]", r"^FAIL\s+\S+", r"\bTest Suites?:\s+.*\b[1-9]\d*\s+failed\b"]
_FAIL_RE = [re.compile(p, re.M) for p in FAIL_SIGNAL_PATTERNS]
# Keys that look like keys: keep them out of a report that may be pasted into a PR. Built so this file itself
# stays clean under a "secret grep".
_SECRET_RE = re.compile(r"\b(?:s" + r"k|p" + r"k|gh[pousr])[-_][A-Za-z0-9_]{16,}|Bearer\s+[A-Za-z0-9._~+/=-]{16,}|"
                        r"(?i:(?:token|secret|passw(?:or)?d|api[_-]?key)\s*[=:]\s*)\S+")


class ProofError(Exception):
    """Bad input (arguments, malformed results file)."""


def redact(text: str) -> str:
    return _SECRET_RE.sub("[redacted]", text)


_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_SECRET_HEADER_EXACT = {"authorization", "proxy-authorization", "cookie", "x-api-key"}
_SECRET_HEADER_WORDS = ("token", "secret", "key", "auth")

def secret_like_header(name: str) -> bool:
    """True for header names that normally carry a credential (case-insensitive)."""
    n = name.strip().lower()
    return n in _SECRET_HEADER_EXACT or any(w in n for w in _SECRET_HEADER_WORDS)

def secret_header_message(source: str, name: str) -> str:
    return (f"{source} {name!r} looks like a credential header, and a value given here would sit in the command line, "
            f"the process list and the agent's context. Ask the user to set an environment variable in their own shell "
            f"and use --header-env instead, e.g. --header-env {name}=MY_PREVIEW_TOKEN. The value is not shown here.")


def resolve_header_env(spec: str, environ=None):
    """Read a request header from an environment variable the USER set, so the secret never passes through the agent.

    `ENVVAR`              the variable holds the whole header as `name:value`.
    `Header-Name=ENVVAR`  the variable holds only the value.
    Errors name the variable, never its value."""
    environ = os.environ if environ is None else environ
    header, sep, var = spec.rpartition("=")
    if not sep:
        header, var = None, spec
    var = var.strip()
    if not _ENV_NAME_RE.match(var):
        raise ProofError("--header-env needs an environment variable NAME (letters, digits, underscore), e.g. --header-env PREVIEW_AUTH")
    raw = environ.get(var)
    if not raw or not raw.strip():
        raise ProofError(f"--header-env {var}: the environment variable {var} is not set (or is empty). Ask the user to set it in their own shell, then run again.")
    if header is None:
        name, colon, value = raw.partition(":")
        if not colon or not name.strip():
            raise ProofError(f"--header-env {var}: the variable must hold name:value (or use --header-env Header-Name={var} when it holds only the value)")
    else:
        name, value = header.strip(), raw
        if not name or ":" in name:
            raise ProofError("--header-env Header-Name=ENVVAR needs a plain header name before the '='")
    return name.strip(), value.strip()


# ---------------------------------------------------------------- tests

def classify_test(exit_code, output: str, timed_out: bool = False):
    """Return (status, reason). status: passed | failed | empty | timeout."""
    if timed_out:
        return "timeout", "command timed out"
    if exit_code != 0:
        return "failed", f"exit code {exit_code}"
    for rx in _EMPTY_RE:
        if rx.search(output or ""):
            return "empty", "exit code 0 but the output says no tests ran"
    for rx in _FAIL_RE:
        if rx.search(output or ""):
            return "failed", "exit code 0 but the output reports failing tests"
    maven_ok = any(int(m.group(1)) - int(m.group(2) or 0) > 0 for m in _MAVEN_RE.finditer(output or ""))
    if not maven_ok and not any(rx.search(output or "") for rx in _PASS_RE):
        return "empty", "exit code 0 but the output shows no recognizable passing-test summary (not proof that tests ran)"
    return "passed", "exit code 0 and the output shows passing tests"


def tail_lines(output: str, n: int = 15, width: int = 240):
    lines = [ln.rstrip() for ln in (output or "").splitlines() if ln.strip()]
    return [ln[:width] for ln in lines[-n:]]


def split_command(cmd: str, allow_shell: bool = False):
    """Turn a test command into an argv list. Shell syntax (&&, |, ;, >, $VAR=..., $(...)) is refused unless the
    caller passed --shell, so a command is never handed to a shell by accident. Returns (argv, use_shell)."""
    if not (cmd or "").strip():
        raise ProofError("empty --test command")
    if allow_shell:
        return cmd, True
    lex = shlex.shlex(cmd, posix=(os.name != "nt"), punctuation_chars=True)
    lex.whitespace_split = True
    try:
        argv = list(lex)
    except ValueError as e:
        raise ProofError(f"cannot parse --test command ({e}); use --shell if it needs shell syntax")
    syntax = [t for t in argv if t and all(c in "();<>|&" for c in t)]
    if syntax or "`" in cmd or "$(" in cmd or (argv and re.match(r"^[A-Za-z_]\w*=", argv[0])):
        raise ProofError(f"--test command {redact(cmd)!r} uses shell syntax; run one plain command, or pass --shell to allow it")
    return argv, False


def run_test(cmd: str, cwd=None, timeout: int = 600, shell: bool = False):
    start = time.time()
    timed_out = False
    argv, use_shell = split_command(cmd, shell)
    try:
        proc = subprocess.Popen(argv, shell=use_shell, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", start_new_session=(os.name != "nt"))
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL) if os.name != "nt" else proc.kill()
            except (ProcessLookupError, PermissionError):
                proc.kill()
            out, _ = proc.communicate()
        code = proc.returncode
    except OSError as e:
        out, code = f"could not start command: {e}", 127
    status, reason = classify_test(code, out or "", timed_out)
    return {
        "kind": "tests", "command": redact(cmd), "exit_code": code, "status": status, "reason": reason,
        "seconds": round(time.time() - start, 1), "tail": [redact(x) for x in tail_lines(out or "")],
        "cwd": cwd or os.getcwd(),
    }


# ---------------------------------------------------------------- device results

def parse_device_results(data) -> dict:
    """Validate a device_check results.json and reduce it to evidence entries. Raises ProofError."""
    if not isinstance(data, dict) or not isinstance(data.get("devices"), list) or not data.get("url"):
        raise ProofError("not a device_check results.json (needs 'url' and 'devices')")
    devices = []
    for d in data["devices"]:
        if not isinstance(d, dict) or d.get("verdict") not in ("pass", "warn", "fail") or "id" not in d:
            raise ProofError(f"device entry malformed: {str(d)[:80]}")
        devices.append(d)
    return {"url": data["url"], "devices": devices, "links": data.get("links"), "sheet": data.get("contactSheet"),
            "generatedAt": data.get("generatedAt", "")}


def parse_time(text):
    """ISO-8601 timestamp (as written by device_check.cjs) -> aware datetime, or None."""
    if not isinstance(text, str) or not text:
        return None
    try:
        t = _dt.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=_dt.timezone.utc)


def _git(args, cwd):
    """Run git; return stdout bytes, or None for ANY failure (git missing, not a repo, error, timeout)."""
    try:
        p = subprocess.run(["git"] + args, cwd=cwd, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout if p.returncode == 0 else None


def tree_fingerprint(cwd):
    """Hash of the uncommitted changes (tracked diff + untracked files), or None when it cannot be computed."""
    diff = _git(["diff", "HEAD", "--binary"], cwd)
    names = _git(["ls-files", "-o", "--exclude-standard", "-z"], cwd)
    top = _git(["rev-parse", "--show-toplevel"], cwd)
    if diff is None or names is None or top is None:
        return None
    h = hashlib.sha256(diff)
    root = top.decode("utf-8", "replace").strip()
    for name in sorted(n for n in names.split(b"\0") if n):
        path = os.path.join(root, name.decode("utf-8", "surrogateescape"))
        try:
            st = os.stat(path)
        except OSError:
            return None
        h.update(name + b"\0" + str(st.st_size).encode() + b"\0" + str(st.st_mtime_ns).encode() + b"\0")
    return h.hexdigest()


def git_state(cwd):
    """(full HEAD sha, dirty) for the code under test, where dirty is False (clean) or a fingerprint of the uncommitted
    changes (True when they cannot be fingerprinted). (None, False) means the git state is UNKNOWN: not a repository,
    git missing or failing, or no commit yet. Callers must treat unknown as 'cannot show the evidence is current'."""
    head = _git(["rev-parse", "HEAD"], cwd)
    sha = head.decode("utf-8", "replace").strip() if head else ""
    if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
        return None, False
    status = _git(["status", "--porcelain"], cwd)
    if status is None:
        return None, False
    if not status.strip():
        return sha, False
    return sha, tree_fingerprint(cwd) or True


def check_results_fresh(data, targets, head=None, dirty=False, now=None, max_age_min=DEFAULT_MAX_AGE_MIN):
    """Refuse a device_check results.json that cannot be proof of the code and page being checked NOW. Fails closed.

    It must carry its own timestamp, be recent (not older than max_age_min, not from the future), be about one of the
    target URLs, and have been recorded at the current HEAD with the same uncommitted changes (or none). When the git
    state of the code is unknown, nothing can show that, so the results are refused. Raises ProofError."""
    if not isinstance(data, dict):
        raise ProofError("not a device_check results.json")
    now = now or _dt.datetime.now(_dt.timezone.utc)
    made = parse_time(data.get("generatedAt"))
    if made is None:
        raise ProofError("refused: the results have no readable generatedAt timestamp, so they cannot be shown to be current")
    age_min = (now - made).total_seconds() / 60
    if age_min < -5:
        raise ProofError("refused: the results are timestamped in the future")
    if age_min > max_age_min:
        raise ProofError(f"refused: the results are {int(age_min)} minutes old (limit {max_age_min}); re-run the page check")
    if not targets:
        raise ProofError("refused: say which page these results are for (--target-url URL, or --url URL), so they cannot "
                         "be used for another page")
    have = _norm_url(str(data.get("url", "")))
    if have not in [_norm_url(t) for t in targets]:
        raise ProofError(f"refused: the results are for {data.get('url')}, not the target page ({', '.join(targets)})")
    if not head:
        raise ProofError("refused: the git state of the code is unknown (not a git repository, git is missing or failing, or "
                         "there is no commit yet), so saved results cannot be shown to match this code. Run the check "
                         "with --url instead, or run in a git checkout")
    sha = str(data.get("gitSha") or "")
    if len(sha) < 7:
        raise ProofError("refused: the results do not record the code version they were taken at. Re-run the page check "
                         "(proof.py --url does this), or add --git-sha \"$(git rev-parse HEAD)\" to device_check.cjs")
    if not (head.startswith(sha) or sha.startswith(head)):
        raise ProofError(f"refused: the results were taken at commit {sha[:10]} but the code is now at {head[:10]}")
    if dirty:
        if not isinstance(dirty, str):
            raise ProofError("refused: the code has uncommitted changes that cannot be fingerprinted, so the results cannot "
                             "be shown to cover them. Commit the changes and re-run the page check")
        if data.get("gitTree") != dirty:
            raise ProofError("refused: the code has uncommitted changes that the results do not cover (they were taken on a "
                             "clean tree or on different changes). Re-run the page check")
    elif data.get("gitDirty") is True:
        raise ProofError("refused: the results were taken with uncommitted changes that are no longer in the code. "
                         "Re-run the page check")


def _is_text_problem(p: str) -> bool:
    return p.startswith("expected text not on page")


def _device_is_bad(d: dict) -> bool:
    """A device counts as failed when its verdict is fail for any reason other than a missing expected text (that is
    judged as its own text evidence), or when its own numbers contradict a pass (no response, HTTP 4xx/5xx, nav error)."""
    problems = d.get("problems", []) or []
    non_text = [p for p in problems if not _is_text_problem(p)]
    if non_text or d.get("navError"):
        return True
    status = d.get("status")
    if not isinstance(status, int) or status >= 400:
        return True
    if d.get("verdict") == "fail":
        # fail with no listed problem, or a text problem the results do not back up with an expectText entry
        has_text_entries = any(not e.get("found") for e in (d.get("expectText") or []))
        return not (problems and has_text_entries)
    return False


def evidence_from_results(data, label_prefix: str, base_dir: str = "") -> list:
    """Turn parsed results into evidence dicts of kind devices (+ text, + links when they were requested)."""
    r = parse_device_results(data)
    out = []
    devs = r["devices"]
    bad = [d for d in devs if _device_is_bad(d)]
    warned = [d for d in devs if d["verdict"] != "fail" and d.get("warnings")] + [d for d in devs if d["verdict"] == "warn"]
    if not devs:
        status, reason = "empty", "no devices in results"
    elif bad:
        status, reason = "failed", f"{len(bad)} of {len(devs)} devices failed"
    else:
        status, reason = "passed", f"{len(devs)} devices loaded the page with no blocking problems"
    out.append({"kind": "devices", "url": r["url"], "status": status, "reason": reason, "devices": devs,
                "warn_count": len({d["id"] for d in warned}), "sheet": r["sheet"], "base_dir": base_dir,
                "generatedAt": r["generatedAt"],
                "failed_device_ids": [d["id"] for d in devs if d["verdict"] == "fail"]})
    texts = {}
    for d in devs:
        for e in d.get("expectText", []) or []:
            texts.setdefault(e.get("text", "?"), []).append((d.get("label", d["id"]), bool(e.get("found"))))
    if texts:
        missing = {t: [lab for lab, ok in v if not ok] for t, v in texts.items()}
        miss = {t: m for t, m in missing.items() if m}
        out.append({"kind": "text", "url": r["url"], "status": "failed" if miss else "passed",
                    "reason": ("; ".join(f'"{t}" missing on {", ".join(m)}' for t, m in miss.items())
                               if miss else f"{len(texts)} expected text(s) found on every device"),
                    "texts": list(texts)})
    lk = r["links"]
    if isinstance(lk, dict) and "checked" in lk:
        broken = lk.get("broken", []) or []
        if lk["checked"] == 0:
            out.append({"kind": "links", "url": r["url"], "status": "empty", "reason": "no links were checked", "broken": []})
        else:
            out.append({"kind": "links", "url": r["url"], "status": "failed" if broken else "passed",
                        "reason": (f"{len(broken)} of {lk['checked']} links broken" if broken else f"{lk['checked']} links OK"),
                        "broken": broken})
    return out


# The page checker needs a normal shell environment (to find node and the browser), not your tokens: pass only these.
_ENV_KEEP = re.compile(r"^(PATH|HOME|USER|LOGNAME|SHELL|TMPDIR|TMP|TEMP|LANG|LC_\w+|TZ|TERM|DISPLAY|XDG_\w+|PLAYWRIGHT_\w+|"
                       r"NODE_(PATH|OPTIONS|EXTRA_CA_CERTS)|(HTTPS?|NO|ALL)_PROXY|(https?|no|all)_proxy|SSL_CERT_(FILE|DIR)|"
                       r"SystemRoot|windir|APPDATA|LOCALAPPDATA|USERPROFILE|PROGRAMFILES.*|COMSPEC|PATHEXT)$")


def child_env(environ=None) -> dict:
    return {k: v for k, v in (environ if environ is not None else os.environ).items() if _ENV_KEEP.match(k)}


def run_device_check(spec: dict, out_dir: str, script: str, node: str, devices=None, links=False, extra=None,
                     cwd=None, git=(None, False)):
    """Run device_check.cjs for one URL spec. Returns (evidence list, error string or None).

    Every run gets its own new output folder and a one-time run id that the checker must write into results.json, so a
    results file left over from an earlier run is never mistaken for this run's."""
    node_bin = shutil.which(node) or None
    if not node_bin:
        return [], f"'{node}' not found on PATH: device checks need Node.js"
    if not os.path.isfile(script):
        return [], f"device_check script not found: {script}"
    run_id = uuid.uuid4().hex
    started = _dt.datetime.now(_dt.timezone.utc)
    out_dir = f"{out_dir}-{run_id[:8]}"
    os.makedirs(out_dir, exist_ok=True)
    cmd = [node_bin, script, spec["url"], "--out", out_dir, "--run-id", run_id]
    if git[0]:
        cmd += ["--git-sha", git[0]] + (["--git-dirty"] if git[1] else [])
        if isinstance(git[1], str):
            cmd += ["--git-tree", git[1]]
    # Header values go to node through the environment, not argv (argv shows up in `ps`).
    # Plain --header values (never credentials, see secret_like_header) travel in PROVEIT_HEADERS. Credentials come only
    # from --header-env: node reads them itself from the variable the user set, so we pass the NAME and keep the
    # variable in the child's environment.
    hdrs = {}
    for h in spec.get("headers", []):
        name, sep, value = h.partition(":")
        if not sep or not name.strip():
            return [], "--header must look like name:value"
        if secret_like_header(name):
            return [], secret_header_message("--header", name.strip())
        hdrs[name.strip()] = value.strip()
    env = child_env()
    for spec_env in spec.get("header_envs", []):
        try:
            resolve_header_env(spec_env)  # validates the variable now, so errors come from here, not from node
        except ProofError as e:
            return [], str(e)
        var = spec_env.rpartition("=")[2].strip()
        env[var] = os.environ[var]
        cmd += ["--header-env", spec_env]
    if hdrs:
        env["PROVEIT_HEADERS"] = json.dumps(hdrs)
    for t in spec.get("expect", []):
        cmd += ["--expect-text", t]
    if devices:
        cmd += ["--devices", devices]
    if links:
        cmd += ["--links"]
    cmd += extra or []
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", env=env, cwd=cwd)
    res_path = os.path.join(out_dir, "results.json")
    # Only the documented result-producing exit codes count: 0 (no device failed) and 1 (a device failed).
    if p.returncode not in (0, 1) or not os.path.isfile(res_path):
        return [], f"device_check could not run (exit {p.returncode}): " + redact(" ".join(tail_lines(p.stdout, 4)))
    try:
        with open(res_path, encoding="utf-8") as f:
            data = json.load(f)
        made = parse_time(data.get("generatedAt")) if isinstance(data, dict) else None
        if not isinstance(data, dict) or data.get("runId") != run_id:
            return [], "device_check results do not belong to this run (run id mismatch); not used as evidence"
        if _norm_url(str(data.get("url", ""))) != _norm_url(spec["url"]):
            return [], f"device_check results are for {data.get('url')}, not {spec['url']}; not used as evidence"
        if made is None or made < started - _dt.timedelta(seconds=5):
            return [], "device_check results are older than this run; not used as evidence"
        return evidence_from_results(data, "D", base_dir=out_dir), None
    except (ValueError, ProofError) as e:
        return [], f"device_check results unreadable: {e}"


# ---------------------------------------------------------------- claims

CLAIM_TAG = re.compile(r"^\s*\[([a-z, ]+)\]\s*")


def parse_claim(raw: str):
    """'[tests] x works' -> (['tests'], 'x works'). Unknown tags raise ProofError."""
    m = CLAIM_TAG.match(raw)
    tags = []
    text = raw.strip()
    if m:
        for t in re.split(r"[ ,]+", m.group(1).strip()):
            if not t:
                continue
            if t not in TAG_ALIASES:
                raise ProofError(f"unknown claim tag [{t}]. Use: tests, devices (ui), text, links")
            k = TAG_ALIASES[t]
            if k not in tags:
                tags.append(k)
        text = raw[m.end():].strip()
    if not text:
        raise ProofError("empty claim")
    return tags, text


def required_kinds(tags, text, present_kinds):
    """Which evidence kinds a claim needs.

    Tagged claims need exactly their tags. Untagged claims need the kinds their own words imply (UI words ->
    devices, test words -> tests, copy words -> text, link words -> links). A claim whose words imply nothing is
    "unscoped": passing evidence elsewhere in the report must not rubber-stamp it, so it can never be VERIFIED.
    """
    if tags:
        return list(tags), "tagged"
    need = []
    for kind, rx in (("tests", TEST_WORDS), ("devices", UI_WORDS), ("text", TEXT_WORDS), ("links", LINK_WORDS)):
        if rx.search(text):
            need.append(kind)
    if not need:
        return [], "unscoped: the claim does not say what proves it (tag it [tests], [devices], [text] or [links])"
    return need, "implied by the wording"


# Words that make a claim a judgment about how the page looks. Measured numbers (overflow, status, console errors) cannot
# prove these: someone has to look at the screenshots and say what they saw (--saw).
VISUAL_WORDS = re.compile(r"\b(looks?|looking|appearance|appears?|visual(?:ly)?|visible|design|aligned|alignment|colou?rs?|styled?|"
                          r"styling|readable|legible|overlap\w*|cut off|clipped|hidden|covered|pretty|beautiful)\b", re.I)
_URL_RE = re.compile(r"https?://[^\s)\]>\"'`,]+", re.I)
_QUOTED_RE = re.compile(r"\"([^\"]+)\"|\u201c([^\u201d]+)\u201d|'([^']{3,})'")


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", (t or "").strip().lower())


def _norm_url(u: str) -> str:
    """Page identity. Only the scheme and the host are case-insensitive; the path and query keep their case exactly
    (/About and /about are different pages). A path that is exactly "/" is the same as none. A "#/route" or "#!route"
    fragment picks a page in a hash-routed app, so it is kept; any other "#anchor" is dropped."""
    u = (u or "").strip()
    try:
        p = urllib.parse.urlsplit(u)
    except ValueError:
        return u
    if not p.scheme or not p.netloc:
        return u
    userinfo, at, hostport = p.netloc.rpartition("@")
    path = "" if p.path == "/" else p.path
    frag = "#" + p.fragment if p.fragment[:1] in ("/", "!") else ""
    return f"{p.scheme.lower()}://{userinfo}{at}{hostport.lower()}{path}{'?' + p.query if p.query else ''}{frag}"


def evidence_matches_claim(kind: str, e: dict, claim_text: str):
    """Does this evidence actually speak about this claim? Returns (matches, why_not).

    text: the claim must contain one of the --expect-text strings (or quote it), so a banner that was checked cannot
          vouch for an unrelated sentence. devices/links: a URL named in the claim must be one that was checked.
    """
    claim_n = _norm(claim_text)
    if kind in ("text", "devices", "links"):
        named = [_norm_url(u) for u in _URL_RE.findall(claim_text)]
        if named and e.get("url") and _norm_url(e["url"]) not in named:
            # the exact page that was checked, not a parent or a child of it: text found on one page says nothing about another
            return False, f"{e['id']} {kind}: the claim names a different page than the one checked ({e.get('url', '?')})"
    if kind == "text":
        texts = [_norm(t) for t in e.get("texts", [])]
        quoted = [_norm(next(g for g in m.groups() if g)) for m in _QUOTED_RE.finditer(claim_text)]
        if any(t and (t in claim_n) for t in texts) or any(q in texts for q in quoted):
            return True, ""
        return False, f"{e['id']} text: the claim does not contain any checked text ({', '.join(repr(t) for t in e.get('texts', []))})"
    return True, ""


# ---------------------------------------------------------------- named devices
# Keep in step with DEVICE_DEFS in device_check.cjs (a test compares the two).
KNOWN_PROFILES = (
    ("iphone-15-pro-max", "iPhone 15 Pro Max", "phone"),
    ("iphone-15", "iPhone 15", "phone"),
    ("ipad-portrait", "iPad portrait", "tablet"),
    ("ipad-landscape", "iPad landscape", "tablet"),
    ("pixel-7", "Pixel 7", "phone"),
    ("desktop", "Desktop 1440", "desktop"),
)
# Generic device words -> (name shown in reports, test on a device record).
_GENERIC_DEVICE_WORDS = (
    (re.compile(r"\biphones?\b"), "iPhone", lambda d: "iphone" in _dev_text(d)),
    (re.compile(r"\bipads?\b"), "iPad", lambda d: "ipad" in _dev_text(d)),
    (re.compile(r"\bios\b"), "iOS", lambda d: "iphone" in _dev_text(d) or "ipad" in _dev_text(d)),
    (re.compile(r"\b(?:android|pixels?)\b"), "Android", lambda d: "pixel" in _dev_text(d) or "android" in _dev_text(d)),
    (re.compile(r"\b(?:smart)?phones?\b"), "phone", lambda d: d.get("kind") == "phone"),
    (re.compile(r"\btablets?\b"), "tablet", lambda d: d.get("kind") == "tablet"),
    (re.compile(r"\bmobile\b"), "mobile", lambda d: d.get("kind") in ("phone", "tablet")),
    (re.compile(r"\bdesktops?\b"), "desktop", lambda d: d.get("kind") == "desktop"),
)


def _dev_text(d: dict) -> str:
    return f"{d.get('id', '')} {d.get('label', '')}".lower()


def device_mentions(claim_text: str) -> list:
    """Devices or device classes a claim names: [(name, test(device_record) -> bool), ...]. A named profile (an iPhone 15
    Pro Max, a Pixel 7, an iPad landscape) matches only that profile; a class word (iPhone, phone, tablet, Android,
    mobile, desktop) matches any profile of that class. URLs are ignored."""
    text = " " + _URL_RE.sub(" ", claim_text or "").lower() + " "
    found = []
    for pid, label, _kind in KNOWN_PROFILES:  # longest names first, and each is removed so "iPhone 15" does not eat "iPhone 15 Pro Max"
        words = [re.escape(w) for w in re.split(r"[\s-]+", label.lower())]
        rx = re.compile(r"(?<![a-z0-9])" + r"[\s-]+".join(words) + r"(?![a-z0-9])")
        if rx.search(text) or re.search(r"(?<![a-z0-9])" + re.escape(pid) + r"(?![a-z0-9])", text):
            found.append((label, (lambda d, pid=pid: d.get("id") == pid)))
            text = rx.sub(" ", text).replace(pid, " ")
    for rx, name, test in _GENERIC_DEVICE_WORDS:
        if rx.search(text):
            found.append((name, test))
    return found


def judge_named_devices(e: dict, mentions: list):
    """Judge a claim that names devices against one devices evidence entry. Returns (state, detail, warn_count) with
    state failed | missing | passed. Only devices the claim names count: a pass on another device proves nothing,
    a failure on a named device fails the claim, and a named device that was never checked leaves it unproven."""
    devs = e.get("devices")
    if not isinstance(devs, list) or not devs:
        if e.get("status") in ("failed", "timeout"):
            return "failed", e.get("reason", "device check failed"), 0
        return "missing", "the evidence does not say which devices were checked", 0
    failed, missing, warned = [], [], set()
    for name, test in mentions:
        hits = [d for d in devs if isinstance(d, dict) and test(d)]
        if not hits:
            missing.append(name)
            continue
        for d in hits:
            if _device_is_bad(d):
                failed.append(f"{d.get('label', d.get('id'))} failed")
            elif d.get("verdict") == "warn" or d.get("warnings"):
                warned.add(d.get("id"))
    if failed:
        return "failed", "; ".join(dict.fromkeys(failed)), 0
    if missing:
        checked = ", ".join(str(d.get("label", d.get("id"))) for d in devs if isinstance(d, dict)) or "none"
        return "missing", f"the claim names {', '.join(missing)} but that device was not checked (checked: {checked})", 0
    return "passed", "", len(warned)


def judge_claim(raw: str, evidence: list, saw=None) -> dict:
    tags, text = parse_claim(raw)
    present = [k for k in KINDS if any(e["kind"] == k for e in evidence)]
    need, why = required_kinds(tags, text, present)
    res = {"claim": text, "needs": need, "why_needs": why, "evidence": [], "verdict": NOT_VERIFIED, "reason": ""}
    if not need:
        res["reason"] = why
        return res
    notes = []
    failed, unproven = [], []
    mentions = device_mentions(text)
    if "devices" in need and VISUAL_WORDS.search(_URL_RE.sub(" ", text)) and not saw:
        unproven.append("a claim about how the page looks needs someone to look at the screenshots and record what they saw "
                        "(--saw); measured layout numbers alone cannot prove it")
    for k in need:
        items = [e for e in evidence if e["kind"] == k]
        if not items:
            unproven.append(f"no {k} evidence")
            continue
        matched, mismatched = [], []
        for e in items:
            ok, why_not = evidence_matches_claim(k, e, text)
            (matched.append(e) if ok else mismatched.append(why_not))
        if not matched:  # evidence about something else cannot vouch for this claim
            unproven.extend(mismatched)
        for e in matched:
            if k == "devices" and mentions:  # a claim that names a device is judged on that device only
                state, why_dev, n_warn = judge_named_devices(e, mentions)
                if state == "missing":
                    unproven.append(f"{e['id']} devices: {why_dev}")
                    continue
                res["evidence"].append(e["id"])
                if state == "failed":
                    failed.append(f"{e['id']} devices: {why_dev}")
                elif n_warn:
                    notes.append(f"{e['id']} has {n_warn} device warning(s)")
                continue
            res["evidence"].append(e["id"])
            if e["status"] in ("failed", "timeout"):
                failed.append(f"{e['id']} {k}: {e['reason']}")
            elif e["status"] == "empty":
                unproven.append(f"{e['id']} {k}: {e['reason']}")
            elif e.get("warn_count"):
                notes.append(f"{e['id']} has {e['warn_count']} device warning(s)")
    if failed:
        res["verdict"], res["reason"] = FAILED, "; ".join(failed)
    elif unproven:
        res["verdict"], res["reason"] = NOT_VERIFIED, "; ".join(unproven)
    elif not res["evidence"]:
        res["verdict"], res["reason"] = NOT_VERIFIED, "no evidence"
    else:
        res["verdict"], res["reason"] = VERIFIED, "; ".join(notes) or "all required evidence passed"
    return res


def overall_verdict(claims: list, evidence: list) -> str:
    if any(e["status"] in ("failed", "timeout") for e in evidence) or any(c["verdict"] == FAILED for c in claims):
        return FAILED
    # Any single device that failed fails the whole report, whatever the evidence summary says.
    if any(d.get("verdict") == "fail" for e in evidence if e["kind"] == "devices" for d in e.get("devices", [])):
        return FAILED
    # Nothing claimed means nothing is verified: evidence alone is never a VERIFIED report.
    if not claims or not evidence or any(c["verdict"] == NOT_VERIFIED for c in claims) or any(e["status"] == "empty" for e in evidence):
        return NOT_VERIFIED
    return VERIFIED


def exit_code_for(verdict: str) -> int:
    return {VERIFIED: 0, FAILED: 1, NOT_VERIFIED: 3}[verdict]


# ---------------------------------------------------------------- report

def auto_not_verified(evidence: list, saw: list, device_runs_had_links: bool) -> list:
    kinds = {e["kind"] for e in evidence}
    out = []
    if "tests" not in kinds:
        out.append("No tests were run for this change.")
    else:
        out.append("Tests that mock external services (payments, email, AI, shipping, other APIs) do not prove those "
                   "services work. Run one real call before claiming an integration works.")
    if "devices" not in kinds:
        out.append("No page was opened on any device (phone, tablet, desktop).")
    else:
        out.append("Devices are emulated with Chromium. Real iOS Safari and Android Chrome were not used.")
        out.append("Only the URLs listed above were loaded. Logged-in screens and multi-step flows were not exercised "
                   "unless listed.")
        if not device_runs_had_links and "links" not in kinds:
            out.append("Links on the page were not checked (run with --links).")
        if not saw:
            out.append("Nobody has recorded looking at the screenshots yet. This tool measures layout and errors; it "
                       "cannot judge whether the page looks right.")
    return out


def _rel(path: str, start: str) -> str:
    try:
        return os.path.relpath(path, start)
    except ValueError:
        return path


def _git_line(cwd):
    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=cwd, capture_output=True, text=True, timeout=10)
        if head.returncode != 0:
            return None
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=cwd, capture_output=True, text=True, timeout=10)
        return f"{head.stdout.strip()}{' (uncommitted changes present)' if dirty.stdout.strip() else ''}"
    except (OSError, subprocess.SubprocessError):
        return None


def render_markdown(report: dict, out_dir: str) -> str:
    """Render PROOF.md. Refuses to print VERIFIED for a claim without evidence ids."""
    for c in report["claims"]:
        if c["verdict"] == VERIFIED and not c["evidence"]:
            raise ProofError(f"refusing to print VERIFIED without evidence: {c['claim']!r}")
    L = []
    a = L.append
    a(f"# PROOF: {report['overall']}")
    a("")
    a(f"Generated {report['generated']} by prove-it {VERSION}." + (f" Code at commit {report['git']}." if report.get("git") else ""))
    a("")
    if report["claims"]:
        a("## Claims")
        a("")
        for c in report["claims"]:
            a(f"### {c['verdict']}: {c['claim']}")
            a(f"- Needs: {', '.join(c['needs'])} ({c['why_needs']})" if c["needs"] else f"- Needs: not stated ({c['why_needs']})")
            a(f"- Evidence: {', '.join(c['evidence']) or 'none'}")
            a(f"- Why: {c['reason']}")
            a("")
    else:
        a("No claims were passed (--claim), so nothing is VERIFIED. The evidence below is unclaimed: say what it proves.")
        a("")
    tests = [e for e in report["evidence"] if e["kind"] == "tests"]
    if tests:
        a("## Tests run")
        a("")
        for e in tests:
            label = {"passed": "PASSED", "failed": "FAILED", "empty": "NOT PROVEN (no passing-test summary)", "timeout": "TIMED OUT"}[e["status"]]
            a(f"### {e['id']}: {label}")
            a(f"- Command: `{e['command']}`")
            a(f"- Exit code: {e['exit_code']} ({e['reason']}), {e['seconds']}s, in `{e['cwd']}`")
            a("- Last lines of output:")
            a("")
            a("```")
            L.extend(e["tail"] or ["(no output)"])
            a("```")
            a("")
    devs = [e for e in report["evidence"] if e["kind"] == "devices"]
    for e in devs:
        a(f"## Page on devices: {e['url']} ({e['id']}: {e['status'].upper()})")
        a("")
        a(f"{e['reason']}. Checked {e.get('generatedAt', '')}.")
        a("")
        if e.get("sheet_path"):
            a(f"![contact sheet, all devices side by side]({_rel(e['sheet_path'], out_dir)})")
            a("")
        a("| Device | Viewport | HTTP | Load | JS errors | Overflow | Small taps | Verdict |")
        a("|---|---|---|---|---|---|---|---|")
        for d in e["devices"]:
            vp = d.get("viewport") or {}
            ov = (d.get("overflow") or {}).get("px")
            tt = d.get("tapTargets")
            a(f"| {d.get('label', d['id'])} | {vp.get('width', '?')}x{vp.get('height', '?')} | {d.get('status') or '-'} | "
              f"{d.get('loadMs', '-')} ms | {len(d.get('consoleErrors', [])) + len(d.get('pageErrors', []))} | "
              f"{'+' + str(ov) + 'px' if ov else 'none' if ov == 0 else '-'} | {tt['count'] if tt else 'n/a'} | {d['verdict'].upper()} |")
        a("")
        for tag, key in (("FAIL", "problems"), ("warn", "warnings")):
            grouped = {}
            for d in e["devices"]:
                for msg in d.get(key, []):
                    grouped.setdefault(msg, []).append(d.get("label", d["id"]))
            for msg, labels in grouped.items():
                who = "all devices" if len(labels) == len(e["devices"]) and len(labels) > 1 else ", ".join(labels)
                a(f"- {tag} ({who}): {msg}")
        a("")
        shots = [d for d in e["devices"] if d.get("screenshot")]
        if shots:
            a("Screenshots: " + ", ".join(f"[{d.get('label', d['id'])}]({_rel(os.path.join(e['base_dir'], d['screenshot']), out_dir)})" for d in shots))
            a("")
    for e in report["evidence"]:
        if e["kind"] == "text":
            a(f"## Text on the page ({e['id']}: {e['status'].upper()})")
            a("")
            a(f"{e['url']}: {e['reason']}.")
            a("")
        elif e["kind"] == "links":
            a(f"## Links ({e['id']}: {e['status'].upper()})")
            a("")
            a(f"{e['url']}: {e['reason']}.")
            for b in e.get("broken", [])[:15]:
                a(f"- broken: {b.get('status') or b.get('error')} {b.get('url')}")
            a("")
    if report["saw"]:
        a("## What I saw in the screenshots")
        a("")
        for s in report["saw"]:
            a(f"- {s}")
        a("")
    a("## NOT verified")
    a("")
    for n in report["not_verified"]:
        a(f"- {n}")
    a("")
    for e in report["errors"]:
        a(f"> Could not collect evidence: {e}")
    return "\n".join(L).rstrip() + "\n"


# ---------------------------------------------------------------- CLI

class _UrlAction(argparse.Action):
    def __call__(self, parser, ns, value, option_string=None):
        if ns.urls is None:
            ns.urls = []
        ns.urls.append({"url": value, "headers": [], "header_envs": [], "expect": []})


class _PerUrl(argparse.Action):
    def __call__(self, parser, ns, value, option_string=None):
        if not getattr(ns, "urls", None):
            parser.error(f"{option_string} must come after a --url")
        if self.dest == "headers":
            hname = value.partition(":")[0]
            if value.partition(":")[1] and secret_like_header(hname):
                parser.error(secret_header_message("--header", hname.strip()))
        ns.urls[-1][self.dest].append(value)


def build_parser():
    p = argparse.ArgumentParser(
        prog="proof.py", description="Collect evidence and write PROOF.md: tests run, pages checked on devices, claims marked "
        "VERIFIED / NOT VERIFIED / FAILED.",
        epilog="Exit codes: 0 verified, 1 failed, 2 usage error, 3 incomplete. Claim tags: '[tests] ...', '[devices] ...', "
        "'[text] ...', '[links] ...'. Untagged claims need the evidence their wording implies; a claim that names nothing stays NOT VERIFIED.")
    p.add_argument("--claim", action="append", default=[], metavar="TEXT", help="what you are about to say is true (repeatable)")
    p.add_argument("--test", action="append", default=[], metavar="CMD", help="test command to run and record (repeatable)")
    p.add_argument("--test-timeout", type=int, default=600, metavar="SEC")
    p.add_argument("--cwd", default=None, help="directory to run test commands in (default: current)")
    p.add_argument("--shell", action="store_true", help="run --test commands through the shell (pipes, &&, VAR=x). Default: one plain command, no shell")
    p.add_argument("--url", action=_UrlAction, dest="urls", default=None, metavar="URL", help="page to open on all devices (repeatable)")
    p.add_argument("--expect-text", action=_PerUrl, dest="expect", metavar="TEXT", help="text that must be on the preceding --url")
    p.add_argument("--header-env", action=_PerUrl, dest="header_envs", metavar="NAME", help="request header for the preceding --url, read from the environment variable NAME that the user set (holds `name:value`), or `Header-Name=NAME` (holds only the value). Use this for secrets: the value never appears in a command")
    p.add_argument("--header", action=_PerUrl, dest="headers", metavar="K:V", help="request header for the preceding --url. Not for secrets (the value would sit in the command line): use --header-env")
    p.add_argument("--results", action="append", default=[], metavar="FILE", help="use a recent device_check results.json instead of running one. Refused if older than --max-age, for another page than the target, or taken at another commit")
    p.add_argument("--target-url", action="append", default=[], metavar="URL", help="the page a --results file must be about (repeatable; each --url also counts)")
    p.add_argument("--max-age", type=int, default=DEFAULT_MAX_AGE_MIN, metavar="MIN", help=f"oldest accepted --results, in minutes (default {DEFAULT_MAX_AGE_MIN})")
    p.add_argument("--devices", default=None, help="device list passed to device_check (default all)")
    p.add_argument("--links", action="store_true", help="also check same-origin links on each --url")
    p.add_argument("--saw", action="append", default=[], metavar="TEXT", help="what you saw in the screenshots (repeatable)")
    p.add_argument("--not-verified", action="append", default=[], metavar="TEXT", help="something you did not check (repeatable)")
    p.add_argument("--out", default="PROOF.md", help="report path (default ./PROOF.md)")
    p.add_argument("--dir", default=None, help="folder for screenshots and results (default: proof/ next to the report)")
    p.add_argument("--json", default=None, metavar="FILE", help="also write the machine-readable report here")
    p.add_argument("--device-script", default=DEFAULT_DEVICE_SCRIPT, help=argparse.SUPPRESS)
    p.add_argument("--node", default="node", help="node binary (default: node)")
    p.add_argument("--version", action="version", version=VERSION)
    return p


def assign_ids(evidence: list):
    counters = {"tests": "T", "devices": "D", "text": "X", "links": "L"}
    n = {k: 0 for k in counters}
    for e in evidence:
        n[e["kind"]] += 1
        e["id"] = f"{counters[e['kind']]}{n[e['kind']]}"


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    out_path = os.path.abspath(args.out)
    out_dir = os.path.dirname(out_path)
    work_dir = os.path.abspath(args.dir) if args.dir else os.path.join(out_dir, "proof")
    evidence, errors = [], []

    try:  # refuse shell syntax before running anything
        for cmd in args.test:
            split_command(cmd, args.shell)
    except ProofError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    code_dir = args.cwd or os.getcwd()
    git = git_state(code_dir)
    for cmd in args.test:
        print(f"running: {redact(cmd)}", file=sys.stderr)
        evidence.append(run_test(cmd, cwd=args.cwd, timeout=args.test_timeout, shell=args.shell))

    for i, spec in enumerate(args.urls or [], 1):
        print(f"device check: {spec['url']}", file=sys.stderr)
        ev, err = run_device_check(spec, os.path.join(work_dir, f"device-check-{i}"), args.device_script, args.node,
                                   devices=args.devices, links=args.links, cwd=code_dir, git=git)
        evidence += ev
        if err:
            errors.append(f"{spec['url']}: {err}")
    targets = [s["url"] for s in (args.urls or [])] + list(args.target_url)
    for path in args.results:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            check_results_fresh(data, targets, head=git[0], dirty=git[1], max_age_min=args.max_age)
            evidence += evidence_from_results(data, "D", base_dir=os.path.dirname(os.path.abspath(path)))
        except (OSError, ValueError, ProofError) as e:
            errors.append(f"{path}: {e}")

    if git[0]:  # the code must not change while the checks run, or the evidence is about two different trees
        after = git_state(code_dir)
        if after != git:
            errors.append("the code changed while the checks were running (a different commit or different uncommitted "
                          "changes than at the start), so the evidence does not describe one version of the code. Re-run")

    for e in evidence:  # contact sheet path for the report
        if e["kind"] == "devices" and e.get("sheet"):
            e["sheet_path"] = os.path.join(e["base_dir"], e["sheet"])
    assign_ids(evidence)

    claims = []
    try:
        for raw in args.claim:
            claims.append(judge_claim(raw, evidence, saw=args.saw))
    except ProofError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    report = {
        "overall": None, "generated": _dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "git": _git_line(args.cwd or os.getcwd()),
        "claims": claims, "evidence": evidence, "saw": args.saw, "errors": errors,
        "not_verified": args.not_verified + auto_not_verified(evidence, args.saw, args.links)
        + ([] if git[0] else ["Which version of the code was checked: the git state is unknown here (not a git repository, git "
                              "missing or failing, or no commit yet), so these results cannot be tied to a commit."]),
    }
    report["overall"] = overall_verdict(claims, evidence)
    if errors and report["overall"] == VERIFIED:
        report["overall"] = NOT_VERIFIED
    try:
        md = render_markdown(report, out_dir)
    except ProofError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    os.makedirs(out_dir, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(md)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({k: v for k, v in report.items()}, f, indent=2, default=str)
    for c in claims:
        print(f"{c['verdict']:<12} {c['claim']}  [{', '.join(c['evidence']) or 'no evidence'}]")
    print(f"overall: {report['overall']}  ->  {out_path}")
    return exit_code_for(report["overall"])


if __name__ == "__main__":
    sys.exit(main())
