"""The account's real home folder, whatever $HOME (or %USERPROFILE%) says now.

The fences (mail_fence, home_guard) move the environment's home to a temp folder, and a child
pytest inherits the moved one, so neither may ask the environment."""
from __future__ import annotations

import os


def live_home() -> str:
    if os.name != "nt":
        import pwd
        return os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)
    import ctypes
    from ctypes import wintypes
    get = ctypes.WinDLL("userenv", use_last_error=True).GetUserProfileDirectoryW
    get.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    get.restype = wintypes.BOOL
    size = wintypes.DWORD(32768)
    buf = ctypes.create_unicode_buffer(size.value)
    if not get(wintypes.HANDLE(-4), buf, ctypes.byref(size)):     # -4: this process's own token
        raise ctypes.WinError(ctypes.get_last_error())
    return os.path.realpath(buf.value)
