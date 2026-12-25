"""Tkinter front end for the article scraper."""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from urllib.parse import urlsplit

from .crawl import CrawlConfig, Crawler, default_output_dir

__all__ = ["main", "ScraperApp"]

APP_TITLE = "Article Scraper"


def _state_folder() -> Path:
    """Where ``settings.json`` lives.

    A portable copy keeps its settings beside itself, so the app can be moved (or
    carried on a stick) with its preferences: the PyInstaller exe, or a bundle
    whose ``pythonw.exe`` sits in the same folder as ``app.py``.  If that folder is
    not writable it falls back to ``%APPDATA%\\ArticleScraper``; a source checkout
    (interpreter elsewhere) also uses ``%APPDATA%``.
    """
    here = Path(__file__).resolve().parent.parent
    exe_dir = Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False) or exe_dir == here:
        try:
            probe = exe_dir / ".write-test"
            probe.write_text("", encoding="utf-8")
            probe.unlink()
            return exe_dir
        except OSError:
            pass
    return Path(os.environ.get("APPDATA", Path.home())) / "ArticleScraper"


STATE_FOLDER = _state_folder()
SETTINGS_FILE = STATE_FOLDER / "settings.json"

DEFAULTS = {
    "url": "",
    "batch_text": "",
    "source": "single",          # "single" | "batch"
    "site_wide": False,
    "out_dir": str(default_output_dir()),
    "per_site": True,
    "dark": True,
    "max_pages": 100,
    "max_depth": 3,
    "delay": 1.0,
    "min_words": 40,
    "same_site": True,
    "subdomains": False,
    "robots": True,
    "sitemap": False,
    "skip_listing": True,
    "strip_commercial": True,
    "combined": False,
    "geometry": "",
}

DARK = {
    "bg": "#232329",
    "field": "#31313b",
    "fg": "#e8e8ee",
    "muted": "#9d9dac",
    "border": "#41414e",
    "accent": "#6fb3ff",
    "log": "#17171c",
}

LIGHT = {
    "bg": "#f3f3f3",
    "field": "#ffffff",
    "fg": "#1c1c1c",
    "muted": "#5a5a5a",
    "border": "#c4c4c4",
    "accent": "#1a6bb5",
}


def _load_settings() -> dict:
    data = dict(DEFAULTS)
    try:
        stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        if isinstance(stored, dict):
            for key, value in stored.items():
                if key in data:
                    data[key] = value
    except (OSError, ValueError):
        pass
    return data


def _save_settings(data: dict) -> None:
    try:
        STATE_FOLDER.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def _clean_url(raw: str) -> str:
    url = raw.strip()
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    return url


def parse_url_lines(raw: str) -> list[str]:
    """One URL per line; blank lines and #comments are ignored."""
    urls: list[str] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        urls.append(line.split()[0])
    return urls


class ScraperApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.settings = _load_settings()
        self.events: queue.Queue = queue.Queue()
        self.crawler: Crawler | None = None
        self.worker: threading.Thread | None = None
        self.running = False

        self.root.title(APP_TITLE)
        self.root.minsize(900, 660)
        if self.settings.get("geometry"):
            try:
                self.root.geometry(self.settings["geometry"])
            except tk.TclError:
                pass
        else:
            self.root.geometry("1060x820")

        self._build_ui()
        self._sync_source()
        self._apply_theme()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(120, self._poll)

    # ------------------------------------------------------------------ UI
    def _init_vars(self) -> None:
        source = str(self.settings.get("source", "single"))
        if source not in ("single", "batch"):
            source = "single"

        self.url_var = tk.StringVar(value=str(self.settings["url"]))
        self.source_var = tk.StringVar(value=source)
        self.site_var = tk.BooleanVar(value=bool(self.settings["site_wide"]))
        self.out_var = tk.StringVar(value=str(self.settings["out_dir"]))
        self.per_site_var = tk.BooleanVar(value=bool(self.settings["per_site"]))
        self.dark_var = tk.BooleanVar(value=bool(self.settings["dark"]))

    def _build_ui(self) -> None:
        self._init_vars()

        outer = ttk.Frame(self.root, padding=(14, 12, 14, 10))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)

        ttk.Label(outer, text=APP_TITLE, style="Heading.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(
            outer,
            text="Paste a link, pick a folder, get clean .txt files.",
            style="Subtle.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(0, 10))

        # -- source ------------------------------------------------------
        source = ttk.LabelFrame(outer, text="Source", padding=10)
        source.grid(row=2, column=0, sticky="ew")
        source.columnconfigure(0, weight=1)

        picker = ttk.Frame(source)
        picker.grid(row=0, column=0, sticky="w")
        ttk.Label(picker, text="What to scrape:").pack(side="left", padx=(0, 8))
        ttk.Radiobutton(
            picker, text="One URL", value="single",
            variable=self.source_var, command=self._sync_source,
        ).pack(side="left")
        ttk.Radiobutton(
            picker, text="Batch - a list of URLs", value="batch",
            variable=self.source_var, command=self._sync_source,
        ).pack(side="left", padx=(12, 0))

        # single-URL block
        self.single_frame = ttk.Frame(source)
        self.single_frame.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self.single_frame.columnconfigure(1, weight=1)

        ttk.Label(self.single_frame, text="URL").grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        self.url_entry = ttk.Entry(
            self.single_frame, textvariable=self.url_var, font=("Segoe UI", 10)
        )
        self.url_entry.grid(row=0, column=1, sticky="ew")
        self.url_entry.bind("<Return>", lambda _event: self._start())
        ttk.Button(self.single_frame, text="Paste", width=8, command=self._paste).grid(
            row=0, column=2, padx=(8, 0)
        )
        self.site_check = ttk.Checkbutton(
            self.single_frame,
            text="Whole site - follow every link on this domain",
            variable=self.site_var,
            command=self._sync_source,
        )
        self.site_check.grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))

        # batch block
        self.batch_frame = ttk.Frame(source)
        self.batch_frame.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.batch_frame.columnconfigure(0, weight=1)

        holder = ttk.Frame(self.batch_frame)
        holder.grid(row=0, column=0, sticky="nsew")
        holder.columnconfigure(0, weight=1)

        self.batch_text = tk.Text(
            holder, height=7, wrap="none", font=("Consolas", 9),
            relief="flat", undo=True, padx=6, pady=4,
        )
        self.batch_text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(holder, orient="vertical", command=self.batch_text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.batch_text.configure(yscrollcommand=scroll.set)
        self.batch_text.bind("<KeyRelease>", lambda _event: self._update_batch_count())
        self.batch_text.bind("<<Paste>>", lambda _event: self.root.after(50, self._update_batch_count))

        batch_row = ttk.Frame(self.batch_frame)
        batch_row.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        ttk.Button(
            batch_row, text="Load list from file...", command=self._load_batch_file
        ).pack(side="left")
        ttk.Button(batch_row, text="Paste", width=8, command=self._paste_batch).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(batch_row, text="Clear", width=8, command=self._clear_batch).pack(
            side="left", padx=(6, 0)
        )
        self.batch_count_label = ttk.Label(batch_row, text="0 URLs", style="Hint.TLabel")
        self.batch_count_label.pack(side="left", padx=(12, 0))

        import_row = ttk.Frame(source)
        import_row.grid(row=3, column=0, sticky="w", pady=(8, 0))
        ttk.Button(
            import_row, text="Import saved page(s)...", command=self._import_files
        ).pack(side="left")
        ttk.Label(
            import_row,
            text="for sites behind a bot check: open it in your browser, tick the box,"
                 " save the page, import it here",
            style="Hint.TLabel",
        ).pack(side="left", padx=(10, 0))

        # -- destination -------------------------------------------------
        dest = ttk.LabelFrame(outer, text="Save articles to", padding=10)
        dest.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        dest.columnconfigure(1, weight=1)

        ttk.Label(dest, text="Folder").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(dest, textvariable=self.out_var).grid(row=0, column=1, sticky="ew")
        ttk.Button(dest, text="Browse...", width=10, command=self._browse).grid(
            row=0, column=2, padx=(8, 0)
        )
        ttk.Button(dest, text="Open", width=8, command=self._open_folder).grid(
            row=0, column=3, padx=(6, 0)
        )

        dest_row = ttk.Frame(dest)
        dest_row.grid(row=1, column=0, columnspan=4, sticky="w", pady=(8, 0))
        ttk.Checkbutton(
            dest_row, text="One subfolder per site  (example.com\\)",
            variable=self.per_site_var,
        ).pack(side="left")
        ttk.Checkbutton(
            dest_row, text="Dark mode", variable=self.dark_var, command=self._apply_theme
        ).pack(side="left", padx=(18, 0))

        # -- options -----------------------------------------------------
        options = ttk.LabelFrame(outer, text="Options", padding=10)
        options.grid(row=4, column=0, sticky="ew", pady=(10, 0))

        self.pages_var = tk.StringVar(value=str(self.settings["max_pages"]))
        self.depth_var = tk.StringVar(value=str(self.settings["max_depth"]))
        self.delay_var = tk.StringVar(value=str(self.settings["delay"]))
        self.words_var = tk.StringVar(value=str(self.settings["min_words"]))

        numeric = ttk.Frame(options)
        numeric.grid(row=0, column=0, sticky="w")
        self.pages_spin = self._labelled_spin(
            numeric, "Max articles", self.pages_var, 1, 5000, 0
        )
        self.depth_spin = self._labelled_spin(
            numeric, "Link depth", self.depth_var, 1, 20, 1
        )
        self._labelled_spin(numeric, "Delay (s)", self.delay_var, 0, 60, 2, step=0.5)
        self._labelled_spin(numeric, "Min words", self.words_var, 0, 10000, 3, step=10)

        self.same_var = tk.BooleanVar(value=bool(self.settings["same_site"]))
        self.subs_var = tk.BooleanVar(value=bool(self.settings["subdomains"]))
        self.robots_var = tk.BooleanVar(value=bool(self.settings["robots"]))
        self.sitemap_var = tk.BooleanVar(value=bool(self.settings["sitemap"]))
        self.listings_var = tk.BooleanVar(value=bool(self.settings["skip_listing"]))
        self.combined_var = tk.BooleanVar(value=bool(self.settings["combined"]))
        self.strip_var = tk.BooleanVar(
            value=bool(self.settings["strip_commercial"])
        )

        row_one = ttk.Frame(options)
        row_one.grid(row=1, column=0, sticky="w", pady=(10, 0))
        self.same_check = ttk.Checkbutton(
            row_one, text="Stay on same site", variable=self.same_var
        )
        self.same_check.pack(side="left")
        self.subs_check = ttk.Checkbutton(
            row_one, text="Include subdomains", variable=self.subs_var
        )
        self.subs_check.pack(side="left", padx=(14, 0))
        ttk.Checkbutton(
            row_one, text="Respect robots.txt", variable=self.robots_var
        ).pack(side="left", padx=(14, 0))
        self.sitemap_check = ttk.Checkbutton(
            row_one, text="Seed from sitemap.xml", variable=self.sitemap_var
        )
        self.sitemap_check.pack(side="left", padx=(14, 0))
        self.listings_check = ttk.Checkbutton(
            row_one, text="Skip index / listing pages", variable=self.listings_var
        )
        self.listings_check.pack(side="left", padx=(14, 0))

        row_two = ttk.Frame(options)
        row_two.grid(row=2, column=0, sticky="w", pady=(6, 0))
        ttk.Checkbutton(
            row_two, text="Also write one combined file", variable=self.combined_var
        ).pack(side="left")
        ttk.Checkbutton(
            row_two,
            text="Strip buying clutter (affiliate notes, price tables, buy buttons)",
            variable=self.strip_var,
        ).pack(side="left", padx=(14, 0))

        # -- actions -----------------------------------------------------
        actions = ttk.Frame(outer)
        actions.grid(row=5, column=0, sticky="ew", pady=(12, 0))
        actions.columnconfigure(2, weight=1)

        self.start_btn = ttk.Button(actions, text="Start scraping", command=self._start)
        self.start_btn.grid(row=0, column=0)
        self.stop_btn = ttk.Button(
            actions, text="Stop", command=self._stop, state="disabled"
        )
        self.stop_btn.grid(row=0, column=1, padx=(8, 16))

        self.progress = ttk.Progressbar(actions, mode="determinate", maximum=100)
        self.progress.grid(row=0, column=2, sticky="ew")

        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(actions, textvariable=self.status_var, style="Status.TLabel").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(6, 0)
        )

        # -- log ---------------------------------------------------------
        log_frame = ttk.LabelFrame(outer, text="Log", padding=(8, 6))
        log_frame.grid(row=6, column=0, sticky="nsew", pady=(10, 0))
        outer.rowconfigure(6, weight=1)
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)

        self.log = scrolledtext.ScrolledText(
            log_frame, height=10, wrap="word", font=("Consolas", 9),
            relief="flat", state="disabled",
        )
        self.log.grid(row=0, column=0, sticky="nsew")

    def _labelled_spin(self, parent, label, variable, lo, hi, column, step=1):
        holder = ttk.Frame(parent)
        holder.grid(row=0, column=column, sticky="w", padx=(0, 18))
        ttk.Label(holder, text=label).pack(anchor="w")
        spin = ttk.Spinbox(
            holder, textvariable=variable, from_=lo, to=hi, increment=step,
            width=8, justify="right",
        )
        spin.pack(anchor="w", pady=(2, 0))
        return spin

    # -------------------------------------------------------------- theme
    def _apply_theme(self) -> None:
        dark = bool(self.dark_var.get())
        palette = DARK if dark else LIGHT
        style = ttk.Style(self.root)

        try:
            style.theme_use("clam" if dark else "vista")
        except tk.TclError:
            try:
                style.theme_use("clam")
            except tk.TclError:
                pass

        bg = palette["bg"]
        field = palette["field"]
        fg = palette["fg"]
        muted = palette["muted"]
        border = palette["border"]
        accent = palette["accent"]

        style.configure(
            ".", background=bg, foreground=fg, fieldbackground=field,
            bordercolor=border, lightcolor=bg, darkcolor=bg, troughcolor=field,
            focuscolor=bg, selectbackground=accent, selectforeground="#101015",
        )
        for name in (
            "TFrame", "TLabelframe", "TLabel", "TCheckbutton",
            "TRadiobutton", "TButton", "TEntry", "TSpinbox",
        ):
            style.configure(name, background=bg, foreground=fg)

        style.configure("TLabelframe", bordercolor=border)
        style.configure("TLabelframe.Label", background=bg, foreground=muted)
        style.configure(
            "TEntry", fieldbackground=field, foreground=fg,
            insertcolor=fg, bordercolor=border,
        )
        style.configure(
            "TSpinbox", fieldbackground=field, foreground=fg,
            arrowcolor=fg, insertcolor=fg, bordercolor=border,
        )
        style.configure(
            "TButton", background=field, bordercolor=border, padding=(10, 4)
        )
        style.map(
            "TButton",
            background=[("active", palette["border"]), ("disabled", bg)],
            foreground=[("disabled", muted)],
        )
        style.map("TCheckbutton", background=[("active", bg)])
        style.map("TRadiobutton", background=[("active", bg)])
        style.configure(
            "TProgressbar", background=accent, troughcolor=field,
            bordercolor=border, lightcolor=accent, darkcolor=accent,
        )

        style.configure(
            "Heading.TLabel", background=bg, foreground=fg,
            font=("Segoe UI", 15, "bold"),
        )
        style.configure("Subtle.TLabel", background=bg, foreground=muted)
        style.configure("Status.TLabel", background=bg, foreground=muted)
        style.configure(
            "Hint.TLabel", background=bg, foreground=muted, font=("Segoe UI", 8)
        )

        self.root.configure(bg=bg)
        self._style_text_widgets(dark, palette)

    def _style_text_widgets(self, dark: bool, palette: dict) -> None:
        if dark:
            log_bg, log_fg = palette["log"], "#dcdce2"
        else:
            log_bg, log_fg = "#1e1e1e", "#d4d4d4"

        self.log.configure(
            background=log_bg, foreground=log_fg, insertbackground=log_fg,
            selectbackground="#3a6ea5", selectforeground="#ffffff",
        )
        self.batch_text.configure(
            background=palette["field"], foreground=palette["fg"],
            insertbackground=palette["fg"],
            highlightthickness=1, highlightbackground=palette["border"],
            highlightcolor=palette["accent"],
            selectbackground="#3a6ea5", selectforeground="#ffffff",
        )

    # ------------------------------------------------------------ helpers
    def _sync_source(self) -> None:
        batch = self.source_var.get() == "batch"
        if batch:
            self.single_frame.grid_remove()
            self.batch_frame.grid()
        else:
            self.batch_frame.grid_remove()
            self.single_frame.grid()

        site_wide = (not batch) and bool(self.site_var.get())
        crawl_state = "normal" if site_wide else "disabled"
        for widget in (
            self.pages_spin, self.depth_spin,
            self.same_check, self.subs_check,
            self.sitemap_check, self.listings_check,
        ):
            widget.configure(state=crawl_state)
        self._update_batch_count()

    def _update_batch_count(self) -> None:
        count = len(self._batch_urls())
        self.batch_count_label.configure(
            text=f"{count} URL{'' if count == 1 else 's'}"
        )

    def _batch_urls(self) -> list[str]:
        return parse_url_lines(self.batch_text.get("1.0", "end"))

    def _log(self, message: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", message + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _paste(self) -> None:
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            return
        text = text.strip().splitlines()[0] if text.strip() else ""
        if text:
            self.url_var.set(text)

    def _paste_batch(self) -> None:
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            return
        if not text.strip():
            return
        if self.batch_text.get("1.0", "end").strip():
            self.batch_text.insert("end", "\n")
        self.batch_text.insert("end", text.strip())
        self._update_batch_count()

    def _clear_batch(self) -> None:
        self.batch_text.delete("1.0", "end")
        self._update_batch_count()

    def _load_batch_file(self) -> None:
        chosen = filedialog.askopenfilename(
            title="Choose a text file with one URL per line",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
        )
        if not chosen:
            return
        try:
            text = Path(chosen).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"Cannot read that file:\n{exc}")
            return
        if self.batch_text.get("1.0", "end").strip():
            self.batch_text.insert("end", "\n")
        self.batch_text.insert("end", text.strip())
        self._update_batch_count()

    def _browse(self) -> None:
        initial = self.out_var.get() or str(default_output_dir())
        chosen = filedialog.askdirectory(
            title="Choose where to save the .txt files",
            initialdir=initial if Path(initial).is_dir() else str(Path.home()),
        )
        if chosen:
            self.out_var.set(chosen)

    def _open_folder(self) -> None:
        target = Path(self.out_var.get().strip() or str(default_output_dir()))
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"Cannot open folder:\n{exc}")
            return
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(target))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                os.system(f'open "{target}"')
            else:
                os.system(f'xdg-open "{target}"')
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"Cannot open folder:\n{exc}")

    def _collect_config(self) -> CrawlConfig | None:
        batch = self.source_var.get() == "batch"
        urls: list[str] = []

        if batch:
            urls = self._batch_urls()
            if not urls:
                messagebox.showwarning(
                    APP_TITLE,
                    "Paste at least one URL in the batch list - one per line.",
                )
                self.batch_text.focus_set()
                return None
            start_url = urls[0]
            mode = "batch"
        else:
            start_url = _clean_url(self.url_var.get())
            if not start_url:
                messagebox.showwarning(APP_TITLE, "Please enter a URL first.")
                self.url_entry.focus_set()
                return None
            if not urlsplit(start_url).netloc:
                messagebox.showwarning(
                    APP_TITLE, f"That does not look like a URL:\n{start_url}"
                )
                return None
            mode = "site" if self.site_var.get() else "single"

        out_dir = Path(self.out_var.get().strip() or str(default_output_dir()))
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"Cannot use that folder:\n{exc}")
            return None

        def as_int(var, fallback, low, high):
            try:
                value = int(float(var.get()))
            except (TypeError, ValueError):
                value = fallback
            return max(low, min(high, value))

        def as_float(var, fallback, low, high):
            try:
                value = float(var.get())
            except (TypeError, ValueError):
                value = fallback
            return max(low, min(high, value))

        return CrawlConfig(
            start_url=start_url,
            out_dir=out_dir,
            mode=mode,
            batch_urls=urls,
            max_pages=as_int(self.pages_var, 100, 1, 5000),
            max_depth=as_int(self.depth_var, 3, 1, 20),
            delay=as_float(self.delay_var, 1.0, 0.0, 60.0),
            min_words=as_int(self.words_var, 40, 0, 10000),
            same_site=bool(self.same_var.get()),
            include_subdomains=bool(self.subs_var.get()),
            respect_robots=bool(self.robots_var.get()),
            use_sitemap=bool(self.sitemap_var.get()) and mode == "site",
            combined_file=bool(self.combined_var.get()),
            skip_listing=bool(self.listings_var.get()),
            strip_commercial=bool(self.strip_var.get()),
            per_site_folders=bool(self.per_site_var.get()),
        )

    def _persist(self) -> None:
        self.settings.update(
            {
                "url": self.url_var.get(),
                "batch_text": self.batch_text.get("1.0", "end").strip()[:20000],
                "source": self.source_var.get(),
                "site_wide": bool(self.site_var.get()),
                "out_dir": self.out_var.get(),
                "per_site": bool(self.per_site_var.get()),
                "dark": bool(self.dark_var.get()),
                "max_pages": self.pages_var.get(),
                "max_depth": self.depth_var.get(),
                "delay": self.delay_var.get(),
                "min_words": self.words_var.get(),
                "same_site": bool(self.same_var.get()),
                "subdomains": bool(self.subs_var.get()),
                "robots": bool(self.robots_var.get()),
                "sitemap": bool(self.sitemap_var.get()),
                "skip_listing": bool(self.listings_var.get()),
                "strip_commercial": bool(self.strip_var.get()),
                "combined": bool(self.combined_var.get()),
                "geometry": self.root.geometry(),
            }
        )
        _save_settings(self.settings)

    # -------------------------------------------------------------- control
    def _start(self) -> None:
        if self.running:
            return
        config = self._collect_config()
        if config is None:
            return

        self._launch(config)

    def _import_files(self) -> None:
        """Saved pages - the honest route past a bot check."""
        if self.running:
            return

        chosen = filedialog.askopenfilenames(
            title="Choose saved web pages (.html or .htm)",
            filetypes=[("Saved web pages", "*.html *.htm"), ("All files", "*.*")],
        )
        if not chosen:
            return

        out_dir = Path(self.out_var.get().strip() or str(default_output_dir()))
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"Cannot use that folder:\n{exc}")
            return

        config = CrawlConfig(
            start_url="",
            out_dir=out_dir,
            mode="files",
            file_paths=list(chosen),
            delay=0.0,
            min_words=0,
            per_site_folders=bool(self.per_site_var.get()),
            strip_commercial=bool(self.strip_var.get()),
        )
        self._launch(config)

    def _launch(self, config: CrawlConfig) -> None:
        self._persist()
        self.running = True
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")

        if config.mode == "files":
            total = len(config.file_paths)
        elif config.mode == "batch":
            total = len(config.batch_urls)
        elif config.mode == "site":
            total = config.max_pages
        else:
            total = 1
        self.progress.configure(maximum=max(1, total), value=0)
        self.status_var.set("Working...")

        crawler = Crawler(
            config,
            on_log=lambda message: self.events.put(("log", message)),
            on_progress=lambda payload: self.events.put(("progress", payload)),
            on_saved=lambda doc: self.events.put(("saved", doc)),
        )
        self.crawler = crawler

        def work() -> None:
            try:
                crawler.run()
            except Exception as exc:  # never let the thread die silently
                self.events.put(("log", f"UNEXPECTED ERROR: {type(exc).__name__}: {exc}"))
            finally:
                self.events.put(("finished", None))

        self.worker = threading.Thread(target=work, name="crawler", daemon=True)
        self.worker.start()

    def _stop(self) -> None:
        if self.crawler is not None and self.running:
            self.crawler.stop()
            self._log("Stopping after the current page...")
            self.status_var.set("Stopping...")
            self.stop_btn.configure(state="disabled")

    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "log":
                    self._log(str(payload))
                elif kind == "progress":
                    self._apply_progress(payload)
                elif kind == "finished":
                    self._finish()
        except queue.Empty:
            pass
        self.root.after(120, self._poll)

    def _apply_progress(self, payload: dict) -> None:
        saved = payload.get("saved", 0)
        total = payload.get("total") or 0
        if total:
            self.progress.configure(maximum=max(1, total))
        self.progress.configure(value=saved)
        if payload.get("done"):
            return
        self.status_var.set(
            f"Saved {saved} of {total or '?'} - "
            f"{payload.get('queued', 0)} queued - "
            f"{payload.get('fetched', 0)} pages fetched"
        )

    def _finish(self) -> None:
        self.running = False
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")

        count = 0
        failed = 0
        blocked = 0
        stopped = False
        out_dir = None

        if self.crawler is not None:
            count = len(self.crawler.saved)
            failed = self.crawler.failed
            blocked = self.crawler.blocked
            stopped = self.crawler.stopped
            out_dir = self.crawler.config.out_dir
            self.status_var.set(
                f"Finished - {count} article(s) saved"
                + (f", {failed} failed" if failed else "")
                + f" - {out_dir}"
            )
            if count:
                self._persist()

        self.crawler = None
        self.worker = None
        self._announce_done(count, failed, stopped, out_dir, blocked)

    def _announce_done(self, count, failed, stopped, out_dir, blocked=0) -> None:
        """Confirm out loud that the job is over - the log is easy to miss."""
        if stopped:
            headline = "Stopped"
        elif count:
            headline = "Job done"
        else:
            headline = "Nothing saved"

        if count:
            body = f"{count} article(s) saved to:\n{out_dir}"
        elif stopped:
            body = "Stopped before anything was saved.\nSee the log for details."
        else:
            body = "Nothing could be saved.\nSee the log for the reason."

        if failed:
            body += f"\n\n{failed} page(s) failed - see the log for which ones."
        if blocked:
            body += (
                f"\n\n{blocked} page(s) behind a bot check (Cloudflare and similar). "
                "Open those in your browser and save them manually."
            )

        self.root.title(f"{APP_TITLE} - {headline}")
        try:
            self.root.bell()
        except tk.TclError:
            pass
        messagebox.showinfo(f"{APP_TITLE} - {headline}", body)
        self.root.title(APP_TITLE)

    def _on_close(self) -> None:
        self._persist()
        if self.crawler is not None and self.running:
            self.crawler.stop()
        self.root.destroy()


def main() -> None:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(f"Tkinter could not start: {exc}", file=sys.stderr)
        raise SystemExit(1)

    icon = Path(__file__).resolve().parent.parent / "icon.ico"
    if icon.exists():
        try:
            root.iconbitmap(default=str(icon))
        except tk.TclError:
            pass

    ScraperApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
