"""Conversions that use programs already on this PC: Microsoft Office, LibreOffice and Windows text recognition.

A Job runs outside this process, so the window stays responsive; the caller polls it.
"""
import json
import os
import shutil
import subprocess
import tempfile
import time
import winreg

from . import sheets
from .engine import IMAGE_TYPES, PdfDoc, PdfError, write_atomic

WORD = (".docx", ".doc", ".docm", ".dotx", ".rtf", ".odt", ".html", ".htm", ".mht")
EXCEL = (".xlsx", ".xls", ".xlsm", ".xlsb", ".ods", ".csv")
SLIDES = (".pptx", ".ppt", ".pptm", ".ppsx", ".pps", ".odp")
TEXT = (".txt", ".log", ".md")
OFFICE = WORD + EXCEL + SLIDES
ALL_TYPES = (".pdf",) + IMAGE_TYPES + OFFICE + TEXT
TIMEOUT = 240

# Paths travel in environment variables, never inside the script text. Macros are disabled, files are
# opened read-only, and a dummy password makes protected files fail instead of showing a hidden prompt.
_HEAD = "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; $d=$null; $a=$null; try { "
_TAIL = " } catch { [Console]::Out.Write($_.Exception.Message); exit 3 } finally { "
# An Office program can refuse calls for a moment after an error, so closing is retried. It is left alone if
# the user's own file has opened in it meanwhile.
def _quit(count, quit_):
    return ("foreach($i in 1..8){ try { if($a -and " + count + " -eq 0){ " + quit_ + " }; break } catch { Start-Sleep -Milliseconds 700 } } }")


_WORD = (_HEAD + "$a=New-Object -ComObject Word.Application; $a.Visible=$false; $a.DisplayAlerts=0; $a.AutomationSecurity=3; "
         "$d=$a.Documents.Open($env:PD_IN,$false,$true,$false,'-'); $d.SaveAs2($env:PD_OUT,[int]$env:PD_FMT)"
         + _TAIL + "try { if($d){$d.Close(0)} } catch {}; " + _quit("$a.Documents.Count", "$a.Quit([ref]0)"))
_EXCEL = (_HEAD + "$a=New-Object -ComObject Excel.Application; $a.Visible=$false; $a.DisplayAlerts=$false; $a.AutomationSecurity=3; "
          "$d=$a.Workbooks.Open($env:PD_IN,0,$true,5,'-'); $d.ExportAsFixedFormat(0,$env:PD_OUT)"
          + _TAIL + "try { if($d){$d.Close($false)} } catch {}; " + _quit("$a.Workbooks.Count", "$a.Quit()"))
# PowerPoint has a single instance, which may be the user's own: leave it running if it was running before.
_PPT_HEAD = (_HEAD + "$own=-not (Get-Process POWERPNT -EA SilentlyContinue); $a=New-Object -ComObject PowerPoint.Application; "
             "$sec=$a.AutomationSecurity; $a.AutomationSecurity=3; ")
_PPT_TAIL = (_TAIL + "try { if($d){$d.Close()} } catch {}; try { $a.AutomationSecurity=$sec } catch {}; "
             + _quit("$own -and $a.Presentations.Count", "$a.Quit()"))
_SLIDES = _PPT_HEAD + "$d=$a.Presentations.Open($env:PD_IN,-1,0,0); $d.SaveAs($env:PD_OUT,32)" + _PPT_TAIL
_TO_SLIDES = (_PPT_HEAD + "$d=$a.Presentations.Add(0); $s=Get-Content -Raw -Encoding UTF8 $env:PD_IN | ConvertFrom-Json; "
              "$d.PageSetup.SlideWidth=$s.width; $d.PageSetup.SlideHeight=$s.height; $i=0; foreach($p in $s.pages){ $i++; "
              "$n=$d.Slides.Add($i,12); $null=$n.Shapes.AddPicture($p.file,0,-1,$p.x,$p.y,$p.w,$p.h) }; $d.SaveAs($env:PD_OUT,24)"
              + _PPT_TAIL)
_OCR = (_HEAD + "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
        "$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]; "
        "$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]; "
        "$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics,ContentType=WindowsRuntime]; "
        "$null=[Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]; "
        "$m=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 "
        "-and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1; "
        "function W($o,$t){ $k=$m.MakeGenericMethod($t).Invoke($null,@($o)); $k.Wait(); $k.Result }; "
        "$e=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new($env:PD_LANG)); "
        "if(-not $e){ throw 'This language is not installed in Windows.' }; $n=0; "
        "foreach($f in (Get-Content -Encoding UTF8 $env:PD_IN)){ "
        "$x=W ([Windows.Storage.StorageFile]::GetFileFromPathAsync($f)) ([Windows.Storage.StorageFile]); "
        "$r=W ($x.OpenAsync(0)) ([Windows.Storage.Streams.IRandomAccessStream]); "
        "$b=W ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($r)) ([Windows.Graphics.Imaging.BitmapDecoder]); "
        "$g=W ($b.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap]); "
        "$o=W ($e.RecognizeAsync($g)) ([Windows.Media.Ocr.OcrResult]); $r.Dispose(); "
        "$l=@($o.Lines | ForEach-Object { $_.Words } | ForEach-Object { ,@($_.BoundingRect.X,$_.BoundingRect.Y,$_.BoundingRect.Width,$_.BoundingRect.Height,$_.Text) }); "
        "ConvertTo-Json -Compress -Depth 4 -InputObject $l | Set-Content -Encoding UTF8 ($f + '.json') }"
        + _TAIL + "}")
