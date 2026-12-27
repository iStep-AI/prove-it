# PROOF: FAILED

Generated 2026-12-26 23:49 by prove-it 0.1.0. Code at commit 77e985a (uncommitted changes present).

## Claims

### FAILED: the bakery page fits on a phone and a tablet
- Needs: devices (tagged)
- Evidence: D1
- Why: D1 devices: 5 of 6 devices failed

### VERIFIED: the Order now button is on the page
- Needs: text (tagged)
- Evidence: X1
- Why: all required evidence passed

### FAILED: every link on the page works
- Needs: links (tagged)
- Evidence: L1
- Why: L1 links: 1 of 2 links broken

## Page on devices: http://127.0.0.1:57202/ (D1: FAILED)

5 of 6 devices failed. Checked 2026-12-27T04:49:06.199Z.

![contact sheet, all devices side by side](buggy-page-contact-sheet.png)

| Device | Viewport | HTTP | Load | JS errors | Overflow | Small taps | Verdict |
|---|---|---|---|---|---|---|---|
| iPhone 15 | 393x659 | 200 | 68 ms | 0 | +863px | 1 | FAIL |
| iPhone 15 Pro Max | 430x739 | 200 | 8 ms | 0 | +827px | 1 | FAIL |
| iPad portrait | 834x1194 | 200 | 12 ms | 0 | +422px | 1 | FAIL |
| iPad landscape | 1194x834 | 200 | 11 ms | 0 | +63px | 1 | FAIL |
| Pixel 7 | 412x839 | 200 | 8 ms | 0 | +844px | 1 | FAIL |
| Desktop 1440 | 1440x900 | 200 | 16 ms | 0 | none | n/a | PASS |

- FAIL (iPhone 15): page is 863px wider than the 393px screen (horizontal scroll)
- FAIL (iPhone 15, iPhone 15 Pro Max, iPad portrait, iPad landscape, Pixel 7): 1 element(s) cut off at the right edge: div.promo (1240px wide)
- FAIL (iPhone 15 Pro Max): page is 827px wider than the 430px screen (horizontal scroll)
- FAIL (iPad portrait): page is 422px wider than the 834px screen (horizontal scroll)
- FAIL (iPad landscape): page is 63px wider than the 1194px screen (horizontal scroll)
- FAIL (Pixel 7): page is 844px wider than the 412px screen (horizontal scroll)
- warn (iPhone 15, iPhone 15 Pro Max, iPad portrait, iPad landscape, Pixel 7): 1 tap target(s) under 44px: Allergy info


## Text on the page (X1: PASSED)

http://127.0.0.1:57202/: 1 expected text(s) found on every device.

## Links (L1: FAILED)

http://127.0.0.1:57202/: 1 of 2 links broken.
- broken: 404 http://127.0.0.1:57202/missing-page.html

## NOT verified

- No tests were run for this change.
- Devices are emulated with Chromium. Real iOS Safari and Android Chrome were not used.
- Only the URLs listed above were loaded. Logged-in screens and multi-step flows were not exercised unless listed.
- Nobody has recorded looking at the screenshots yet. This tool measures layout and errors; it cannot judge whether the page looks right.
