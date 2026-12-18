"""Make the Chrome window show up as AgentBrowser on the Windows taskbar.

The window belongs to chrome.exe, so by default Windows groups it under Chrome
with Chrome's icon. We give our windows their own AppUserModelID (separate
taskbar button), relaunch info (pinning re-opens AgentBrowser, not Chrome) and
our icon. The same AppUserModelID is written to our shortcuts so a pinned
shortcut and the running window share one taskbar button.
"""
from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
import uuid
from ctypes import wintypes as wt

log = logging.getLogger("agentbrowser")

# run-dev.ps1 sets AgentBrowser.Dev so a source run gets its own taskbar button.
APP_ID = os.environ.get("AGENTBROWSER_APP_ID", "AgentBrowser.App")

shell32 = ctypes.windll.shell32
user32 = ctypes.windll.user32
ole32 = ctypes.windll.ole32


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def of(cls, s: str) -> "GUID":
        return cls.from_buffer_copy(uuid.UUID(s).bytes_le)


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wt.DWORD)]


class PROPVARIANT(ctypes.Structure):  # only the VT_LPWSTR case; 24 bytes on x64
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                ("r3", ctypes.c_ushort), ("pwszVal", ctypes.c_wchar_p), ("pad", ctypes.c_void_p)]


IID_IPropertyStore = GUID.of("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")
_AUMID_FMTID = "9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"
PKEY_ID = PROPERTYKEY(GUID.of(_AUMID_FMTID), 5)
PKEY_RELAUNCH_COMMAND = PROPERTYKEY(GUID.of(_AUMID_FMTID), 2)
PKEY_RELAUNCH_ICON = PROPERTYKEY(GUID.of(_AUMID_FMTID), 3)
PKEY_RELAUNCH_NAME = PROPERTYKEY(GUID.of(_AUMID_FMTID), 4)
VT_LPWSTR = 31

_GetValue = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(PROPERTYKEY),
                               ctypes.POINTER(PROPVARIANT))
_SetValue = _GetValue
_Commit = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)
_Release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)


def _vtable(ptr):
    return ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0],
                       ctypes.POINTER(ctypes.c_void_p))


def _set_props(store: ctypes.c_void_p, props: list[tuple[PROPERTYKEY, str]]) -> None:
    vt = _vtable(store)
    try:
        for key, value in props:
            pv = PROPVARIANT(vt=VT_LPWSTR, pwszVal=value)
            hr = _SetValue(vt[6])(store, ctypes.byref(key), ctypes.byref(pv))
            if hr < 0:
                raise OSError(f"IPropertyStore::SetValue failed 0x{hr & 0xFFFFFFFF:08X}")
        hr = _Commit(vt[7])(store)
        if hr < 0:
            raise OSError(f"IPropertyStore::Commit failed 0x{hr & 0xFFFFFFFF:08X}")
    finally:
        _Release(vt[2])(store)


def get_window_app_id(hwnd: int) -> str | None:
    store = ctypes.c_void_p()
    if shell32.SHGetPropertyStoreForWindow(wt.HWND(hwnd), ctypes.byref(IID_IPropertyStore),
                                           ctypes.byref(store)) < 0:
        return None
    vt = _vtable(store)
    try:
        pv = PROPVARIANT()
        if _GetValue(vt[5])(store, ctypes.byref(PKEY_ID), ctypes.byref(pv)) < 0 or pv.vt != VT_LPWSTR:
            return None
        return pv.pwszVal
    finally:
        _Release(vt[2])(store)


def set_window_identity(hwnd: int, exe: str | None, icon: str) -> None:
    store = ctypes.c_void_p()
    hr = shell32.SHGetPropertyStoreForWindow(wt.HWND(hwnd), ctypes.byref(IID_IPropertyStore),
                                             ctypes.byref(store))
    if hr < 0:
        raise OSError(f"SHGetPropertyStoreForWindow failed 0x{hr & 0xFFFFFFFF:08X}")
    props = []
    if exe:  # relaunch info first, then the ID (per the shell docs)
        props += [(PKEY_RELAUNCH_COMMAND, f'"{exe}"'),
                  (PKEY_RELAUNCH_NAME, "AgentBrowser"),
                  (PKEY_RELAUNCH_ICON, f"{icon},0" if icon.lower().endswith(".exe") else icon)]
    props.append((PKEY_ID, APP_ID))
    _set_props(store, props)


