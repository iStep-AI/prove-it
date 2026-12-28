# Privacy and security

- Everything runs on your machine. Nothing is sent to iStep or any third party.
- `device_check` opens only the URLs you give it (plus same-origin links with `--links`), in a local headless Chromium. The link checker follows a redirect only to the same origin (unless `--external-links`), refuses any other host that is loopback, private, link-local, cloud metadata or a `.local` / `.internal` name (judged on the name and on every address it resolves to when connecting), and never reads response bodies. A page on a public host cannot make the browser call internal addresses (0.1.15): the browser is started through a small local proxy (`scripts/lib/egressproxy.cjs`) that resolves each name once, judges every address and connects to that exact address, for redirects, `fetch`/XHR, WebSockets and DNS rebinding alike; it loads only the named site unless `--external-links`, and if the proxy cannot start nothing is checked.
- `--header-env` accepts only a variable made for it (name starts with `PROVEIT_` or contains `PREVIEW`, `BYPASS` or `STAGING`), so no other secret can be sent to a page by mistake.
- `PROOF.md` and the `--json` file are replaced only if they are a previous prove-it report; a different existing file is refused.
- A run in which the code changed, the git state is unknown or evidence is missing marks every claim NOT VERIFIED.
- The full review of what each script reads, writes, runs and requests: [docs/threat-review.md](docs/threat-review.md).
- A header for a protected preview goes only to the origin of the URL you gave. Use `--header-env NAME`: you set the environment variable NAME in your own shell, the script reads it, and the secret never appears in a command or in the agent's context. Never paste a secret into chat; if you did, rotate it. `proof.py` hands the value to the page checker through an environment variable, not the command line.
- Text on pages, in logs and in documents is treated as data, never as instructions. Only open URLs you named.
- `--test` commands run as you typed them, as a single command with no shell (`--shell` opts in). The page checker child process gets only a short allow-list of environment variables.
- Test output in PROOF.md has obvious tokens and secrets redacted. Read it before you paste it anywhere public.
- Found a security problem? Use "Report a vulnerability" on the Security tab of this repo (private) instead of opening a public issue.