_LANGS = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
          "$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]; "
          "[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag + '|' + $_.DisplayName }")
# After a cancel: end only hidden Office programs that automation started since the job began.
_CLEAN = ("$t=[DateTimeOffset]::FromUnixTimeSeconds([long]$env:PD_SINCE).LocalDateTime; Get-CimInstance Win32_Process -Filter "
          "'Name=''WINWORD.EXE'' or Name=''EXCEL.EXE'' or Name=''POWERPNT.EXE''' | Where-Object { $_.CommandLine -match "
          "'[-/]Embedding' -and $_.CreationDate -ge $t -and (Get-Process -Id $_.ProcessId).MainWindowHandle -eq 0 } | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")


def _powershell(script):
    exe = os.path.join(os.environ["WINDIR"], r"System32\WindowsPowerShell\v1.0\powershell.exe")
    return [exe, "-NoProfile", "-NonInteractive", "-Command", script]


def _spawn(cmd, env=None):
    return subprocess.Popen(cmd, env={**os.environ, **(env or {})}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)


def has(app):
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, app + r".Application\CLSID"))
        return True
    except OSError:
        return False


def _libreoffice():
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        p = os.path.join(base or "", r"LibreOffice\program\soffice.exe")
        if os.path.exists(p):
            return p


class Job:
    """Tries each attempt in turn until one produces the output file."""

    def __init__(self, attempts, folder, finish, failed):
        self.attempts, self.folder, self.finish, self.failed = attempts, folder, finish, failed
        self.proc, self.reason = None, ""
        self.since = int(time.time()) - 1

    def poll(self):
        """None while running, else the result. Raises PdfError when every attempt failed."""
        if self.proc is None:
            if not self.attempts:
                self.close()
                raise PdfError(self.failed + (f"\n\n{self.reason}" if self.reason else ""))
            cmd, env, self.out = self.attempts.pop(0)
            self.proc, self.started = _spawn(cmd, env), time.monotonic()
            return None
        if self.proc.poll() is None:
            if time.monotonic() - self.started > TIMEOUT:
                self._stop()
                self.reason, self.proc = "It took too long.", None
            return None
        said = self.proc.stdout.read().decode("utf-8", "replace").strip()
        ok, self.proc = self.proc.returncode == 0 and os.path.exists(self.out), None
        if not ok:
            self.reason = said.split("\n")[0].strip()[:160] or self.reason
            return None
        try:
            return self.finish(self.out)
        finally:
            self.close()

    def _stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()
            _spawn(_powershell(_CLEAN), {"PD_SINCE": str(self.since)})

    def cancel(self):
        self._stop()
        self.close()

    def close(self):
        shutil.rmtree(self.folder, ignore_errors=True)


def wait(job):
    """Run a job to the end without a window."""
    while (r := job.poll()) is None:
        time.sleep(0.01)
    return r


def to_pdf(path):
    """Job giving a new PdfDoc from an Office, web or CSV file."""
    ext, name = os.path.splitext(path)[1].lower(), os.path.basename(path)
    tmp = tempfile.mkdtemp(prefix="pdfdesk")
    out = os.path.join(tmp, "out.pdf")
    src = os.path.abspath(path)
    try:
        if ext == ".csv":  # read it here, so the separator does not depend on Windows settings
            with open(path, "rb") as f:
                rows = sheets.read_csv(f.read())
            src = os.path.join(tmp, "table.xlsx")
            with open(src, "wb") as f:
                f.write(sheets.xlsx([(os.path.splitext(name)[0], rows)]))
        elif not os.path.isfile(path):
            raise FileNotFoundError(path)
    except OSError as e:
        shutil.rmtree(tmp, ignore_errors=True)
        raise PdfError(f"Could not open “{name}”.") from e
    app, script = (("Word", _WORD) if ext in WORD else ("Excel", _EXCEL) if ext in EXCEL else ("PowerPoint", _SLIDES))
    attempts = []
    if has(app):
        attempts.append((_powershell(script), {"PD_IN": src, "PD_OUT": out, "PD_FMT": "17"}, out))
    lo = _libreoffice()
    if lo:
        profile = "file:///" + os.path.join(tmp, "profile").replace("\\", "/").replace(" ", "%20")
        attempts.append(([lo, "--headless", "--norestore", f"-env:UserInstallation={profile}", "--convert-to", "pdf",
                          "--outdir", tmp, src], {}, os.path.join(tmp, os.path.splitext(os.path.basename(src))[0] + ".pdf")))

    def finish(p):
        doc = PdfDoc.open(p)
        doc.path, doc._saved = None, -1
        doc.title = os.path.splitext(name)[0] + ".pdf"
        return doc
    why = (f"“{name}” could not be converted. It may be damaged, protected with a password, or empty."
           if attempts else f"Converting “{name}” needs Microsoft {app} or LibreOffice on this PC.")
    return Job(attempts, tmp, finish, why)


