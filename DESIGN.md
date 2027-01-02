---
name: "SmarTidy — OpenAI Codex Desktop"
description: "Minimalist, near-monochrome desktop workbench inspired by VoltAgent/awesome-design-md (openai/DESIGN.md) and the OpenAI Codex Desktop experience."
version: "1.0"
colors:
  light:
    bg_canvas: "#FFFFFF"
    bg_sidebar: "#F9F9F9"
    bg_surface: "#FFFFFF"
    bg_surface_alt: "#F7F7F8"
    bg_surface_hover: "#EFEFEF"
    bg_input: "#FFFFFF"
    border: "#E5E5E5"
    border_subtle: "#ECECEC"
    border_strong: "#D4D4D8"
    text_primary: "#0D0D0D"
    text_secondary: "#5D5D5D"
    text_muted: "#8E8E93"
    accent_bg: "#0D0D0D"
    accent_hover: "#262626"
    accent_fg: "#FFFFFF"
    focus_ring: "#2563EB"
    match_fg: "#047857"
    warn_fg: "#B45309"
    dup_fg: "#6D28D9"
    ai_fg: "#1D4ED8"
    error_fg: "#B91C1C"
  dark:
    bg_canvas: "#0D0D0D"
    bg_sidebar: "#141414"
    bg_surface: "#171717"
    bg_surface_alt: "#1F1F1F"
    bg_surface_hover: "#2A2A2A"
    bg_input: "#141414"
    border: "#262626"
    border_subtle: "#1F1F1F"
    border_strong: "#3A3A3A"
    text_primary: "#F3F3F3"
    text_secondary: "#A1A1AA"
    text_muted: "#71717A"
    accent_bg: "#FFFFFF"
    accent_hover: "#E4E4E7"
    accent_fg: "#0D0D0D"
    focus_ring: "#60A5FA"
    match_fg: "#34D399"
    warn_fg: "#FBBF24"
    dup_fg: "#A78BFA"
    ai_fg: "#60A5FA"
    error_fg: "#F87171"
typography:
  ui_family: "Segoe UI Variable Text, Segoe UI, Microsoft YaHei UI"
  mono_family: "Cascadia Mono, Consolas, Courier New"
  title: { size: "20px", weight: "600" }
  section: { size: "13px", weight: "600" }
  body: { size: "12.5px", weight: "400" }
  caption: { size: "11px", weight: "400" }
  kpi: { size: "24px", weight: "600" }
radius:
  card: "10px"
  row: "8px"
  input: "8px"
  button_pill: "16px"
  button_compact: "8px"
  badge: "6px"
  pill: "11px"
  checkbox: "4px"
---

# SmarTidy Design System (`Codex` Aesthetic)

## 1. Visual Theme & Atmosphere
- **Editorial Monochrome Workbench**: Inspired by `openai/DESIGN.md` in `VoltAgent/awesome-design-md` and the OpenAI Codex desktop application.
- **Restraint First**: Structural chrome (sidebar, canvas, headers, buttons, dividers) is strictly near-monochrome black, white, and crisp neutral grays.
- **Data-Driven Color Only**: Muted semantic tints (emerald, amber, violet, Codex blue, crimson) appear strictly to communicate file-operation safety states—existing destination, new folder / needs confirmation, duplicate quarantine, AI suggestion / focus ring, and destructive/error feedback.
- **Flat, Hairline Elevation**: Depth is expressed with `1px` crisp hairlines and subtle tonal surface shifts rather than heavy drop shadows.

## 2. Color Palette & Roles
- **Canvas (`#FFFFFF` / `#0D0D0D`)**: Main workspace background on the right split pane.
- **Sidebar (`#F9F9F9` / `#141414`)**: Subtle separated left rail (`228px`) divided by a `1px` vertical hairline.
- **Surface (`#FFFFFF` / `#171717`)**: Flat bordered cards for configuration, KPI stats, lists, and dialogs.
- **Surface Alt (`#F7F7F8` / `#1F1F1F`)**: Segmented control tracks, secondary pill fills, notice strips, and code/rule editor wells.
- **Primary Action (`#0D0D0D` ink / `#FFFFFF` text in Light; inverted in Dark)**: Full-pill monochrome buttons reserved for the primary action on each view (`开始扫描`, `开始安全整理`, `保存设置`, `保存 AI 设置`).
- **Focus Ring (`#2563EB` / `#60A5FA`)**: Single chromatic interactive cue for focused inputs and active AI accents.
- **Semantic Status Tints**:
  - **Existing Directory (Emerald)**: Ready-to-move items going into folders that already exist.
  - **New Directory / Pending / Low Confidence (Amber)**: Items that require creating a new folder, user approval, or manual review.
  - **Duplicate Quarantine (Violet)**: Exact duplicate files safely moved without deletion.
  - **AI / Manual (Codex Blue)**: AI-classified suggestions, confidence scores, and online mode indicator.
  - **Danger / Error (Crimson)**: Undo, delete record, clear cache, or error badges.

## 3. Typography
- **UI Sans**: `"Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI"` — clean legibility across English and Simplified Chinese.
- **Monospace**: `"Cascadia Mono", "Consolas"` — used for file sizes, extensions, counts, KPI numerals, batch IDs, and local filesystem paths.
- **Hierarchy**: Clear visual contrast using weight and color opacity rather than oversized headings.

## 4. Border Radius & Elevation
- **Primary CTAs & Navigation**: Pill-shaped (`16px`–`18px` radius on `32px`–`36px` tall buttons) creating a crisp geometric contrast with softly squared cards.
- **Cards**: `10px` radius, `1px solid border`, zero heavy shadows.
- **List Rows & Sub-panels**: `8px` radius, `1px solid border`.
- **Inputs & Dropdowns**: `8px` radius, `1px solid border`, `focus_ring` border when focused.
- **Badges & Destination Pills**: `6px` radius for compact status badges, `10px`–`11px` radius for destination path pills.
- **Checkboxes**: `4px` radius, `16px × 16px`, inverted high-contrast check fill when selected.

## 5. Component Stylings
- **Sidebar Navigation**: Flush left rail with minimal geometric brand mark, numbered workspace links (`01`–`04`), active tonal pill highlight, bottom mode badge, and dark-mode toggle switch.
- **Segmented Control**: Pill track in `bg_surface_alt` with crisp elevated `bg_surface` active segment and `1px` border.
- **Virtualized Lists (`QListView`)**: Smooth per-pixel scrolling (`ScrollPerPixel`), custom-painted rounded cards, generous padding, elided paths/reasons so nothing overlaps at `960px` minimum width.
- **Scrollbars**: Slim `6px` rounded neutral thumbs, invisible track background, zero arrow buttons.

## 6. Layout & Spacing
- **Window**: Default `1160 × 760`, minimum `960 × 620`.
- **Split Pane**: `228px` fixed sidebar + flexible content pane with `28px` horizontal and `24px` vertical padding.
- **Vertical Rhythm**: `16px` between major sections, `12px` between toolbar and list card, `8px`–`10px` inside compact toolbars.

## 7. Do's and Don'ts
- **Do**: Keep structural chrome neutral and monochrome so status badges and destination pills stand out immediately.
- **Do**: Use monospace numerals and paths for quick scanning and visual alignment.
- **Do**: Elide long filenames and paths cleanly against available card width.
- **Don't**: Introduce saturated brand gradients, rainbow cards, or heavy drop shadows.
- **Don't**: Nest dozens of heavy widgets inside scrollable containers for large file lists; always use Qt Model/View virtualization.
