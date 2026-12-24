# AI Usage Tracker updates

Checkout upgrades are manual.
See the [fresh install and update commands](../README.md#install-update-or-uninstall).

### What's new in v2.3.0 Stable

- The [panel menu](DESIGN.md#reading-the-grouped-menu) groups readings by provider so you can match each reset time to its allowance.
- In **Settings → Updates**, click an underlined release note link or press Tab and Enter to open a supported project page on GitHub.
- Stable stays the default and never checks the Beta feed.
  [Opt into v2.4.0 Beta previews](#try-beta-or-return-to-stable) separately if you want to test upcoming changes.
- Eligible managed keyless upgrades can [set up recovery](#refresh-a-v220-keyless-bootstrap) without changing versions and later restore the saved Stable copy offline.

### What's new in v2.2.0

- See available Codex credits rounded to whole numbers next to your remaining allowance, for example `74% · 13 cr`.
  The menu lists banked resets separately.
- Keep the panel menu open while readings refresh without losing the selected action.
- Use the new dark Settings sidebar to navigate grouped controls and preview changes before saving.
  To hide credits, open **Providers → Codex → Display**, turn off **Show credits** and save.
  [Analytics](ANALYTICS.md#codex) still shows both current counts.

### Claude Code connections in 2.1.2

Keep an existing connection when updating the same checkout or applying a managed upgrade.
The [status line command](../ai_usage_tracker/claude_setup.py) uses the checkout location for manual installs and `current` for managed releases.
Before moving a checkout, switching installation types or uninstalling, [disconnect Claude](../README.md#disconnect-or-switch-accounts) while the original installation is available.
Check any forwarding script you maintain yourself for old paths.
After switching, reconnect from the new installation and check [Claude Analytics](ANALYTICS.md#claude) after a response.
The [Claude permission prompt](../README.md#if-claude-settings-allow-group-writes) concerns Claude Code settings only, not the launcher or managed update dependencies.

## One-time switch from Burnstrip

There is no bridge release or automatic upgrade from Burnstrip.
Do not use its updater to make the switch, even if GitHub redirects the old repository.

1. Wait for any update to finish, choose **Quit** and close any terminal instance.
   If installed as a user service, run `systemctl --user disable --now burnstrip.service` and confirm it is inactive before continuing.
   Keep the old checkout, unit, drop-ins, desktop entry, keyring item and managed directory intact for rollback.
2. Make a private backup of your old config and state using the XDG roots you used to run the app.
   In Bash, with trusted absolute roots, run:

   ```bash
   (
     set -eu
     umask 077
     backup=$(mktemp -d "$HOME/tracker-backup.XXXXXXXX")
     printf 'Backup: %s\n' "$backup"
     config=${XDG_CONFIG_HOME:-$HOME/.config}
     state=${XDG_STATE_HOME:-$HOME/.local/state}
     if [[ -d $config/burnstrip ]]; then cp -aT -- "$config/burnstrip" "$backup/config"; fi
     if [[ -d $state/burnstrip ]]; then cp -aT -- "$state/burnstrip" "$backup/state"; fi
   )
   ```

   Verify the backup before proceeding, including any custom icons stored elsewhere.
   If a source is a symlink, back up its actual contents separately.
3. Follow the [fresh main install](../README.md#install-update-or-uninstall) in a new directory, but do not launch yet.
   For a clean start, skip the copy step below.
4. To retain preferences and history, copy only trusted regular files into **new, empty** directories before first launch.
   The following Bash example stops if a destination exists, including a symlink.
   If it fails, keep both sets and inspect them privately instead of merging or overwriting files.

   ```bash
   (
     set -eu
     umask 077
     config=${XDG_CONFIG_HOME:-$HOME/.config}
     state=${XDG_STATE_HOME:-$HOME/.local/state}
     mkdir -p -- "$config" "$state"
     mkdir -- "$config/ai-usage-tracker" "$state/ai-usage-tracker"
     for file in config.json daily.json key-periods.json alerts.json analytics.json; do
       root=$state
       if [[ $file == config.json ]]; then root=$config; fi
       src=$root/burnstrip/$file
       if [[ -f $src && ! -L $src ]]; then
         install -m 600 -T -- "$src" "$root/ai-usage-tracker/$file"
       fi
     done
   )
   ```

   Review copied preferences before launch: enabled providers can start polling immediately.
   Do not copy caches, locks, `updates.json`, service overrides, managed releases, bootstrap, pins, policies or verifier files.
   Set up [managed updates](#managed-updates) independently only after an authenticated new release is available.
5. Open **AI Usage Tracker** and check **Settings → Updates**, provider settings and **Open Analytics**.
   Re-enter your OpenRouter key through Settings if using the keyring: the new schema is `dev.blackbx.AIUsageTracker.OpenRouter`.
   The provider variable `OPENROUTER_API_KEY` is unchanged.
   Re-select custom PNGs or copy trusted local defaults to the [new icons directory](BRANDING.md#provider-icon-defaults).
   Check login startup separately and enable only the new service if desired.
6. For rollback, quit AI Usage Tracker, disable and stop `ai-usage-tracker.service` and reopen the original launcher with its untouched data.
   Restore its prior login setting if needed.
   Keep both histories separate and never run both apps together.

## Checking for updates

Choose **Open Settings** in the panel menu, then **Updates** in the sidebar to compare versions, see the last check and read release notes.
When an update is available, the panel menu also offers a shortcut to this page without changing the 22 px toolbar.
The [Updates page](../ai_usage_tracker/ui/updates.py) shows **Unknown** until the first successful check.
**Last checked** records the last completed attempt, including failures.
**Offline** means the check failed, not necessarily that your network is down.
Cached notes and the highest stable tag seen so far can still appear after a failure or a lower result.

| Control | Behavior |
| --- | --- |
| **Check Now** | Check once without saving preferences, even with automatic checks off, unless busy or waiting to retry. |
| **View Release** | Open the validated release page in your browser, not an installer. |
| **Skip This Version** | Hide the menu shortcut and suppress notices for this tag only. |
| **Remind Me Later** | Hide the shortcut for 24 hours and allow one reminder for this tag when notifications are enabled. |

To stop scheduled requests, clear **Check automatically** and click **Save**.
Existing configurations without an `updates` section use these [defaults](../ai_usage_tracker/config.py) in `config.json`:

| Key | Default | Effect |
| --- | --- | --- |
| `updates.automatic` | `true` | Turn off to prevent scheduled GitHub checks. |
| `updates.interval_hours` | `24` | Choose 12, 24 or 48 hours. |
| `updates.channel` | `stable` | Choose `beta` to include prereleases. |
| `updates.beta_hours` | `1` | Choose 1, 6, 12 or 24 hours independently of Stable. |
| `updates.notify` | `true` | Allow one desktop notice per newer version across restarts, subject to notification mute. |

Muting **Notify me about updates** or disabling desktop notifications does not stop checks.
Turning off automatic checks does not clear cached releases or silence their alerts.
The [controller](../ai_usage_tracker/updates/controller.py) waits at least 60 seconds after startup before checking automatically and measures the interval from the last success, including manual checks.
It runs one request at a time on a separate worker.
After failure, both manual and scheduled checks wait at least one hour, longer if GitHub requests it.
The page shows the retry time without a background error notification.

### Try Beta or return to Stable

Beta builds can crash.
Use a [keyless managed installation](#keyless-opt-in) with `updates/recovery.py` in the independent bootstrap.
If you started with v2.2.0, [refresh the bootstrap](#refresh-a-v220-keyless-bootstrap) before opting in.
Manual and Ed25519-only installations cannot install Beta.
Do not replace bootstrap files individually or install a branch checkout.

1. In **Settings → Updates**, choose **Beta**, read the warning and click **Save**.
2. Reopen **Updates** and click **Check Now** to check the saved channel.
3. Review the notes and confirm the exact tag and commit before restarting.
   Checks never install builds automatically.
   The [controller](../ai_usage_tracker/updates/controller.py) compares both feeds and offers a final release ahead of a Beta with the same version, without changing your preference.
   If Beta is unavailable or fails verification, Settings warns you separately and keeps successful Stable offers and notifications.
   Stable alone never contacts the Beta feed.
4. To stop checking Beta, select **Stable** and save.
   To also replace a running Beta immediately, choose **Return to Stable** and confirm the saved version.
   This changes the channel to Stable and can restore an older version offline.

![Synthetic Beta example showing the build, commit prefix and Return to Stable](../assets/showcase/beta-230.png)

The [managed helper](../ai_usage_tracker/updates/recovery.py) keeps the last running stable directory, its private digest and the `known-stable` tag across Beta updates.
It checks the complete tree before reuse and refuses a different downgrade target.
The [transaction](../ai_usage_tracker/updates/transaction.py) attempts to switch back to the previous build if restart readiness fails.
Preflight leaves your saved channel alone.
If a return to Stable fails or is interrupted, rollback restores the previous channel before restarting Beta, including a Stable preference you saved separately.
If Beta cannot open, run the independent bootstrap as the same desktop user with the same XDG settings:

```sh
cd "$HOME/.local/share/ai-usage-tracker-managed/bootstrap" && /usr/bin/python3 -EsB -m ai_usage_tracker.updates.recovery
```

The first command prints the exact `--restore` argument without switching.
Review the tag and repeat the Python command with that argument to confirm.
If verification fails, keep both copies and use the manual recovery instructions below.
Recovery does not migrate usage data or repair incompatible settings.

### Refresh a v2.2.0 keyless bootstrap

The [setup check](../ai_usage_tracker/updates/guided.py) requires a managed keyless Stable build whose independent launcher still lacks recovery.
The latest transaction must be a completed install, not a restore, and its target must match both the current release and the running version.
If setup is missing and recovery is unavailable, stay on Stable rather than copying files by hand.

![Synthetic Settings example showing Set Up Beta Recovery on 2.3.0 with Stable selected](../assets/showcase/stable-230.png)

1. Once v2.3.0 ships, use **Update & Restart** on managed keyless v2.2.0 to install v2.3.0 Stable directly.
2. Save any edits, then open **Settings → Updates → Set Up Beta Recovery…** from the managed launcher.
   No terminal or Git checkout is needed.
   Fresh keyless installations with recovery already in the bootstrap skip this step.
3. Check that the prompt names the installed Stable version.
   Choose **Cancel** to leave the launcher unchanged or **Set Up & Restart** to proceed.
4. After restart, check that the installed version is unchanged and the setup button is gone.
   Choose Beta separately and save to receive v2.4.0 previews.

The [independent helper](../ai_usage_tracker/updates/guided.py) runs outside the panel service.
Under the update lock, [setup](../ai_usage_tracker/updates/manage.py) requires the installed keyless policy, completed Stable journal entry, clean selected release and working dependencies.
It rebuilds the exact archive, checks the private digest, downloads that tag's Sigstore proof and verifies the canonical manifest with the pinned Stable verifier before staging.
It checks the panel PID, stops the service and requires an inactive unit before exchanging complete directories atomically.
It keeps `bootstrap-previous-*` and checks readiness for the same Stable tag under both directory locks.
On failed health checks it attempts to stop, reverse the exchange and restart with the old bootstrap.

If verification fails, check connectivity and the [pinned verifier](#keyless-opt-in) before retrying.
If interrupted, reopen the desktop launcher and check the version and setup button again.
Keep both directories and stay on Stable if setup still appears or startup fails.
Do not copy individual files or repeat migration.
Never substitute the old bootstrap while a Beta or a Beta transaction is present.

### Beta feed and owner setup

Before enabling [beta.yml](../.github/workflows/beta.yml), protect `develop` against direct pushes, require reviewed PRs and owner review of workflows, tools and packaged code, and prohibit force pushes.
Create a dedicated `beta-feed` branch with an initial empty tree, restrict updates to the publisher and disallow deletion and force pushes.
Configure a separate `beta-develop` environment restricted to `develop` only, with no secrets or tags.
Keep `release-main` and stable protections unchanged.
GitHub scopes `contents: write` to the repository, not a single branch, so enforce branch and tag rules separately.

After offline CI passes, [tools/beta.py](../tools/beta.py) checks the current push SHA against a merged PR and packages Git blobs from that SHA.
The reviewed `TARGET` is `v2.4.0`; the workflow run number supplies `N` in `v2.4.0-beta.N` only in the archive.
The [version ordering](../ai_usage_tracker/updates/versions.py) puts `.10` after `.9` and final `v2.4.0` above every `v2.4.0-beta.N`.
Packaging refuses a target at or below the source Stable version.
When opening the next minor train, review a change to `TARGET = 'v2.4.0'` and its packaging regression test together, separately from Stable versioning and publication.
The signing job alone gets OIDC permission.
Publication verifies both proofs and advances the feed with a non-forced ref update, without creating a tag or GitHub Release.
Verify the first publication against the merged SHA before inviting testers.

Beta checks also request `https://raw.githubusercontent.com/blackbxdev/ai-usage-tracker/refs/heads/beta-feed/latest.json` and use a separate `updates-beta.json` cache.
The [feed reader](../ai_usage_tracker/updates/beta.py) expects a JSON pair of base64 strings: canonical UTF-8 manifest and Sigstore bundle.
Schema 1 binds channel, repository, ref, tag, commit, size, SHA-256 and generated notes.
Installation rechecks the feed and verifies `<tag>-<commit>.tar` with its `.sigstore.json` sibling under the same pinned GitHub issuer, `beta.yml` identity, `develop` ref, push event and SHA.
If the feed changes before confirmation, check again.
**View Release** opens the commit for Beta builds.

### Stable privacy and release selection

The [checker](../ai_usage_tracker/updates/checker.py) makes only an unauthenticated HTTPS `GET` to `https://api.github.com/repos/blackbxdev/ai-usage-tracker/releases/latest`.
GitHub receives the network request even if all providers are off.
The user agent is `AI Usage Tracker`, with no installed version, credentials, tracking identifiers, provider settings or usage data in the request.
The checker uses a five-second socket timeout, rejects redirects and rejects response bodies over 256 KiB.
Demo mode omits the Updates page, makes no update requests and writes no update state or preferences.

The checker rejects drafts, prereleases and [tags](../ai_usage_tracker/updates/versions.py) outside `vMAJOR.MINOR.PATCH`, including numbers with leading zeros.
The controller compares the three numbers in order, so `v2.10.0` is newer than `v2.9.0`.
Only a newer version counts as an update.
The browser link uses `https://github.com/blackbxdev/ai-usage-tracker/releases/tag/` plus the validated tag, never a supplied URL.
The [notes renderer](../ai_usage_tracker/ui/markdown.py) styles headings, lists, emphasis and code with fixed GTK text tags.
Click an underlined link or use Tab and Enter to open it. Only this project's versioned README, release and comparison pages on GitHub can open.
Rendering notes never opens links, interprets HTML, fetches images or runs commands.

The [private cache](../ai_usage_tracker/updates/state.py) stores the last attempt, last success, tag, up to 64 KiB of notes, retry deadline, notified and skipped versions and reminder state in `$XDG_STATE_HOME/ai-usage-tracker/updates.json` (normally `~/.local/state/ai-usage-tracker/updates.json`).
AI Usage Tracker ignores malformed state and adjusts future check timestamps if the clock moves backward.
If the cache cannot be saved, choices and notification suppression may not survive a restart.
See [Security and privacy](../SECURITY.md) for existing data locations.

<a id="maintainer-checklist-for-v200"></a>

## Maintainer checklist for v2.3.0

- [ ] Confirm `VERSION = '2.3.0'` in [version.py](../ai_usage_tracker/version.py) and the expected tag `v2.3.0`.
- [ ] Check the [Beta packaging target](../tools/beta.py) separately: `v2.4.0-beta.N` must not replace the Stable version in the checkout.
- [ ] Compare the Claude connection, permission and Analytics screenshots with the candidate using synthetic data.
- [ ] Test both permission choices, custom status lines and an existing connection in a temporary home.
- [ ] Check the installed version without Git or a `.git` directory and reconcile version references, install examples and privacy disclosures with the candidate.
- [ ] Cross-review the checker, runtime, UI, tests and documentation against the same candidate.
- [ ] Use fake time and transport to test stable ordering, invalid responses, rate limits, scheduling, restart suppression, reminder expiry, mute and demo isolation.
- [ ] Run the [full offline regression suite](../CONTRIBUTING.md#run-the-tests-offline) with isolated HOME/XDG and Xvfb, including GTK with no skips.
- [ ] Inspect the complete diff for unintended files, whitespace errors, secrets and real user data.
- [ ] Require [CI](../.github/workflows/offline.yml) `unittest` for both targets and `release-source` for `main`.
- [ ] Follow [review and release](../CONTRIBUTING.md#review-and-release): feature changes target `develop`, and only this repository's `develop` can supply a release PR to `main`.
- [ ] Leave manual merges to @blackbxdev and require separate owner approval for publication.
- [ ] Before announcing availability, confirm the release tag matches the approved `main` commit and the matching GitHub release is stable, not a draft or prerelease, and selected as latest.

## Managed updates

Use a trusted, clean official checkout at an independently verified stable tag containing these tools.
The [migration](../ai_usage_tracker/updates/manage.py) checks the local tag and origin, but neither proves who created the checkout.
For a fresh installation, run `./install.sh` first.
For a running checkout launcher, leave the service in place and run the following commands from a separate verified release checkout.
Use the standard unmodified launcher, physical home and checkout paths without spaces, system Python 3.12+, `python3-cryptography`, the panel dependencies and a systemd user session with `systemd-run` and `systemctl`.

### Keyless opt-in

For Linux x86-64, review [the dependency script](../tools/verifier.sh) and [pinned SHA-256 values](../ai_usage_tracker/updates/keyless.py) in your independently authenticated checkout. Run the first command once, as your desktop user, with `curl` available. It creates a new `~/.local/share/ai-usage-tracker-verifier` directory, downloads [Cosign 3.1.6](https://github.com/sigstore/cosign/releases/tag/v3.1.6) and the [Sigstore 4.6.0 wheel](https://pypi.org/project/sigstore/4.6.0/), and checks both hashes. It doesn't install the wheel. Only its public Sigstore trusted root is read. AI Usage Tracker never installs or refreshes these files automatically.

```sh
bash tools/verifier.sh
/usr/bin/python3 -EsB -m ai_usage_tracker.updates.manage preflight --keyless
```

Run preflight before quitting. Stop on error. Keep both files private, user-owned and in place. If the directory already exists, inspect it rather than overwriting it. After a successful check, verify the published checkout and launcher as described below, save and quit, then run:

```sh
/usr/bin/python3 -EsB -m ai_usage_tracker.updates.manage migrate --keyless &&
systemctl --user start ai-usage-tracker.service
```

This stores a private `policy` instead of a `pin`. It binds the two package digests, issuer `https://token.actions.githubusercontent.com` and exact identity `https://github.com/blackbxdev/ai-usage-tracker/.github/workflows/release.yml@refs/heads/main`. Cosign checks the manifest signature, certificate chain and transparency log using that local root, with a 15-second timeout per invocation. The repository, main ref and dispatch event are required. Never substitute a root or verifier suggested by a release. A changed policy, conflicting trust files or missing verifier blocks verification. No fallback to Ed25519. If the root or tool needs replacement, review a new trusted checkout and repeat the explicit transition.


### Launcher checks and optional Ed25519 migration

**Before quitting**, check the launcher and dependencies without a pin, service changes or provider requests (append `--keyless` for the new mode):

```sh
/usr/bin/python3 -EsB -m ai_usage_tracker.updates.manage preflight
```

If this fails, keep the old app running. Check the official origin, clean exact tag and `systemctl --user show -p DropInPaths ai-usage-tracker.service`. Don't post file contents. Stay on manual updates if your setup differs. The [validator](../ai_usage_tracker/updates/dependencies.py) accepts no overrides except these optional files under `${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/ai-usage-tracker.service.d/`:

* `20-codex-path.conf`: `[Service]` followed by `Environment="PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin"`. The first local `codex` must be executable. Other supported home locations include `bin`, `.npm-global/bin`, `.local/share/pnpm`, `.cargo/bin` and `.nvm/versions/node/v22.1.0/bin` (substitute your version). A CLI symlink may point inside a supported local installation tree. Include the interpreter directory for Node scripts. Only the Codex child receives this PATH.
* `30-ayatana.conf`: `[Service]` followed by `Environment=GI_TYPELIB_PATH=%h/.local/share/girepository-1.0` or `Environment=GI_TYPELIB_PATH=%h/.local/lib/girepository-1.0`.
  The [probe](../ai_usage_tracker/updates/probe.py) exposes only the regular `AyatanaAppIndicator3-0.1.typelib` file from that directory.
  For a local library add `Environment=LD_LIBRARY_PATH=%h/.local/lib` on a separate line.
  The host multiarch directory may follow `lib`, including under `.local/ayatana/usr/lib`.
  Without that assignment, the `lib` layout checks known library names in the typelib directory's parent; the `share` layout uses system libraries only.
  Never use `share` as a library directory.
  Neither search variable is forwarded.

Use `%h` or your absolute home path, one assignment per line, ASCII files up to 4096 bytes, no shell expressions, empty PATH elements or extra directives. Local directories and files must be user-owned and not group/world writable. Only use trusted dependencies: the probe loads native libraries, but doesn't execute Codex or test login. With no Codex drop-in the ordinary service PATH applies and Codex is optional.

#### If preflight reports group write

Keep the old app running.
The [preflight command](../ai_usage_tracker/updates/manage.py) reports missing keyless tools alongside launcher errors, but never reads dependency paths from unsafe drop-ins.
Rerun after each repair to expose checks that were blocked.
Group names and current group membership do not establish trust.

1. Review the physical path from home through `systemd/user` and the AI Usage Tracker drop-in directory above.
   Stop if ownership, writable parents, ACLs, links or unexpected files cast doubt on the installation.
   Verify contents independently; changing permissions cannot undo tampering.
2. For a verified user-owned `ai-usage-tracker.service.d` at `0775` with trusted parents, remove group write on that directory alone (`chmod g-w` to reach `0755`).
   Recheck the entries after securing the directory.
   For verified single-link regular files `20-codex-path.conf` and `30-ayatana.conf` at `0664`, remove group write individually (`0644`) or recreate them privately at `0600` from trusted text.
   Never run recursive permission changes or use `sudo`.
3. Leave NVM untouched if its directories or resolved executable are writable by others.
   Install an independently authenticated standalone Codex binary as `~/.local/ai-usage-tracker-codex/bin/codex` in a fresh private tree under a trusted `.local` (directories and executable `0700`).
   Do not copy or link the suspect installation, use a wrapper, or change your shell PATH.
   Use just these lines in AI Usage Tracker's `20-codex-path.conf`:

   ```ini
   [Service]
   Environment="PATH=%h/.local/ai-usage-tracker-codex/bin:/usr/bin:/bin"
   ```

4. Verify the Ayatana installation independently and rerun preflight with the intended trust mode.
   If the verifier is missing, follow [keyless setup](#keyless-opt-in) before expecting a native probe or success.
   Stay on manual updates if you cannot verify any dependency.

#### Release verification

For isolated QA, `preflight` also works from a trusted candidate checkout before the tag exists.
It checks the configured origin, launcher and dependencies, not the release, and prints `Release not verified`.
Do not quit based on that result alone.
For installation, independently verify the published release and clean checkout first, then save settings and choose **Quit**.
Migration repeats the checks, requires an inactive service and uses [package](../ai_usage_tracker/updates/release.py) to require a clean HEAD at the exact local tag.
Only for optional Ed25519 releases, obtain the complete 64 lowercase hex digits of the raw Ed25519 public key directly from the maintainer over a previously authenticated independent channel.
Do not take a pin from GitHub, a downloaded file or a test.
If you cannot establish trust, stay on manual updates.

```sh
read -r -p 'Verified public key: ' pin
/usr/bin/python3 -EsB -m ai_usage_tracker.updates.manage migrate --trusted-public-hex "$pin" &&
systemctl --user start ai-usage-tracker.service
```

Migration creates `~/.local/share/ai-usage-tracker-managed` once, backs up the launcher files and changes the same user unit without changing login enablement, settings, usage or credentials.
It saves the two supported drop-ins by their original names before removing them from systemd. The desktop and update probe use the private `dependencies` file across signed upgrades and rollback. Keep the dependencies installed and don't add overrides to the managed unit. Check **Refresh Now**, **Open Analytics** and **Settings → Updates** after starting.
The unit starts in `bootstrap/`, a separate copy of the trusted migration release, never in `current`.
The [launcher](../ai_usage_tracker/updates/helper.py) checks the transaction and release digest there, changes to the selected physical release directory and replaces itself with a fresh Python process.
Normal signed upgrades do not replace `bootstrap/` or the unit.

New installations require their private record even when no local paths were configured.
Missing required data, malformed records and conflicts with migration backups stop startup or update checks rather than falling back.
Do not create an empty file or delete backups to work around a failure.
Restore the original migration data or follow the manual recovery steps below.

For keyless Beta recovery use [Set Up Beta Recovery](#refresh-a-v220-keyless-bootstrap).
For other bootstrap changes or a candidate unit with `ExecStartPre` in `current`, return to the manual launcher first using the recovery steps below.
While stopped, retain the old managed directory under a different unused name before migrating again from the new verified checkout.
For rotation, quit and repeat the command with `rotate` instead of `migrate` and a newly authenticated pin.
There is no online revocation service.
On suspected compromise stop updating, restore a separately verified checkout and reestablish trust before using any managed code.

Choose **Settings → Updates → Update & Restart** and confirm the exact version.
Cancel before confirming to avoid starting the independent helper.
After confirmation, closing Settings does not cancel installation.
The [helper](../ai_usage_tracker/updates/helper.py) runs in a separate transient user service with a four-minute runtime limit.
The [transport](../ai_usage_tracker/updates/download.py) allows one HTTPS handoff from GitHub to its release asset CDN, with no cookies or authorization.
It limits the manifest to 4096 bytes, the `.sigstore.json` bundle to 64 KiB (Ed25519 `.sig` exactly 64 bytes) and the archive to 32 MiB.

### Prepare a keyless draft (owner only)

1. Keep the repository public and use standard GitHub-hosted Ubuntu runners. Enable Actions and [manual dispatch](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow). The [workflow](../.github/workflows/release.yml) must exist on default `develop` for discovery and on reviewed `main` for execution. Protect both branches, require owner review of the workflow, tools and packaged code, and prohibit tag updates/deletions. Allow Actions to create new stable tags and drafts. Configure `release-main` in advance for **branch main only**, no tags, required reviewer `blackbxdev`, self-review allowed for the owner, no bypass and no secrets. Do not enable this path if these controls are unavailable.
2. After manually merging the reviewed release, freeze other release and main changes. As `blackbxdev`, choose **Prepare keyless draft → Run workflow → main**. Enter the full current 40-character commit ID and unused stable tag matching `ai_usage_tracker/version.py`. Approve the environment jobs only after checking the exact SHA and version. Do not rerun a job. The offline regression runs first. The [preparation script](../tools/prepare.py) checks main and collisions, creates a runner-local tag and packages the sorted Git blobs at that commit.
3. Only signing gets OIDC write permission. Cosign uses an ephemeral key and GitHub OIDC; Fulcio and Rekor are public. Only the public bundle crosses jobs via a bounded output, with no Actions artifact or cache. Only the draft job gets contents write. It rebuilds the archive and manifest, verifies the bundle including the approved commit, checks main again, creates a **public tag** without replacement, creates a **draft** and uploads the tar, `.tar.json` and `.tar.sigstore.json`. No personal token or stored signing key is needed.
4. GitHub operations aren't atomic. If any step fails, a public log entry, tag or partial draft can remain. Do not publish, overwrite, move tags or retry against existing releases. Inspect the failure and use a newly reviewed version if needed. On success compare main, tag, asset digests and release notes. **Only the owner may manually publish** the reviewed stable release and select it as latest.

[Local tests](../tests/test_keyless.py) simulate the verifier and [draft API](../tests/test_prepare.py). They do not prove real OIDC, certificate, transparency, runner or release API compatibility. Require a successful owner-approved run and independent verification of the resulting bundle before publication.

### Optional Ed25519 offline signing only

Only the release owner initializes the signing key, once on the offline signing machine, never during a build, desktop installation or test.
If no key exists, use OpenSSL 3 in a new private directory outside any checkout and choose a strong passphrase at the prompt.
Do not put the passphrase on the command line or in an environment variable.

```sh
(
  set -eu
  umask 077
  mkdir /offline/ai-usage-tracker-keys
  openssl genpkey -algorithm ED25519 -aes-256-cbc -out /offline/ai-usage-tracker-keys/release.pem
  openssl pkey -in /offline/ai-usage-tracker-keys/release.pem -pubout -out /offline/ai-usage-tracker-keys/public.pem
  /usr/bin/python3 -I -c 'from pathlib import Path; from cryptography.hazmat.primitives import serialization as s; print(s.load_pem_public_key(Path("/offline/ai-usage-tracker-keys/public.pem").read_bytes()).public_bytes(s.Encoding.Raw, s.PublicFormat.Raw).hex())'
)
```

Back up the encrypted private key offline, store the passphrase separately and distribute only the raw public hex over the authenticated channel.
The printed hex is the key itself, not a fingerprint or the PEM file.
For planned rotation distribute and confirm the replacement pin before switching signers.

On the isolated signing machine use a reviewed, clean checkout of the exact approved tag and an existing encrypted Ed25519 PKCS8 PEM file owned by you, mode 0600, outside the repository.
Use a new output directory outside the checkout and enter the passphrase at the prompt.

```sh
/usr/bin/python3 -EsB -m ai_usage_tracker.updates.release v2.3.0 /offline/ai-usage-tracker-keys/release.pem /offline/out-v2.3.0
```

Substitute the actual tag and paths.
The [signer](../ai_usage_tracker/updates/release.py) builds sorted USTAR from Git blobs, signs the exact manifest, checks the written files and prints the raw public key in hex.
Compare it with the independently distributed pin before transferring only `ai-usage-tracker-v2.3.0.tar`, `ai-usage-tracker-v2.3.0.tar.json` and `ai-usage-tracker-v2.3.0.tar.sig` for owner-approved publication on that stable release.
Do not sign releases requiring incompatible data migrations: rollback restores code only.

### Installation and recovery

The [GTK integration tests](../tests/test_candidate_gtk.py) supply a temporary managed root, fake service, synthetic release bundle and test-only pin.
The [bridge](../ai_usage_tracker/updates/installer.py) never infers trust from the checkout, environment, metadata or artifact.
Without a managed adapter or recognized trust record the page offers manual steps instead of **Update & Restart**.

1. Show the installed and exact target versions and require explicit confirmation for that target.
   If the target changes, cancel and ask again.
2. Lock the private, user-owned root and check `current` points to `releases/<installed tag>` and the service confirms a clean tree.
   Otherwise leave it untouched and offer manual instructions.
3. [Verify](../ai_usage_tracker/updates/verification.py) the exact UTF-8 JSON manifest bytes with the selected keyless policy or the previously pinned Ed25519 key and detached signature.
   Bind the repository, exact newer stable tag, artifact name, size and digest to the signature.
   Verify the downloaded bytes before extraction or execution.
4. Accept only a matching SHA-256 digest and size up to 32 MiB for `ai-usage-tracker-<tag>.tar`.
   Stage regular files and directories from plain USTAR in a private directory, rejecting links, unsafe paths and existing targets.
   Check the staged tree, a 1 MiB free-space reserve and service-reported dependencies before switching, without installing packages.
5. Retain the old installation and launcher target and keep settings, usage, icons, keyring entries and login preferences intact.
   Record the pending switch durably before stopping the old process and atomically selecting the staged version.
6. Require systemd readiness from the GTK event loop and the exact version within 30 seconds, independent of provider connectivity.
   Mark success only after both checks pass.
7. On switch failure, the [transaction](../ai_usage_tracker/updates/transaction.py) attempts to restore the previous target and restart it once.
    On the next service start the independent bootstrap restores an interrupted switch with pending restart permission before importing the selected application.
    During a supervised restart the helper holds the lock and the bootstrap only checks the expected journal phase, selected tag and tree without trying to recover again.
   If that fails, stop retrying, retain both copies and show manual recovery steps for the last known good version.
    The private [transaction log](../ai_usage_tracker/updates/transaction_store.py) retains up to 64 timestamped version and phase records under the managed root.
   The GTK page shows up to ten outcomes from this session only.

**If the first managed launch fails:** keep the original checkout and all migration backups.
Preflight checks the native import in a separate process, not the service display or indicator creation.
The [desktop](../ai_usage_tracker/desktop.py) now passes the validated module directly to the [indicator](../ai_usage_tracker/ui/indicator.py) in the new process.
Check the new startup message locally for the dependency record, Ayatana, Codex or graphical session stage.
Report only the stage and version, never raw logs, settings or environment values.
Do not edit sealed releases, relax permissions, or add search paths to the managed unit.
Use the manual recovery steps below if needed.
If the original launcher already works again, leave it running and wait for a verified published fix.

Check `systemctl --user status ai-usage-tracker.service` and `~/.local/share/ai-usage-tracker-managed/transaction.log` after restart.
For an interrupted pending switch with no helper running, use `systemctl --user start ai-usage-tracker.service` if the service is stopped.
If the service is already running, run `(cd "$HOME/.local/share/ai-usage-tracker-managed/bootstrap" && /usr/bin/python3 -EsB -m ai_usage_tracker.updates.helper recover)` to check for a pending rollback.
An `installed` or `rolled_back` journal entry needs no further action.
If the last entry is `restoring` or `rollback_failed` and the app did not start, do not delete the journal or force another retry.
If recovery fails, stop the service with `systemctl --user stop ai-usage-tracker.service`, keep both copies and run `./install.sh` from the verified original checkout to return to manual updates.
If migration failed during launcher changes it attempts to put the files back. For an interruption or a return to manual updates, keep the managed directory and verify the original checkout and backups first. After restoring the launcher with `./install.sh` as above, restore any missing drop-ins before starting. Stop on conflicts; don't overwrite later changes:

```sh
(
  set -eu
  root="$HOME/.local/share/ai-usage-tracker-managed"
  dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/ai-usage-tracker.service.d"
  for name in 20-codex-path.conf 30-ayatana.conf; do
    test -f "$root/$name" || continue
    mkdir -p "$dir"
    if test -e "$dir/$name" || test -L "$dir/$name"; then
      cmp -s "$root/$name" "$dir/$name" || exit 1
    else
      install -m 600 "$root/$name" "$dir/$name"
    fi
  done
  systemctl --user daemon-reload
  systemctl --user start ai-usage-tracker.service
)
```

Check the installed version and preferences. Keep `original.service` and `original.desktop` as references to the previous launcher and checkout.
Managed releases are not automatically pruned or overwritten, so a failed staged tag requires manual intervention or a newer release.
Managed mode disables automatic crash restarts to prevent restart loops.

### Required offline failure tests

The [migration fault tests](../tests/test_migration_faults.py) inject launcher replacement failures and simulate a nonzero exit and timeout below the `systemctl` wrapper.
They check restored contents and permissions, both drop-ins, settings and the unchanged login symlink before completing recovery.
The [managed process tests](../tests/test_managed_process.py) exercise signed updates with a fake manager in disposable repositories.
The [native lookup test](../tests/test_native_panel.py) uses the distribution's GModule typelib and library as a synthetic panel in a fresh process without `GI_TYPELIB_PATH`, `LD_LIBRARY_PATH` or `PYTHONPATH`.
It exercises a native call and rejects missing files, but does not test the actual Ayatana ABI.

For [real Ayatana startup](../tests/native_startup.py), use a disposable Linux environment without an installed Ayatana typelib and with network access disabled.
Use trusted packages staged as in [offline CI](../.github/workflows/offline.yml), with only the Ayatana GIR package extracted separately under `panel`.
From the checkout root, set `stage` to the parent of `deps` and `panel`, then run:

```sh
bash tests/native_startup.sh "$stage/deps/usr" "$stage/panel/usr/lib/x86_64-linux-gnu"
```

The script uses Xvfb, a private session bus, temporary homes, disabled providers and disabled automatic checks.
It simulates the manager, checkout packaging and verifier availability, then launches the real bootstrap and requires `READY=1` and the exact version over a private socket.
It also checks failures and manual recovery without changing login startup.
This does not test GNOME panel visibility, Wayland or a systemd user manager.

Python 3.12 is the minimum for `Path.walk()` in [helper.py](../ai_usage_tracker/updates/helper.py) and `NamedTemporaryFile(delete_on_close=False)` in [manage.py](../ai_usage_tracker/updates/manage.py).
Repeat the [isolated suite](../CONTRIBUTING.md#run-the-tests-offline) on Ubuntu 24.04 with system Python 3.12 before release.

Use synthetic fixtures, temporary homes, fake time, transport, signature results and service managers.

| Injected failure | Required result |
| --- | --- |
| Canceled confirmation, changed target, concurrent attempt or dirty checkout | No switch or unattended retry. |
| Missing signature, untrusted signer, wrong tag, stale version or altered bytes | Reject before extraction or execution. |
| Truncated download, unsafe archive path, low disk space or missing dependency | Keep the old installation active and preserve user data. |
| Crash immediately before or after switching | Recover from the pending record without switching twice. |
| Restart failure, wrong reported version or health timeout | Restore the previous target and verify the old version starts. |
| Rollback restart also fails | Stop, retain recovery files and report manual recovery without exposing secrets. |

Last verified: 2026-12-24 at `2.3.0` (candidate).
