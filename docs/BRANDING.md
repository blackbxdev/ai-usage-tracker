# AI Usage Tracker artwork and credits

## Application icon

<img src="../assets/ai-usage-tracker.png" width="96" height="96" alt="Mint gauge around three white bars on navy">

The [SVG source](../assets/ai-usage-tracker.svg) pairs a usage gauge with a rising bar chart.
The [social preview](../assets/showcase/social.png) combines the mark with a sample panel reading.
It contains no provider marks, embedded images, external resources or font dependencies.

The [512 × 512 RGBA PNG](../assets/ai-usage-tracker.png) is the launcher artwork.
Keep the transparent corners and square canvas when regenerating it.
The [installer](../install.sh) uses `assets/ai-usage-tracker.png` when available and otherwise retains the `utilities-system-monitor` fallback from the desktop template.
Do not substitute this launcher icon for the 22-pixel panel image defined in [DESIGN.md](DESIGN.md).

The README badges are local SVGs in `assets/badges/`.
The CI badge links to workflow runs and does not assert a build result.

## Provider favicons and author credit

AI Usage Tracker bundles three third-party favicons to identify readings in the panel and settings preview offline:

- [balance.png](../assets/providers/balance.png) shows the OpenRouter mark, which belongs to [OpenRouter](https://openrouter.ai/brand).
- [quota.png](../assets/providers/quota.png) shows the OpenAI mark for Codex, which belongs to [OpenAI](https://openai.com/brand/).
- [claude.png](../assets/providers/claude.png) shows Anthropic's corporate mark for Claude.
  It preserves the 48 × 48 RGBA frame from [Anthropic's favicon](https://www.anthropic.com/favicon.ico) without cropping or recoloring.
  Source ICO SHA-256: `45fa55283b0671b71451d4e067932e3d4ae57eeb7b59582c4c3c1ab21558b0a4`.

Anthropic, Claude and the Anthropic mark are trademarks of Anthropic, PBC.
AI Usage Tracker is an independent project, not affiliated with or endorsed by OpenRouter, OpenAI or Anthropic.
AI Usage Tracker's [PolyForm Shield license](../LICENSE) grants no rights to use or redistribute these favicons.
Check each owner's terms before reusing the artwork.

Keep the provider names and units in the menu so the readings remain clear when icons are hidden.

The [About panel](../ai_usage_tracker/ui/dialogs.py) credits the author and links to the project and license.
The author link uses a native external-link icon from the desktop theme rather than a social network logo.

## Provider icon defaults

The [icon picker](../ai_usage_tracker/ui/icon_picker.py) changes the panel and preview, not the application launcher.
For each provider, AI Usage Tracker [tries these sources in order](../ai_usage_tracker/ui/icons.py) and uses the first readable, valid image:

1. **Custom:** the PNG selected under **Settings → Appearance → Provider icons**.
2. **Local default:** `openrouter.png`, `codex.png` or `claude.png` in the `icons/` subdirectory of the [AI Usage Tracker configuration directory](../ai_usage_tracker/paths.py), normally `~/.config/ai-usage-tracker/icons/`.
3. **Built-in:** the bundled favicon for that provider.

If none loads, AI Usage Tracker draws a white ring.
If the picker says **Using default**, the selected file could not be used.
Choose a replacement or click **Reset** and **Save** to clear the selection.
To return to the bundled favicon when a local default exists, also move or rename that default file.

Use a regular, non-animated PNG with visible content, no larger than 1 MiB or 1024 pixels on either side.
The loader rejects symbolic links and fits the image into a square without stretching it.
Only use artwork you have permission to use.

## Trademark guidance

The [software license](../LICENSE) does not grant trademark rights in the AI Usage Tracker name or logo or in third-party marks.
Use the AI Usage Tracker name to identify the project accurately.
For a fork, choose distinct branding so users can tell it apart from an official build.
Avoid suggesting sponsorship or endorsement by AI Usage Tracker or any third party.
This guidance does not change the software license or limit uses permitted by law.

Provider names belong to their respective rights holders.

Last verified: 2026-12-19 at `d4f8d52` with the Claude favicon change.
