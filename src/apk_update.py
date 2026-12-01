"""Publish the phone APK onto the PC so the companion can self-update.

Flow:
  GitHub release (optional) → this PC → phone bridge /update → phone installer
  or a local APK we just built → same server → phone
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import sys
import tempfile
import threading
import re
import zipfile
from functools import lru_cache
import urllib.request

from .config import APP_DIR, BASE_DIR

MOBILE_REPO = "iGlitchOff/AutoRewarder-Mobile"
APK_NAME = "AutoRewarder.apk"
_PUBLISH_LOCK = threading.RLock()
_FETCH_LOCK = threading.Lock()
_INVALID_APK = (
    OSError,
    ValueError,
    IndexError,
    KeyError,
    struct.error,
    zipfile.BadZipFile,
)


def updates_dir():
    path = os.path.join(APP_DIR, "updates")
    os.makedirs(path, exist_ok=True)
    return path


def apk_path():
    return os.path.join(updates_dir(), APK_NAME)


@lru_cache(maxsize=8)
def _apk_info(path, size, modified):
    """Read the version from the compiled AndroidManifest.xml in this exact APK."""
    with zipfile.ZipFile(path) as apk:
        if apk.testzip() is not None:
            raise ValueError("Corrupt APK contents")
        data = apk.read("AndroidManifest.xml")
    strings = []
    offset = 8
    while offset + 8 <= len(data):
        kind, header, length = struct.unpack_from("<HHI", data, offset)
        if length < header or header < 8 or offset + length > len(data):
            raise ValueError("Invalid Android manifest chunk")
        if kind == 1:
            count, _, flags, start = struct.unpack_from("<4I", data, offset + 8)
            for index in range(count):
                relative = struct.unpack_from("<I", data, offset + header + index * 4)[
                    0
                ]
                pos = offset + start + relative
                if flags & 0x100:
                    pos += 2 if data[pos] & 128 else 1
                    pos += 2 if data[pos] & 128 else 1
                    end = data.index(0, pos)
                    strings.append(data[pos:end].decode("utf8", "replace"))
                else:
                    n = struct.unpack_from("<H", data, pos)[0]
                    pos += 2
                    if n & 0x8000:
                        n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", data, pos)[
                            0
                        ]
                        pos += 2
                    end = pos + 2 * n
                    strings.append(data[pos:end].decode("utf-16le", "replace"))
        elif kind == 0x102:
            ext = offset + header
            name, first, stride, count = struct.unpack_from("<IHHH", data, ext + 4)
            if strings[name] != "manifest":
                break
            attrs = {}
            for index in range(count):
                pos = ext + first + stride * index
                key, _, _, _, typ, value = struct.unpack_from("<IIHBBI", data, pos + 4)
                attrs[strings[key]] = strings[value] if typ == 3 else value
            if attrs.get("package") != "off.iglitch.autorewarder":
                raise ValueError("Unexpected APK package")
            code = int(attrs["versionCode"])
            name = str(attrs["versionName"])
            if code <= 0 or not re.fullmatch(r"\d+\.\d+\.\d+", name):
                raise ValueError("Invalid APK version")
            with open(path, "rb") as fh:
                digest = hashlib.file_digest(fh, "sha256").hexdigest()
            return {
                "versionCode": code,
                "versionName": name,
                "size": size,
                "digest": "sha256:" + digest,
            }
        offset += length
    raise ValueError("APK version metadata missing")


def _info(path):
    stat = os.stat(path)
    return _apk_info(path, stat.st_size, stat.st_mtime_ns)


def _candidates():
    exe_dir = ""
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
    desktop = os.path.join(os.path.expanduser("~"), "Desktop", "AutoRewarder.apk")
    return [
        os.path.join(updates_dir(), APK_NAME),
        os.path.join(exe_dir, "AutoRewarder.apk") if exe_dir else "",
        desktop,
        os.path.join(
            BASE_DIR,
            "android",
            "app",
            "build",
            "outputs",
            "apk",
            "release",
            "app-release.apk",
        ),
    ]


def _candidate_info(path):
    try:
        return _info(path)
    except _INVALID_APK:
        return {}


def publish_local():
    """Promote a validated APK without changing an existing newer version."""
    dest = apk_path()
    with _PUBLISH_LOCK:
        best = _candidate_info(dest)
        for path in _candidates()[1:]:
            if not path or not os.path.isfile(path):
                continue
            incoming = _candidate_info(path)
            if incoming.get("versionCode", 0) <= best.get("versionCode", 0):
                continue
            temp_path = None
            try:
                with tempfile.NamedTemporaryFile(
                    dir=updates_dir(), delete=False
                ) as tmp:
                    temp_path = tmp.name
                    with open(path, "rb") as source:
                        shutil.copyfileobj(source, tmp)
                copied = _info(temp_path)
                if copied == incoming:
                    os.replace(temp_path, dest)
                    best = copied
            except _INVALID_APK:
                continue
            finally:
                if temp_path:
                    try:
                        os.unlink(temp_path)
                    except FileNotFoundError:
                        pass
        return best


def fetch_github():
    """Download the published asset before updating the file served by the bridge."""
    if not _FETCH_LOCK.acquire(blocking=False):
        return None
    temp_path = None
    try:
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        repo = os.environ.get("AR_MOBILE_GITHUB_REPO") or MOBILE_REPO
        req = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/releases/latest",
            headers={
                "User-Agent": "AutoRewarder",
                "Accept": "application/vnd.github+json",
            },
        )
        if token:
            req.add_header("Authorization", "Bearer " + token)
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.load(resp)
        asset = next(
            (
                item
                for item in data.get("assets", [])
                if item.get("name") == APK_NAME and item.get("browser_download_url")
            ),
            None,
        )
        if not asset:
            return None

        with _PUBLISH_LOCK:
            existing = publish_local()
        if asset.get("digest") and existing.get("digest") == asset["digest"]:
            return existing

        req = urllib.request.Request(
            asset["browser_download_url"], headers={"User-Agent": "AutoRewarder"}
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            with tempfile.NamedTemporaryFile(dir=updates_dir(), delete=False) as out:
                temp_path = out.name
                shutil.copyfileobj(resp, out)
        info = _info(temp_path)
        if (
            info["size"] != asset.get("size")
            or (asset.get("digest") and info["digest"] != asset["digest"])
            or info["versionName"] != str(data.get("tag_name", "")).lstrip("vV")
        ):
            raise ValueError("Incomplete or invalid APK download")
        with _PUBLISH_LOCK:
            existing = publish_local()
            if info["versionCode"] > existing.get("versionCode", 0):
                os.replace(temp_path, apk_path())
                return info
            return existing
    except (
        OSError,
        TypeError,
        ValueError,
        KeyError,
        IndexError,
        struct.error,
        zipfile.BadZipFile,
    ) as exc:
        print(f"[WARNING] GitHub APK download failed: {exc}")
        return None
    finally:
        try:
            if temp_path:
                os.unlink(temp_path)
        except FileNotFoundError:
            pass
        finally:
            _FETCH_LOCK.release()


def publish():
    info = publish_local()
    threading.Thread(target=fetch_github, daemon=True, name="github-apk").start()
    return info


def update_payload():
    info = publish_local()
    if not info:
        return {"ok": False, "error": "no_apk"}
    digest = info["digest"].removeprefix("sha256:")
    return {"ok": True, **info, "apk": f"/update/apk?sha256={digest}"}


def apk_bytes(expected_digest=""):
    """Read a consistent snapshot and release the publish lock before sending it."""
    with _PUBLISH_LOCK:
        info = publish_local()
        if not info:
            return None
        with open(apk_path(), "rb") as source:
            data = source.read()
        digest = hashlib.sha256(data).hexdigest()
        if info["digest"] != "sha256:" + digest or (
            expected_digest and expected_digest != digest
        ):
            return None
        return data


def latest_apk_download_url():
    repo = os.environ.get("AR_MOBILE_GITHUB_REPO") or MOBILE_REPO
    return f"https://github.com/{repo}/releases/latest/download/{APK_NAME}"
