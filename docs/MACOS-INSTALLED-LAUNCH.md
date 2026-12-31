# Test the installed macOS app by hand

## Goal

Check first launch, menu bar settings and Quit on two separate Macs using the same candidate revision.
Test `macos-x64` on Intel and `macos-arm64` on Apple Silicon, never under Rosetta.

## Prerequisites

- Use a clean disposable account on each test Mac with no credentials, provider sessions, usage data or previous installation.
- In **About This Mac**, confirm the processor or chip and note the macOS version.
- Obtain the approved normal DMG and an independently trusted record linking the full source commit to the [tag, target, filename and SHA-256](DESKTOP-NOTICES.md).
  Do not substitute a rebuild or smoke package.
- Before opening the image, type `shasum -a 256` in Terminal, add a space, drag the DMG into Terminal and press Return.
  Stop if any detail differs from the approved record.
- Never enter credentials, grant permissions, remove quarantine or bypass Gatekeeper.
  Leave monitoring off and do not click **Test connection** or **Save**.

## Steps

1. Confirm that Activity Monitor shows no **AI Usage Tracker** process.
   In Finder, copy `AI Usage Tracker.app` from the DMG to `/Applications`, then eject the image before opening the app.
2. Run `file "/Applications/AI Usage Tracker.app/Contents/MacOS/AI Usage Tracker"` in Terminal.
   Stop unless the [packaged architecture](../tools/packaging/dmg.py) is `x86_64` alone on Intel or `arm64` alone on Apple Silicon.
3. Open the installed copy once in Finder and allow 45 seconds for one **Welcome to AI Usage Tracker** window.
   In Activity Monitor, note the sole app process ID (PID) and check **Open Files and Ports** for the executable path from step 2.
4. Allow five seconds for each response in this step and the next.
   In [Welcome](../ai_usage_tracker/qtapp/dialog.py), change **Codex** > **Allowance remaining** to the other [choice](../ai_usage_tracker/qtapp/forms.py), **Session** or **Weekly**.
   Verify that the displayed value changes, then click **Cancel** and confirm the window closes while the same PID remains.
5. From the app's [menu bar item](../ai_usage_tracker/macos/__init__.py), choose **Settings…** and verify that **AI Usage Tracker Settings** opens on **General**.
   Select **About**, check that the displayed version matches the candidate, then click **Cancel** and verify the window closes.
6. Confirm the same single PID, then choose **Quit AI Usage Tracker** from the menu bar item.
   Within 10 seconds, verify that the item disappears and Activity Monitor shows neither that process nor a replacement.

## Check

Keep one text record per target with the candidate review, even if you stop early.
Omit usernames, personal paths, machine identifiers, screenshots and raw logs.

```text
Date (UTC) | macOS version | chip | target | tag | full commit | DMG filename | SHA-256
Digest match | image ejected | installed path verified | architecture | single PID throughout
Welcome seconds | value before/after | Cancel | Settings section change | About version
Quit seconds | menu item gone | process gone | PASS / FAIL / BLOCKED | step and reason
```

- **PASS** only if every check succeeds within its limit on that target.
- **FAIL** for a mismatch, duplicate instance, crash, wrong response, timeout or forced exit.
- **BLOCKED** if trust evidence, hardware, permissions, system policy or missing observations prevent a valid check.

Human observation does not establish a zero exit code or prove [internal cleanup](../ai_usage_tracker/qtapp/host.py).
It neither clears the [automated readiness requirement](../tools/packaging/installed_launch.py) nor authorizes release.

Last verified: 2026-12-31 at `e22e5e2` (source review only).
