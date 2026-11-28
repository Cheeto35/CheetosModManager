"""The Mod Manager window: browse, search, install, update and remove community mods."""
import gc
import json
import os
import queue
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import messagebox

from . import installer as ins
from .scrollpage import ScrollPage
from .index import DEFAULT_TAGS, SORTS, data_dir, load_at, load_index, search, tag_label, tags_in_use
from .submit import INDEX_OWNER, issue_url, owner_names, parse_repo, remove_url, report_url
from .thumbs import Thumbs
from . import watch as gh_watch

try:
    from tavern_shared.theme import AMBER, BG, BORDER, MUTED, PARCH, SURF, _btn, _mk_scrollbar
except Exception:  # running outside the launcher
    BG, SURF, BORDER, AMBER, PARCH, MUTED = "#1a1210", "#241c17", "#4a3828", "#e8a840", "#f0e6cc", "#8a7a62"

    def _btn(parent, text, cmd, style="normal", **kw):
        return tk.Button(parent, text=text, command=cmd, **kw)

    def _mk_scrollbar(parent, command, orient="vertical"):
        return tk.Scrollbar(parent, command=command, orient=orient)

try:
    from tavern_shared.window_chrome import _finish_dark_window, _set_window_icon, _start_hidden
except Exception:
    _finish_dark_window = _set_window_icon = _start_hidden = lambda w: None

WARNING = ("Mods run code on your PC. This list is submitted by the community and isn't reviewed, "
           "so only install mods you trust.")
NO_MELON = "Install MelonLoader first from the launcher's Mods window."
SUBMITTED = ("Your browser will open GitHub. Submit the issue there. Keep Mod Manager open: it shows the mod "
             "as soon as the list's bot adds it (usually under a minute), or tells you why it couldn't.")
EDITED = ("Your browser will open GitHub. Submit the issue there. Keep Mod Manager open: it shows the new "
          "details as soon as the list's bot saves them. Only the person who added the mod, or the owner of its "
          "repo, can change it.")
WATCH_WAITING = "Waiting for GitHub: submit the form in your browser. Mod Manager updates by itself."
WATCH_CHECKING = "GitHub got it. The list's bot is checking {name}…"
WATCH_REJECTED = "{name} wasn't {verb}: {reason} Edit the issue on GitHub to try again."
WATCH_TIMEOUT = "Stopped waiting for GitHub. Press ⟳ Refresh once your request is done."
BUTTON_TEXT = {"not_installed": "Install", "installed": "Installed ✓", "update": "Update",
               "unavailable": "Unavailable"}
BUTTON_STYLE = {"not_installed": "primary", "installed": "dim", "update": "success", "unavailable": "dim"}
SIDE_LABEL = {"client": "client", "server": "server", "both": "client + server"}
# The corner badge on every card: who installs the mod.
SIDE_BADGE = {"client": ("C", "#3f8f4f"), "server": ("S", "#3a6fb0"), "both": ("S+C", "#8a5cc0")}
SIDE_HINT = {"client": "Client mod: players install it.",
             "server": "Server mod: server owners install it. Players don't need it.",
             "both": "Server + client mod: the server and its players both install it."}
SIDE_FILTERS = (("client", "Client mods"), ("server", "Server mods"), ("all", "All"))
HIDDEN_NOTE = {"client": "{n} server-only mod{s} hidden. Choose All to see {them}.",
               "server": "{n} client-only mod{s} hidden. Choose All to see {them}."}
WARN_FG, OK_FG = "#e8743b", "#7fb069"
PLACEHOLDER_BG = ("#3a2a1e", "#2e3a26", "#26323a", "#3a2634", "#34321f")
TILE_W, GAP = 214, 6
CHECK_ABOUT = ("The list's bot looks inside every new release for things harmful mods do. It can't prove a mod "
               "is safe, so only install mods you trust.")
NOT_CHECKED = "This version hasn't been checked yet. New releases are checked within an hour."
WARN_INSTALL = ("The safety check found this in {name}:\n\n{items}\n\nSome mods do these things for good "
                "reasons, but harmful mods do them too. Install anyway?")


class Flow(tk.Frame):
    """Lays its items out left to right and wraps them onto more rows when the window is narrow."""

    def __init__(self, parent, bg, gap=4):
        super().__init__(parent, bg=bg, height=1)
        self.gap = gap
        self.items = []
        self.bind("<Configure>", lambda e: self.reflow())

    def set_items(self, items):
        for old in self.items:
            if old not in items:
                old.destroy()
        self.items = items
        self.reflow()

    def reflow(self):
        width = self.winfo_width()
        if width <= 1:
            width = max(self.master.winfo_width(), 600)
        x = y = row_h = 0
        for w in self.items:
            rw, rh = w.winfo_reqwidth(), w.winfo_reqheight()
            if x and x + rw > width:
                x, y, row_h = 0, y + row_h + self.gap, 0
            w.place(x=x, y=y)
            x += rw + self.gap
            row_h = max(row_h, rh)
        height = y + row_h if self.items else 1
        if int(self.cget("height")) != height:
            self.configure(height=height)


