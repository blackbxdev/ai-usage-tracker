# Security and privacy

## Report a concern privately

Contact the repository owner, @blackbxdev, through an established private channel, not an issue, pull request or public post.
Include the revision, affected component, possible impact and steps with invented inputs.
Do not attach credentials, raw logs, environment dumps, account identifiers, settings, state files, provider responses or desktop captures.
If a secret was exposed, notify its owner so they can revoke or rotate it through the provider.
Do not test or forward the secret.

## When AI Usage Tracker connects

The [offline demo](ai_usage_tracker/demo.py) uses sample readings and temporary settings without polling real providers.
The preview can still read local icons, and clicking links in **About** can open a browser.
In normal mode, providers start disabled.
**Test connection** can contact OpenRouter or run Codex before you save; canceling cannot undo those requests.
Saving an enabled provider starts recurring checks ([desktop.py](ai_usage_tracker/desktop.py)).

- **OpenRouter:** [credentials.py](ai_usage_tracker/credentials.py) reads `OPENROUTER_API_KEY` or the selected Secret Service keyring, without falling back to the other source.
  A successful [provider check](ai_usage_tracker/providers/openrouter.py) sends the key as a bearer token in two HTTPS requests to `openrouter.ai`: `/api/v1/credits` and `/api/v1/key`.
  Testing a newly entered key uses it for that check without saving it to the keyring.
  A manually entered key goes to the keyring on Save, before preferences are written, so it may remain there even if saving preferences fails ([editor.py](ai_usage_tracker/ui/editor.py)).
- **Codex:** [codex_stdio.py](ai_usage_tracker/providers/codex_stdio.py) runs `codex app-server --listen stdio://` and requests `account/rateLimits/read`.
  The CLI manages its own sign-in and can contact its service.
  AI Usage Tracker passes selected environment variables, including `HOME` and `CODEX_HOME` when set, but not `OPENROUTER_API_KEY`.

### Claude Code status line

Claude Code handles subscription sign-in.
The [local helper](ai_usage_tracker/providers/claude.py) reads status line input, not Claude credentials, and makes no network requests.
It saves only valid quota percentages, reset times and the observation time, not the raw input.
An existing [custom command](ai_usage_tracker/claude_setup.py) can still receive the full input, so review it before connecting.
Treat `settings.json` and the command it runs as private.

