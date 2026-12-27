"""Pack dist/PDF Desk into one setup file. Run build.py first. Uses the C# compiler that ships with Windows."""
import os
import subprocess
import sys
import tempfile
import zipfile

here = os.path.dirname(os.path.abspath(__file__))
app = os.path.join(here, "dist", "PDF Desk")
src = os.path.join(here, "installer")
out = os.path.join(here, "dist", "PDF Desk Setup.exe")
csc = os.path.join(os.environ["WINDIR"], r"Microsoft.NET\Framework64\v4.0.30319\csc.exe")


def compile_(target, *extra):
    refs = ["System.Windows.Forms", "System.Drawing", "System.IO.Compression", "System.IO.Compression.FileSystem",
            "Microsoft.CSharp", "System.Core"]
    r = subprocess.run([csc, "/nologo", "/target:winexe", "/platform:x64", "/optimize", "/codepage:65001", "/out:" + target,
                        "/win32icon:" + os.path.join(here, "app.ico"),
                        "/win32manifest:" + os.path.join(src, "setup.manifest"),
                        *["/r:" + x + ".dll" for x in refs], *extra, os.path.join(src, "Setup.cs")],
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit(r.stdout + r.stderr)


with tempfile.TemporaryDirectory() as tmp:
    un, pack = os.path.join(tmp, "Uninstall.exe"), os.path.join(tmp, "app.zip")
    compile_(un, "/define:UNINSTALLER")
    with zipfile.ZipFile(pack, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.write(un, "Uninstall.exe")
        for d, _, files in os.walk(app):
            for f in files:
                p = os.path.join(d, f)
                z.write(p, os.path.relpath(p, app))
    compile_(out, "/resource:" + pack + ",app.zip")
print(f"{out}  {os.path.getsize(out) / 1e6:.0f} MB")