class ModManagerWindow(tk.Toplevel):
    def __init__(self, parent, exe_path, *, side="client", load=load_index, download=None, settings_path=None,
                 fetch_image=None, github_get=None, **panel_options):
        super().__init__(parent)
        _start_hidden(self)
        self.title("Mod Manager")
        self.configure(bg=BG)
        self.geometry("920x640")
        self.minsize(640, 420)
        self.side = side
        self.panel_options = panel_options
        self.panels = {}
        _set_window_icon(self)
        self.launcher = parent
        self.game_dir = os.path.dirname(exe_path)
        self._load = load
        self._download = download
        self._settings_path = settings_path or os.path.join(data_dir(), "mod_manager_settings.json")
        self.mods = None
        self.records = ins.load_records(self.game_dir)
        self.view = "browse"
        self.busy = False
        self.action_buttons = {}
        self._q = queue.Queue()
        self.thumbs = Thumbs(self._ui, fetch_image)
        self._blank = tk.PhotoImage(master=self, width=1, height=1)
        self.layout = "grid" if self._settings().get("layout") == "grid" else "list"
        self.sort = self._settings().get("sort") if self._settings().get("sort") in SORTS else "name"
        self.tag_filter = []
        self._grid_cols = None
        self._github_get = github_get
        self._watch_token = None
        self.watch_interval_ms = gh_watch.INTERVAL_MS
        self._build()
        _finish_dark_window(self)
        self._poll()
        self.refresh()

    # ---------- layout ----------
    def _build(self):
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=10, pady=(10, 0))
        extra = ("modpacks", "Modpacks") if self.side == "client" else ("server_pack", "Server pack")
        self.tabs = {}
        for key, label in (("browse", "Browse"), ("installed", "Installed (0)"), extra):
            b = _btn(bar, label, lambda k=key: self.show_tab(k), font=("Segoe UI", 10, "bold"), padx=14, pady=6)
            b.pack(side="left", padx=(0, 2))
            self.tabs[key] = b
        self.browse_btn, self.installed_btn = self.tabs["browse"], self.tabs["installed"]
        _btn(bar, "+ Submit a mod", self.open_submit, "primary", font=("Segoe UI", 9, "bold"),
             padx=10, pady=4).pack(side="right")
        self.update_all_btn = _btn(bar, "Update all (0)", self.update_all, "success", font=("Segoe UI", 9),
                                   padx=10, pady=4)
        self.update_all_btn.pack(side="right", padx=4)
        _btn(bar, "⟳ Refresh", self.refresh, font=("Segoe UI", 9), padx=8, pady=4).pack(side="right")
        tk.Frame(self, bg=BORDER, height=1).pack(fill="x", padx=10)

        self.status_var = tk.StringVar(value="Loading the mod list…")
        tk.Label(self, textvariable=self.status_var, bg=BG, fg=MUTED, font=("Segoe UI", 8), anchor="w"
                 ).pack(side="bottom", fill="x", padx=10, pady=(4, 8))

        self._list_area = tk.Frame(self, bg=BG)
        self._panel_area = tk.Frame(self, bg=BG)
        # Modpacks and Server pack can be taller than the window, so their tab scrolls as one page.
        self.panel_page = ScrollPage(self._panel_area, BG)
        self.panel_page.pack(fill="both", expand=True)
        top = tk.Frame(self._list_area, bg=BG)
        top.pack(fill="x", pady=(8, 6))
        self.search_var = tk.StringVar()
        e = tk.Entry(top, textvariable=self.search_var, bg=SURF, fg=PARCH, insertbackground=AMBER,
                     relief="flat", font=("Segoe UI", 10), bd=6)
        e.pack(side="left", fill="x", expand=True)
        self.search_var.trace_add("write", lambda *_: self.render(top=True))
        # Players don't need server-only mods and server owners don't need client-only ones, so each launcher
        # starts on its own kind (mods for both always show).
        self.side_var = tk.StringVar(value=self.side if self.side in ("client", "server") else "all")
        for i, (value, label) in enumerate(SIDE_FILTERS):
            tk.Radiobutton(top, text=label, value=value, variable=self.side_var,
                           command=lambda: self.render(top=True),
                           indicatoron=False, bg=SURF, fg=PARCH, selectcolor=BORDER, activebackground=BORDER,
                           activeforeground=AMBER, relief="flat", bd=0, padx=10, pady=4,
                           font=("Segoe UI", 9)).pack(side="left", padx=(6 if i == 0 else 2, 0))
        self.sort_btn = tk.Menubutton(top, bg=SURF, fg=PARCH, activebackground=BORDER, activeforeground=AMBER,
                                      relief="flat", bd=0, padx=10, pady=4, font=("Segoe UI", 9))
        sort_menu = tk.Menu(self.sort_btn, tearoff=False, bg=SURF, fg=PARCH, activebackground=BORDER,
                            activeforeground=AMBER)
        self.sort_var = tk.StringVar(value=self.sort)
        for key, label in SORTS.items():
            sort_menu.add_radiobutton(label=label, value=key, variable=self.sort_var,
                                      command=lambda: self.set_sort(self.sort_var.get()))
        self.sort_btn.config(menu=sort_menu)
        self.sort_btn.pack(side="left", padx=(8, 0))
        self.layout_btn = _btn(top, "", self.toggle_layout, font=("Segoe UI", 9), padx=10, pady=4)
        self.layout_btn.pack(side="left", padx=(4, 0))
        self._mark_controls()
        self.chips = Flow(self._list_area, BG)
        self.chips.pack(fill="x", pady=(0, 6))

        self.page = ScrollPage(self._list_area, BG)
        self.page.pack(fill="both", expand=True)
        self._canvas, self._list = self.page.canvas, self.page.inner
        self._canvas.bind("<Configure>", self._on_width, add="+")
        self.bind("<MouseWheel>", self._on_wheel, add="+")
        self._list_area.pack(fill="both", expand=True, padx=10)

    def show_tab(self, name):
        if name not in self.tabs:
            return
        self.view = name
        if name in ("browse", "installed"):
            self._panel_area.pack_forget()
            for panel in self.panels.values():
                panel.pack_forget()
            self._list_area.pack(fill="both", expand=True, padx=10)
            self.render(top=True)
        else:
            self._list_area.pack_forget()
            self._panel_area.pack(fill="both", expand=True, padx=10, pady=(6, 0))
            for key, panel in self.panels.items():
                if key != name:
                    panel.pack_forget()
            panel = self.panels.get(name) or self._make_panel(name)
            self.panels[name] = panel
            panel.pack(fill="both", expand=True)
            if hasattr(panel, "refresh"):
                panel.refresh()
            self.panel_page.sync(top=True)
        self._mark_tabs()

    def _make_panel(self, name):
        if name == "modpacks":
            from . import packhooks
            if packhooks.GUARD_MESSAGE:
                return tk.Label(self.panel_page.inner, text=packhooks.GUARD_MESSAGE, bg=BG, fg=AMBER,
                                font=("Segoe UI", 10), wraplength=560, justify="left")
            from .modpacks.window import ModpacksPanel
            panel = ModpacksPanel(self.panel_page.inner, self.launcher, self.game_dir)
            self.launcher._modpacks_window = panel  # Modpacks refreshes this after launches and updates
            return panel
        return self._make_server_panel()

    def _make_server_panel(self):
        from .serverpack_ui import ServerPackPanel
        return ServerPackPanel(self.panel_page.inner, self)

    def _mark_tabs(self):
        for key, b in self.tabs.items():
            b.config(fg=AMBER if key == self.view else PARCH)

    def _pointer_widget(self, event):
        """The widget under the mouse (on Windows, wheel events go to the focused widget instead)."""
        try:
            return self.winfo_containing(event.x_root, event.y_root) or event.widget
        except (tk.TclError, KeyError):
            return event.widget

    def _on_wheel(self, event):
        try:
            if not self.winfo_exists():
                return
            widget = self._pointer_widget(event)
            if not str(widget).startswith(str(self)):
                return
            if self.view in ("browse", "installed"):
                self.page.scroll(event.delta)
                return
            panel = self.panels.get(self.view)
            owner = getattr(panel, "wheel_owner", None)
            if owner and owner(widget):
                return  # one of the tab's own lists scrolls instead
            self.panel_page.scroll(event.delta)
        except tk.TclError:
            pass

    # ---------- thread plumbing ----------
    def _poll(self):
        try:
            while True:
                fn = self._q.get_nowait()
                fn()
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(30, self._poll)

    def _ui(self, fn):
        """Run fn on the Tk thread (safe to call from a worker)."""
        self._q.put(fn)

    def _run(self, work, done, label):
        self._set_busy(True, label)
        # Free leftover Tk objects here on the Tk thread; if the worker's garbage collection freed them,
        # Tcl would abort the whole launcher.
        gc.collect()

        def worker():
            try:
                result, err = work(), None
            except Exception as e:  # reported to the user below
                result, err = None, e
            self._ui(lambda: (self._set_busy(False), done(result, err)))
        threading.Thread(target=worker, daemon=True).start()

    def _ask_from_worker(self, title, text):
        box, ev = {}, threading.Event()

        def ask():
            box["ok"] = messagebox.askyesno(title, text, parent=self)
            ev.set()
        self._ui(ask)
        ev.wait()
        return box["ok"]

    # ---------- data ----------
    def mod_by_id(self, mod_id):
        return next((m for m in self.mods or [] if m.id == mod_id), None)

    def refresh(self, after=None, at=None):
        """Reloads the list. after(mods) runs once it's shown; at=<commit> loads the list as of that commit
        (both used by the GitHub watcher)."""
        def done(result, err):
            mods, note = result if result else ([], "Couldn't load the mod list.")
            self.mods = mods
            self.loaded_at = time.monotonic()
            self.records = ins.load_records(self.game_dir)
            self.tag_filter = [t for t in self.tag_filter if any(t in m.tags for m in mods)]
            self._build_chips()
            self.render()
            panel = self.panels.get("server_pack")
            if panel is not None:
                panel.refresh()
            self.status_var.set(note or f"{len(mods)} mod{'s' if len(mods) != 1 else ''} in the community list.")
            if after:
                after(mods)
        load = self._load
        if at and load is load_index:
            load = lambda: load_at(at)  # noqa: E731
        self._run(load, done, "Loading the mod list…")

    # ---------- following a request on GitHub ----------
    def watch_github(self, label, repo, name, verb, done_text, check):
        """Follows the issue the browser is about to create, and refreshes as soon as the bot has handled it.
        check(mods) says whether the list shows the change yet (GitHub can take a few seconds to serve it)."""
        token = self._watch_token = object()
        watcher = gh_watch.Watch(label, repo, get=self._github_get)
        started = time.monotonic()
        self.status_var.set(WATCH_WAITING)

        def alive():
            try:
                return self._watch_token is token and self.winfo_exists()
            except tk.TclError:
                return False

        def tick():
            if not alive():
                return
            if time.monotonic() - started > gh_watch.TIMEOUT_S:
                self._watch_token = None
                self.status_var.set(WATCH_TIMEOUT)
                return
            gc.collect()  # see _run: never let a worker free Tk objects

            def work():
                try:
                    result = watcher.poll()
                except Exception:  # offline or rate limited for a moment: try again next tick
                    result = None
                self._ui(lambda: handle(result))
            threading.Thread(target=work, daemon=True).start()

        def handle(result):
            if not alive():
                return
            if result is not None:
                state, text = result
                if state == gh_watch.DONE:
                    self._watch_token = None
                    self._show_when_listed(check, done_text, tries=4, at=watcher.sha)
                    return
                if state == gh_watch.WAITING:
                    self.status_var.set(WATCH_WAITING)
                elif state == gh_watch.CHECKING:
                    self.status_var.set(WATCH_CHECKING.format(name=name))
                elif state == gh_watch.REJECTED:
                    self.status_var.set(WATCH_REJECTED.format(name=name, verb=verb, reason=watcher.reason))
                    if text:
                        messagebox.showwarning("Mod Manager", f"The list's bot couldn't do that for {name}:\n\n"
                                               f"{text}\n\nEdit the issue on GitHub and it checks again. Mod "
                                               "Manager keeps watching.", parent=self)
            self.after(self.watch_interval_ms, tick)
        self.after(min(1000, self.watch_interval_ms), tick)
        return watcher

    def _show_when_listed(self, check, done_text, tries, at=None):
        if self.busy:  # an install is running; refresh right after it
            self.after(1000, lambda: self._show_when_listed(check, done_text, tries, at))
            return

        def after(mods):
            if check(mods):
                self.status_var.set(done_text)
            elif tries > 1:
                self.after(3000, lambda: self._show_when_listed(check, done_text, tries - 1, at))
        self.refresh(after=after, at=at)


    def _visible(self):
        mods = search(self.mods or [], self.search_var.get(), self.side_var.get(), self.tag_filter, self.sort)
        if self.view == "installed":
            mods = [m for m in mods if m.id in self.records]
        return mods

    def _statuses(self):
        return {m.id: ins.status(self.records, m) for m in self.mods or []}

    # ---------- rendering ----------
    def render(self, top=False):
        """Redraws the list. top=True (a new search, filter or tab) starts again at the top."""
        for child in self._list.winfo_children():
            child.destroy()
        self.action_buttons = {}
        statuses = self._statuses()
        n_inst = sum(1 for m in self.mods or [] if m.id in self.records)
        n_upd = sum(1 for s in statuses.values() if s == "update")
        self.installed_btn.config(text=f"Installed ({n_inst})")
        self.update_all_btn.config(text=f"Update all ({n_upd})",
                                   state="normal" if n_upd and not self.busy else "disabled")
        self._mark_tabs()
        if self.view not in ("browse", "installed"):
            return
        mods = self._visible()
        self._reset_grid()
        hidden = self.hidden_count()
        if self.mods is not None and not mods:
            msg = ("No mods installed from the list yet." if self.view == "installed"
                   else "No mods match your search.")
            if hidden:
                msg += " " + self.hidden_text(hidden)
            tk.Label(self._list, text=msg, bg=BG, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=12)
        elif self.layout == "grid":
            cols = self._grid_cols = self._columns()
            width = max(120, (self._canvas.winfo_width() - GAP * (cols - 1)) // cols) if cols > 1 else TILE_W
            width = max(width, TILE_W) if cols == 1 else width
            for i in range(cols):
                self._list.columnconfigure(i, weight=1, uniform="tile")
            for i, m in enumerate(mods):
                tile = self._tile(m, statuses[m.id], width)
                tile.grid(row=i // cols, column=i % cols, sticky="nsew",
                          padx=(0 if i % cols == 0 else GAP, 0), pady=(0, GAP))
        else:
            for m in mods:
                self._card(m, statuses[m.id])
        if mods and hidden:
            note = tk.Label(self._list, text=self.hidden_text(hidden), bg=BG, fg=MUTED, font=("Segoe UI", 8))
            if self.layout == "grid":
                note.grid(row=(len(mods) - 1) // self._grid_cols + 1, column=0, columnspan=self._grid_cols,
                          sticky="w", pady=(2, 8))
            else:
                note.pack(anchor="w", pady=(2, 8))
        self._list.update_idletasks()
        self.page.sync(top)

    def hidden_count(self):
        """How many mods the Client mods / Server mods filter is hiding from the current search."""
        side = self.side_var.get()
        if side not in HIDDEN_NOTE or self.mods is None:
            return 0
        every = search(self.mods, self.search_var.get(), "all", self.tag_filter)
        if self.view == "installed":
            every = [m for m in every if m.id in self.records]
        return sum(1 for m in every if m.side not in (side, "both"))

    def hidden_text(self, n):
        return HIDDEN_NOTE[self.side_var.get()].format(n=n, s="s" if n != 1 else "", them="them" if n != 1 else "it")

    def _reset_grid(self):
        cols, _rows = self._list.grid_size()
        for i in range(cols):
            self._list.columnconfigure(i, weight=0, uniform="")

    def _columns(self):
        width = self._canvas.winfo_width()
        if width <= 1:
            width = 880
        return max(1, (width + GAP) // (TILE_W + GAP))

    def _on_width(self, event):
        if self.layout == "grid" and self.view in ("browse", "installed") and self._columns() != self._grid_cols:
            self.after_idle(self.render)

    # ---------- card parts ----------
    def _thumb(self, parent, m, size):
        color = PLACEHOLDER_BG[sum(map(ord, m.id)) % len(PLACEHOLDER_BG)]
        label = tk.Label(parent, image=self._blank, text=(m.name[:1] or "?").upper(), compound="center",
                         width=size, height=size, bg=color, fg=AMBER, bd=0,
                         font=("Georgia", 22 if size >= 100 else 16, "bold"))
        if m.image_url:
            self.thumbs.want(label, m.image, m.image_url, size)
        return label

    def _side_badge(self, parent, m):
        """The coloured S / C / S+C box in a card's top-left corner."""
        text, color = SIDE_BADGE[m.side]
        badge = tk.Label(parent, text=text, bg=color, fg="#ffffff", font=("Segoe UI", 8, "bold"), padx=5, pady=1,
                         bd=0)
        badge.bind("<Enter>", lambda e, side=m.side: self.status_var.set(SIDE_HINT[side]))
        badge.place(x=3, y=3)
        badge.lift()
        return badge

    def _version(self, m, state):
        if state == "update":
            return f"{self.records.get(m.id, {}).get('tag')} → {m.latest_tag}"
        return m.latest_tag or "no release"

    def safety_text(self, m):
        """The card's safety-check line: (text, colour)."""
        if not m.checked:
            return "Not checked yet", MUTED
        if m.warnings:
            n = len(m.warnings)
            return f"⚠ {n} warning{'s' if n != 1 else ''}", WARN_FG
        return ("✓ Checked · notes" if m.notes else "✓ Checked"), OK_FG

    def _safety(self, parent, m, bg=SURF):
        text, fg = self.safety_text(m)
        label = tk.Label(parent, text=text, bg=bg, fg=fg, font=("Segoe UI", 8, "bold" if m.warnings else ""),
                         cursor="hand2")
        label.bind("<Button-1>", lambda e, mod=m: self.show_safety(mod))
        return label

    def _tag_labels(self, parent, m, limit=6):
        for t in m.tags[:limit]:
            lab = tk.Label(parent, text="#" + t, bg=SURF, fg=AMBER if t in self.tag_filter else MUTED,
                           font=("Segoe UI", 8), cursor="hand2")
            lab.bind("<Button-1>", lambda e, tag=t: self.toggle_tag(tag))
            lab.pack(side="left", padx=(0, 6))

    def _buttons(self, parent, m, state, width=11):
        more = _btn(parent, "⋯", None, font=("Segoe UI", 10), padx=8, pady=2)
        more.config(command=lambda b=more, mod=m: self._menu(b, mod))
        more.pack(side="right", padx=(6, 0))
        btn = _btn(parent, BUTTON_TEXT[state], lambda mod=m: self._on_action(mod), BUTTON_STYLE[state],
                   font=("Segoe UI", 9, "bold"), padx=12, pady=4, width=width)
        if state in ("installed", "unavailable") or self.busy:
            btn.config(state="disabled")
        btn.pack(side="right")
        self.action_buttons[m.id] = btn

    def _card(self, m, state):
        card = tk.Frame(self._list, bg=SURF, highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="x", pady=(0, 6))
        self._thumb(card, m, 64).pack(side="left", padx=(8, 0), pady=8, anchor="n")
        left = tk.Frame(card, bg=SURF)
        left.pack(side="left", fill="both", expand=True, padx=10, pady=8)
        head = tk.Frame(left, bg=SURF)
        head.pack(anchor="w", fill="x")
        tk.Label(head, text=m.name, bg=SURF, fg=AMBER, font=("Georgia", 10, "bold")).pack(side="left")
        meta = f"   {self._version(m, state)}   ·   by {m.author}"
        tk.Label(head, text=meta, bg=SURF, fg=MUTED, font=("Segoe UI", 8)).pack(side="left")
        if m.description:
            tk.Label(left, text=m.description, bg=SURF, fg=PARCH, font=("Segoe UI", 9), wraplength=440,
                     justify="left", anchor="w").pack(anchor="w", pady=(3, 0))
        foot = tk.Frame(left, bg=SURF)
        foot.pack(anchor="w", fill="x", pady=(4, 0))
        self._safety(foot, m).pack(side="left", padx=(0, 10))
        self._tag_labels(foot, m)

        right = tk.Frame(card, bg=SURF)
        right.pack(side="right", padx=10, pady=8)
        self._buttons(right, m, state)
        self._side_badge(card, m)

    def _tile(self, m, state, width):
        tile = tk.Frame(self._list, bg=SURF, highlightbackground=BORDER, highlightthickness=1)
        self._thumb(tile, m, 128).pack(pady=(10, 6))
        tk.Label(tile, text=m.name, bg=SURF, fg=AMBER, font=("Georgia", 10, "bold"), wraplength=width - 20,
                 justify="center").pack(padx=8)
        tk.Label(tile, text=f"{self._version(m, state)}  ·  by {m.author}", bg=SURF, fg=MUTED,
                 font=("Segoe UI", 8), justify="center", wraplength=width - 20).pack(padx=8)
        if m.description:
            text = m.description if len(m.description) <= 120 else m.description[:117].rstrip() + "…"
            tk.Label(tile, text=text, bg=SURF, fg=PARCH, font=("Segoe UI", 9), wraplength=width - 24,
                     justify="center").pack(padx=10, pady=(4, 0))
        self._safety(tile, m).pack(pady=(4, 0))
        if m.tags:
            tags = tk.Frame(tile, bg=SURF)
            tags.pack(pady=(2, 0))
            self._tag_labels(tags, m, limit=3)
        tk.Frame(tile, bg=SURF).pack(fill="both", expand=True)  # keeps the buttons at the bottom
        row = tk.Frame(tile, bg=SURF)
        row.pack(side="bottom", pady=(6, 10))
        self._buttons(row, m, state, width=10)
        self._side_badge(tile, m)
        return tile

    # ---------- filters, sort, layout ----------
    def _build_chips(self):
        tags, counts = tags_in_use(self.mods or [])
        chips = []
        for t in tags:
            on = t in self.tag_filter
            n = counts.get(t, 0)
            chip = tk.Label(self.chips, text=f"{tag_label(t)} {n}" if n else tag_label(t),
                            bg=BORDER if on else SURF, fg=AMBER if on else (PARCH if n else MUTED),
                            font=("Segoe UI", 8, "bold" if on else ""), padx=8, pady=2, cursor="hand2")
            chip.bind("<Button-1>", lambda e, tag=t: self.toggle_tag(tag))
            chips.append(chip)
        if self.tag_filter:
            clear = tk.Label(self.chips, text="✕ Clear", bg=BG, fg=MUTED, font=("Segoe UI", 8), padx=6, pady=2,
                             cursor="hand2")
            clear.bind("<Button-1>", lambda e: self.clear_tags())
            chips.append(clear)
        self.chips.set_items(chips)

    def toggle_tag(self, tag):
        if tag in self.tag_filter:
            self.tag_filter.remove(tag)
        else:
            self.tag_filter.append(tag)
        self._build_chips()
        self.render(top=True)

    def clear_tags(self):
        self.tag_filter = []
        self._build_chips()
        self.render(top=True)

    def set_sort(self, key):
        self.sort = key if key in SORTS else "name"
        self.sort_var.set(self.sort)
        self._save_setting("sort", self.sort)
        self._mark_controls()
        self.render(top=True)

    def toggle_layout(self):
        self.layout = "list" if self.layout == "grid" else "grid"
        self._save_setting("layout", self.layout)
        self._mark_controls()
        self.render(top=True)

    def _mark_controls(self):
        self.sort_btn.config(text=f"Sort: {SORTS[self.sort]} ▾")
        self.layout_btn.config(text="☰ List" if self.layout == "grid" else "▦ Grid")

    # ---------- safety check ----------
    def safety_message(self, m):
        lines = [f"{m.name} {m.latest_tag or ''}".strip(), ""]
        if not m.checked:
            lines.append(NOT_CHECKED)
        elif not m.warnings and not m.notes:
            lines.append("Nothing risky found.")
        for w in m.warnings:
            lines.append(f"⚠ {w['text']}" + (f"  ({', '.join(w['files'])})" if w["files"] else ""))
        for n in m.notes:
            lines.append(f"•  {n['text']}")
        lines += ["", CHECK_ABOUT]
        return "\n".join(lines)

    def show_safety(self, m):
        show = messagebox.showwarning if m.checked and m.warnings else messagebox.showinfo
        show("Safety check", self.safety_message(m), parent=self)

    def _ok_to_install(self, mods):
        """Asks before installing mods the safety check warned about. True when there's nothing to ask."""
        flagged = [m for m in mods if m.checked and m.warnings]
        if not flagged:
            return True
        if len(flagged) == 1:
            m = flagged[0]
            items = "\n".join("⚠ " + w["text"] for w in m.warnings)
            text = WARN_INSTALL.format(name=m.name, items=items)
        else:
            items = "\n".join(f"⚠ {m.name}: {len(m.warnings)} warning{'s' if len(m.warnings) != 1 else ''}"
                              for m in flagged)
            text = WARN_INSTALL.format(name="these mods", items=items)
        return messagebox.askyesno("Safety check warning", text, icon="warning", parent=self)

    def _menu(self, widget, m):
        menu = self._build_menu(widget, m)
        menu.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())

    def _build_menu(self, widget, m):
        menu = tk.Menu(self, tearoff=False, bg=SURF, fg=PARCH, activebackground=BORDER, activeforeground=AMBER)
        menu.add_command(label="Open GitHub page", command=lambda: webbrowser.open("https://github.com/" + m.repo))
        menu.add_command(label="Safety check…", command=lambda: self.show_safety(m))
        menu.add_command(label="Report this mod", command=lambda: webbrowser.open(report_url(m.id)))
        menu.add_command(label="Edit listing…", command=lambda: self.edit_listing(m))
        menu.add_command(label="Remove from the list…", command=lambda: self.remove_from_list(m))
        if self.side == "client" and m.latest_tag:
            sub = tk.Menu(menu, tearoff=False, bg=SURF, fg=PARCH, activebackground=BORDER, activeforeground=AMBER)
            for name in self.pack_names():
                sub.add_command(label=name, command=lambda n=name: self.add_to_pack(m, n))
            if self.pack_names():
                sub.add_separator()
            sub.add_command(label="New pack…", command=lambda: self._new_pack_for(m))
            menu.add_cascade(label="Add to pack", menu=sub, state="disabled" if self.busy else "normal")
        if m.id in self.records:
            menu.add_separator()
            menu.add_command(label="Uninstall", command=lambda: self.uninstall(m),
                             state="disabled" if self.busy else "normal")
        return menu

    def remove_from_list(self, m):
        """Opens the removal form. The list's bot only accepts it from whoever added the mod or owns its repo."""
        who = owner_names(m.repo, m.submitted_by)
        if self.is_list_owner:
            text = (f"You manage the community list, so you can remove {m.name}.\n\n"
                    f"GitHub opens a removal form. Submit it while signed in as {INDEX_OWNER}, and {m.name} is "
                    "removed within a few minutes. This doesn't uninstall it from your game.")
        else:
            text = (f"Only {who} can remove {m.name} from the community list.\n\n"
                    f"GitHub opens a removal form. If you're signed in as {who}, {m.name} is removed within a few "
                    "minutes. This doesn't uninstall it from your game.")
        if messagebox.askokcancel("Remove from the list", text, parent=self):
            webbrowser.open(remove_url(m.repo, m.name))
            self.watch_github("removal", m.repo, m.name, "removed", f"✓ {m.name} was removed from the list.",
                              lambda mods: all(x.id != m.id for x in mods))

    def _set_busy(self, busy, msg=None):
        self.busy = busy
        if msg:
            self.status_var.set(msg)
        if self.mods is not None:
            self.render()

    # ---------- actions ----------
    def _on_action(self, m):
        self.install(m)

    def pack_names(self):
        try:
            from .modpacks import engine
            return [p.name for p in engine.list_packs(self.game_dir)]
        except Exception:
            return []

    def _new_pack_for(self, m):
        from tkinter import simpledialog
        name = simpledialog.askstring("New pack", "Name for the new pack:", parent=self)
        if name and name.strip():
            self.add_to_pack(m, name.strip(), create=True)

    def add_to_pack(self, m, pack_name, create=False):
        if self.busy or not m.latest_tag or not self._ok_to_install([m]):
            return
        from .modpacks import engine

        def work():
            pack = engine.find_pack(self.game_dir, pack_name)
            if pack is None:
                if not create:
                    raise ins.InstallError(f"there's no pack called {pack_name}")
                pack = engine.create_pack(self.game_dir, pack_name, "all")
            return ins.install_to_pack(self.game_dir, m, pack.path, self._download, self._progress(m.name),
                                       self._confirm_replace)

        def done(r, e):
            self._after_change(f"Added {m.name} to {pack_name}.", e, m.name)
            panel = self.panels.get("modpacks")
            if e is None and panel is not None and hasattr(panel, "refresh"):
                panel.refresh()
        self._run(work, done, f"Adding {m.name} to {pack_name}…")

    def _settings(self):
        try:
            with open(self._settings_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _warned(self):
        return bool(self._settings().get("warned"))

    def _set_warned(self):
        self._save_setting("warned", True)

    def _save_setting(self, key, value):
        data = self._settings()
        data[key] = value
        try:
            os.makedirs(os.path.dirname(self._settings_path) or ".", exist_ok=True)
            with open(self._settings_path, "w", encoding="utf-8") as f:
                json.dump(data, f)
        except OSError:
            pass

    @property
    def is_list_owner(self):
        """True on the PC of the community list's owner ("github_user" in mod_manager_settings.json).
        Edit listing and Remove then work for every mod, because the list's bot accepts them from that account."""
        return str(self._settings().get("github_user") or "").lower() == INDEX_OWNER.lower()

    def _can_install(self):
        if self.busy:
            return False
        if not self._warned():
            if not messagebox.askokcancel("Before you install", WARNING, parent=self):
                return False
            self._set_warned()
        if not ins.melonloader_installed(self.game_dir):
            opener = getattr(self.launcher, "_open_mods", None)
            if opener and messagebox.askyesno("MelonLoader needed", NO_MELON + "\n\nOpen the Mods window now?",
                                              parent=self):
                opener()
            elif not opener:
                messagebox.showinfo("MelonLoader needed", NO_MELON, parent=self)
            return False
        return True

    def _confirm_replace(self, paths):
        names = ", ".join(p.split("/")[-1] for p in paths)
        verb = "already exists" if len(paths) == 1 else "already exist"
        return self._ask_from_worker("Replace files?", f"{names} {verb} (installed by hand). "
                                     "Replace it and let Mod Manager manage it?")

    def _progress(self, name):
        def report(done, total):
            pct = f" {done * 100 // total}%" if total else ""
            self._ui(lambda: self.status_var.set(f"Downloading {name}…{pct}"))
        return report

    def _install_one(self, m):
        return ins.install(self.game_dir, m, self._download, self._progress(m.name), self._confirm_replace)

    def _after_change(self, ok_msg, err, name):
        self.records = ins.load_records(self.game_dir)
        self.render()
        if err is None:
            self.status_var.set(ok_msg)
        elif isinstance(err, ins.InstallCancelled):
            self.status_var.set("Cancelled.")
        elif isinstance(err, ins.ModLockedError):
            self.status_var.set(str(err))
            messagebox.showwarning("Mod Manager", str(err), parent=self)
        else:
            text = f"Couldn't install {name}: {err}"
            self.status_var.set(text)
            messagebox.showerror("Mod Manager", text, parent=self)

    def install(self, m):
        if not self._can_install() or not self._ok_to_install([m]):
            return
        verb = "Updated" if m.id in self.records else "Installed"
        self._run(lambda: self._install_one(m),
                  lambda r, e: self._after_change(f"{verb} {m.name} {m.latest_tag}. Restart the game to load it.",
                                                  e, m.name),
                  f"Installing {m.name}…")

    def update_all(self):
        todo = [m for m in self.mods or [] if ins.status(self.records, m) == "update"]
        if not todo or not self._can_install() or not self._ok_to_install(todo):
            return

        def work():
            failed = []
            for m in todo:
                try:
                    self._install_one(m)
                except ins.InstallError as e:
                    failed.append((m.name, e))
                    if isinstance(e, ins.ModLockedError):
                        raise
                except Exception as e:
                    failed.append((m.name, e))
            if failed:
                raise ins.InstallError("; ".join(f"{n}: {e}" for n, e in failed))
        self._run(work, lambda r, e: self._after_change(
            f"Updated {len(todo)} mod{'s' if len(todo) != 1 else ''}. Restart the game to load them.",
            e, "some mods"), "Updating mods…")

    def uninstall(self, m, ask=True):
        if self.busy:
            return
        if ask and not messagebox.askyesno("Uninstall", f"Remove {m.name} from this game folder?", parent=self):
            return

        def done(r, e):
            if isinstance(e, ins.ModLockedError) or e is None:
                self._after_change(f"Removed {m.name}.", e, m.name)
            else:
                self._after_change("", ins.InstallError(f"couldn't remove it ({e})"), m.name)
        self._run(lambda: ins.uninstall(self.game_dir, m.id), done, f"Removing {m.name}…")

    # ---------- submit ----------
    def open_submit(self):
        return SubmitDialog(self)

    def edit_listing(self, m):
        """The submit form, filled in with the listing's details; the bot only takes it from an owner."""
        return SubmitDialog(self, mod=m)


class SubmitDialog(tk.Toplevel):
    def __init__(self, parent, mod=None):
        super().__init__(parent)
        _start_hidden(self)
        self.mod = mod
        self.heading = "Edit listing" if mod else "Submit a mod"
        self.title(self.heading)
        self.configure(bg=BG)
        self.resizable(False, False)
        _set_window_icon(self)
        self.transient(parent)
        intro = ("Change how this mod shows up in the list. Only the person who added it, or the owner of its "
                 "repo, can do this." if mod else
                 "Share a mod that has a GitHub release with a .dll (or a .zip with one) attached.")
        tk.Label(self, text=intro,
                 bg=BG, fg=MUTED, font=("Segoe UI", 9), wraplength=420, justify="left"
                 ).pack(anchor="w", padx=16, pady=(14, 6))
        self.vars = {}
        self.tag_vars = {}
        for key, label in (("repo", "GitHub repo link"), ("name", "Mod name"),
                           ("description", "Short description"), ("tags", "Tags"),
                           ("other_tags", "Other tags (optional, comma separated)"),
                           ("image", "Picture link (optional)")):
            tk.Label(self, text=label, bg=BG, fg=PARCH, font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=16,
                                                                                         pady=(6, 2))
            if key == "tags":
                boxes = tk.Frame(self, bg=BG)
                boxes.pack(anchor="w", padx=12)
                for i, t in enumerate(DEFAULT_TAGS):
                    v = self.tag_vars[t] = tk.BooleanVar(value=bool(mod and t in mod.tags))
                    tk.Checkbutton(boxes, text=tag_label(t), variable=v, bg=BG, fg=PARCH, selectcolor=SURF,
                                   activebackground=BG, activeforeground=AMBER, font=("Segoe UI", 9)
                                   ).grid(row=i // 4, column=i % 4, sticky="w", padx=(0, 6))
                continue
            v = self.vars[key] = tk.StringVar()
            tk.Entry(self, textvariable=v, bg=SURF, fg=PARCH, insertbackground=AMBER, relief="flat",
                     font=("Segoe UI", 10), bd=6, width=52).pack(fill="x", padx=16)
            if key == "image":
                hint = ("Leave empty to keep the current picture, or type none to remove it. You can also drag a "
                        "picture onto the GitHub page." if mod else
                        "A link to a PNG, JPG, GIF or WebP. You can also drag a picture onto the GitHub page.")
                tk.Label(self, text=hint, bg=BG, fg=MUTED, font=("Segoe UI", 8), wraplength=420, justify="left"
                         ).pack(anchor="w", padx=16, pady=(2, 0))
        tk.Label(self, text="Who installs it?", bg=BG, fg=PARCH, font=("Segoe UI", 9, "bold")
                 ).pack(anchor="w", padx=16, pady=(6, 2))
        self.side = tk.StringVar(value=mod.side if mod else "both")
        if mod:
            for key, value in (("repo", "https://github.com/" + mod.repo), ("name", mod.name),
                               ("description", mod.description),
                               ("other_tags", ", ".join(t for t in mod.tags if t not in DEFAULT_TAGS))):
                self.vars[key].set(value)
        sides = tk.Frame(self, bg=BG)
        sides.pack(anchor="w", padx=16)
        for value, label in (("client", "Players (client)"), ("server", "Server owners"), ("both", "Both")):
            tk.Radiobutton(sides, text=label, value=value, variable=self.side, bg=BG, fg=PARCH, selectcolor=SURF,
                           activebackground=BG, activeforeground=AMBER, font=("Segoe UI", 9)).pack(side="left")
        btns = tk.Frame(self, bg=BG)
        btns.pack(fill="x", padx=16, pady=14)
        _btn(btns, "Open GitHub to save" if mod else "Open GitHub to submit", self._submit, "primary", font=("Segoe UI", 9, "bold"), padx=12,
             pady=6).pack(side="left")
        _btn(btns, "Cancel", self.destroy, font=("Segoe UI", 9), padx=10, pady=6).pack(side="left", padx=6)
        _finish_dark_window(self)

    def _submit(self):
        repo = parse_repo(self.vars["repo"].get())
        name = self.vars["name"].get().strip()
        if not repo:
            messagebox.showinfo(self.heading, "Paste the mod's GitHub link, like https://github.com/You/YourMod.",
                                parent=self)
            return
        if not name:
            messagebox.showinfo(self.heading, "Give the mod a name.", parent=self)
            return
        description = self.vars["description"].get().strip()
        webbrowser.open(issue_url(repo, name, description, self.side.get(), self.tags_text(),
                                  edit=self.mod is not None, image=self.vars["image"].get().strip()))
        owner = self.master
        messagebox.showinfo(self.heading, EDITED if self.mod else SUBMITTED, parent=self)
        self.destroy()
        if hasattr(owner, "watch_github"):
            mod_id, words = repo.lower(), " ".join(description.split())[:200]
            done = f"✓ {name}'s listing is updated." if self.mod else f"✓ {name} is listed."
            owner.watch_github("submission", repo, name, "listed", done,
                               lambda mods: any(m.id == mod_id and m.name == name[:60] and m.description == words for m in mods))

    def tags_text(self):
        """The ticked default tags, then the typed ones, as one comma separated list."""
        tags = [t for t in DEFAULT_TAGS if self.tag_vars[t].get()]
        for t in self.vars["other_tags"].get().split(","):
            t = " ".join(t.split()).lower()
            if t and t not in tags:
                tags.append(t)
        return ", ".join(tags)


STALE_SECONDS = 300  # reopening the window fetches the list again after this long


def open_for(launcher, side="client", tab=None):
    """Opens (or brings forward) the window for a launcher that has a v_exe path variable."""
    exe = launcher.v_exe.get().strip() if hasattr(launcher, "v_exe") else ""
    if not exe or not os.path.isfile(exe):
        messagebox.showinfo("Mod Manager", "Set the game's exe path first.", parent=launcher)
        return None
    win = getattr(launcher, "_mod_manager_win", None)
    try:
        alive = win is not None and win.winfo_exists()
    except tk.TclError:
        alive = False
    if not alive:
        win = launcher._mod_manager_win = ModManagerWindow(launcher, exe, side=side)
    else:
        win.deiconify()
        win.lift()
        if not win.busy and time.monotonic() - getattr(win, "loaded_at", 0) > STALE_SECONDS:
            win.refresh()  # the window stays open between uses; don't keep showing an old list
    if tab:
        win.show_tab(tab)
    return win


def _install_modpacks_open_hook():
    try:
        from .modpacks import window as mp_window
    except Exception:
        return
    mp_window.OPEN_HOOK = lambda root, game_dir: open_for(root, "client", "modpacks")


_install_modpacks_open_hook()
