# Panel indicator

Burnstrip publishes one transparent image through AyatanaAppIndicator, not a native text label or a global shell style.
The [launcher icon](BRANDING.md) is separate from this image.

## Default layout

The default strip pairs a balance glyph with `$42.75` and a quota glyph with `74%` in the [demo](../burnstrip/demo.py).
These [original Burnstrip glyphs](BRANDING.md) distinguish the readings without using provider logos.
The dollar value is the balance; the percentage is allowance remaining for the selected weekly or session window.

| Element | Default |
| --- | --- |
| Image height | 22 physical pixels |
| Provider icon | 16 × 16 pixels, centered vertically |
| Text | Ubuntu Regular at 12 px, white |
| Icon to value | 5 px |
| Between providers | 12 px, no trailing gap |

[Appearance settings](../burnstrip/config.py) control order, sizes, gaps, icons and burn highlighting.
The [renderer](../burnstrip/ui/strip.py) caps icon and font sizes at 22 px and removes the icon gap when icons are hidden.
Desktop scaling and font fallback can change the apparent size.

## States and accessibility

- Pending readings show `$--.--` or `--%` when disconnected providers are visible.
- A persistent failure shows `!` for the affected provider only, or hides it when disconnected providers are hidden.
- With no visible readings, the indicator shows three bars and keeps the settings menu available.
- When enabled, amber balance text (`#f6d32d`) marks a rate at or above the configured threshold, independently of notification delivery.

The [GTK menu](../burnstrip/ui/indicator.py) names providers and publishes an accessible description alongside the image.
Keep units and the selected Codex window explicit so readers do not have to infer meaning from color or the icon.
Update and reset times follow the selected time zone and system, 12-hour or 24-hour format ([readings.py](../burnstrip/readings.py)).
Check layout changes with [synthetic panel tests](../tests/test_indicator_panel.py).

Last verified: 2026-12-16 at Burnstrip v1.
