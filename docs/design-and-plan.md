# PDF Desk: design and plan

**Intent:** one light Windows app that views and edits PDFs and does the everyday
Acrobat-style jobs offline. Approved 2026-12-27.

## Scope
- View: tabs, continuous scroll, zoom, search, outline, dark mode, print
- Edit: change existing text (line or paragraph), add text/images, move, delete, fill forms
- Comment: highlight, underline, strikeout, notes, pen, shapes, stamps, drawn or image signature
- Pages: reorder, rotate, delete, insert, extract, crop, merge, split
- Protect/output: passwords, permanent redaction, watermark, page numbers, compress, export images/text
- Safety: undo/redo for every change; the file on disk changes only on Save (atomic replace)

**Not in version 1:** certificate signatures, Word-style reflow across a document.

## Approaches
1. **Python + Qt + MuPDF (chosen):** strongest free PDF editing; roughly 100-200 MB. AGPL, so the source is public.
2. PDFium-based: permissive licence, weaker text editing.
3. Web shell (Electron/WebView + pdf.js): good viewing, poor content editing, heavier.

## Structure
| File | Responsibility |
|---|---|
| `pdfdesk/engine.py` | `PdfDoc`: every document operation, undo/redo, save. No Qt. |
| `pdfdesk/content.py` | Content-stream scanner that locates image placements. |
| `pdfdesk/fonts.py` | Finds Windows fonts that match a PDF font. |
| `pdfdesk/view.py` | Page canvas: rendering, tools, inline editors. |
| `pdfdesk/window.py` | Main window, tool tabs, side panels, dialogs. |
| `pdfdesk/convert.py` | Jobs that run Office, LibreOffice or Windows OCR outside the app. |
| `pdfdesk/sheets.py` | Table detection, CSV and a small .xlsx writer. |
| `pdfdesk/update.py` | Finds and downloads new releases, checks their SHA-256, starts the installer. |
| `pdfdesk/recent.py` | Start screen thumbnails of recent files. |
| `pdfdesk/single.py` | One window per user: later launches send their files to it. |
| `installer/` | Per-user installer and uninstaller (C#). |
| `tests/` | Engine tests and UI tests that drive the real window. |

All engine coordinates are **unrotated page points, origin top left**; the view maps rotation.

## Tasks
1. Engine with tests per operation
2. View and window with tests that drive the tools with mouse events
3. Package with PyInstaller and test the packaged exe

## Review focus (each has a test)
- Rotated pages: edits land where the user clicked
- Password-protected files stay protected after edit and save; restricted files are read-only
- Editing one line never removes characters from tightly spaced neighbours
- A failed save (locked file) leaves the original intact and the document still marked unsaved
- Editing text while redactions are pending must not apply those redactions
