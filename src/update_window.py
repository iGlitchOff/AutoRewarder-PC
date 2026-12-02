"""Create the compact native window shared by the Windows updater flows."""

import ctypes
import os
from ctypes import wintypes

from .config import GUI_DIR

UPDATER_BACKGROUNDS = {"gray": "#e9edf1", "light": "#f5f8ff", "dark": "#252a31"}


def normalize_updater_theme(value):
    return value if isinstance(value, str) and value in UPDATER_BACKGROUNDS else "gray"


def _round_window(window):
    form = window.native
    if os.name != "nt" or form is None:
        return
    gdi = ctypes.windll.gdi32
    user = ctypes.windll.user32
    gdi.CreateRoundRectRgn.restype = wintypes.HANDLE
    user.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.BOOL]
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    gdi.DeleteObject.argtypes = [wintypes.HANDLE]
    handle = form.Handle.ToInt64()
    bounds = wintypes.RECT()
    if not user.GetWindowRect(handle, ctypes.byref(bounds)):
        return
    diameter = round(36 * getattr(form, "DeviceDpi", 96) / 96)
    shape = gdi.CreateRoundRectRgn(
        0,
        0,
        bounds.right - bounds.left + 1,
        bounds.bottom - bounds.top + 1,
        diameter,
        diameter,
    )
    if shape and not user.SetWindowRgn(handle, shape, True):
        gdi.DeleteObject(shape)


def _start_native_drag(window):
    form = window.native
    if os.name != "nt" or form is None or form.IsDisposed:
        return

    from System import Action  # type: ignore[import-not-found]

    user = ctypes.windll.user32
    user.GetAsyncKeyState.restype = wintypes.SHORT
    user.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user.SendMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user.SendMessageW.restype = ctypes.c_ssize_t

    def begin():
        # A queued drag can arrive after the mouse button has been released.
        if not (user.GetAsyncKeyState(0x01) & 0x8000):
            return
        pointer = wintypes.POINT()
        if not user.GetCursorPos(ctypes.byref(pointer)):
            return
        screen_position = (pointer.x & 0xFFFF) | ((pointer.y & 0xFFFF) << 16)
        user.ReleaseCapture()
        # WM_NCLBUTTONDOWN with HTCAPTION lets Windows take over the drag.
        user.SendMessageW(form.Handle.ToInt64(), 0x00A1, 2, screen_position)

    form.BeginInvoke(Action(begin))


def create_update_window(webview, api, theme):
    window = webview.create_window(
        "AutoRewarder Update",
        os.path.join(GUI_DIR, "updater.html"),
        js_api=api,
        width=328,
        height=320,
        resizable=False,
        frameless=True,
        easy_drag=False,
        draggable=False,
        on_top=True,
        shadow=False,
        background_color=UPDATER_BACKGROUNDS[normalize_updater_theme(theme)],
    )

    def start_updater_drag():
        _start_native_drag(window)

    window.expose(start_updater_drag)
    window.events.before_show += _round_window
    # A second window created by an already-running WebView can be shown
    # before create_window returns. Apply its region now too.
    if window.events.before_show.is_set():
        _round_window(window)
    return window
