"""One window per user: later launches hand their files to the first one.

The sending side uses no Qt, so a second launch is over quickly.
"""
import ctypes
import hashlib
import json
import os
import threading
import time

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateMutexW.restype = ctypes.c_void_p
_k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
_k32.CloseHandle.argtypes = [ctypes.c_void_p]
_mutex = None

PROFILE = os.environ.get("PDFDESK_PROFILE", "")  # a separate instance with its own settings, for testing


def name():
    """Unique per Windows user and logon session."""
    session = ctypes.c_ulong()
    _k32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session))
    who = f"{os.environ.get('USERDOMAIN')}\\{os.environ.get('USERNAME')}|{session.value}|{PROFILE}"
    return "PDFDesk-" + hashlib.sha256(who.encode()).hexdigest()[:16]


def _become_first():
    global _mutex
    handle = _k32.CreateMutexW(None, 0, "Local\\" + name())
    if handle and ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
        _mutex = handle  # Windows releases it when this process ends
        return True
    if handle:
        _k32.CloseHandle(handle)
    return False


def _send(paths):
    with open("\\\\.\\pipe\\" + name(), "r+b", buffering=0) as pipe:
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # let the first window come to the front
        pipe.write(json.dumps(paths).encode() + b"\n")
        return pipe.read(2) == b"ok"


def claim(paths, wait=15):
    """True: this process should show the window. False: another window took the files."""
    paths = [os.path.abspath(p) for p in paths]
    result = []

    def attempt():
        end = time.monotonic() + wait
        while time.monotonic() < end:
            if _become_first():
                result.append(True)
                return
            try:  # the first process may still be starting, or be about to exit
                if _send(paths):
                    result.append(False)
                    return
            except OSError:
                pass
            time.sleep(0.05)
    t = threading.Thread(target=attempt, daemon=True)
    t.start()
    t.join(wait)
    return result[0] if result else True  # no answer: show a window rather than nothing


def listen(parent, received):
    """Start accepting files; received(list of paths) is called for each launch."""
    from PySide6.QtNetwork import QLocalServer
    server = QLocalServer(parent)
    server.setSocketOptions(QLocalServer.UserAccessOption)

    def connected():
        while sock := server.nextPendingConnection():
            def read(sock=sock):
                if sock.canReadLine():
                    try:
                        paths = json.loads(bytes(sock.readLine()))
                    except ValueError:
                        return sock.abort()
                    sock.write(b"ok")
                    sock.flush()
                    received([p for p in paths if isinstance(p, str)])
            sock.readyRead.connect(read)
            sock.disconnected.connect(sock.deleteLater)
            read()
    server.newConnection.connect(connected)
    server.listen(name())
    return server