Confirming [connection or disconnection](README.md#claude-subscription) changes monitoring immediately, independently of **Save**.
Setup can edit `statusLine` in `~/.claude/settings.json` or `$CLAUDE_CONFIG_DIR/settings.json`.
In 2.1.2, removing group write access from eligible settings paths you own requires **Fix Permissions & Connect**.
Choose **Cancel** if anyone else needs write access or you don't trust the contents.
Restricting future writes cannot undo earlier edits.
The [permission repair](ai_usage_tracker/claude_permissions.py) removes only group write access from the listed paths, not their contents recursively.
For example, `0775` becomes `0755` on the directory and `0664` becomes `0644` on the file.
When [connection setup](ai_usage_tracker/claude_setup.py) replaces the settings file, the new file is private (`0600`).
Disconnecting or a later setup failure does not restore group write access.
Never run setup with `sudo`.

### GitHub update checks

In normal mode, the [update checker](ai_usage_tracker/updates/checker.py) sends an unauthenticated HTTPS `GET` to `https://api.github.com/repos/blackbxdev/ai-usage-tracker/releases/latest` even with all providers disabled.
GitHub sees your connection's IP address and the `AI Usage Tracker` user agent, not credentials, provider data, installed version or tracking IDs.
Automatic checks default to 24 hours, with a 60-second startup delay when due.
Clear **Open Settings → Updates → Check automatically** and click **Save** to stop future scheduled checks.
Muting alerts does not stop requests, and **Check Now** can still contact GitHub.
The demo makes no update requests and writes no update state.

Opting into [Beta](docs/UPDATES.md#try-beta-or-return-to-stable) adds a separate feed check, hourly by default.
Guided recovery setup contacts GitHub to verify the installed Stable release before replacing the recovery launcher.
Restoring the saved Stable copy works offline.
The [notes renderer](ai_usage_tracker/ui/markdown.py) does not load images, interpret HTML or visit links automatically.
Activating an underlined link opens this project's versioned README, release or comparison page in your browser, where your normal GitHub session may apply.
**View Release** opens a GitHub page in your browser using a validated tag.
The checker neither installs software nor verifies signatures.
Only a [managed installation](docs/UPDATES.md#managed-updates) offers signed updates after explicit version confirmation.
The [downloader](ai_usage_tracker/updates/download.py) requests the selected tag's assets from github.com and optionally release-assets.githubusercontent.com without credentials.
These hosts see your IP and the requested release.
The private `~/.local/share/ai-usage-tracker-managed` directory holds the public pin or keyless policy, releases, hashes, launcher backups, progress and transaction history.
Trust starts with the independently verified bootstrap checkout, local account and user manager.
Explicit Ed25519 installations also trust the pinned signer.
[Keyless installations](docs/UPDATES.md#keyless-opt-in) trust GitHub Actions, the protected release workflow on `main`, Sigstore's public infrastructure and pinned verifier packages.
Only setup downloads those packages from GitHub and PyPI.
Verification supplies a local trusted root, not one from a release.
Public signing records the workflow identity and manifest digest in a transparency log even if the owner never publishes the draft.
Never use a test key or a key from release metadata to establish trust.
[Switching from the previous product](docs/UPDATES.md#one-time-switch-from-burnstrip) requires a separate installation and fresh trust setup.

## What stays on your computer

The [path resolver](ai_usage_tracker/paths.py) uses absolute XDG locations when set.
Keep the [installed checkout](packaging/ai-usage-tracker.service.in) in a location you trust: the user service runs code directly from it.

| Default location | Contents |
| --- | --- |
| `~/.config/ai-usage-tracker/` | `config.json` with preferences, source selections, optional workspace ID and custom icon paths; optional local defaults in `icons/` |
| `~/.local/state/ai-usage-tracker/` | Usage baselines, timestamps, key or account fingerprints and notification cooldowns |
| `~/.local/state/ai-usage-tracker/analytics.json` | [Local history](ai_usage_tracker/analytics/__init__.py): timestamps, balances, cumulative usage, session and weekly allowance percentages and hashed provider scopes |
| `~/.local/state/ai-usage-tracker/claude.json` | Latest Claude observation time, usage percentages and reset times |
| `~/.local/state/ai-usage-tracker/claude-history.json` | [Claude observations](ai_usage_tracker/analytics/claude.py) and active reset times for suppressing repeat alerts |
| `~/.local/state/ai-usage-tracker/updates.json` | [Update state](ai_usage_tracker/updates/state.py): last attempt and success, retry time, cached tag and notes, notified and skipped tags, reminder time and reminded tag |
| `~/.cache/ai-usage-tracker/` | Instance lock and rendered panel images that can contain balances |

The corresponding roots are `XDG_CONFIG_HOME`, `XDG_STATE_HOME` and `XDG_CACHE_HOME`.

`analytics.json` records accepted OpenRouter and Codex polls even if the window is closed.
It keeps one point per provider per 15-minute interval in a rolling 30-day window, ignoring expired points on load and pruning on subsequent samples.
Older data can remain on disk until the next write.
The [Analytics preview](docs/ANALYTICS.md) reads older `analytics.json` files without a migration.
It keeps the `keys`, `router` and `codex` arrays and adds an optional `router_breaks` string when it records credit adjustments.
Each character corresponds to one `router` row: `1` breaks the chart before that row and `0` adds no break.
This preserves a break even if a later poll replaces the reading in the same 15-minute interval.
Without the mask, AI Usage Tracker can still detect adjustments visible in consecutive rows.
An invalid character or length makes saved history unavailable.
The file does not store current key limits, banked reset counts, reset schedules or forecasts.
When an accepted reading changes the key or Codex account scope, AI Usage Tracker clears that provider's history only.
Disable providers to stop sampling, quit AI Usage Tracker and remove `analytics.json` to clear this history.
The demo keeps its samples in memory and does not load this file.

Claude history keeps up to 2,000 observations from the past 30 days on save, without account identifiers.
While monitoring is enabled, Claude Code can update `claude.json` even when the panel app is closed.
Disconnecting stops collection but does not erase either file or your scripts.
To clear Claude history and alert suppression, close Claude Code sessions, disconnect, quit the tracker and remove both Claude state files.
Do this or [back up both files separately](README.md#disconnect-or-switch-accounts) before switching accounts.

AI Usage Tracker [loads the bundled provider favicons from disk](ai_usage_tracker/ui/icons.py) without contacting providers for artwork.
The [provider icon picker](ai_usage_tracker/ui/icon_picker.py) references local files by absolute path in `appearance.icon_paths`.
Paths can reveal your username or directory names in settings and tooltips.
**Reset** clears the selection on Save without deleting the source image or local default.
The [optional OpenRouter Lens import](ai_usage_tracker/migration.py) reads compatible preferences into a draft only when you choose **Import Lens settings and usage**.
Saving the draft copies missing daily and key usage baselines without importing credentials, overwriting existing usage files or changing the originals.
[Uninstalling](uninstall.sh) does not disconnect Claude, clear these directories, remove the keyring entry or sign you out of either CLI.

Treat the panel, menu, Analytics charts, notification history and browser activity links as private.
The activity URL can include a workspace ID and date range.
Use [synthetic tests](CONTRIBUTING.md#run-the-tests-offline) for reproductions.

Managed migration stores normalized dependency paths and private copies of supported drop-ins (including comments) under `~/.local/share/ai-usage-tracker-managed/`.
Keep backups private.
The release signature does not authenticate external dependencies.
Only use trusted local installations: even [preflight](docs/UPDATES.md#managed-updates) loads native panel libraries in a separate process.

Last verified: 2026-12-24 at `2.3.0` (candidate).
