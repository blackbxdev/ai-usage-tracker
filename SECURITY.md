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

## What stays on your computer

The [path resolver](burnstrip/paths.py) uses absolute XDG locations when set.
Keep the [installed checkout](packaging/burnstrip.service.in) in a location you trust: the user service runs code directly from it.

| Default location | Contents |
| --- | --- |
| `~/.config/burnstrip/` | `config.json` with preferences, source selections, optional workspace ID and custom icon paths; optional local defaults in `icons/` |
| `~/.local/state/burnstrip/` | Usage baselines, timestamps, key or account fingerprints and notification cooldowns |
| `~/.cache/burnstrip/` | Instance lock and rendered panel images that can contain balances |

The corresponding roots are `XDG_CONFIG_HOME`, `XDG_STATE_HOME` and `XDG_CACHE_HOME`.

Burnstrip [loads the bundled provider favicons from disk](burnstrip/ui/icons.py) without contacting either provider for artwork.
The [provider icon picker](burnstrip/ui/icon_picker.py) references local files by absolute path in `appearance.icon_paths`.
Paths can reveal your username or directory names in settings and tooltips.
**Reset** clears the selection on Save without deleting the source image or local default.
The [optional OpenRouter Lens import](burnstrip/migration.py) reads compatible preferences into a draft only when you choose **Import Lens settings and usage**.
Saving the draft copies missing daily and key usage baselines without importing credentials, overwriting existing usage files or changing the originals.
[Uninstalling](uninstall.sh) does not clear these directories, remove the keyring entry or sign you out of Codex.

Treat the panel, menu, notification history and browser activity links as private.
The activity URL can include a workspace ID and date range.
Use [synthetic tests](CONTRIBUTING.md#run-the-tests-offline) for reproductions.

Last verified: 2026-12-16 at `v1.0.0`.
