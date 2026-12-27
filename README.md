# PDF Desk

<img src="logo.png" width="72" alt="GP logo">

Made by Genta Prekazi

A light PDF viewer and editor for Windows. Everything stays on your PC.

- View one or two pages, scrolling or page by page, full screen, search, print, dark mode; every double-clicked PDF opens as a tab in one window
- Edit text and images, add text, page numbers and watermarks, fill in forms
- Highlight, notes, drawing, shapes, stamps, signature
- Cut, copy, paste, reorder, rotate, replace, crop, merge, split and mix pages; 2 or 4 pages per sheet; bookmarks
- Create PDFs from Word, Excel, PowerPoint, web pages, images and text
- Convert PDFs to Word, Excel, PowerPoint, images and text; recognise text in scans
- Permanent redaction, passwords, smaller files, export to images or text

**[Download the latest version](https://github.com/adwoagp/pdf-desk/releases/latest)** and run it. No admin rights needed.
PDF Desk checks once a day for a new version and can install it for you. You can turn this off under File > About.

## Build from source
```
pip install -r requirements.txt
python make_icon.py
python make_logo.py
python build.py
python build_installer.py
python -m pytest -n 4
```
Use a short folder path: Windows path limits can break the install.

Office conversions use Microsoft Office on the same PC, or LibreOffice for creating PDFs. Text recognition uses the
languages installed in Windows. Nothing is uploaded.

## Licence
Copyright (C) 2026 Genta Prekazi. Free software under the [GNU Affero General Public License v3](LICENSE), without any
warranty. It uses MuPDF through PyMuPDF (AGPL) and Qt through PySide6 (LGPL).