def set_shortcut_app_id(lnk_path: str) -> None:
    store = ctypes.c_void_p()
    GPS_READWRITE = 2
    hr = shell32.SHGetPropertyStoreFromParsingName(
        ctypes.c_wchar_p(lnk_path), None, GPS_READWRITE,
        ctypes.byref(IID_IPropertyStore), ctypes.byref(store))
    if hr < 0:
        raise OSError(f"SHGetPropertyStoreFromParsingName failed 0x{hr & 0xFFFFFFFF:08X}")
    _set_props(store, [(PKEY_ID, APP_ID)])


# ---- window icon -----------------------------------------------------------
WM_SETICON, WM_GETICON, ICON_SMALL, ICON_BIG = 0x80, 0x7F, 0, 1
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
user32.LoadImageW.restype = wt.HANDLE
user32.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT,
                                       ctypes.POINTER(ctypes.c_size_t)]


def _load_icon(path: str, size: int) -> int:
    return user32.LoadImageW(None, path, IMAGE_ICON, size, size, LR_LOADFROMFILE) or 0


def _send(hwnd, msg, wparam, lparam) -> int:
    res = ctypes.c_size_t()
    user32.SendMessageTimeoutW(hwnd, msg, wparam, lparam, 0x2, 300, ctypes.byref(res))
    return res.value


# ---- finding our Chrome windows --------------------------------------------
EnumWindowsProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def _browser_pid(profile_dir: str) -> int | None:
    import psutil
    want = os.path.normcase(os.path.abspath(profile_dir))
    for p in psutil.process_iter(["name", "cmdline"]):
        try:
            if (p.info["name"] or "").lower() != "chrome.exe":
                continue
            args = p.info["cmdline"] or []
            if any(a.startswith("--type=") for a in args):
                continue  # renderer/GPU/etc. helper, not the browser process
            for a in args:
                if a.startswith("--user-data-dir=") and \
                        os.path.normcase(os.path.abspath(a.split("=", 1)[1].strip('"'))) == want:
                    return p.pid
        except Exception:
            continue
    return None


def _top_windows(pid: int) -> list[int]:
    found = []

    def cb(hwnd, _):
        wpid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value == pid and user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, name, 64)
            if name.value == "Chrome_WidgetWin_1":
                found.append(hwnd)
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    return found


def _known_shortcuts() -> list[str]:
    buf = ctypes.create_unicode_buffer(260)
    paths = []
    for csidl in (0x10, 0x02):  # Desktop, Start Menu\Programs
        if shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0:
            paths.append(os.path.join(buf.value, "AgentBrowser.lnk"))
    paths.append(os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Internet Explorer\Quick Launch"
                              r"\User Pinned\TaskBar\AgentBrowser.lnk"))
    return [p for p in paths if os.path.exists(p)]


def start_branding(profile_dir: str, icon_path: str, exe: str | None,
                   stop: threading.Event) -> threading.Thread:
    """Keep our Chrome windows branded as AgentBrowser until `stop` is set."""

    def run():
        ole32.CoInitializeEx(None, 0x2)
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:
            pass
        # Only the installed app owns the AgentBrowser shortcuts; a source run leaves them alone.
        for lnk in (_known_shortcuts() if exe else []):
            try:
                set_shortcut_app_id(lnk)
            except Exception as ex:
                log.warning("shortcut app id %s: %s", lnk, ex)
        big, small = _load_icon(icon_path, 256), _load_icon(icon_path, 32)
        if not big:
            log.warning("could not load icon %s", icon_path)
        pid, done = None, set()
        while not stop.is_set():
            try:
                if pid is None:
                    pid = _browser_pid(profile_dir)
                if pid is not None:
                    for hwnd in _top_windows(pid):
                        if hwnd not in done or get_window_app_id(hwnd) != APP_ID:
                            set_window_identity(hwnd, exe, icon_path)
                            done.add(hwnd)
                            log.info("branded window %s", hwnd)
                        if big and _send(hwnd, WM_GETICON, ICON_BIG, 0) != big:
                            _send(hwnd, WM_SETICON, ICON_BIG, big)
                            _send(hwnd, WM_SETICON, ICON_SMALL, small or big)
            except Exception as ex:
                log.warning("branding: %s", ex)
            stop.wait(0.5 if not done else 1.5)

    t = threading.Thread(target=run, name="win-branding", daemon=True)
    t.start()
    return t
