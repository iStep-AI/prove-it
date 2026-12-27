# Privacy and security

- Everything runs on your machine. Nothing is sent to iStep or any third party.
- `device_check` opens only the URLs you give it (plus same-origin links with `--links`), in a local headless Chromium.
- A `--header` value (for a protected preview) goes only to the origin of the URL you gave. `proof.py` passes it through an environment variable, not the command line.
- `--test` commands run as you typed them, as a single command with no shell (`--shell` opts in). The page checker child process gets only a short allow-list of environment variables.
- Test output in PROOF.md has obvious tokens and secrets redacted. Read it before you paste it anywhere public.
- Found a security problem? Use "Report a vulnerability" on the Security tab of this repo (private) instead of opening a public issue.
