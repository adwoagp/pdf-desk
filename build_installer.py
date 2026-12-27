"""Pack dist/PDF Desk into one setup file. Run build.py first. Uses the C# compiler that ships with Windows."""
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

from pdfdesk import AUTHOR, COPYRIGHT, __version__

here = os.path.dirname(os.path.abspath(__file__))
app = os.path.join(here, "dist", "PDF Desk")
src = os.path.join(here, "installer")
out = os.path.join(here, "dist", "PDF Desk Setup.exe")
csc = os.path.join(os.environ["WINDIR"], r"Microsoft.NET\Framework64\v4.0.30319\csc.exe")


def details(path):
    """Version and author for the C# side, from pdfdesk/__init__.py."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"""using System.Reflection;
[assembly: AssemblyVersion("{__version__}.0")]
[assembly: AssemblyInformationalVersion("{__version__}")]
[assembly: AssemblyCompany("{AUTHOR}")]
[assembly: AssemblyCopyright("{COPYRIGHT}")]
static class Info {{ public const string Version = "{__version__}", Author = "{AUTHOR}", Copyright = "{COPYRIGHT}"; }}
""")
    return path


def compile_(target, info, *extra):
    refs = ["System.Windows.Forms", "System.Drawing", "System.IO.Compression", "System.IO.Compression.FileSystem",
            "Microsoft.CSharp", "System.Core"]
    r = subprocess.run([csc, "/nologo", "/target:winexe", "/platform:x64", "/optimize", "/codepage:65001", "/out:" + target,
                        "/win32icon:" + os.path.join(here, "app.ico"),
                        "/win32manifest:" + os.path.join(src, "setup.manifest"),
                        *["/r:" + x + ".dll" for x in refs], *extra, info, os.path.join(src, "Setup.cs")],
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit(r.stdout + r.stderr)


with tempfile.TemporaryDirectory() as tmp:
    un, pack = os.path.join(tmp, "Uninstall.exe"), os.path.join(tmp, "app.zip")
    info = details(os.path.join(tmp, "Info.cs"))
    compile_(un, info, "/define:UNINSTALLER")
    with zipfile.ZipFile(pack, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.write(un, "Uninstall.exe")
        for d, _, files in os.walk(app):
            for f in files:
                p = os.path.join(d, f)
                z.write(p, os.path.relpath(p, app))
    compile_(out, info, "/resource:" + pack + ",app.zip", *[f"/resource:{os.path.join(here, n)},{n}" for n in ("app.png", "logo.png")])
shutil.copyfile(out, os.path.join(here, "dist", f"PDF-Desk-Setup-{__version__}.exe"))  # the name the updater looks for
print(f"{out}  {os.path.getsize(out) / 1e6:.0f} MB")
