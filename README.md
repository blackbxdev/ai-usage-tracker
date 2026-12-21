<img src="assets/ai-usage-tracker.png" alt="AI Usage Tracker usage gauge" width="88" height="88" align="right">

# AI Usage Tracker

See your OpenRouter balance and remaining Codex and Claude allowances in the Linux panel without opening a dashboard.
Open the menu to check spending per minute, usage totals and reset times.

[![Linux](assets/badges/linux.svg)](#prerequisites)
[![Python 3.12+](assets/badges/python.svg)](#prerequisites)
[![GTK 3](assets/badges/gtk.svg)](#prerequisites)
[![PolyForm Shield 1.0.0](assets/badges/shield.svg)](LICENSE)
[![Offline CI runs](assets/badges/ci.svg)](https://github.com/blackbxdev/ai-usage-tracker/actions/workflows/offline.yml)

<img src="assets/showcase/panel-v1.png" width="302" alt="OpenRouter balance of $42.75 and 74% of the weekly Codex allowance remaining">

The panel, menu and settings examples use sample data from an earlier interface.
The menu example omits local usage totals.
[Try the offline demo](#quickstart-try-the-offline-demo) or [install from main](#install-update-or-uninstall).

| Open the panel menu | Choose what to monitor |
| :---: | :---: |
| <img src="assets/showcase/menu-v1.png" width="390" alt="Usage menu with spending rates, allowance and reset times"> | <img src="assets/showcase/setup-v1.png" width="420" alt="First-run setup with separate OpenRouter and Codex controls"> |

## Quickstart: try the offline demo

Use `main` for stable updates and [contribute](CONTRIBUTING.md) through the default branch, `develop`.
Once you have the [demo prerequisites](#prerequisites), clone the repository and run:

```sh
git clone --branch main https://github.com/blackbxdev/ai-usage-tracker.git
cd ai-usage-tracker
python3 -m ai_usage_tracker --demo
```

The demo opens a window with sample readings, not a live panel indicator.
In **Settings → Providers → Codex**, switch from weekly to session and save.
The sample allowance changes from 74% to 38%.
Quit to discard changes.
No provider account, API key or service installation is needed ([demo data](ai_usage_tracker/demo.py)).

### Prerequisites

| Use | What you need |
| --- | --- |
| Demo | Graphical Linux session, Git for cloning, Python 3.12+, PyGObject, GTK 3 and Pillow |
| Panel | AyatanaAppIndicator3 0.1 and a panel that displays AppIndicators; on GNOME check that an AppIndicator extension is enabled |
| Desktop notifications | `/usr/bin/notify-send` and a notification daemon |
| Launcher and login startup | Bash and a systemd user session |
| Optional keyring | Secret 1 introspection bindings and an unlocked desktop Secret Service |

On Ubuntu 24.04, the [offline workflow](.github/workflows/offline.yml) uses `python3-gi`, `gir1.2-gtk-3.0`, `python3-pil` and `fonts-ubuntu`.
For the panel, notifications and keyring, the corresponding packages are `gir1.2-ayatanaappindicator3-0.1`, `libnotify-bin` and `gir1.2-secret-1`.

## Connect a provider

Quit the demo and run `python3 -m ai_usage_tracker` from the checkout, or [install the launcher](#install-update-or-uninstall) first.
Normal mode uses the panel, not the demo window, and allows one instance per cache directory.
All providers are off on first launch.
Enable the ones you want in **Welcome to AI Usage Tracker**, or use **Open Settings → Providers** later.
**Test connection** runs a real, one-time provider check; **Save** starts regular checks for enabled providers.

### OpenRouter

Choose **keyring** and enter a key in **New key for keyring**, or choose **environment** if `OPENROUTER_API_KEY` is already available to the process starting AI Usage Tracker.
The launcher uses a user service, which may not inherit your terminal environment.
Never paste the key into a settings file or a bug report.

The [OpenRouter adapter](ai_usage_tracker/providers/openrouter.py) reads credits and key usage every 30 seconds by default.
The strip shows the balance, not the key limit.
The compact menu shows the latest spending rate after two comparable readings.
The local daily total starts at the baseline time shown in the menu, not necessarily midnight.
The optional workspace ID selects the **Daily Activity** link, not a filter on the balance.

### Codex

Sign in through the Codex CLI and make sure `codex` is on AI Usage Tracker's `PATH`.
The [adapter](ai_usage_tracker/providers/codex.py) asks the CLI app-server for rate limits every 10 minutes by default.
Choose **weekly** (7 days) or **session** (5 hours) for the percentage **remaining**.
If the CLI omits the selected window, try the other metric.
Optional credit counts are not dollars.
With **Show credits** on, the Codex menu shows banked reset credits separately from scheduled resets.
Analytics → **Overview** and **Codex** show the current count even if hidden in the menu.
Zero means none remain. A missing or invalid count or a failed refresh shows as unavailable in Analytics and removes the menu count. AI Usage Tracker never saves this count to history.

### Claude subscription

Claude monitoring and its alerts are off by default, including on upgrades.
Sign in through [Claude Code](https://code.claude.com/docs/en/cli-reference) with your subscription, not Console API billing.
The tracker never needs your credentials.

1. In Welcome or **Settings → Providers → Claude**, choose **Connect Claude Code**.
2. Choose **Connect** to allow the tracker to update your local [status line](https://code.claude.com/docs/en/statusline) and start monitoring immediately.
   No separate Save is needed, and Cancel in the main window discards only pending edits.
3. Send a message in Claude Code and check **Analytics → Claude** after the response.
   If the tracker is still waiting, reopen Claude Code and check that both apps use the same user and configuration and state directories.

[Connection setup](ai_usage_tracker/claude_setup.py) changes only `statusLine` in your Claude Code user settings, normally `~/.claude/settings.json`.
It keeps your existing display by passing the same input to the original command using Bash and GNU `tee`.
If you already added forwarding inside your own script in v2.1, select **My custom status line already sends usage to this tracker** to leave it unchanged.
The tracker recognizes its original direct command automatically at the same installation location.
Disconnect before moving a checkout or uninstalling.
Managed upgrades use the stable `current` link.

The [helper](ai_usage_tracker/providers/claude.py) accepts up to 64 KiB on stdin and ignores `spend_limit`, session and workspace data.
Only valid 5-hour and 7-day percentages, reset times and the local observation time go to `claude.json` in `$XDG_STATE_HOME/ai-usage-tracker` (normally `~/.local/state/ai-usage-tracker`).
The panel checks that file every 15 seconds by default, without sending requests.
Refresh cannot force a new response.
The observation time tracks the last change to the available quota windows, percentages or reset times.
If Claude Code sends the same limits again, the helper still prints them but does not refresh the timestamp or add history.
The selected window shows `--%` while waiting, if missing, after its reset or after 15 minutes without a change, even if you keep working.
The menu shows local times and labels stale values.
[Claude history](ai_usage_tracker/analytics/claude.py) keeps up to 2,000 observations from the last 30 days on save in `claude-history.json` and shows the latest 100 in range.
Optional alerts check both windows and suppress repeats for the same reset.
The history file stores active low-quota reset times separately from observations so suppression survives restarts and removal of older rows.

Choose **Disconnect** to stop monitoring immediately and undo the tracker's status line changes when safe.
If removing the status line would discard your edits, the tracker offers to leave it unchanged.
Claude Code may still run the helper, but it ignores new usage while monitoring is off.
Finish editing Claude Code settings before connecting or disconnecting.
The tracker checks for changes after staging each replacement, including during rollback, but another app can still write between the final check and replacement or removal.
The two apps' settings are saved separately.
The tracker leaves your own scripts and local history in place.
Before switching accounts, close Claude Code sessions, disconnect and quit the tracker.
Move both Claude state files to a private backup location so history and alerts do not mix: the tracker cannot identify accounts.
Switch accounts in Claude Code, then reconnect.

### Alerts and settings

The [defaults](ai_usage_tracker/config.py) highlight a current spending rate of $1/minute or more and warn at 20% and 5% Codex allowance remaining.
The strip shows one Codex window, but alerts cover both recognized windows when available.
Adjust thresholds and cooldowns under **Providers**, or mute notifications under **Notifications**.
After three consecutive failures, the affected reading shows `!` by default.
Check the provider settings and choose **Refresh Now** to retry.

Settings normally live in `~/.config/ai-usage-tracker/config.json`.
Migration from OpenRouter Lens is optional.
Choose **Import Lens settings and usage** during setup or under **General**, review the draft, then save to import missing usage baselines.
See [Security and privacy](SECURITY.md) for file locations and what stays on disk.

### Local Analytics

Choose **Open Analytics** in the panel menu.
Start on **Overview** to check your balance, spending, estimated runway and both Codex allowances.
Choose the last hour, 6 hours, 24 hours (default), 7 days or 30 days.
Hover over a chart or focus it and use **←** and **→** to inspect readings.
Check coverage before comparing totals: gaps do not mean zero usage.
The [history](ai_usage_tracker/analytics/__init__.py) uses accepted polls, not connection tests, and needs no extra requests.
See [OpenRouter and Codex examples](docs/ANALYTICS.md) for chart units, reset times and when forecasts appear.

![Analytics preview with synthetic data: $56.98 balance, $8.63 observed spend and 46% session allowance left](assets/showcase/analytics-overview.png)

### Update checks

In normal mode, AI Usage Tracker checks GitHub for stable releases every 24 hours by default, even with all providers off.
The checkout shows formatted release notes and [manual upgrade instructions](docs/UPDATES.md).
For **Update & Restart**, [opt into managed updates](docs/UPDATES.md#managed-updates) from a verified checkout.
[Keyless verification](docs/UPDATES.md#keyless-opt-in) uses pinned Cosign on Linux x86-64.
To opt out, clear **Open Settings → Updates → Check automatically** and click **Save**.
Muting notifications does not stop checks, and **Check Now** still works with automatic checks off.
AI Usage Tracker saves the latest release notes, check times and notification choices in [local update state](SECURITY.md#what-stays-on-your-computer) (`updates.json`).
The demo skips update checks and writes no update state.

### Customize provider icons

<img src="assets/showcase/appearance-v1.png" width="700" alt="Appearance settings with provider icon previews, PNG selection and reset controls">

Open **Settings → Appearance → Provider icons** and click **Choose PNG…** next to OpenRouter, Codex or Claude.
Select a local, still PNG up to 1 MiB and 1024 × 1024 pixels, check the preview, then click **Save**.
Keep the file in place: AI Usage Tracker saves its path, not a copy.
Turn on **Show icons** to see the icons in the panel.

To set local defaults without using the picker, place `openrouter.png`, `codex.png` or `claude.png` in `~/.config/ai-usage-tracker/icons/` (or `$XDG_CONFIG_HOME/ai-usage-tracker/icons/` if configured).
**Reset** followed by **Save** clears that provider's custom path without deleting any files.
AI Usage Tracker then uses the [local default or bundled provider favicon](docs/BRANDING.md#provider-icon-defaults).

## Install, update or uninstall

**Switching from Burnstrip?** Follow the [one-time manual switch](docs/UPDATES.md#one-time-switch-from-burnstrip) before launching the new app.

The [installer](install.sh) uses your existing checkout and does not install dependencies.
Check the [panel and launcher prerequisites](#prerequisites) and run it as your desktop user, without `sudo`.
If you cloned `main` for the demo, quit and run `./install.sh` from that checkout.
For a fresh installation of AI Usage Tracker 2.1.0 once it is on `main`:

```sh
git clone --branch main https://github.com/blackbxdev/ai-usage-tracker.git
cd ai-usage-tracker
./install.sh && ~/.local/bin/ai-usage-tracker --version
```

The installer links `~/.local/bin/ai-usage-tracker` to the checkout.
Add `~/.local/bin` to your `PATH` to run `ai-usage-tracker --demo` from any directory.
Use the desktop launcher instead of this checkout command for managed releases.
Keep the checkout in place: the [user service](packaging/ai-usage-tracker.service.in) runs `python3 -m ai_usage_tracker` from that directory.
The installer writes the [launcher](packaging/ai-usage-tracker.desktop) and service files and reloads the user manager without starting the app or enabling login startup.
Open **AI Usage Tracker** from the application menu, then use **Open Settings → General → Start at login** if desired.
If only terminal startup works, check that the service can find Python, its desktop dependencies and any enabled provider tools.

For manual installations only, choose **Quit**, update the clean checkout and reopen the launcher:

```sh
git fetch origin main
git switch main
git pull --ff-only origin main
./install.sh
```

The uninstaller removes the CLI link only when it points to this checkout.
To remove the launcher, **quit AI Usage Tracker first**, then run `./uninstall.sh`.
The [uninstaller](uninstall.sh) disables the unit and removes it and the launcher without stopping a running process.
It leaves the checkout, settings, usage state, cache, keyring entry and any existing Lens installation alone.

## Development and support

See [Contributing](CONTRIBUTING.md) for isolated tests and a provider example, [Architecture](docs/ARCHITECTURE.md) for the polling flow and [Design](docs/DESIGN.md) for the strip layout.
Only @blackbxdev merges pull requests, always manually, never through automation.
Report ordinary bugs with synthetic steps and [report sensitive issues privately](SECURITY.md).

## License

AI Usage Tracker is source-available under [PolyForm Shield 1.0.0](LICENSE), not an OSI-approved open source license.
You can use AI Usage Tracker personally or internally at work, for example to monitor your team's spending.
Using AI Usage Tracker to provide a competing product or service requires separate permission, even if you offer it for free, unless a license exception applies.
Competition includes competing with AI Usage Tracker or with products the licensor or its affiliates provide using AI Usage Tracker.
See [LICENSE](LICENSE) for the full terms, including notice requirements and exceptions for new and discontinued products.
For permission requests, use the author link in **Settings → About**.
The bundled OpenRouter and Codex favicons belong to OpenRouter and OpenAI, respectively.
Their inclusion does not imply endorsement or grant rights to the artwork.
See [Artwork and credits](docs/BRANDING.md) for details.

Last verified: 2026-12-19 at `2.1.0` (source).
