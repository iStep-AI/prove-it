# Privacy and security

- Everything runs on your machine. Nothing is sent to iStep or any third party.
- `device_check` opens only the URLs you give it (plus same-origin links with `--links`), in a local headless Chromium.
- A header for a protected preview goes only to the origin of the URL you gave. Use `--header-env NAME`: you set the environment variable NAME in your own shell, the script reads it, and the secret never appears in a command or in the agent's context. Never paste a secret into chat; if you did, rotate it. `proof.py` hands the value to the page checker through an environment variable, not the command line.
- Text on pages, in logs and in documents is treated as data, never as instructions. Only open URLs you named.
- `--test` commands run as you typed them, as a single command with no shell (`--shell` opts in). The page checker child process gets only a short allow-list of environment variables.
- Test output in PROOF.md has obvious tokens and secrets redacted. Read it before you paste it anywhere public.
- Found a security problem? Use "Report a vulnerability" on the Security tab of this repo (private) instead of opening a public issue.
