# Read your Analytics charts

Choose **Open Analytics** in the panel menu.
These native GTK screenshots use synthetic readings in memory, not a live account or the short history you get when starting the demo.

## Overview

Check each provider's update age before relying on a balance or allowance.
After a failed refresh, history can still show the last known reading.
Choose **Refresh Now** in the panel menu to retry.

![Overview with OpenRouter spending and runway, Codex credits, banked resets and both allowance countdowns](../assets/showcase/analytics-overview.png)

The [range selector](../ai_usage_tracker/ui/analytics.py) applies across tabs: **Last hour**, **Last 6 hours**, **Last 24 hours** (default), **Last 7 days** or **Last 30 days**.
Hover over a bar or point to read its value and time, or focus the [chart](../ai_usage_tracker/ui/chart.py) and use **←** and **→**.
**Home** and **End** select the first and last bar or point on the chart.
When a Codex forecast appears, **End** selects the forecast endpoint rather than the last observed reading.
Under **Settings → General**, choose **Time zone** and **Clock** (`system`, `12h` or `24h`).
The [display settings](../ai_usage_tracker/readings.py) change how you see times, such as `Dec 18 Fri 3:30 PM` or `Dec 18 Fri 15:30`, without changing stored timestamps.

For OpenRouter and Codex, **Coverage** counts the time between comparable readings as a share of the selected past range.
AI Usage Tracker keeps the latest sample in each 15-minute interval and uses its actual timestamp.
A single reading covers no elapsed time.
Missing intervals and breaks reduce coverage, even if the latest reading is fresh.
See [local history and cache compatibility](../SECURITY.md#what-stays-on-your-computer) for retention and deletion.

## OpenRouter

![OpenRouter spend bars with account usage and current key totals](../assets/showcase/analytics-openrouter.png)

- **Spend** (default) shows dollars spent between adjacent readings of cumulative account usage.
- **Balance** shows the account balance in dollars at each reading.
- **Burn** shows the interval rate in dollars per hour, unlike the menu's dollars per minute.

When the chart is crowded, AI Usage Tracker [groups adjacent spending intervals](../ai_usage_tracker/ui/chart_plot.py) without crossing gaps.
Hovering or using the arrow keys shows the total for each bar, not the individual amounts within it.

Observed spend excludes gaps and intervals crossing a detected top-up or credit adjustment.
AI Usage Tracker never spreads that missing spend across the chart.
Average burn divides observed spend by covered hours; peak burn is the highest interval rate.
The [comparison](../ai_usage_tracker/analytics/metrics.py) requires at least 90% coverage in both the selected range and the immediately preceding range of equal length.
There is no prior comparison for 30 days or percentage change from a zero baseline.

**Current key** shows provider totals and limits separately from account history.
Changing the chart range does not change those totals.
**Dashboard** and **Daily Activity** open OpenRouter in your browser when the provider is enabled outside the demo.

The **Overview** estimate uses the recent pace, independent of the chart range.
It needs a live reading no more than 15 minutes old and at least 24 continuous readings spanning six hours or more within the past day, with spending in at least three intervals.
A credit adjustment starts a new period.
**Next 24h** assumes that pace continues; **runway** estimates how long a positive balance would last at that pace.

## Codex

![Codex session chart with 38% remaining, a dashed forecast, two banked resets and 13 Codex credits](../assets/showcase/analytics-codex.png)

Choose **Session** (5 hours) or **Weekly** (7 days) to see the percentage remaining on a 0–100% scale.
A rise in allowance, a detected reset or missing data breaks the line.

**Overview** and **Codex** show two current readings even when you turn off [Show credits](../README.md#codex).
**Codex credits** show the available balance rounded to whole credits or `unlimited` when the [CLI reports it](../ai_usage_tracker/providers/codex.py).
**Banked reset credits** count available resets, not dollars or scheduled reset times.
Zero banked resets means none remain.
An unavailable value means the tracker has no valid current reading for that field, not that the balance is zero.
After a failed check, both values become unavailable and the menu drops the credit rows.
Neither value goes into [local history](../ai_usage_tracker/analytics/__init__.py).

**Sustainable / h** divides the remaining percentage points by the hours until the scheduled reset.
For example, 46% left with two hours to go allows 23 points per hour.
At an observed pace of 18 points per hour, the projection would reach 10% just before reset if it spans those two hours.

The [forecast](../ai_usage_tracker/analytics/metrics.py) needs an identified account, a valid future reset and a reading no more than 15 minutes old.
It needs at least five consecutive readings under the same reset, with at least three decreases totaling at least three percentage points.
They must span at least one hour for Session or one day for Weekly.
After a reset or interruption, the sustainable rate can return before enough history exists to forecast.
The dashed line stops at zero, the reset or the length of the observed run, whichever comes first.
It can extend beyond the selected history but never counts toward coverage.

## Claude

After [connecting Claude Code](../README.md#claude-subscription), open the **Claude** tab rather than Overview.
Check the observation time and each reported window: **Session (5h)** and **Weekly (7d)**.
The [history list](../ai_usage_tracker/ui/analytics.py) shows up to 100 recent observations in the selected range, newest first.
Each percentage shows what remained at that time, not a forecast or a spending total.

![Claude Analytics showing session and weekly limits, reset times and a list of past observations](../assets/showcase/analytics-claude.png)

**Refresh Now** checks the local file, not Claude's servers.
Identical limits do not advance the [observation time](../ai_usage_tracker/providers/claude.py).
After 15 minutes without a change, the last known value is stale even if you kept working.
After a reset, wait for a response with a new limit instead of assuming the allowance is full.
If nothing appears, [check sign-in and status line forwarding](../README.md#claude-subscription).
Disconnecting hides the list without deleting [local history](../SECURITY.md#what-stays-on-your-computer).

Last verified: 2026-12-24 at `3cab17a`.
