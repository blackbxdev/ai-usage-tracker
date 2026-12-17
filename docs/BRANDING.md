# Burnstrip artwork and credits

## Application icon

<img src="../assets/burnstrip.png" width="96" height="96" alt="Orange flame above two amber strips on a dark tile">

The [SVG source](../assets/burnstrip.svg) is an original drawing for Burnstrip, built from a rounded rectangle and four filled paths.
The flame represents the spending rate and the two strips represent the paired readings.
It contains no provider marks, embedded images, external resources or font dependencies.

The [512 × 512 RGBA PNG](../assets/burnstrip.png) is the launcher artwork.
Keep the transparent corners and square canvas when regenerating it.
The [installer](../install.sh) uses `assets/burnstrip.png` when available and otherwise retains the `utilities-system-monitor` fallback from the desktop template.
Do not substitute this launcher icon for the 22-pixel panel image defined in [DESIGN.md](DESIGN.md).

The README badges are local SVGs in `assets/badges/`.
The CI badge links to workflow runs and does not assert a build result.

## Provider favicons and author credit

Burnstrip bundles two third-party favicons to identify readings in the panel and settings preview:

- [balance.png](../assets/providers/balance.png) shows the OpenRouter mark, which belongs to [OpenRouter](https://openrouter.ai/brand).
- [quota.png](../assets/providers/quota.png) shows the OpenAI mark for Codex, which belongs to [OpenAI](https://openai.com/brand/).

Burnstrip is an independent project, not affiliated with or endorsed by OpenRouter or OpenAI.
Burnstrip's [PolyForm Shield license](../LICENSE) grants no rights to use or redistribute these favicons.
Check each owner's terms before reusing the artwork.

Keep the provider names and units in the menu so the readings remain clear when icons are hidden.

The [About panel](../burnstrip/ui/dialogs.py) credits the author and links to the project and license.
The author link uses a native external-link icon from the desktop theme rather than a social network logo.

## Provider icon defaults

The [icon picker](../burnstrip/ui/icon_picker.py) changes the panel and preview, not the application launcher.
For each provider, Burnstrip [tries these sources in order](../burnstrip/ui/icons.py) and uses the first readable, valid image:

1. **Custom:** the PNG selected under **Settings → Appearance → Provider icons**.
2. **Local default:** `openrouter.png` or `codex.png` in the `icons/` subdirectory of the [Burnstrip configuration directory](../burnstrip/paths.py), normally `~/.config/burnstrip/icons/`.
3. **Built-in:** the bundled favicon for that provider.

If none loads, Burnstrip draws a white ring.
If the picker says **Using default**, the selected file could not be used.
Choose a replacement or click **Reset** and **Save** to clear the selection.
To return to the bundled favicon when a local default exists, also move or rename that default file.

Use a regular, non-animated PNG with visible content, no larger than 1 MiB or 1024 pixels on either side.
The loader rejects symbolic links and fits the image into a square without stretching it.
Only use artwork you have permission to use.

## Trademark guidance

The [software license](../LICENSE) does not grant trademark rights in the Burnstrip name or logo or in third-party marks.
Use the Burnstrip name to identify the project accurately.
For a fork, choose distinct branding so users can tell it apart from an official build.
Avoid suggesting sponsorship or endorsement by Burnstrip or any third party.
This guidance does not change the software license or limit uses permitted by law.

Provider names belong to their respective rights holders.

Last verified: 2026-12-16 at `v1.0.0`.
