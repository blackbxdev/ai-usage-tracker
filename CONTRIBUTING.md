# Contributing to AI Usage Tracker

Start feature branches from `develop`, the default branch, and submit changes back to `develop`.
Reserve `main` for stable installations and owner-approved releases.
Use a separate checkout for development if your desktop launcher runs from an existing checkout.
The [demo quickstart](README.md#quickstart-try-the-offline-demo) clones `main`, not a development branch.
From a clone where `origin` points to `blackbxdev/ai-usage-tracker`, start one change like this:

```sh
git fetch origin develop
git switch --no-track -c fix/usage-label origin/develop
```

Replace `fix/usage-label` with a name that describes your change.
Add a regression test in `tests/test_*.py` and keep the [panel layout](docs/DESIGN.md) and [privacy boundaries](SECURITY.md) intact.
Keep synthetic data in [tests/fixtures](tests/fixtures/).
For migration tests, create sample Lens files in a temporary home rather than copying real settings or usage records.

## Run the tests offline

Use the [demo prerequisites](README.md#prerequisites) plus `fonts-ubuntu`, `xvfb`, `xauth` and `python3-cryptography` for the offline Ed25519 tests on Ubuntu 24.04.
Run from the repository root:

```sh
(
  set -eu
  root=$(mktemp -d)
  trap 'rm -rf -- "${root:?}"' EXIT
  mkdir -m 700 "$root/runtime"
env -i PATH=/usr/bin:/bin HOME="$root" TMPDIR="$root" \
  CLAUDE_CONFIG_DIR="$root/.claude" \
    XDG_CONFIG_HOME="$root/config" XDG_STATE_HOME="$root/state" \
    XDG_CACHE_HOME="$root/cache" XDG_DATA_HOME="$root/data" XDG_RUNTIME_DIR="$root/runtime" \
    PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 GSETTINGS_BACKEND=memory \
    AI_USAGE_TRACKER_TEST_XVFB=1 xvfb-run -a /usr/bin/python3 -m unittest discover -q
)
```

Expect `OK` with no skipped GTK tests.
For a focused run, replace `discover -q` with `-v tests.test_architecture_scheduler`.
The temporary home and display isolate user settings, not network access.
Use synthetic fixtures, fake provider transports, keyrings, notification callbacks and service managers.
For [Claude setup tests](tests/test_claude_setup.py), change permissions only on disposable fixtures.
Check that canceling leaves shared settings untouched and that a custom status line still works after connecting and disconnecting.
Never use real status line input or a personal Claude Code configuration.
See [staged packaging tests](tests/test_packaging_integration.py) for a launcher test that never touches a real service.
The [offline workflow](.github/workflows/offline.yml) also isolates the test process from the network.

## Example: add a provider

Start with a synthetic adapter that implements the [provider contract](ai_usage_tracker/contracts.py).
This example exercises the scheduler without changing desktop settings or contacting a service:

```python
from ai_usage_tracker.contracts import Settings, Snapshot, StripValue
from ai_usage_tracker.registry import Registry
from ai_usage_tracker.scheduler import Scheduler


class SampleQuota:
    provider_id = 'sample'
    placeholder = StripValue('--%', 'Waiting for sample quota')

    def poll(self, settings: Settings) -> Snapshot:
        return Snapshot(StripValue('60%', 'Sample allowance remaining'))


registry = Registry()
registry.register(SampleQuota())
scheduler = Scheduler(registry, lambda work, complete: complete(work()))
scheduler.configure({'providers': {'sample': {'enabled': True, 'refresh_seconds': 60}}})
scheduler.tick()
assert scheduler.views()['sample'].strip.text == '60%'
```

The inline dispatcher and partial settings are for this test only.
AI Usage Tracker does not discover plugins or accept arbitrary provider names in `config.json`.
For a desktop provider:

1. Add a bounded adapter in `ai_usage_tracker/providers/` and include disabled defaults, validation and ordering in [config.py](ai_usage_tracker/config.py).
2. Register it in [desktop.py](ai_usage_tracker/desktop.py) and add opt-in fields, a connection test and synthetic preview data in the UI.
3. Return typed metadata for calculations and handle it only after [scheduler acceptance](docs/ARCHITECTURE.md#polling-and-acceptance).
4. Test disabled behavior, malformed results and timeouts as in [the OpenRouter tests](tests/test_openrouter_adapter.py).
   Cover reconfiguration during a poll as in [the scheduler tests](tests/test_architecture_scheduler.py).

## Submit a pull request

Review `git status -sb` and `git diff`, stage only intended paths, then check `git diff --cached` and `git diff --cached --check`.
Push your feature branch to your fork or a remote you can write to, then open a draft pull request against AI Usage Tracker's `develop` branch.
Describe the user-visible change, tests, known limitations and any new provider access or stored data.
Use synthetic examples, not real logs or desktop captures.
Document the source and permissions for new artwork in [BRANDING.md](docs/BRANDING.md).

## Review and release

Only @blackbxdev manually merges pull requests, including releases.
Leave PRs open for review and do not use auto-merge, bots or scripts to merge them.
Release PRs must come from this repository's `develop` branch and target `main`.
The [offline workflow](.github/workflows/offline.yml) runs tests for both targets and fails the release-source check if a PR to `main` comes from another branch or repository.
Passing checks do not approve or merge a PR.
The source check is not a server-side branch protection rule.

## Contribution rights

Submit only work you have the right to contribute under [PolyForm Shield 1.0.0](LICENSE).
By submitting a contribution, you license it under those same terms.
You retain ownership of your work.
Submission does not assign your rights or automatically authorize relicensing under different terms.
Anyone who needs permission from you or another rights holder to use a different license must obtain it separately in writing.

Last verified: 2026-12-21 at `a19b0ca`.
