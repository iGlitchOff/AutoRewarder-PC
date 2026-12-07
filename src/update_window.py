"""Create the compact native window shared by the Windows updater flows."""

import ctypes
import os
from ctypes import wintypes

from .config import GUI_DIR

UPDATER_BACKGROUNDS = {"gray": "#e9edf1", "light": "#f5f8ff", "dark": "#252a31"}


def normalize_updater_theme(value):
    return value if isinstance(value, str) and value in UPDATER_BACKGROUNDS else "gray"


def _prepare_native_window(window, theme):
    """Add a Windows drag strip without waiting for the browser bridge."""
    form = window.native
    if os.name != "nt" or form is None or form.IsDisposed:
        return

    from System import Action  # type: ignore[import-not-found]
    from System.Drawing import ColorTranslator  # type: ignore[import-not-found]
    from System.Windows.Forms import (  # type: ignore[import-not-found]
        Cursors,
        DockStyle,
        MouseButtons,
        Panel,
    )

    def install():
        if form.IsDisposed or form.Controls.ContainsKey("AutoRewarderDragStrip"):
            return
        try:
            pref = ctypes.c_int(3)  # DWMWCP_ROUNDSMALL
            dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
            dwm.argtypes = [
                wintypes.HWND,
                wintypes.DWORD,
                ctypes.c_void_p,
                wintypes.DWORD,
            ]
            dwm(form.Handle.ToInt64(), 33, ctypes.byref(pref), ctypes.sizeof(pref))
        except (AttributeError, OSError):
            pass  # Opaque rectangular fallback, without WebView clipping.

        strip = Panel()
        strip.Name = "AutoRewarderDragStrip"
        strip.AccessibleName = "Move AutoRewarder Update"
        strip.Height = max(12, round(12 * getattr(form, "DeviceDpi", 96) / 96))
        strip.BackColor = ColorTranslator.FromHtml(UPDATER_BACKGROUNDS[theme])
        strip.Dock = DockStyle.Top
        strip.Cursor = Cursors.SizeAll

        def on_mouse_down(_sender, event):
            if event.Button == MouseButtons.Left:
                _start_native_drag(window)

        strip.MouseDown += on_mouse_down
        form.Controls.Add(strip)
        strip.SendToBack()

    if form.InvokeRequired:
        form.BeginInvoke(Action(install))
    else:
        install()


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

    if form.InvokeRequired:
        form.BeginInvoke(Action(begin))
    else:
        begin()


def create_update_window(webview, api, theme):
    theme = normalize_updater_theme(theme)
    window = webview.create_window(
        "AutoRewarder Update",
        os.path.join(GUI_DIR, "updater.html"),
        js_api=api,
        width=328,
        height=332,
        resizable=False,
        frameless=True,
        easy_drag=False,
        draggable=False,
        on_top=True,
        shadow=False,
        background_color=UPDATER_BACKGROUNDS[theme],
    )

    def start_updater_drag():
        _start_native_drag(window)

    window.expose(start_updater_drag)

    def prepare_window():
        _prepare_native_window(window, theme)

    window.events.before_show += prepare_window
    if window.events.before_show.is_set():
        prepare_window()
    return window
