---
name: Rebook
description: A daylight timetable for verifying meeting changes.
colors:
  evergreen: "#173b32"
  canvas: "#edf2ee"
  surface: "#ffffff"
  ink: "#1a2923"
  muted: "#54685e"
  line: "#dbe5de"
  action: "#205c45"
  mint: "#e6f1e8"
  busy: "#e0e6e9"
  focus: "#faefce"
  taken: "#fbecdf"
  stop: "#8a382f"
typography:
  headline:
    fontFamily: "Public Sans, Segoe UI, system-ui, sans-serif"
    fontSize: "2.12rem"
    fontWeight: 760
    lineHeight: 1.2
    letterSpacing: "-.039em"
  body:
    fontFamily: "Public Sans, Segoe UI, system-ui, sans-serif"
    fontSize: ".9375rem"
    fontWeight: 400
    lineHeight: 1.5
rounded:
  control: "7px"
  panel: "12px"
spacing:
  desk-gap: "16px"
  panel-inset: "20px"
  workspace-inset: "32px"
components:
  button-primary:
    backgroundColor: "{colors.action}"
    textColor: "{colors.surface}"
    rounded: "{rounded.control}"
    padding: "6px 12px"
  panel:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
---

# Design system: Rebook

## Overview

The calendar shows the decision; the log explains it. Rebook is a daylight workspace for reading a request, seeing which slot was tried, and checking the artifact written at the end. The local sandbox badge distinguishes the desk from a live external calendar.

## Colors

Evergreen marks navigation, green marks the primary action and recorded meeting, and sage separates the working surface from the page. Focus and contested time use different warm fills and line treatments; all states also have text. Rust marks Stop and errors. The calendar hatching encodes a time state and does not appear on decorative surfaces.

## Typography

Use the locally served [Public Sans variable font](rebook/static/public-sans.woff2), with its [SIL Open Font License](rebook/static/public-sans-OFL.txt). System fonts cover glyphs outside the shipped Latin subset. Times use tabular numerals; monospace is reserved for run IDs and reference hashes.

## Layout

Desktop places scheduling chat and inbox side by side above the shared calendar and live activity. The Test lab and Run history have their own destinations. Navigation moves to the top below 900px; the desk stacks below 690px. Stop lives in the sticky utility bar throughout. Calendar entries have a full-size list alternative on touch and when tracks contain narrow slots.

## Elevation & Depth

Panels are flat. Shadow marks an overlaid disclosure or notification, with no simulated depth on the calendar itself.

## Shapes

Use a 12px radius on work panels and 7px on actions and form controls. Calendar blocks use a tighter 4px radius so interval boundaries stay legible.

## Components

- Calendar spans correspond to actual intervals. The confirmed, previous, candidate, focus, and taken states remain distinguishable with labels and line styles.
- The decision log appends entries; it follows progress without moving a reader who has scrolled back. The final booking gets one brief emphasis. Reduced-motion displays the resulting state directly.
- Receipt actions reveal the reply and file downloads. Keep proof verification in the same view so the result stays close to what was verified.
- The chat asks for one missing detail at a time. Time offers are buttons and stay proposals until chosen and saved. A completed scheduling message links to the existing receipt view.

## Do's and Don'ts

- Lead with the actual request and resulting time.
- Reserve saturated accents for actions, selections, and meaningful calendar states.
- Keep imported message details private. Use the interpreted window and structured outcome in the desk.
- Avoid fabricated activity, aggregate statistics without evidence, and decorative motion.
