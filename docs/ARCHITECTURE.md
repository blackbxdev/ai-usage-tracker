# How AI Usage Tracker updates the panel

## Startup

[The entry point](../ai_usage_tracker/__main__.py) checks for a graphical display and selects one of two paths:

- `--demo` starts [Runtime](../ai_usage_tracker/app.py) with [synthetic providers](../ai_usage_tracker/demo.py), a GTK window and temporary preferences.
- Normal startup acquires `instance.lock` in the cache directory and starts [Desktop](../ai_usage_tracker/desktop.py), a `Runtime` subclass with a tray, provider adapters and callbacks for credentials, login, migration and delivery.

If the lock is held, the second normal instance exits without opening another indicator.
Without a saved config, normal mode waits for onboarding before scheduling work.
Saving with all three providers off still exposes the panel menu.
The [dialog editor](../ai_usage_tracker/ui/editor.py) tests OpenRouter and Codex against the draft outside the scheduler, so a test does not advance usage baselines or trigger spending alerts.
The [Claude connection dialog](../ai_usage_tracker/ui/claude.py) instead commits a confirmed monitoring change immediately, without saving unrelated draft fields.

## Polling and acceptance

1. [Registry](../ai_usage_tracker/registry.py) orders adapters by `appearance.order`, then registration order.
   [Scheduler](../ai_usage_tracker/scheduler.py) creates a slot only for registered, enabled providers.
2. Activation checks for due work immediately and then once a second.
   Each deadline is measured from dispatch on a monotonic clock, not from the response time.
   **Refresh Now** bypasses the deadline, not a pending poll.
3. `Runtime._dispatch` sends work to a two-thread pool and posts completion to the GTK loop.
   Each adapter receives a copy of its own settings and returns a [Snapshot](../ai_usage_tracker/contracts.py) or raises an error.
4. The scheduler checks slot and request identity before work and on completion.
   Saving desktop settings retires all pending slots, even if only the key changed.
   An old read can finish, but its result cannot update totals, trigger alerts or replace a newer view.
5. On the GTK loop, the scheduler calls `Desktop._accept` only for a current successful result.
   [Readings.accept](../ai_usage_tracker/readings.py) enriches OpenRouter and Codex snapshots before the scheduler stores them.
   It uses typed OpenRouter usage and Codex quota metadata rather than parsing formatted menu text.

Keep persistent writes, notifications and GTK updates out of provider workers.
See [the provider example](../CONTRIBUTING.md#example-add-a-provider) and [scheduler regression tests](../tests/test_architecture_scheduler.py).

## From a reading to a view

[Monitoring](../ai_usage_tracker/monitoring.py) derives rates from cumulative usage and elapsed time, so a balance top-up cannot hide spending.
It resets the baseline on counter resets, scope changes, nonpositive elapsed time or excessive gaps.
`Totals` stores account usage since the first daily check and separate key baselines for today, the week starting Monday and the calendar month in the selected time zone.
The [Codex adapter](../ai_usage_tracker/providers/codex.py) selects one window for the strip but passes all recognized windows to [AlertMonitor](../ai_usage_tracker/notifications.py).
The monitor persists cooldowns and calls the injected delivery function, which runs `notify-send` synchronously in desktop mode.

The scheduler turns an adapter failure into **Refresh failed** without exposing the exception.
It keeps the previous value or placeholder until `advanced.stale_after_failures`, then marks only that provider unavailable.
The [indicator](../ai_usage_tracker/ui/indicator.py) renders the [strip](DESIGN.md) from the ordered views and filters menu links against approved destinations.
The desktop resolves the OpenRouter activity date range at click time using the current time zone and workspace.

## Claude Code observations

[Setup](../ai_usage_tracker/claude_setup.py) connects Claude Code's status line to `--claude-statusline`.
The [entry point](../ai_usage_tracker/__main__.py) handles this mode before desktop startup.
The [helper](../ai_usage_tracker/providers/claude.py) checks saved monitoring consent and writes changed quota observations to `claude.json`.
The scheduled adapter reads that file rather than requesting limits from Anthropic.

`Desktop._accept` routes Claude snapshots to [ClaudeHistory](../ai_usage_tracker/analytics/claude.py) instead of the OpenRouter and Codex chart buckets.
The desktop reformats the view at a reset or freshness deadline without waiting for another poll.
Missing or stale limits show `--%`, not a zero balance or a failed request.
See [Claude Analytics](ANALYTICS.md#claude) for the observation list.

Last verified: 2026-12-21 at `a19b0ca`.
