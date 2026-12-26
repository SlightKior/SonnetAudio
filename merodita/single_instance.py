"""Windows session-local launch gate. No files, sockets or command payloads."""

from __future__ import annotations

import ctypes
import mmap
import os
import sys
from ctypes import wintypes


class LaunchGate:
    def __init__(self, name: str = r"Local\Merodita.D7345056-EF85-4AE1-8D05-07C3E440EF86"):
        self.primary = True
        self.handle = self.notifier = self.owner = None
        if sys.platform != "win32":
            return
        kernel = self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
        kernel.CreateEventW.restype = wintypes.HANDLE
        kernel.SetEvent.argtypes = kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        # Creating an auto-reset event elects one owner atomically. Signals
        # received while the library/UI loads remain pending until Qt is ready.
        self.handle = kernel.CreateEventW(None, False, False, name)
        error = ctypes.get_last_error()
        if not self.handle:
            raise ctypes.WinError(error)
        self.primary = error != 183  # ERROR_ALREADY_EXISTS
        try:
            self.owner = mmap.mmap(-1, 4, tagname=name + '.pid')
            if self.primary:
                self.owner[:] = os.getpid().to_bytes(4, 'little')
            else:
                pid = int.from_bytes(self.owner[:], 'little')
                if 0 < pid < 0xFFFFFFFF:
                    # Transfer the foreground permission from the shortcut
                    # launch to the existing GUI process, not to all programs.
                    ctypes.windll.user32.AllowSetForegroundWindow(wintypes.DWORD(pid))
                if not kernel.SetEvent(self.handle):
                    raise ctypes.WinError(ctypes.get_last_error())
        except BaseException:
            self.close()
            raise

    def listen(self, restore):
        if self.handle and self.primary:
            from PySide6.QtCore import QTimer

            def check():
                if self.handle and self.kernel.WaitForSingleObject(self.handle, 0) == 0:
                    restore()

            self.notifier = QTimer()
            self.notifier.timeout.connect(check)
            self.notifier.start(150)

    def close(self):
        if self.notifier is not None:
            self.notifier.stop()
            self.notifier = None
        if self.owner is not None:
            self.owner.close()
            self.owner = None
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None
