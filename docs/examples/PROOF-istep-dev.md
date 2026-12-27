# PROOF: NOT VERIFIED

Generated 2026-12-26 23:50 by prove-it 0.1.0. Code at commit 3ac9560 (uncommitted changes present).

## Claims

### VERIFIED: proof.py and device_check unit tests pass
- Needs: tests (tagged)
- Evidence: T1
- Why: all required evidence passed

### VERIFIED: istep.dev loads on phone, tablet and desktop with no horizontal overflow and no first-party JS errors
- Needs: devices (tagged)
- Evidence: D1
- Why: D1 has 6 device warning(s)

### VERIFIED: the istep.dev hero headline and the Book a free call button are on the page at every size
- Needs: text (tagged)
- Evidence: X1
- Why: all required evidence passed

### VERIFIED: same-origin links on istep.dev are not broken
- Needs: links (tagged)
- Evidence: L1
- Why: all required evidence passed

### NOT VERIFIED: istep.dev is fully accessible and has perfect SEO
- Needs: not stated (unscoped: the claim does not say what proves it (tag it [tests], [devices], [text] or [links]))
- Evidence: none
- Why: unscoped: the claim does not say what proves it (tag it [tests], [devices], [text] or [links])

## Tests run

### T1: PASSED
- Command: `python3 -m unittest discover tests`
- Exit code: 0 (exit code 0), 20.8s, in `.`
- Last lines of output:

```
................................................
----------------------------------------------------------------------
Ran 48 tests in 19.992s
OK
```

## Page on devices: https://istep.dev (D1: PASSED)

6 devices loaded the page with no blocking problems. Checked 2026-12-27T04:46:46.685Z.

![contact sheet, all devices side by side](../demo.png)

| Device | Viewport | HTTP | Load | JS errors | Overflow | Small taps | Verdict |
|---|---|---|---|---|---|---|---|
| iPhone 15 | 393x659 | 200 | 240 ms | 0 | none | 7 | WARN |
| iPhone 15 Pro Max | 430x739 | 200 | 170 ms | 0 | none | 7 | WARN |
| iPad portrait | 834x1194 | 200 | 205 ms | 0 | none | 7 | WARN |
| iPad landscape | 1194x834 | 200 | 202 ms | 0 | none | 7 | WARN |
| Pixel 7 | 412x839 | 200 | 158 ms | 0 | none | 7 | WARN |
| Desktop 1440 | 1440x900 | 200 | 219 ms | 0 | none | n/a | WARN |

- warn (all devices): 1 third-party request(s) failed (could be a local blocker): GET https://static.cloudflareinsights.com/beacon.min.js/vce701823e78c4301a35b7e07294d87301792088814092 (net::ERR_NAME_NO
- warn (iPhone 15, iPhone 15 Pro Max, iPad portrait, iPad landscape, Pixel 7): 7 tap target(s) under 44px: iStep, Example 1, Example 2, Example 3


## Text on the page (X1: PASSED)

https://istep.dev: 2 expected text(s) found on every device.

## Links (L1: PASSED)

https://istep.dev: 21 links OK.

## What I saw in the screenshots

- Viewed contact-sheet.png: the hero (Everyday problems. Engineered away.) and the Book a free call button are fully visible on all six sizes; no clipped text. The Chat with Gavin bubble overlaps the Call Gavin button at phone sizes.

## NOT verified

- Accessibility (screen reader, contrast) and SEO were not checked at all.
- Tests that mock external services (payments, email, AI, shipping, other APIs) do not prove those services work. Run one real call before claiming an integration works.
- Devices are emulated with Chromium. Real iOS Safari and Android Chrome were not used.
- Only the URLs listed above were loaded. Logged-in screens and multi-step flows were not exercised unless listed.
