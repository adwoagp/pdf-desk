# PDF Desk

A light PDF viewer and editor for Windows. Everything stays on your PC.

- View, search, print, dark mode; every double-clicked PDF opens as a tab in one window
- Edit text and images, add text, page numbers and watermarks, fill in forms
- Highlight, notes, drawing, shapes, stamps, signature
- Cut, copy, paste, reorder, rotate, replace, crop, merge, split and mix pages; 2 or 4 pages per sheet; bookmarks
- Create PDFs from Word, Excel, PowerPoint, web pages, images and text
- Convert PDFs to Word, Excel, PowerPoint, images and text; recognise text in scans
- Permanent redaction, passwords, smaller files, export to images or text

Run `PDF Desk Setup.exe` to install (no admin rights needed), or build it as shown below.

## Build from source
```
pip install -r requirements.txt
python make_icon.py
python build.py
python build_installer.py
python -m pytest -n 4
```
Use a short folder path: Windows path limits can break the install.

Office conversions use Microsoft Office on the same PC, or LibreOffice for creating PDFs. Text recognition uses the
languages installed in Windows. Nothing is uploaded.

Uses MuPDF (PyMuPDF) under the AGPL and Qt under the LGPL. If you give the app to others, the AGPL requires you to
share its source code or to buy a MuPDF licence.
