# Security and privacy

## Report a concern privately

Contact the repository owner, @blackbxdev, through an established private channel, not an issue, pull request or public post.
Include the revision, affected component, possible impact and steps with invented inputs.
Do not attach credentials, raw logs, environment dumps, account identifiers, settings, state files, provider responses or desktop captures.
If a secret was exposed, notify its owner so they can revoke or rotate it through the provider.
Do not test or forward the secret.

## When Burnstrip connects

The [offline demo](burnstrip/demo.py) uses sample readings and temporary settings without polling real providers.
The preview can still read local icons, and clicking links in **About** can open a browser.
In normal mode, providers start disabled.
**Test connection** can contact a provider before you save; canceling cannot undo those requests.
Saving an enabled provider starts recurring checks ([desktop.py](burnstrip/desktop.py)).

- **OpenRouter:** [credentials.py](burnstrip/credentials.py) reads `OPENROUTER_API_KEY` or the selected Secret Service keyring, without falling back to the other source.
  A successful [provider check](burnstrip/providers/openrouter.py) sends the key as a bearer token in two HTTPS requests to `openrouter.ai`: `/api/v1/credits` and `/api/v1/key`.
  Testing a newly entered key uses it for that check without saving it to the keyring.
  A manually entered key goes to the keyring on Save, before preferences are written, so it may remain there even if saving preferences fails ([editor.py](burnstrip/ui/editor.py)).
- **Codex:** [codex_stdio.py](burnstrip/providers/codex_stdio.py) runs `codex app-server --listen stdio://` and requests `account/rateLimits/read`.
  The CLI manages its own sign-in and can contact its service.
  Burnstrip requests `account/rateLimits/read` and passes selected environment variables, including `HOME` and `CODEX_HOME` when set, but not `OPENROUTER_API_KEY`.

### GitHub update checks in the 1.3.2 candidate

In normal mode, the [update checker](burnstrip/updates/checker.py) sends an unauthenticated HTTPS `GET` to `https://api.github.com/repos/blackbxdev/burnstrip/releases/latest` even with both providers disabled.
GitHub sees your connection's IP address and the `Burnstrip` user agent, not credentials, provider data, installed version or tracking IDs.
Automatic checks default to 24 hours, with a 60-second startup delay when due.
Clear **Open Settings → Updates → Check automatically** and click **Save** to stop future scheduled checks.
Muting alerts does not stop requests, and **Check Now** can still contact GitHub.
The demo makes no update requests and writes no update state.

Release notes use [fixed GTK text styles](burnstrip/ui/markdown.py) for a limited Markdown subset, without active links, HTML or remote images.
**View Release** opens a GitHub page in your browser using a validated tag.
The checker neither installs software nor verifies signatures.
Only a [managed installation](docs/UPDATES.md#managed-updates) offers signed updates after explicit version confirmation.
The [downloader](burnstrip/updates/download.py) requests the selected tag's assets from github.com and optionally release-assets.githubusercontent.com without credentials.
These hosts see your IP and the requested release.
The private `~/.local/share/burnstrip-managed` directory holds the public pin or keyless policy, releases, hashes, launcher backups, progress and transaction history.
Trust starts with the independently verified bootstrap checkout, local account and user manager. Legacy installations also trust the pinned signer.
[Keyless installations](docs/UPDATES.md#keyless-opt-in) trust GitHub Actions, the protected release workflow on `main`, Sigstore's public infrastructure and pinned verifier packages. Only setup downloads those packages from GitHub and PyPI. Verification supplies a local trusted root, not one from a release. Public signing records the workflow identity and manifest digest in a transparency log even if the owner never publishes the draft.
Never use a test key or a key from release metadata to establish trust.
The [first upgrade from v1.0](docs/UPDATES.md#moving-from-v10-manually) requires a separate manual checkout of the published release.

## What stays on your computer

The [path resolver](burnstrip/paths.py) uses absolute XDG locations when set.
Keep the [installed checkout](packaging/burnstrip.service.in) in a location you trust: the user service runs code directly from it.

| Default location | Contents |
| --- | --- |
| `~/.config/burnstrip/` | `config.json` with preferences, source selections, optional workspace ID and custom icon paths; optional local defaults in `icons/` |
| `~/.local/state/burnstrip/` | Usage baselines, timestamps, key or account fingerprints and notification cooldowns |
| `~/.local/state/burnstrip/analytics.json` | [Local history](burnstrip/analytics/__init__.py): timestamps, balances, cumulative usage, session and weekly allowance percentages and hashed provider scopes |
| `~/.local/state/burnstrip/updates.json` | [Update state](burnstrip/updates/state.py): last attempt and success, retry time, cached tag and notes, notified and skipped tags, reminder time and reminded tag |
| `~/.cache/burnstrip/` | Instance lock and rendered panel images that can contain balances |

The corresponding roots are `XDG_CONFIG_HOME`, `XDG_STATE_HOME` and `XDG_CACHE_HOME`.

Analytics records accepted provider polls even if the window is closed.
It keeps one point per provider per 15-minute interval in a rolling 30-day window, ignoring expired points on load and pruning on subsequent samples.
Older data can remain on disk until the next write.
The [Analytics preview](docs/ANALYTICS.md) reads older `analytics.json` files without a migration.
It keeps the `keys`, `router` and `codex` arrays and adds an optional `router_breaks` string when it records credit adjustments.
Each character corresponds to one `router` row: `1` breaks the chart before that row and `0` adds no break.
This preserves a break even if a later poll replaces the reading in the same 15-minute interval.
Without the mask, Burnstrip can still detect adjustments visible in consecutive rows.
An invalid character or length makes saved history unavailable.
The file does not store current key limits, banked reset counts, reset schedules or forecasts.
When an accepted reading changes the key or Codex account scope, Burnstrip clears that provider's history only.
Disable providers to stop sampling, quit Burnstrip and remove `analytics.json` to clear this history.
The demo keeps its samples in memory and does not load this file.

Burnstrip [loads the bundled provider favicons from disk](burnstrip/ui/icons.py) without contacting either provider for artwork.
The [provider icon picker](burnstrip/ui/icon_picker.py) references local files by absolute path in `appearance.icon_paths`.
Paths can reveal your username or directory names in settings and tooltips.
**Reset** clears the selection on Save without deleting the source image or local default.
The [optional OpenRouter Lens import](burnstrip/migration.py) reads compatible preferences into a draft only when you choose **Import Lens settings and usage**.
Saving the draft copies missing daily and key usage baselines without importing credentials, overwriting existing usage files or changing the originals.
[Uninstalling](uninstall.sh) does not clear these directories, remove the keyring entry or sign you out of Codex.

Treat the panel, menu, Analytics charts, notification history and browser activity links as private.
The activity URL can include a workspace ID and date range.
Use [synthetic tests](CONTRIBUTING.md#run-the-tests-offline) for reproductions.

Managed migration stores normalized dependency paths and private copies of supported drop-ins (including comments) under `~/.local/share/burnstrip-managed/`. Keep backups private. The release signature does not authenticate external dependencies. Only use trusted local installations: even [preflight](docs/UPDATES.md#managed-updates) loads native panel libraries in a separate process.

Last verified: 2026-12-18 at `e9a24c9` (Analytics history).
