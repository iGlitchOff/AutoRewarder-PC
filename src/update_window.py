"""Create the compact native window shared by the Windows updater flows."""

import os

from .config import GUI_DIR

UPDATER_BACKGROUNDS = {"gray": "#e9edf1", "light": "#f5f8ff", "dark": "#252a31"}


def normalize_updater_theme(value):
    return value if isinstance(value, str) and value in UPDATER_BACKGROUNDS else "gray"


def create_update_window(webview, api, theme):
    theme = normalize_updater_theme(theme)
    window = webview.create_window(
        "AutoRewarder Update",
        os.path.join(GUI_DIR, "updater.html"),
        js_api=api,
        width=328,
        height=332,
        resizable=False,
        frameless=False,
        easy_drag=False,
        draggable=False,
        on_top=True,
        shadow=False,
        background_color=UPDATER_BACKGROUNDS[theme],
    )

    return window
