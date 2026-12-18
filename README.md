<img src="assets/burnstrip.png" alt="Burnstrip flame and two amber strips" width="88" height="88" align="right">

# Burnstrip

See your OpenRouter balance and remaining Codex allowance in the Linux panel without opening a dashboard.
Open the menu to check spending per minute, usage totals and reset times.

[![Linux](assets/badges/linux.svg)](#prerequisites)
[![Python 3.12+](assets/badges/python.svg)](#prerequisites)
[![GTK 3](assets/badges/gtk.svg)](#prerequisites)
[![PolyForm Shield 1.0.0](assets/badges/shield.svg)](LICENSE)
[![Offline CI runs](assets/badges/ci.svg)](https://github.com/blackbxdev/burnstrip/actions/workflows/offline.yml)

<img src="assets/showcase/panel-v1.png" width="302" alt="OpenRouter balance of $42.75 and 74% of the weekly Codex allowance remaining">

The panel, menu and settings examples show v1.0 with sample data.
The menu example omits local usage totals.
[Try the offline demo](#quickstart-try-the-offline-demo) or [install v1.0.0](#install-update-or-uninstall).

| Open the panel menu | Choose what to monitor |
| :---: | :---: |
| <img src="assets/showcase/menu-v1.png" width="390" alt="Usage menu with spending rates, allowance and reset times"> | <img src="assets/showcase/setup-v1.png" width="420" alt="First-run setup with separate OpenRouter and Codex controls"> |

## Quickstart: try the offline demo

Testing the [Analytics preview](docs/ANALYTICS.md) from this development tree?
Run `python3 -m burnstrip --demo` here and select **Open Analytics** to explore the sample readings in memory.
Provider links are disabled in demo Analytics.

These instructions target [v1.0.0](https://github.com/blackbxdev/burnstrip/tree/v1.0.0).
Use `main` for stable updates and [contribute](CONTRIBUTING.md) through the default branch, `develop`.
Once you have the [demo prerequisites](#prerequisites), clone the repository and run:

```sh
git clone --branch v1.0.0 https://github.com/blackbxdev/burnstrip.git
cd burnstrip
python3 -m burnstrip --demo
```

The demo opens a window with sample readings, not a live panel indicator.
In **Settings → Providers → Codex**, switch from weekly to session and save.
The sample allowance changes from 74% to 38%.
Quit to discard changes.
No provider account, API key or service installation is needed ([demo data](burnstrip/demo.py)).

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

Quit the demo and run `python3 -m burnstrip` from the checkout, or [install the launcher](#install-update-or-uninstall) first.
Normal mode uses the panel, not the demo window, and allows one instance per cache directory.
Both providers are off on first launch.
Enable either one in **Welcome to Burnstrip**, or leave both off and use **Open Settings → Providers** later.
**Test connection** runs a real, one-time provider check; **Save** starts regular checks for enabled providers.

### OpenRouter

Choose **keyring** and enter a key in **New key for keyring**, or choose **environment** if `OPENROUTER_API_KEY` is already available to the process starting Burnstrip.
The launcher uses a user service, which may not inherit your terminal environment.
Never paste the key into a settings file or a bug report.

The [OpenRouter adapter](burnstrip/providers/openrouter.py) reads credits and key usage every 30 seconds by default.
The strip shows the balance, not the key limit.
In 1.2 the compact menu shows the latest spending rate after two comparable readings.
The local daily total starts at the baseline time shown in the menu, not necessarily midnight.
The optional workspace ID selects the **Daily Activity** link, not a filter on the balance.

### Codex

Sign in through the Codex CLI and make sure `codex` is on Burnstrip's `PATH`.
The [adapter](burnstrip/providers/codex.py) asks the CLI app-server for rate limits every 10 minutes by default.
Choose **weekly** (7 days) or **session** (5 hours) for the percentage **remaining**.
If the CLI omits the selected window, try the other metric.
Optional credit counts are not dollars.
With **Show credits** on, the Codex menu shows banked reset credits separately from scheduled resets.
Analytics → **Overview** and **Codex** show the current count even if hidden in the menu.
Zero means none remain. A missing or invalid count or a failed refresh shows as unavailable in Analytics and removes the menu count. Burnstrip never saves this count to history.
In v1.0.0, **Show models** does not add model availability to the menu.

### Alerts and settings

The [defaults](burnstrip/config.py) highlight a current spending rate of $1/minute or more and warn at 20% and 5% Codex allowance remaining.
The strip shows one Codex window, but alerts cover both recognized windows when available.
Adjust thresholds and cooldowns under **Providers**, or mute notifications under **Notifications**.
After three consecutive failures, the affected reading shows `!` by default.
Check the provider settings and choose **Refresh Now** to retry.

Settings normally live in `~/.config/burnstrip/config.json`.
Migration from OpenRouter Lens is optional.
Choose **Import Lens settings and usage** during setup or under **General**, review the draft, then save to import missing usage baselines.
See [Security and privacy](SECURITY.md) for file locations and what stays on disk.

### Local Analytics

In the 1.4 development tree, choose **Open Analytics** in the panel menu.
Start on **Overview** to check your balance, spending, estimated runway and both Codex allowances.
Choose the last hour, 6 hours, 24 hours (default), 7 days or 30 days.
Hover over a chart or focus it and use **←** and **→** to inspect readings.
Check coverage before comparing totals: gaps do not mean zero usage.
The [history](burnstrip/analytics/__init__.py) uses accepted polls, not connection tests, and needs no extra requests.
See [OpenRouter and Codex examples](docs/ANALYTICS.md) for chart units, reset times and when forecasts appear.

![Analytics preview with synthetic data: $56.98 balance, $8.63 observed spend and 46% session allowance left](assets/showcase/analytics-overview.png)

### Update checks in the 1.3.2 candidate

In normal mode, Burnstrip checks GitHub for stable releases every 24 hours by default, even with both providers off.
The checkout shows formatted release notes and [manual upgrade instructions](docs/UPDATES.md).
For **Update & Restart**, [opt into managed updates](docs/UPDATES.md#managed-updates) from a verified checkout.
The candidate supports [keyless verification](docs/UPDATES.md#keyless-opt-in) with pinned Cosign on Linux x86-64. Existing Ed25519 users keep their pin until they explicitly migrate.
To opt out, clear **Open Settings → Updates → Check automatically** and click **Save**.
Muting notifications does not stop checks, and **Check Now** still works with automatic checks off.
Burnstrip saves the latest release notes, check times and notification choices in [local update state](SECURITY.md#what-stays-on-your-computer) (`updates.json`).
The demo skips update checks and writes no update state.

### Customize provider icons

<img src="assets/showcase/appearance-v1.png" width="700" alt="Appearance settings with provider icon previews, PNG selection and reset controls">

Open **Settings → Appearance → Provider icons** and click **Choose PNG…** next to OpenRouter or Codex.
Select a local, still PNG up to 1 MiB and 1024 × 1024 pixels, check the preview, then click **Save**.
Keep the file in place: Burnstrip saves its path, not a copy.
Turn on **Show icons** to see the icons in the panel.

To set local defaults without using the picker, place `openrouter.png` or `codex.png` in `~/.config/burnstrip/icons/` (or `$XDG_CONFIG_HOME/burnstrip/icons/` if configured).
**Reset** followed by **Save** clears that provider's custom path without deleting any files.
Burnstrip then uses the [local default or bundled provider favicon](docs/BRANDING.md#provider-icon-defaults).

## Install, update or uninstall

The [installer](install.sh) uses your existing checkout and does not install dependencies.
For an existing checkout launcher, **before quitting or reinstalling**, run the [managed migration preflight](docs/UPDATES.md#managed-updates) from a separate verified release checkout. It checks supported local Codex and Ayatana drop-ins without changing the running service. Skip this step if staying on manual updates.
Check the [panel and launcher prerequisites](#prerequisites) and run it as your desktop user, without `sudo`.
If you already cloned v1.0.0 for the demo, quit Burnstrip and run only `./install.sh` from that checkout.
For a fresh **v1.0.0** install:

```sh
git clone --branch v1.0.0 https://github.com/blackbxdev/burnstrip.git burnstrip-1.0.0
cd burnstrip-1.0.0
./install.sh
```

Keep the checkout in place: the [user service](packaging/burnstrip.service.in) runs `python3 -m burnstrip` from that directory.
The installer writes the [launcher](packaging/burnstrip.desktop) and service files and reloads the user manager without starting the app or enabling login startup.
Open **Burnstrip** from the application menu, then use **Open Settings → General → Start at login** if desired.
If only terminal startup works, check that the service can find Python, its desktop dependencies and any enabled provider tools.

v1.0.0 has no update checker.
Follow the [manual upgrade steps](docs/UPDATES.md#moving-from-v10-manually) only after the target stable release is published.
To stay on v1.0.0, skip the following update commands.
To move to the latest `main`, choose **Quit**, run these commands from a clean checkout and reopen the launcher:

```sh
git fetch origin main
git switch main
git pull --ff-only origin main
./install.sh
```

To remove the launcher, **quit Burnstrip first**, then run `./uninstall.sh`.
The [uninstaller](uninstall.sh) disables the unit and removes it and the launcher without stopping a running process.
It leaves the checkout, settings, usage state, cache, keyring entry and any existing Lens installation alone.

## Development and support

See [Contributing](CONTRIBUTING.md) for isolated tests and a provider example, [Architecture](docs/ARCHITECTURE.md) for the polling flow and [Design](docs/DESIGN.md) for the strip layout.
Only @blackbxdev merges pull requests, always manually, never through automation.
Report ordinary bugs with synthetic steps and [report sensitive issues privately](SECURITY.md).

## License

Burnstrip is source-available under [PolyForm Shield 1.0.0](LICENSE), not an OSI-approved open source license.
You can use Burnstrip personally or internally at work, for example to monitor your team's spending.
Using Burnstrip to provide a competing product or service requires separate permission, even if you offer it for free, unless a license exception applies.
Competition includes competing with Burnstrip or with products the licensor or its affiliates provide using Burnstrip.
See [LICENSE](LICENSE) for the full terms, including notice requirements and exceptions for new and discontinued products.
For permission requests, use the author link in **Settings → About**.
The bundled OpenRouter and Codex favicons belong to OpenRouter and OpenAI, respectively.
Their inclusion does not imply endorsement or grant rights to the artwork.
See [Artwork and credits](docs/BRANDING.md) for details.

Last verified: 2026-12-18 at `e9a24c9` (Analytics preview); install examples still target `v1.0.0`.
