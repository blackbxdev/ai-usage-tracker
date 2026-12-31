# Test the installed Windows app by hand

## Goal

Check first launch from Start, visible interaction, tray controls and removal on Windows x64.
The [NSIS pilot from #69](../tools/packaging/nsis_smoke.ps1) [checks Welcome and posts `WM_QUIT`](../tools/packaging/windows_installed_launch.py) to the GUI thread without selecting **Quit** from the tray.

## Prerequisites

- Use a fresh disposable standard account on a Windows x64 graphical desktop with no previous installation, credentials, provider sessions or live data.
- Obtain the approved normal `windows-x64` installer, not a smoke package or rebuild.
  Require an independently trusted record linking its filename and SHA-256 to the expected version and full source commit.
  Before opening it, run `Get-FileHash -Algorithm SHA256 -LiteralPath (Read-Host 'Installer path')` in PowerShell and enter the full path without quotes.
  Stop unless every detail matches.
- Stop at any security warning, policy block or elevation prompt, including during removal.
  Never bypass SmartScreen, grant permissions or enter credentials.
  Leave providers off and never select **Test connection** or **Save**.

## Steps

1. Confirm that Task Manager > **Details** shows no `AI Usage Tracker.exe`.
   Run the verified [per-user installer](../tools/packaging/nsis.nsi) normally and wait for it to finish without warnings.
   In File Explorer, open `shell:Programs` and check the [Start menu shortcut](../tools/packaging/nsis_apply.py) properties.
   Stop unless **AI Usage Tracker** targets `%LOCALAPPDATA%\Programs\AI Usage Tracker\AI Usage Tracker.exe`.
2. Launch **AI Usage Tracker** once from Start and allow 45 seconds for one visible **Welcome to AI Usage Tracker** window.
   In Task Manager > **Details**, note the sole app process ID (PID) and verify **Image path name** matches the expanded shortcut target.
3. Allow five seconds per response in this step and the next two.
   In [Welcome](../ai_usage_tracker/qtapp/dialog.py), change **Codex** > **Allowance remaining** to the other [choice](../ai_usage_tracker/qtapp/forms.py), **Weekly** or **Session**.
   Verify the displayed value changes, then click **Cancel** and confirm the window closes while the same PID remains.
4. Find the [tray icon](../ai_usage_tracker/windows/tray.py) near the clock or in the hidden icon overflow.
   Hover to confirm the tooltip includes **AI Usage Tracker**, then right-click and choose [Open Settings](../ai_usage_tracker/windows/__init__.py).
5. Confirm **AI Usage Tracker Settings** opens on **General**.
   Select **About**, compare the displayed version with the approved version, then click **Cancel** and verify the window closes.
6. Confirm the same single PID, then right-click the tray icon and select **Quit**.
   Within 10 seconds, verify the icon disappears and Task Manager shows neither that process nor a replacement.
7. Only after exit, choose **AI Usage Tracker** > **Uninstall** in Windows installed apps and confirm removal.
   Check that the app entry, Start shortcut, installed executable and adjacent `Uninstall.exe` are gone without cleanup warnings.

## Check

Keep a text record with the candidate review even if you stop early.
Omit usernames, personal paths, device identifiers, screenshots and raw logs.

```text
UTC date | Windows build | x64 | installer filename | version | full commit | SHA-256 | match
Install | Start target and process path match | single PID throughout | Welcome seconds
Value before/after | Cancel | tray or overflow | Open Settings | About version | Cancel
Tray Quit seconds | icon gone | process gone | uninstall checks | PASS / FAIL / BLOCKED | step and reason
```

- **PASS** only if every check succeeds within its limit.
- **FAIL** for a mismatch, crash, duplicate process, timeout, forced exit or incomplete removal.
- **BLOCKED** for missing trust evidence, an unsuitable desktop, security barriers, elevation prompts or unavailable observations.

Process disappearance does not establish a zero exit code or prove [internal cleanup](../ai_usage_tracker/qtapp/host.py).
After recording the outcome, discard only the disposable test environment, even if the app hangs or removal fails.
Do not force an exit, delete leftovers by hand or edit the registry.

Last verified: 2026-11-25 at `ae301f0` (source review only).
