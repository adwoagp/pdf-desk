"""Find, download and start new versions from the GitHub releases of this project.

Only the latest version number is requested; nothing about the user or their files is sent. An installer is used
only if it comes from this project's release page and matches the SHA-256 that GitHub publishes for it.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass

from . import __version__
from .engine import PdfError

PROJECT = "https://github.com/adwoagp/pdf-desk"
LATEST = "https://api.github.com/repos/adwoagp/pdf-desk/releases/latest"
FILES = PROJECT + "/releases/download/"
MAX_BYTES = 400_000_000
DAY = 24 * 3600


@dataclass
class Release:
    version: str
    url: str
    sha256: str
    size: int
    page: str


def number(version):
    """'v1.4.0' -> (1, 4, 0); None if it is not a plain version."""
    m = re.fullmatch(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})", version or "")
    return m and tuple(map(int, m.groups()))


def parse(data):
    """The Release in GitHub's answer if it is newer than this version, else None."""
    new = number(data.get("tag_name"))
    if not new or new <= number(__version__) or data.get("draft") or data.get("prerelease"):
        return None
    version = ".".join(map(str, new))
    for a in data.get("assets", ()):
        digest = re.fullmatch(r"sha256:([0-9a-f]{64})", a.get("digest") or "")
        if (a.get("name") == f"PDF-Desk-Setup-{version}.exe" and digest and a.get("state") == "uploaded"
                and a.get("browser_download_url", "").startswith(FILES) and 0 < a.get("size", 0) <= MAX_BYTES):
            return Release(version, a["browser_download_url"], digest[1], a["size"], f"{PROJECT}/releases/tag/v{version}")
    return None


def _folder():
    """One fixed place for downloads: scanning a large temp folder for old ones can take very long."""
    path = os.path.join(tempfile.gettempdir(), "pdfdesk-update")
    os.makedirs(path, exist_ok=True)
    return path


def _open(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "PDF-Desk"}), timeout=20)


class _Task:
    """Runs work() in a thread. poll() gives None while running, then (result,), or raises PdfError."""
    failed = ""

    def __init__(self):
        self.stop, self.result, self.error = threading.Event(), None, None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        try:
            self.result = (self.work(),)
        except PdfError as e:
            self.error = e
        except Exception as e:  # network, disk or malformed answer
            self.error = PdfError(self.failed)
            self.error.__cause__ = e

    def poll(self):
        if self.thread.is_alive():
            return None
        if self.error:
            raise self.error
        return self.result

    def cancel(self):
        self.stop.set()


class Check(_Task):
    failed = "Could not check for updates. Check your internet connection and try again."

    def work(self):
        for name in os.listdir(_folder()):  # installers of past updates
            old = os.path.join(_folder(), name)
            if time.time() - os.path.getmtime(old) > 600:
                shutil.rmtree(old, ignore_errors=True)
        with _open(LATEST) as r:
            return parse(json.loads(r.read(5_000_000)))


class Download(_Task):
    failed = "The update could not be downloaded. Check your internet connection and try again."

    def __init__(self, release):
        self.release, self.progress = release, 0
        super().__init__()

    def work(self):
        r = self.release
        folder = tempfile.mkdtemp(dir=_folder())
        path, digest, done = os.path.join(folder, f"PDF-Desk-Setup-{r.version}.exe"), hashlib.sha256(), 0
        try:
            with _open(r.url) as src, open(path, "wb") as f:
                while block := src.read(1 << 18):
                    done += len(block)
                    if self.stop.is_set() or done > r.size:
                        break
                    digest.update(block)
                    f.write(block)
                    self.progress = min(done * 100 // r.size, 99)
            if self.stop.is_set():
                raise PdfError("Cancelled.")
            if done != r.size or digest.hexdigest() != r.sha256:
                raise PdfError("The downloaded update is damaged or was changed, so it was not installed. Please try again.")
            return path
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise


def installed():
    """True when running from an installed copy, which the installer can replace."""
    return bool(getattr(sys, "frozen", False)) and os.path.exists(
        os.path.join(os.path.dirname(sys.executable), "installed-files.txt"))


def start_installer(path):
    """Start the installer; it waits for this process to end, updates, and opens PDF Desk again."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("_PYI")}  # belongs to this copy only
    subprocess.Popen([path, f"/update={os.getpid()}"], env=env, cwd=os.path.dirname(path), close_fds=True)
