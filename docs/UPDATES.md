# Burnstrip updates

The 1.3.2 testing candidate checks release metadata but **checkout upgrades are manual**.
The launcher created by `install.sh` is unmanaged. No trust mode is selected by default.
You can opt into [managed updates](#managed-updates) separately.

## Moving from v1.0 manually

The first upgrade is manual because v1.0 has no update checker.
Wait until the owner publishes the intended stable release in `blackbxdev/burnstrip`.
The example below targets `v1.2.0` exactly, not the latest commit on a branch.
For a later upgrade, substitute the intended published stable tag throughout.

1. Review the [prerequisites](../README.md#prerequisites) and choose **Quit**.
2. Open the checkout used by the [launcher](../README.md#install-update-or-uninstall), not a development copy.
3. Run `git status --porcelain` and `git remote get-url origin`.
   Stop if the first command lists changes or the remote is not the official repository.
4. Once the stable tag is published, run the following as your desktop user, without `sudo`:

   ```sh
   git fetch origin tag v1.2.0 &&
   git switch --detach refs/tags/v1.2.0 &&
   ./install.sh
   ```

5. Stop on any error rather than forcing a checkout or replacing an existing tag.
   Keep the checkout in place because the [service](../packaging/burnstrip.service.in) runs from it.
6. Reopen **Burnstrip** from the application menu and confirm **Settings → Updates** shows `1.2.0` installed and your provider settings are intact.

The [installer](../install.sh) refreshes the launcher and service, not dependencies.
For terminal-only use, omit the installer and its preceding `&&`, then restart with `python3 -m burnstrip` from the checkout.
Selecting a tag does not verify a release signature.

## Checking for updates

Open **Settings → Updates** to compare the installed and latest stable versions, see the last check and read release notes.
When an update is available, the panel menu also offers a shortcut to this tab without changing the 22 px toolbar.
The [Updates tab](../burnstrip/ui/updates.py) shows **Unknown** until the first successful check.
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
Existing configurations without an `updates` section use these [defaults](../burnstrip/config.py) in `config.json`:

| Key | Default | Effect |
| --- | --- | --- |
| `updates.automatic` | `true` | Turn off to prevent scheduled GitHub checks. |
| `updates.interval_hours` | `24` | Choose 12, 24 or 48 hours. |
| `updates.notify` | `true` | Allow one desktop notice per newer version across restarts, subject to notification mute. |

Muting **Notify me about updates** or disabling desktop notifications does not stop checks.
Turning off automatic checks does not clear cached releases or silence their alerts.
The [controller](../burnstrip/updates/controller.py) waits at least 60 seconds after startup before checking automatically and measures the interval from the last success, including manual checks.
It runs one request at a time on a separate worker.
After failure, both manual and scheduled checks wait at least one hour, longer if GitHub requests it.
The tab shows the retry time without a background error notification.

### Privacy and release selection

The [checker](../burnstrip/updates/checker.py) makes only an unauthenticated HTTPS `GET` to `https://api.github.com/repos/blackbxdev/burnstrip/releases/latest`.
GitHub receives the network request even if both providers are off.
The user agent is `Burnstrip`, with no installed version, credentials, tracking identifiers, provider settings or usage data in the request.
The checker uses a five-second socket timeout, rejects redirects and rejects response bodies over 256 KiB.
Demo mode omits the Updates tab, makes no update requests and writes no update state or preferences.

The checker rejects drafts, prereleases and [tags](../burnstrip/updates/versions.py) outside `vMAJOR.MINOR.PATCH`, including numbers with leading zeros.
The controller compares the three numbers in order, so `v1.10.0` is newer than `v1.9.0`.
Only a newer version counts as an update.
The browser link uses `https://github.com/blackbxdev/burnstrip/releases/tag/` plus the validated tag, never a supplied URL.
The [notes renderer](../burnstrip/ui/markdown.py) styles headings, lists, emphasis and code with fixed GTK text tags.
It does not interpret HTML, activate links, fetch images or run commands.

The [private cache](../burnstrip/updates/state.py) stores the last attempt, last success, tag, up to 64 KiB of notes, retry deadline, notified and skipped versions and reminder state in `$XDG_STATE_HOME/burnstrip/updates.json` (normally `~/.local/state/burnstrip/updates.json`).
Burnstrip ignores malformed state and adjusts future check timestamps if the clock moves backward.
If the cache cannot be saved, choices and notification suppression may not survive a restart.
See [Security and privacy](../SECURITY.md) for existing data locations.

## Maintainer checklist for v1.3.2

- [ ] Confirm `VERSION = '1.3.2'` in `burnstrip/version.py` and derive the expected tag `v1.3.2` by adding `v` once.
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
The [migration](../burnstrip/updates/manage.py) checks the local tag and origin, but neither proves who created the checkout.
For a fresh installation, run `./install.sh` first. For a running v1.2 checkout launcher, leave that checkout and service in place. Use a separate verified checkout of the new release for both commands below.
Use the standard unmodified launcher, physical home and checkout paths without spaces, system Python 3.12+, `python3-cryptography`, the panel dependencies and a systemd user session with `systemd-run` and `systemctl`.

### Keyless opt-in

For Linux x86-64, review [the dependency script](../tools/verifier.sh) and [pinned SHA-256 values](../burnstrip/updates/keyless.py) in your independently authenticated checkout. Run the first command once, as your desktop user, with `curl` available. It creates a new `~/.local/share/burnstrip-verifier` directory, downloads [Cosign 3.1.6](https://github.com/sigstore/cosign/releases/tag/v3.1.6) and the [Sigstore 4.6.0 wheel](https://pypi.org/project/sigstore/4.6.0/), and checks both hashes. It doesn't install the wheel. Only its public Sigstore trusted root is read. Burnstrip never installs or refreshes these files automatically.

```sh
bash tools/verifier.sh
/usr/bin/python3 -EsB -m burnstrip.updates.manage preflight --keyless
```

Run preflight before quitting. Stop on error. Keep both files private, user-owned and in place. If the directory already exists, inspect it rather than overwriting it. After a successful check, verify the published checkout and launcher as described below, save and quit, then run:

```sh
/usr/bin/python3 -EsB -m burnstrip.updates.manage migrate --keyless &&
systemctl --user start burnstrip.service
```

This stores a private `policy` instead of a `pin`. It binds the two package digests, issuer `https://token.actions.githubusercontent.com` and exact identity `https://github.com/blackbxdev/burnstrip/.github/workflows/release.yml@refs/heads/main`. Cosign checks the manifest signature, certificate chain and transparency log using that local root, with a 15-second timeout per invocation. The repository, main ref and dispatch event are required. Never substitute a root or verifier suggested by a release. A changed policy, conflicting trust files or missing verifier blocks verification. No fallback to Ed25519. If the root or tool needs replacement, review a new trusted checkout and repeat the explicit transition.

**One-time transition from managed v1.3.0 or another Ed25519 install:** the old updater cannot authenticate a keyless-only release. Don't rotate or edit the pin. Verify a separate published checkout and prepare the verifier first. Quit, follow [manual launcher recovery](#installation-and-recovery) including restoring drop-ins, and check the manual launcher works. Quit again, ensure the unit is inactive and move the entire managed directory to an unused private backup name on the same filesystem. Keep the old bootstrap, pin and releases together. Run keyless preflight and migration above from the verified checkout. On failure stay on the manual launcher; never combine managed directories. Checkout-only v1.3.0 users can use the standard migration directly.

### Launcher checks and legacy Ed25519 migration

**Before quitting**, check the launcher and dependencies without a pin, service changes or provider requests (append `--keyless` for the new mode):

```sh
/usr/bin/python3 -EsB -m burnstrip.updates.manage preflight
```

If this fails, keep the old app running. Check the official origin, clean exact tag and `systemctl --user show -p DropInPaths burnstrip.service`. Don't post file contents. Stay on manual updates if your setup differs. The [validator](../burnstrip/updates/dependencies.py) accepts no overrides except these optional files under `${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/burnstrip.service.d/`:

* `20-codex-path.conf`: `[Service]` followed by `Environment="PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin"`. The first local `codex` must be executable. Other supported home locations include `bin`, `.npm-global/bin`, `.local/share/pnpm`, `.cargo/bin` and `.nvm/versions/node/v22.1.0/bin` (substitute your version). A CLI symlink may point inside a supported local installation tree. Include the interpreter directory for Node scripts. Only the Codex child receives this PATH.
* `30-ayatana.conf`: `[Service]` followed by `Environment=GI_TYPELIB_PATH=%h/.local/share/girepository-1.0` or `Environment=GI_TYPELIB_PATH=%h/.local/lib/girepository-1.0`.
  The [probe](../burnstrip/updates/probe.py) exposes only the regular `AyatanaAppIndicator3-0.1.typelib` file from that directory.
  For a local library add `Environment=LD_LIBRARY_PATH=%h/.local/lib` on a separate line.
  The host multiarch directory may follow `lib`, including under `.local/ayatana/usr/lib`.
  Without that assignment, the `lib` layout checks known library names in the typelib directory's parent; the `share` layout uses system libraries only.
  Never use `share` as a library directory.
  Neither search variable is forwarded.

Use `%h` or your absolute home path, one assignment per line, ASCII files up to 4096 bytes, no shell expressions, empty PATH elements or extra directives. Local directories and files must be user-owned and not group/world writable. Only use trusted dependencies: the probe loads native libraries, but doesn't execute Codex or test login. With no Codex drop-in the ordinary service PATH applies and Codex is optional.

#### If preflight reports group write

Keep the old app running.
The [preflight command](../burnstrip/updates/manage.py) reports missing keyless tools alongside launcher errors, but never reads dependency paths from unsafe drop-ins.
Rerun after each repair to expose checks that were blocked.
Group names and current group membership do not establish trust.

1. Review the physical path from home through `systemd/user` and the Burnstrip drop-in directory above.
   Stop if ownership, writable parents, ACLs, links or unexpected files cast doubt on the installation.
   Verify contents independently; changing permissions cannot undo tampering.
2. For a verified user-owned `burnstrip.service.d` at `0775` with trusted parents, remove group write on that directory alone (`chmod g-w` to reach `0755`).
   Recheck the entries after securing the directory.
   For verified single-link regular files `20-codex-path.conf` and `30-ayatana.conf` at `0664`, remove group write individually (`0644`) or recreate them privately at `0600` from trusted text.
   Never run recursive permission changes or use `sudo`.
3. Leave NVM untouched if its directories or resolved executable are writable by others.
   Install an independently authenticated standalone Codex binary as `~/.local/burnstrip-codex/bin/codex` in a fresh private tree under a trusted `.local` (directories and executable `0700`).
   Do not copy or link the suspect installation, use a wrapper, or change your shell PATH.
   Use just these lines in Burnstrip's `20-codex-path.conf`:

   ```ini
   [Service]
   Environment="PATH=%h/.local/burnstrip-codex/bin:/usr/bin:/bin"
   ```

4. Verify the Ayatana installation independently and rerun preflight with the intended trust mode.
   If the verifier is missing, follow [keyless setup](#keyless-opt-in) before expecting a native probe or success.
   Stay on manual updates if you cannot verify any dependency.

#### Release verification

For isolated QA, `preflight` also works from a trusted candidate checkout before the tag exists.
It checks the configured origin, launcher and dependencies, not the release, and prints `Release not verified`.
Do not quit based on that result alone.
For installation, independently verify the published release and clean checkout first, then save settings and choose **Quit**.
Migration repeats the checks, requires an inactive service and uses [package](../burnstrip/updates/release.py) to require a clean HEAD at the exact local tag.
Only for legacy Ed25519 releases, obtain the complete 64 lowercase hex digits of the raw Ed25519 public key directly from the maintainer over a previously authenticated independent channel.
Do not take a pin from GitHub, a downloaded file or a test.
If you cannot establish trust, stay on manual updates.

```sh
read -r -p 'Verified public key: ' pin
/usr/bin/python3 -EsB -m burnstrip.updates.manage migrate --trusted-public-hex "$pin" &&
systemctl --user start burnstrip.service
```

Migration creates `~/.local/share/burnstrip-managed` once, backs up the launcher files and changes the same user unit without changing login enablement, settings, usage or credentials.
It saves the two supported drop-ins by their original names before removing them from systemd. The desktop and update probe use the private `dependencies` file across signed upgrades and rollback. Keep the dependencies installed and don't add overrides to the managed unit. Check **Refresh Now**, **Open Analytics** and **Settings → Updates** after starting.
The unit starts in `bootstrap/`, a separate copy of the trusted migration release, never in `current`.
The [launcher](../burnstrip/updates/helper.py) checks the transaction and release digest there, changes to the selected physical release directory and replaces itself with a fresh Python process.
Normal signed upgrades do not replace `bootstrap/` or the unit.

**Staying on Ed25519 with v1.3.0?** Use **Update & Restart** without migrating again only for a release signed with your existing key. Keyless-only releases require the [one-time transition](#keyless-opt-in).
The [dependency reader](../burnstrip/updates/dependencies.py) accepts a missing `dependencies` file only for the original v1.3.0 bootstrap without the newer dependency module or backed-up drop-ins.
That layout keeps the standard service lookup, adds no custom paths and imports no shell environment into the dependency record or probe.
The upgrade creates no dependency file and leaves the bootstrap and pin in place.
New installations require their private record even when no local paths were configured.
Missing required data, malformed records and conflicts with migration backups stop startup or update checks rather than falling back.
Do not create an empty file or delete backups to work around a failure.
Restore the original migration data or follow the manual recovery steps below.

If an upgrade requires a new bootstrap or you used a candidate unit with `ExecStartPre` in `current`, return to the manual launcher first using the recovery steps below.
While stopped, retain the old managed directory under a different unused name before migrating again from the new verified checkout.
For rotation, quit and repeat the command with `rotate` instead of `migrate` and a newly authenticated pin.
There is no online revocation service.
On suspected compromise stop updating, restore a separately verified checkout and reestablish trust before using any managed code.

Choose **Settings → Updates → Update & Restart** and confirm the exact version.
Cancel before confirming to avoid starting the independent helper.
After confirmation, closing Settings does not cancel installation.
The [helper](../burnstrip/updates/helper.py) runs in a separate transient user service with a four-minute runtime limit.
The [transport](../burnstrip/updates/download.py) allows one HTTPS handoff from GitHub to its release asset CDN, with no cookies or authorization.
It limits the manifest to 4096 bytes, the `.sigstore.json` bundle to 64 KiB (legacy `.sig` exactly 64 bytes) and the archive to 32 MiB.

### Prepare a keyless draft (owner only)

1. Keep the repository public and use standard GitHub-hosted Ubuntu runners. Enable Actions and [manual dispatch](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow). The [workflow](../.github/workflows/release.yml) must exist on default `develop` for discovery and on reviewed `main` for execution. Protect both branches, require owner review of the workflow, tools and packaged code, and prohibit tag updates/deletions. Allow Actions to create new stable tags and drafts. Configure `release-main` in advance for **branch main only**, no tags, required reviewer `blackbxdev`, self-review allowed for the owner, no bypass and no secrets. Do not enable this path if these controls are unavailable.
2. After manually merging the reviewed release, freeze other release and main changes. As `blackbxdev`, choose **Prepare keyless draft → Run workflow → main**. Enter the full current 40-character commit ID and unused stable tag matching `burnstrip/version.py`. Approve the environment jobs only after checking the exact SHA and version. Do not rerun a job. The offline regression runs first. The [preparation script](../tools/prepare.py) checks main and collisions, creates a runner-local tag and packages the sorted Git blobs at that commit.
3. Only signing gets OIDC write permission. Cosign uses an ephemeral key and GitHub OIDC; Fulcio and Rekor are public. Only the public bundle crosses jobs via a bounded output, with no Actions artifact or cache. Only the draft job gets contents write. It rebuilds the archive and manifest, verifies the bundle including the approved commit, checks main again, creates a **public tag** without replacement, creates a **draft** and uploads the tar, `.tar.json` and `.tar.sigstore.json`. No personal token or stored signing key is needed.
4. GitHub operations aren't atomic. If any step fails, a public log entry, tag or partial draft can remain. Do not publish, overwrite, move tags or retry against existing releases. Inspect the failure and use a newly reviewed version if needed. On success compare main, tag, asset digests and release notes. **Only the owner may manually publish** the reviewed stable release and select it as latest.

[Local tests](../tests/test_keyless.py) simulate the verifier and [draft API](../tests/test_prepare.py). They do not prove real OIDC, certificate, transparency, runner or release API compatibility. Require a successful owner-approved run and independent verification of the resulting bundle before publication.

### Legacy Ed25519 offline signing only

Only the release owner initializes the signing key, once on the offline signing machine, never during a build, desktop installation or test.
If no key exists, use OpenSSL 3 in a new private directory outside any checkout and choose a strong passphrase at the prompt.
Do not put the passphrase on the command line or in an environment variable.

```sh
(
  set -eu
  umask 077
  mkdir /offline/burnstrip-keys
  openssl genpkey -algorithm ED25519 -aes-256-cbc -out /offline/burnstrip-keys/release.pem
  openssl pkey -in /offline/burnstrip-keys/release.pem -pubout -out /offline/burnstrip-keys/public.pem
  /usr/bin/python3 -I -c 'from pathlib import Path; from cryptography.hazmat.primitives import serialization as s; print(s.load_pem_public_key(Path("/offline/burnstrip-keys/public.pem").read_bytes()).public_bytes(s.Encoding.Raw, s.PublicFormat.Raw).hex())'
)
```

Back up the encrypted private key offline, store the passphrase separately and distribute only the raw public hex over the authenticated channel.
The printed hex is the key itself, not a fingerprint or the PEM file.
For planned rotation distribute and confirm the replacement pin before switching signers.

On the isolated signing machine use a reviewed, clean checkout of the exact approved tag and an existing encrypted Ed25519 PKCS8 PEM file owned by you, mode 0600, outside the repository.
Use a new output directory outside the checkout and enter the passphrase at the prompt.

```sh
/usr/bin/python3 -EsB -m burnstrip.updates.release v1.3.2 /offline/burnstrip-keys/release.pem /offline/out-v1.3.2
```

Substitute the actual tag and paths.
The [signer](../burnstrip/updates/release.py) builds sorted USTAR from Git blobs, signs the exact manifest, checks the written files and prints the raw public key in hex.
Compare it with the independently distributed pin before transferring only `burnstrip-v1.3.2.tar`, `burnstrip-v1.3.2.tar.json` and `burnstrip-v1.3.2.tar.sig` for owner-approved publication on that stable release.
Do not sign releases requiring incompatible data migrations: rollback restores code only.

### Installation and recovery

The [GTK integration tests](../tests/test_candidate_gtk.py) supply a temporary managed root, fake service, synthetic release bundle and test-only pin.
The [bridge](../burnstrip/updates/installer.py) never infers trust from the checkout, environment, metadata or artifact.
Without a managed adapter or recognized trust record the page offers manual steps instead of **Update & Restart**.

1. Show the installed and exact target versions and require explicit confirmation for that target.
   If the target changes, cancel and ask again.
2. Lock the private, user-owned root and check `current` points to `releases/<installed tag>` and the service confirms a clean tree.
   Otherwise leave it untouched and offer manual instructions.
3. [Verify](../burnstrip/updates/verification.py) the exact UTF-8 JSON manifest bytes with the selected keyless policy or the previously pinned Ed25519 key and detached signature.
   Bind the repository, exact newer stable tag, artifact name, size and digest to the signature.
   Verify the downloaded bytes before extraction or execution.
4. Accept only a matching SHA-256 digest and size up to 32 MiB for `burnstrip-<tag>.tar`.
   Stage regular files and directories from plain USTAR in a private directory, rejecting links, unsafe paths and existing targets.
   Check the staged tree, a 1 MiB free-space reserve and service-reported dependencies before switching, without installing packages.
5. Retain the old installation and launcher target and keep settings, usage, icons, keyring entries and login preferences intact.
   Record the pending switch durably before stopping the old process and atomically selecting the staged version.
6. Require systemd readiness from the GTK event loop and the exact version within 30 seconds, independent of provider connectivity.
   Mark success only after both checks pass.
7. On switch failure, the [transaction](../burnstrip/updates/transaction.py) attempts to restore the previous target and restart it once.
    On the next service start the independent bootstrap restores an interrupted switch with pending restart permission before importing the selected application.
    During a supervised restart the helper holds the lock and the bootstrap only checks the expected journal phase, selected tag and tree without trying to recover again.
   If that fails, stop retrying, retain both copies and show manual recovery steps for the last known good version.
    The private [transaction log](../burnstrip/updates/transaction_store.py) retains up to 64 timestamped version and phase records under the managed root.
   The GTK page shows up to ten outcomes from this session only.

**If the first managed launch fails:** keep the original checkout and all migration backups.
Preflight checks the native import in a separate process, not the service display or indicator creation.
With a local-only typelib, v1.3.1 could pass preflight but fail a second version lookup after the temporary search directory disappeared.
The [desktop](../burnstrip/desktop.py) now passes the validated module directly to the [indicator](../burnstrip/ui/indicator.py) in the new process.
The old generic error alone does not identify the cause.
Check the new startup message locally for the dependency record, Ayatana, Codex or graphical session stage.
Report only the stage and version, never raw logs, settings or environment values.
Do not edit sealed releases, relax permissions, or add search paths to the managed unit.
Use the manual recovery steps below if needed.
If the original launcher already works again, leave it running and wait for a verified published fix.

Check `systemctl --user status burnstrip.service` and `~/.local/share/burnstrip-managed/transaction.log` after restart.
For an interrupted pending switch with no helper running, use `systemctl --user start burnstrip.service` if the service is stopped.
If the service is already running, run `(cd "$HOME/.local/share/burnstrip-managed/bootstrap" && /usr/bin/python3 -EsB -m burnstrip.updates.helper recover)` to check for a pending rollback.
An `installed` or `rolled_back` journal entry needs no further action.
If the last entry is `restoring` or `rollback_failed` and the app did not start, do not delete the journal or force another retry.
If recovery fails, stop the service with `systemctl --user stop burnstrip.service`, keep both copies and run `./install.sh` from the verified original checkout to return to manual updates.
If migration failed during launcher changes it attempts to put the files back. For an interruption or a return to manual updates, keep the managed directory and verify the original checkout and backups first. After restoring the launcher with `./install.sh` as above, restore any missing drop-ins before starting. Stop on conflicts; don't overwrite later changes:

```sh
(
  set -eu
  root="$HOME/.local/share/burnstrip-managed"
  dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/burnstrip.service.d"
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
  systemctl --user start burnstrip.service
)
```

Check the installed version and preferences. Keep `original.service` and `original.desktop` as references to the previous launcher and checkout.
Managed releases are not automatically pruned or overwritten, so a failed staged tag requires manual intervention or a newer release.
Managed mode disables automatic crash restarts to prevent restart loops.

### Required offline failure tests

The [migration fault tests](../tests/test_migration_faults.py) inject launcher replacement failures and simulate a nonzero exit and timeout below the `systemctl` wrapper.
They check restored contents and permissions, both drop-ins, settings and the unchanged login symlink before completing recovery.
For the [cross-version test](../tests/legacy_upgrade.py), use the isolated test command in CONTRIBUTING.md with `-v tests.legacy_upgrade` instead of `discover -q`.
This separate test needs local Git objects for `b985753c9b12c655ed3abe06d9c8da8c536bfc4e` and Git with `--no-lazy-fetch`.
It runs the old migration and bootstrap with a fake manager, then verifies a test-signed upgrade to the candidate.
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

Python 3.12 is the minimum for `Path.walk()` in [helper.py](../burnstrip/updates/helper.py) and `NamedTemporaryFile(delete_on_close=False)` in [manage.py](../burnstrip/updates/manage.py).
The local candidate suite ran on Python 3.14.4 with PyGObject 3.56.2, which emitted asyncio policy deprecation warnings.
The 3.12 grammar check does not verify runtime behavior or older PyGObject bindings.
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

Last verified: 2026-12-17 at `1.3.2` (candidate source, not a published release).
