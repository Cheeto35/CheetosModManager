"""Mod pictures for the cards: downloaded in the background, kept on disk, shown at 64 or 128 pixels.

The list's bot stores every picture as a 256x256 PNG, so Tk can show it without extra libraries.
"""
import base64
import os
import re
import threading

import tkinter as tk

from .index import USER_AGENT, data_dir

MAX_BYTES = 1024 * 1024
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_NAME = re.compile(r"[a-z0-9-]+\.png")


def default_fetch(url):
    if not url.lower().startswith(("http://", "https://")):
        with open(url, "rb") as f:
            return f.read(MAX_BYTES + 1)
    from .modpacks import tls
    return tls.fetch(url, MAX_BYTES, {"User-Agent": USER_AGENT}, 15)[1]


def cache_dir():
    return os.path.join(data_dir(), "mod_manager_images")


class Thumbs:
    """Pictures by (path, size). get() returns a PhotoImage or None; when the picture arrives, every label
    registered with want() for it is updated on the Tk thread."""

    def __init__(self, ui, fetch=None, folder=None):
        self._ui = ui  # runs a function on the Tk thread
        self._fetch = fetch or default_fetch
        self._folder = folder or cache_dir()
        self._raw = {}      # path -> base64 PNG (or None when it failed)
        self._photos = {}   # (path, size) -> PhotoImage (kept for the window's life)
        self._waiting = {}  # path -> [(label, size)]
        self._lock = threading.Lock()

    def get(self, path, size):
        key = (path, size)
        if key in self._photos:
            return self._photos[key]
        raw = self._raw.get(path)
        if not raw:
            return None
        try:
            photo = tk.PhotoImage(data=raw)
            factor = max(1, -(-max(photo.width(), photo.height()) // size))
            if factor > 1:
                photo = photo.subsample(factor, factor)
        except tk.TclError:
            self._raw[path] = None
            return None
        self._photos[key] = photo
        return photo

    def want(self, label, path, url, size):
        """Shows the picture on `label` now if it's loaded, else once it downloads."""
        photo = self.get(path, size)
        if photo is not None:
            label.configure(image=photo, text="")
            return
        if path in self._raw:  # failed before; keep the placeholder
            return
        with self._lock:
            first = path not in self._waiting
            self._waiting.setdefault(path, []).append((label, size))
        if first:
            threading.Thread(target=self._load, args=(path, url), daemon=True).start()

    def _load(self, path, url):
        data = self._read_cache(path)
        if data is None:
            try:
                data = self._fetch(url)
            except Exception:
                data = None
            if data is not None and (len(data) > MAX_BYTES or not data.startswith(PNG_MAGIC)):
                data = None
            if data is not None:
                self._write_cache(path, data)
        raw = base64.b64encode(data).decode("ascii") if data else None
        self._ui(lambda: self._arrived(path, raw))

    def _arrived(self, path, raw):
        self._raw[path] = raw
        with self._lock:
            waiting = self._waiting.pop(path, [])
        for label, size in waiting:
            photo = self.get(path, size)
            if photo is None:
                continue
            try:
                if label.winfo_exists():
                    label.configure(image=photo, text="")
            except tk.TclError:
                pass

    def _file(self, path):
        name = path.rsplit("/", 1)[-1]
        return os.path.join(self._folder, name) if _NAME.fullmatch(name) else None

    def _read_cache(self, path):
        f = self._file(path)
        try:
            with open(f, "rb") as fh:
                data = fh.read(MAX_BYTES + 1)
            return data if data.startswith(PNG_MAGIC) and len(data) <= MAX_BYTES else None
        except (OSError, TypeError):
            return None

    def _write_cache(self, path, data):
        f = self._file(path)
        if not f:
            return
        try:
            os.makedirs(self._folder, exist_ok=True)
            with open(f + ".tmp", "wb") as fh:
                fh.write(data)
            os.replace(f + ".tmp", f)
        except OSError:
            pass
