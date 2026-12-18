# CV Design Specification

Implemented by `services/render/`. Page: A4 (210 × 297 mm) by default; US Letter when the CV's contact location is in the US or Canada.

## Typography
| Element | Font (LTR) | Size base → min | Style |
|---------|------------|-----------------|-------|
| Name | Calibri (fallback Carlito / Noto Sans) | 20 → 16 pt | Bold |
| Headline | same | 11 → 10 pt | Regular, colour #333333 |
| Contact line | same | 10 → 9 pt | Regular, separated by " · " |
| Section heading | same | 11.5 → 10.5 pt | Bold, ALL CAPS (EN only), 0.5 pt bottom border |
| Entry title line | same | 11 → 10 pt | Bold title, regular employer, dates right-aligned via tab stop |
| Body / bullets | same | 11 → 10 pt | Regular, line spacing 1.0–1.08 |

RTL (Arabic/Hebrew): Noto Sans Arabic / Noto Sans Hebrew, same sizes; paragraphs set `w:bidi`, runs `w:rtl`; alignment right; Latin terms kept as separate LTR runs; dates tab stop on the left.

All text is black or #333333 on white. No colour fills, no icons.

## Spacing
* Margins: 18 mm base → 12.7 mm min (all sides).
* Space before section heading 8 pt → 4 pt; after 3 pt → 2 pt.
* Space between entries 4 pt → 2 pt. Bullet hanging indent 4 mm.

## Fit ladder (applied in order until the PDF has one page)
1. Margins 18 → 15 → 12.7 mm
2. Section/entry spacing to minimum
3. Body 11 → 10.5 → 10 pt
4. Name 20 → 16 pt
5. Stop. Render 2 pages and report: "Your CV content needs two pages at readable sizes. Consider removing older or less relevant items yourself."

Never: shrink below minimums, remove content automatically, use condensed fonts, or put text in multiple columns.

## Structure rules
* Exactly the section order in `cv_rewriting.md`.
* Empty sections are omitted.
* Dates aligned on one tab stop; `Present` for current roles.
* Document properties: Title = "<Name> — CV", Author = candidate name, no company/template metadata.
