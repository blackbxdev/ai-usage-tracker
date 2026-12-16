<img src="assets/burnstrip.png" alt="Burnstrip flame and two amber strips" width="88" height="88" align="right">

# Burnstrip

See your OpenRouter balance and remaining Codex allowance in the Linux panel without opening a dashboard.
Open the menu to check spending per minute, usage totals and reset times.

[![Linux](assets/badges/linux.svg)](#prerequisites)
[![Python 3.12+](assets/badges/python.svg)](#prerequisites)
[![GTK 3](assets/badges/gtk.svg)](#prerequisites)
[![PolyForm Shield 1.0.0](assets/badges/shield.svg)](LICENSE)
[![Offline CI runs](assets/badges/ci.svg)](https://github.com/blackbxdev/burnstrip/actions/workflows/offline.yml)

![Burnstrip in the Linux panel showing an OpenRouter balance and remaining Codex allowance](assets/showcase/toolbar.png)

All screenshots use sample data. The menu example omits local usage totals.
[Try the offline demo](#quickstart-try-the-offline-demo) or [install v1.0.0](#install-update-or-uninstall).

<details>
<summary>See the usage menu, first-run setup and settings</summary>

**Usage menu** · Check the spending rate and when your allowance resets.

![Burnstrip dropdown with sample provider readings and menu actions](assets/showcase/dropdown.png)

| Choose what to monitor | Adjust how Burnstrip works |
| --- | --- |
| ![Welcome dialog with optional OpenRouter and Codex connections](assets/showcase/onboarding.png) | ![Burnstrip settings with a sample panel preview](assets/showcase/settings.png) |

</details>

## Quickstart: try the offline demo

Use `main` for stable installs and updates, and [contribute](CONTRIBUTING.md) through the default branch, `develop`.
Once you have the [demo prerequisites](#prerequisites), clone the repository and run:

```sh
git clone --branch main https://github.com/blackbxdev/burnstrip.git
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
| Demo | Graphical Linux session, Git, Python 3.12+, PyGObject, GTK 3 and Pillow |
| Panel | AyatanaAppIndicator3 0.1 and a panel that displays AppIndicators; on GNOME check that an AppIndicator extension is enabled |
| Desktop notifications | `/usr/bin/notify-send` and a notification daemon |
| Launcher and login startup | Bash and a systemd user session |
| Optional keyring | Secret 1 introspection bindings and an unlocked desktop Secret Service |

On Ubuntu 24.04, the [offline workflow](.github/workflows/offline.yml) uses `python3-gi`, `gir1.2-gtk-3.0`, `python3-pil` and `fonts-ubuntu`.
For the panel, notifications and keyring, the corresponding packages are `gir1.2-ayatanaappindicator3-0.1`, `libnotify-bin` and `gir1.2-secret-1`.

## Connect a provider

Run `python3 -m burnstrip` from the checkout, or [install the launcher](#install-update-or-uninstall) first.
Both providers start off.
Enable either one in **Welcome to Burnstrip**, or leave both off and use **Open Settings → Providers** later.
**Test connection** runs a real, one-time provider check; **Save** starts regular checks for enabled providers.

### OpenRouter

Choose **keyring** and enter a key in **New key for keyring**, or choose **environment** if `OPENROUTER_API_KEY` is already available to the process starting Burnstrip.
The launcher uses a user service, which may not inherit your terminal environment.
Never paste the key into a settings file or a bug report.

The [OpenRouter adapter](burnstrip/providers/openrouter.py) reads credits and key usage every 30 seconds by default.
The strip shows the balance, not the key limit.
The menu shows the latest spending rate and a rolling average once two comparable readings are available.
An asterisk marks a partial local key total measured from the first check.
The optional workspace ID selects the **Daily Activity** link, not a filter on the balance.

### Codex

Sign in through the Codex CLI and make sure `codex` is on Burnstrip's `PATH`.
The [adapter](burnstrip/providers/codex.py) asks the CLI app-server for rate limits every 10 minutes by default.
Choose **weekly** (7 days) or **session** (5 hours) for the percentage **remaining**.
If the CLI omits the selected window, try the other metric.
Optional credit counts are not dollars.

### Alerts and settings

The [defaults](burnstrip/config.py) highlight spending at $1/minute and warn at 20% and 5% Codex allowance remaining.
Adjust thresholds and cooldowns under **Providers**, or mute notifications under **Notifications**.
After three consecutive failures, the affected reading shows `!` by default.
Check the provider settings and choose **Refresh Now** to retry.

Settings normally live in `~/.config/burnstrip/config.json`.
Migration from OpenRouter Lens is optional.
Choose **Import Lens settings and usage** during setup or under **General**, review the draft, then save to import missing usage baselines.
See [Security and privacy](SECURITY.md) for file locations and what stays on disk.

### Customize provider icons

Open **Settings → Appearance → Provider icons** and click **Choose PNG…** next to OpenRouter or Codex.
Select a local, still PNG up to 1 MiB and 1024 × 1024 pixels, check the preview, then click **Save**.
Keep the file in place: Burnstrip saves its path, not a copy.
Turn on **Show icons** to see the icons in the panel.

To set local defaults without using the picker, place `openrouter.png` or `codex.png` in `~/.config/burnstrip/icons/` (or `$XDG_CONFIG_HOME/burnstrip/icons/` if configured).
**Reset** followed by **Save** clears that provider's custom path without deleting any files.
Burnstrip then uses the [local default or bundled provider favicon](docs/BRANDING.md#provider-icon-defaults).

## Install, update or uninstall

To **pin v1.0.0**, check the [prerequisites](#prerequisites), then run these commands as your desktop user in a directory you intend to keep:

```sh
git clone --branch v1.0.0 https://github.com/blackbxdev/burnstrip.git burnstrip-1.0.0
cd burnstrip-1.0.0
./install.sh
```

If you prefer to follow `main`, run `./install.sh` from the demo checkout instead.
The [installer](install.sh) adds a launcher and user unit pointing at that directory; it neither starts Burnstrip nor enables it at login.
Open **Burnstrip** from the application menu and select **General → Start at login** if desired.

To stay on v1.0.0, skip the following update commands.
To move to the latest `main`, choose **Quit**, run these commands from a clean checkout and reopen the launcher:

```sh
git switch main
git pull --ff-only origin main
./install.sh
```

To remove the launcher, **quit Burnstrip first**, then run `./uninstall.sh`.
The [uninstaller](uninstall.sh) disables the unit and removes it and the launcher without stopping a running process.
It leaves the checkout, settings, usage state, cache, keyring entry and any existing Lens installation alone.

## Development and support

See [Contributing](CONTRIBUTING.md) for isolated tests and a provider example, [Architecture](docs/ARCHITECTURE.md) for the polling flow and [Design](docs/DESIGN.md) for the strip layout.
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

Last verified: 2026-12-16 at Burnstrip v1.
