"""Build the Windows app into dist/ and drop library parts it never uses."""
import os
import shutil
import sys
import tempfile

import PyInstaller.__main__

here = os.path.dirname(os.path.abspath(__file__))
work = os.path.join(tempfile.gettempdir(), "pdfdesk-build")
icon = os.path.join(here, "app.ico")
args = ["--noconfirm", "--windowed", "--name", "PDF Desk", "--icon", icon, "--add-data", icon + ";.",
        "--add-data", os.path.join(here, "logo.png") + ";.", "--add-data", os.path.join(here, "LICENSE") + ";.", "--add-data", os.path.join(here, "app.png") + ";.",
        "--distpath", os.path.join(here, "dist"), "--workpath", work, "--specpath", work]
for m in ("tkinter", "numpy", "PIL", "onnxruntime"):
    args += ["--exclude-module", m]
PyInstaller.__main__.run(args + [os.path.join(here, "main.py")])
lib = os.path.join(here, "dist", "PDF Desk", "_internal")
for part in ("pymupdf/layout", "PySide6/translations", "PySide6/opengl32sw.dll"):
    p = os.path.join(lib, part)
    shutil.rmtree(p) if os.path.isdir(p) else os.path.exists(p) and os.remove(p)
size = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(lib) for f in fs)
print(f"Built, {size / 1e6:.0f} MB", file=sys.stderr)
