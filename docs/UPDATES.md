# Burnstrip updates

The 1.3.0 testing candidate checks release metadata but **checkout upgrades are manual**.
The launcher created by `install.sh` is unmanaged, and this tree has no trusted release pin.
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

## Maintainer checklist for v1.3.0

- [ ] Confirm `VERSION = '1.3.0'` in `burnstrip/version.py` and derive the expected tag `v1.3.0` by adding `v` once.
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
For older installations, first follow the manual steps above with the appropriate published tag.
Use the standard unmodified `./install.sh` launcher without systemd overrides, a local home without spaces or symlinks, system Python 3.12+, `python3-cryptography`, the panel dependencies and a systemd user session with `systemd-run` and `systemctl`.
Quit Burnstrip and save any settings first.
Obtain the complete 64 lowercase hex digits of the raw Ed25519 public key directly from the maintainer over a previously authenticated independent channel.
Do not take a pin from GitHub, a downloaded file or a test.
If you cannot establish trust, stay on manual updates.

```sh
read -r -p 'Verified public key: ' pin
/usr/bin/python3 -EsB -m burnstrip.updates.manage migrate --trusted-public-hex "$pin" &&
systemctl --user start burnstrip.service
```

Migration creates `~/.local/share/burnstrip-managed` once, backs up the launcher files and changes the same user unit without changing login enablement, settings, usage or credentials.
The unit starts in `bootstrap/`, a separate copy of the trusted migration release, never in `current`.
The [launcher](../burnstrip/updates/helper.py) checks the transaction and release digest there, changes to the selected physical release directory and replaces itself with a fresh Python process.
Normal signed upgrades do not replace `bootstrap/` or the unit.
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
It limits manifest, signature and archive to 4096 bytes, 64 bytes and 32 MiB respectively.

### Offline signing for maintainers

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
/usr/bin/python3 -EsB -m burnstrip.updates.release v1.3.0 /offline/burnstrip-keys/release.pem /offline/out-v1.3.0
```

Substitute the actual tag and paths.
The [signer](../burnstrip/updates/release.py) builds sorted USTAR from Git blobs, signs the exact manifest, checks the written files and prints the raw public key in hex.
Compare it with the independently distributed pin before transferring only `burnstrip-v1.3.0.tar`, `burnstrip-v1.3.0.tar.json` and `burnstrip-v1.3.0.tar.sig` for owner-approved publication on that stable release.
Do not sign releases requiring incompatible data migrations: rollback restores code only.

### Installation and recovery

The [GTK integration tests](../tests/test_candidate_gtk.py) supply a temporary managed root, fake service, synthetic release bundle and test-only pin.
The [bridge](../burnstrip/updates/installer.py) never infers trust from the checkout, environment, metadata or artifact.
Without a managed adapter or pin the page offers manual steps instead of **Update & Restart**.

1. Show the installed and exact target versions and require explicit confirmation for that target.
   If the target changes, cancel and ask again.
2. Lock the private, user-owned root and check `current` points to `releases/<installed tag>` and the service confirms a clean tree.
   Otherwise leave it untouched and offer manual instructions.
3. Use [Ed25519 verification](../burnstrip/updates/verification.py) from `python3-cryptography` on the exact UTF-8 JSON manifest bytes with a detached signature and a previously pinned key.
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

Check `systemctl --user status burnstrip.service` and `~/.local/share/burnstrip-managed/transaction.log` after restart.
For an interrupted pending switch with no helper running, use `systemctl --user start burnstrip.service` if the service is stopped.
If the service is already running, run `(cd "$HOME/.local/share/burnstrip-managed/bootstrap" && /usr/bin/python3 -EsB -m burnstrip.updates.helper recover)` to check for a pending rollback.
An `installed` or `rolled_back` journal entry needs no further action.
If the last entry is `restoring` or `rollback_failed` and the app did not start, do not delete the journal or force another retry.
If recovery fails, stop the service with `systemctl --user stop burnstrip.service`, keep both copies and run `./install.sh` from the verified original checkout to return to manual updates.
Then run `systemctl --user start burnstrip.service` and check the installed version and preferences.
Managed releases are not automatically pruned or overwritten, so a failed staged tag requires manual intervention or a newer release.
Managed mode disables automatic crash restarts to prevent restart loops.

### Required offline failure tests

Use synthetic fixtures, temporary homes, fake time, transport, signature results and service managers.

| Injected failure | Required result |
| --- | --- |
| Canceled confirmation, changed target, concurrent attempt or dirty checkout | No switch or unattended retry. |
| Missing signature, untrusted signer, wrong tag, stale version or altered bytes | Reject before extraction or execution. |
| Truncated download, unsafe archive path, low disk space or missing dependency | Keep the old installation active and preserve user data. |
| Crash immediately before or after switching | Recover from the pending record without switching twice. |
| Restart failure, wrong reported version or health timeout | Restore the previous target and verify the old version starts. |
| Rollback restart also fails | Stop, retain recovery files and report manual recovery without exposing secrets. |

Last verified: 2026-12-17 at `1.3.0` (candidate source, not a published release).
