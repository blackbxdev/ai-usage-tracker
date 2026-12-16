# Burnstrip artwork and credits

## Application icon

<img src="../assets/burnstrip.png" width="96" height="96" alt="Orange flame above two amber strips on a dark tile">

The [SVG source](../assets/burnstrip.svg) is an original drawing for Burnstrip, built from a rounded rectangle and four filled paths.
The flame represents the spending rate and the two strips represent the paired readings.
It contains no provider marks, embedded images, external resources or font dependencies.

The [512 × 512 RGBA PNG](../assets/burnstrip.png) is a raster export of that SVG using GdkPixbuf.
Keep the transparent corners and square canvas when regenerating it.
The [installer](../install.sh) uses `assets/burnstrip.png` when available and otherwise retains the `utilities-system-monitor` fallback from the desktop template.
Do not substitute this launcher icon for the 22-pixel panel image defined in [DESIGN.md](DESIGN.md).

The README badges are local SVGs in `assets/badges/`.
The CI badge links to workflow runs and does not assert a build result.

## Provider glyphs and author credit

Burnstrip uses original, non-branded glyphs for the OpenRouter balance and Codex allowance in the panel and settings preview.
These symbols identify the readings, not the providers' brands.
Keep the provider names and units in the menu so the readings remain clear when icons are hidden.

The [About panel](../burnstrip/ui/dialogs.py) credits the author and links to the project and license.
The author link uses a native external-link icon from the desktop theme rather than a social network logo.

## Trademark guidance

The [software license](../LICENSE) does not grant trademark rights in the Burnstrip name or logo or in third-party marks.
Use the Burnstrip name to identify the project accurately.
For a fork, choose distinct branding so users can tell it apart from an official build.
Avoid suggesting sponsorship or endorsement by Burnstrip or any third party.
This guidance does not change the software license or limit uses permitted by law.

Provider names belong to their respective rights holders.
This guide grants no rights to redistribute third-party artwork and does not imply provider endorsement.

Last verified: 2026-12-16 at Burnstrip v1.
