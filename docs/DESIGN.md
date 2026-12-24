# Panel indicator

AI Usage Tracker publishes one transparent image through AyatanaAppIndicator, not a native text label or a global shell style.
The [launcher icon](BRANDING.md) is separate from this image.

## Default layout

With the [bundled favicons](BRANDING.md#provider-favicons-and-author-credit), the [settings preview](../ai_usage_tracker/ui/preview.py) for the [demo](../ai_usage_tracker/demo.py) shows `$42.75` beside the OpenRouter mark and `74% · 13 cr` beside the OpenAI mark for Codex.
The `cr` suffix marks the available Codex balance, never the number of banked resets.
Turn off **Providers → Codex → Show credits** to keep just the percentage for Codex.
The dollar value is the balance; the percentage is allowance remaining for the selected weekly or session window.
In normal mode, connecting Claude adds a separate remaining percentage beside the Anthropic mark.
The [defaults](../ai_usage_tracker/config.py) select weekly for Codex and session for Claude.

| Element | Default |
| --- | --- |
| Image height | 22 physical pixels |
| Provider icon | 16 × 16 pixels, centered vertically |
| Text | 12 px white, preferring Ubuntu Regular when available |
| Icon to value | 5 px |
| Between providers | 12 px, no trailing gap |

[Appearance settings](../ai_usage_tracker/config.py) control order, sizes, gaps, icons and burn highlighting.
The [renderer](../ai_usage_tracker/ui/strip.py) caps icon and font sizes at 22 px and removes the icon gap when icons are hidden.
Desktop scaling and font fallback can change the apparent size.

## Reading the grouped menu

The [indicator](../ai_usage_tracker/ui/indicator.py) separates providers with horizontal lines and puts shared actions below the readings.
Read each reset time with the window immediately above it.
In this synthetic example, the Codex session resets Tuesday at 13:00, but the weekly allowance resets Friday at 10:00.

![GTK panel menu with separate OpenRouter, Codex and Claude sections](../assets/showcase/menu-230.png)

## States and accessibility

The [strip](../ai_usage_tracker/ui/strip.py) appends an amber `BETA` label only on prerelease builds, even with no providers visible.
Settings uses native GTK choices, a visible warning and a cancel-first restart dialog.

- Pending readings show `$--.--` or `--%` when disconnected providers are visible.
- A persistent failure shows `!` for the affected provider only, or hides it when disconnected providers are hidden.
- With no visible readings, the panel shows three bars and keeps the settings menu available.
  The [settings preview](../ai_usage_tracker/ui/preview.py) shows OpenRouter and Codex samples when all providers are off and includes Claude only when enabled.
- [Claude](../ai_usage_tracker/analytics/claude.py) shows `--%` while waiting, when the selected window is missing or expired, or when the observation is stale.
- When enabled, amber balance text (`#f6d32d`) marks a rate at or above the configured threshold, independently of notification delivery.

The [GTK menu](../ai_usage_tracker/ui/indicator.py) names providers and publishes an accessible description alongside the image.
During automatic checks, the indicator updates rows in place so the open menu stays open and the selected action stays selected if it still exists.
Keep units and the selected Codex and Claude windows explicit so readers do not have to infer meaning from color or the icon.
Update and reset times follow the selected time zone and system, 12-hour or 24-hour format ([readings.py](../ai_usage_tracker/readings.py)).
Check layout changes with [synthetic panel tests](../tests/test_indicator_panel.py).

Last verified: 2026-12-24 at `2.3.0` (candidate).