def from_text(path):
    with open(path, "rb") as f:
        return PdfDoc.from_text(sheets.decode(f.read()), os.path.splitext(os.path.basename(path))[0] + ".pdf")


def _export(doc):
    """An unprotected copy for the other program. Needs permission to copy."""
    tmp = tempfile.mkdtemp(prefix="pdfdesk")
    try:
        return tmp, doc.extract(range(len(doc))).output()
    except PdfError:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def _deliver(target):
    def finish(p):
        with open(p, "rb") as f:
            write_atomic(target, f.read())
        return target
    return finish


def to_word(doc, target):
    if not has("Word"):
        raise PdfError("Converting to Word needs Microsoft Word on this PC.")
    tmp, data = _export(doc)
    src, out = os.path.join(tmp, "in.pdf"), os.path.join(tmp, "out.docx")
    with open(src, "wb") as f:
        f.write(data)
    return Job([(_powershell(_WORD), {"PD_IN": src, "PD_OUT": out, "PD_FMT": "16"}, out)], tmp, _deliver(target),
               "Word could not convert this PDF.")


class to_excel:
    """Job that reads one page per poll. Needs no other program."""

    def __init__(self, doc, target):
        doc._require_copy()
        self.steps, self.target, self.found = sheets.table_steps(doc), target, []

    def poll(self):
        part = next(self.steps, None)
        if part is not None:
            self.found += part
            return None
        if not self.found:
            raise PdfError("This PDF has no text to put in a table. If it is a scan, use Recognise text first.")
        write_atomic(self.target, sheets.xlsx(self.found))
        return self.target

    def cancel(self):
        self.steps.close()


def to_slides(doc, target, dpi=150):
    if not has("PowerPoint"):
        raise PdfError("Converting to PowerPoint needs Microsoft PowerPoint on this PC.")
    doc._require_copy()
    tmp = tempfile.mkdtemp(prefix="pdfdesk")
    first = doc.page(0).rect
    k = min(4000 / max(first.width, first.height), 1)
    w, h = max(first.width * k, 72), max(first.height * k, 72)
    pages = []
    for i in range(len(doc)):
        page = doc.page(i)
        f = os.path.join(tmp, f"{i}.png")
        page.get_pixmap(dpi=dpi).save(f)
        s = min(w / page.rect.width, h / page.rect.height)
        pw, ph = page.rect.width * s, page.rect.height * s
        pages.append({"file": f, "x": (w - pw) / 2, "y": (h - ph) / 2, "w": pw, "h": ph})
    spec, out = os.path.join(tmp, "spec.json"), os.path.join(tmp, "out.pptx")
    with open(spec, "w", encoding="utf-8") as f:
        json.dump({"width": w, "height": h, "pages": pages}, f)
    return Job([(_powershell(_TO_SLIDES), {"PD_IN": spec, "PD_OUT": out}, out)], tmp, _deliver(target),
               "PowerPoint could not create the slides.")


def ocr_languages():
    """[(tag, name)] installed in Windows."""
    out = _spawn(_powershell(_LANGS)).communicate(timeout=30)[0].decode("utf-8", "replace")
    return [tuple(line.split("|", 1)) for line in out.splitlines() if "|" in line]


def ocr(doc, pages, language, dpi=200):
    """Job that reads text from the images of these pages: {page: [(rect as seen, text)]}."""
    tmp = tempfile.mkdtemp(prefix="pdfdesk")
    files, scale = [], {}
    for p in pages:
        page = doc.page(p)
        k = min(dpi / 72, 9000 / max(page.rect.width, page.rect.height))
        f = os.path.join(tmp, f"{p}.png")
        page.get_pixmap(matrix=doc.matrix(k), alpha=False).save(f)
        files.append(f)
        scale[p] = k
    listing = os.path.join(tmp, "list.txt")
    with open(listing, "w", encoding="utf-8") as f:
        f.write("\n".join(files))

    def finish(_):
        out = {}
        for p, f in zip(pages, files):
            with open(f + ".json", encoding="utf-8-sig") as j:
                words = json.load(j) or []
            out[p] = [((x / scale[p], y / scale[p], (x + w) / scale[p], (y + h) / scale[p]), t) for x, y, w, h, t in words]
        return out
    last = files[-1] + ".json"
    return Job([(_powershell(_OCR), {"PD_IN": listing, "PD_LANG": language}, last)], tmp, finish,
               "Windows could not recognise the text.")
