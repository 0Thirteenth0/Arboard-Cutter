"""Delete a test file on Windows while another program, such as a virus scanner, may still be reading it."""
import ctypes
import os
import sys
import time
from ctypes import wintypes


class _Process(ctypes.Structure):
    _fields_ = [
        ("pid", wintypes.DWORD), ("started", wintypes.FILETIME), ("name", wintypes.WCHAR * 256),
        ("service", wintypes.WCHAR * 64), ("kind", ctypes.c_int), ("status", wintypes.ULONG),
        ("session", wintypes.DWORD), ("restartable", wintypes.BOOL),
    ]


def holders(path):
    """[(process id, name)] of the programs that have a file open, from Windows' Restart Manager."""
    manager = ctypes.WinDLL("rstrtmgr")
    session, key = wintypes.DWORD(), ctypes.create_unicode_buffer(33)
    if error := manager.RmStartSession(ctypes.byref(session), 0, key):
        raise ctypes.WinError(error)
    try:
        files = (wintypes.LPCWSTR * 1)(str(path))
        if error := manager.RmRegisterResources(session, 1, files, 0, None, 0, None):
            raise ctypes.WinError(error)
        needed, count, reason = wintypes.UINT(), wintypes.UINT(16), wintypes.DWORD()
        found = (_Process * 16)()
        if error := manager.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), found, ctypes.byref(reason)):
            raise ctypes.WinError(error)
        return [(p.pid, p.name) for p in found[:count.value]]
    finally:
        manager.RmEndSession(session)


def delete(path, seconds=10):
    """Wait for other programs to let go of a file. A file that this program still has open is a fault at once."""
    end = time.monotonic() + seconds
    while True:
        try:
            path.unlink()
            return
        except PermissionError as error:
            if sys.platform != "win32":
                raise
            who = holders(path)
            print(f"{path.name} is in use by {who or 'a program that Windows does not name'}", file=sys.stderr, flush=True)
            if any(pid == os.getpid() for pid, _ in who) or time.monotonic() > end:
                raise PermissionError(f"{error}. In use by {who}") from error
            time.sleep(.1)
