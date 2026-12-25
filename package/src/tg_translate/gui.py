"""
tg-translate GUI with CustomTkinter
"""

from __future__ import annotations

import io
import sys
import os
import re
import shutil
import subprocess
import threading
import webbrowser
from pathlib import Path
from tkinter import (
    Canvas as TkCanvas,
    Frame as TkFrame,
    Listbox as TkListbox,
    Menu as TkMenu,
    Text,
    Toplevel as TkToplevel,
    ttk,
)

import customtkinter as ctk

from .i18n import _, set_language, get_language, available_languages, language_name

vlc = None

from .icons import get

import tkinter.simpledialog as _sd
_orig_body = getattr(_sd._QueryDialog, "body", None)
if _orig_body:
    def _patched_body(self, master):
        result = _orig_body(self, master)
        if hasattr(self, "entry") and self.entry:
            self.entry.bind("<KP_Enter>", lambda e: self.ok())
        return result
    _sd._QueryDialog.body = _patched_body

#
from .backend import (
    APP_ENV_PATH,
    ChatInfo,
    MAX_PER_CHAT,
    MODEL,
    MessageInfo,
    NotAuthorizedError,
    ask_summary_agent,
    check_env,
    cleanup_summary_context,
    clear_summary_context,
    close_telegram_service,
    download_video_sync,
    fetch_messages_with_photos_sync,
    is_authorized_sync,
    list_chats_sync,
    load_appearance,
    load_chats_cache,
    load_summary_context,
    load_window_geometry,
    save_chats_cache,
    mark_read_sync,
    save_appearance,
    save_window_geometry,
    send_reaction_sync,
    summarize_chat_sync,
    translate_chat_sync,
)

from .providers import (
    PROVIDERS,
    fetch_models,
    get_llm_config,
    get_model,
    get_provider,
    get_provider_id,
)

from . import APP_VERSION

# ── Theme ───────────────────────────────────────────────────────────────
ctk.set_appearance_mode("system")
ctk.set_default_color_theme(os.path.join(os.path.dirname(__file__), "assets", "theme.json"))

# ── Constants (να μπει στις ρυθμισεις?) ───────────────────────────────────────────────────────────
BUBBLE_PAD = 8
BUBBLE_RADIUS = 12


# ── Telegram text formatting ────────────────────────────────────────────


def _ctk_dialog(title, message, parent=None):
    dlg = ctk.CTkToplevel(parent) if parent else ctk.CTkToplevel()
    dlg.title(title)
    dlg.geometry("450x200")
    dlg.resizable(False, False)
    if parent:
        try:
            x = parent.winfo_rootx() + parent.winfo_width() // 2 - 225
            y = parent.winfo_rooty() + parent.winfo_height() // 2 - 100
            dlg.geometry(f"+{x}+{y}")
        except Exception:
            pass
    dlg.transient(parent)
    dlg.update_idletasks()
    dlg.grab_set()
    ctk.CTkLabel(dlg, text=message, wraplength=400, font=("", 13)).pack(pady=30, padx=20)
    ctk.CTkButton(dlg, text=_("dialog.ok"), width=80, command=dlg.destroy).pack(pady=10)
    if parent:
        parent.wait_window(dlg)


class _LoadingSpinner(ctk.CTkToplevel):
    """Small non-blocking window with a rotating arc while video downloads."""

    def __init__(self, parent, message: str) -> None:
        super().__init__(parent)
        self.title(_("video.viewer_title"))
        self.geometry("260x130")
        self.resizable(False, False)
        self.transient(parent)
        self.cancelled = False
        self._angle = 0
        self._after_id = None

        try:
            x = parent.winfo_rootx() + parent.winfo_width() // 2 - 130
            y = parent.winfo_rooty() + parent.winfo_height() // 2 - 65
            self.geometry(f"+{x}+{y}")
        except Exception:
            pass

        bg = _theme_colors()["bubble_bg"]
        self.canvas = TkCanvas(self, width=48, height=48, bg=bg, highlightthickness=0)
        self.canvas.pack(pady=(16, 4))
        ctk.CTkLabel(self, text=message, font=("", 12)).pack(pady=(0, 12))

        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self._animate()
        try:
            self.grab_set()
        except Exception:
            pass

    def _animate(self) -> None:
        try:
            self.canvas.delete("all")
            self.canvas.create_arc(
                5, 5, 43, 43,
                start=self._angle, extent=270,
                style="arc", width=4, outline="#3B90D0",
            )
            self._angle = (self._angle + 30) % 360
            self._after_id = self.after(80, self._animate)
        except Exception:
            pass

    def _cancel(self) -> None:
        self.cancelled = True
        self.close()

    def close(self) -> None:
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()


def _theme_colors() -> dict[str, str]:
    """Resolve the hard-coded palette for the active appearance mode.

    CustomTkinter restyles its own widgets when the appearance mode changes,
    but the colors passed explicitly below are frozen once a widget exists.
    They all come from here so a theme switch can re-apply them.
    """
    dark = ctk.get_appearance_mode() == "Dark"
    return {
        "bubble_bg": "#2a2a2a" if dark else "#e8e8e8",
        "bubble_border": "#3a3a3a" if dark else "#d0d0d0",
        "bubble_text": "#e0e0e0" if dark else "#333333",
        "header_fg": "#aaaaaa" if dark else "#666666",
        "muted_fg": "#888888",
        "highlight_bg": "#3B8ED0" if dark else "#5EB5F7",
        "agent_bubble_bg": "#2F5F86" if dark else "#4A9BD8",
        "username_fg": "gray60" if dark else "gray40",
        "code_fg": "#00cc66" if dark else "#2d7d2d",
        "code_bg": "#333333" if dark else "#e8e8e8",
        "pre_fg": "#e0e0e0" if dark else "#333333",
        "pre_bg": "#2d2d2d" if dark else "#f0f0f0",
    }


def _restyle_inline_tags(tw) -> None:
    """Re-apply the appearance-dependent colors of inline code/pre tags."""
    existing = tw.tag_names()
    c = _theme_colors()
    if "code" in existing:
        tw.tag_config("code", foreground=c["code_fg"], background=c["code_bg"])
    if "pre" in existing:
        tw.tag_config("pre", foreground=c["pre_fg"], background=c["pre_bg"])


def _bind_link_tag(tw, tag: str, url: str) -> None:
    """Style a per-link tag and open its own URL when clicked."""
    tw.tag_config(tag, foreground="#00aaff", underline=True)
    tw.tag_bind(tag, "<Button-1>", lambda e, u=url: webbrowser.open(u))
    tw.tag_bind(tag, "<Enter>", lambda e, w=tw: w.configure(cursor="hand2"))
    tw.tag_bind(tag, "<Leave>", lambda e, w=tw: w.configure(cursor=""))


def _apply_formatting(widget, text: str) -> None:
    # Use internal _textbox for CTkTextbox (bypasses font restriction in tag_config)
    if hasattr(widget, '_textbox'):
        tw = widget._textbox
    else:
        tw = widget
    pattern = (
        r"(?P<pre>```.+?```)|"
        r"(?P<code>`[^`]+?`)|"
        r"(?P<bold>\*\*(.+?)\*\*)|"
        r"(?P<italic>__(.+?)__)|"
        r"(?P<strike>~~(.+?)~~)|"
        r"(?P<link>\[([^\]]+)\]\(([^)]+)\))"
    )

    for tag_name in ("bold", "italic", "strike", "code", "pre", "sep"):
        if tag_name not in tw.tag_names():
            if tag_name == "bold":
                tw.tag_config("bold", font=("TkDefaultFont", 12, "bold"))
            elif tag_name == "italic":
                tw.tag_config("italic", font=("TkDefaultFont", 12, "italic"))
            elif tag_name == "strike":
                tw.tag_config("strike", overstrike=True, font=("TkDefaultFont", 12, "overstrike"))
            elif tag_name in ("code", "pre"):
                tw.tag_config(tag_name, font=("Courier", 11))
            elif tag_name == "sep":
                tw.tag_config("sep", foreground="#888888", font=("TkDefaultFont", 9))
    _restyle_inline_tags(tw)

    link_seq = getattr(tw, "_mdlink_seq", 0)
    pos = 0
    while pos < len(text):
        match = re.search(pattern, text[pos:], re.DOTALL)
        if not match:
            tw.insert("end", text[pos:])
            break

        if match.start() > 0:
            tw.insert("end", text[pos: pos + match.start()])

        kind = match.lastgroup
        if kind == "bold":
            tw.insert("end", match.group(4), "bold")
        elif kind == "italic":
            tw.insert("end", match.group(6), "italic")
        elif kind == "strike":
            tw.insert("end", match.group(8), "strike")
        elif kind == "code":
            tw.insert("end", match.group(0).strip("`"), "code")
        elif kind == "pre":
            tw.insert("end", "\n")
            content = match.group(0).strip("```").strip()
            start = tw.index("end-1c")
            tw.insert("end", content)
            end = tw.index("end-1c")
            tw.tag_add("pre", start, end)
            tw.insert("end", "\n")
        elif kind == "link":
            link_match = re.match(r"\[([^\]]+)\]\(([^)]+)\)", match.group(0))
            if link_match:
                link_text, link_url = link_match.group(1), link_match.group(2)
                link_seq += 1
                link_tag = f"mdlink_{link_seq}"
                tw.insert("end", link_text, link_tag)
                _bind_link_tag(tw, link_tag, link_url)

        pos += match.end()

    tw._mdlink_seq = link_seq
    tw.insert("end", "\n")


_URL_RE = re.compile(r"https?://[^\s<>'\"]+")


def _open_url_tag(event):
    tw = event.widget
    try:
        idx = tw.index("current")
        ranges = tw.tag_ranges("url_link")
        for i in range(0, len(ranges), 2):
            start, end = ranges[i], ranges[i + 1]
            if tw.compare(start, "<=", idx) and tw.compare(idx, "<=", end):
                webbrowser.open(tw.get(start, end))
                break
    except Exception:
        pass


def _insert_with_links(widget, text):
    tw = getattr(widget, "_textbox", widget)
    if "url_link" not in tw.tag_names():
        tw.tag_config("url_link", foreground="#00aaff", underline=True)
        tw.tag_bind("url_link", "<Button-1>", _open_url_tag)
        tw.tag_bind("url_link", "<Enter>", lambda e: tw.configure(cursor="hand2"))
        tw.tag_bind("url_link", "<Leave>", lambda e: tw.configure(cursor=""))
    pos = 0
    for m in _URL_RE.finditer(text):
        if m.start() > pos:
            tw.insert("end", text[pos:m.start()])
        url = m.group(0)
        while url and url[-1] in ".,;:!?)]}\"'" :
            url = url[:-1]
        tw.insert("end", url, "url_link")
        pos = m.start() + len(url)
    tw.insert("end", text[pos:])


# ── Media helpers ───────────────────────────────────────────────────────


def _download_message_media(client, msg) -> bytes | None:
    """Download media from a message. Returns bytes or None."""
    import asyncio

    async def _download():
        if msg.photo:
            buf = io.BytesIO()
            await client.download_media(msg, buf)
            buf.seek(0)
            return buf.read()
        return None

    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(_download())
    finally:
        loop.close()


def _photo_from_bytes(data: bytes, max_width=320):
    """convert image bytes to CTkImage (for scaling support), resized. Future: put variable to change from settings the iamge preview size."""
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(data))
        w, h = img.size
        if w > max_width:
            ratio = max_width / w
            img = img.resize((max_width, int(h * ratio)), Image.LANCZOS)
        return ctk.CTkImage(img, size=img.size)
    except Exception:
        return None


def _load_vlc():
    """Import python-vlc lazily so startup does not pay for libvlc."""
    global vlc
    if vlc is None:
        try:
            import vlc as module
        except Exception:
            # On Windows/macOS without VLC installed, python-vlc can fail
            # while trying to load libvlc. Fall back to the OS default player.
            vlc = False
        else:
            vlc = module
    return vlc or None


def _vlc_plugin_path() -> str | None:
    """Return the VLC plugins directory (bundled first, then system)."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "vlc" / "plugins")
    if sys.platform.startswith("linux"):
        candidates += [
            Path("/usr/lib/vlc/plugins"),
            Path("/usr/lib64/vlc/plugins"),
            Path("/usr/local/lib/vlc/plugins"),
        ]
    for path in candidates:
        if path.is_dir():
            return str(path)
    return None


def _open_default_player(path: str) -> bool:
    """Open a downloaded video with the OS default player."""
    try:
        if sys.platform.startswith("linux"):
            for opener, args in (("xdg-open", [path]), ("gio", ["open", path])):
                exe = shutil.which(opener)
                if exe:
                    subprocess.Popen(
                        [exe, *args],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                    return True
        elif sys.platform == "win32":
            getattr(os, "startfile")(path)
            return True
        elif sys.platform == "darwin":
            subprocess.Popen(
                ["open", path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
    except Exception:
        pass
    return False


# ── Context menu ────────────────────────────────────────────────────────


def _bind_arrows(app):
    try:
        for path in app.winfo_toplevel().tk.eval('winfo children .').split():
            if app.winfo_toplevel().tk.eval(f'winfo class {path}').strip() == 'Dialog':
                win = app._nametowidget(path)
                def nav(e, w=win):
                    try:
                        btns = [b for b in w.winfo_children() if b.winfo_class() == 'Button']
                        for i, btn in enumerate(btns):
                            if btn == w.focus_get():
                                if e.keysym == 'Left' and i > 0: btns[i-1].focus_set()
                                elif e.keysym == 'Right' and i < len(btns)-1: btns[i+1].focus_set()
                                elif e.keysym in ('Return', 'KP_Enter'): btn.invoke()
                                return
                        if btns and e.keysym in ('Left', 'Right'): btns[0].focus_set()
                    except: pass
                win.bind('<Left>', nav)
                win.bind('<Right>', nav)
                win.bind('<Return>', nav)
                win.bind('<KP_Enter>', nav)
    except: pass


_open_menu = None
_menu_close_bound = False


def _close_context_menu(event=None):
    global _open_menu
    m = _open_menu
    _open_menu = None
    if m is not None:
        try:
            if m.winfo_ismapped():
                m.unpost()
        except Exception:
            pass


def _inner_text(widget):
    """Return the real tk.Text behind a CTkTextbox, or the widget itself."""
    return getattr(widget, "_textbox", widget)


def _copy_selection(widget) -> None:
    """Copy the selected text to the clipboard."""
    tw = _inner_text(widget)
    try:
        content = tw.get("sel.first", "sel.last")
    except Exception:
        return
    tw.clipboard_clear()
    tw.clipboard_append(content)


def _copy_all_text(widget) -> None:
    """Copy the whole widget content to the clipboard."""
    tw = _inner_text(widget)
    tw.clipboard_clear()
    tw.clipboard_append(tw.get("1.0", "end-1c"))


def _select_all_text(widget) -> None:
    """Select the whole widget content."""
    tw = _inner_text(widget)
    tw.tag_add("sel", "1.0", "end-1c")
    tw.focus_set()


def _add_context_menu(widget) -> None:
    """Add right-click context menu to a Text or CTkTextbox widget."""
    global _menu_close_bound
    if not _menu_close_bound:
        _menu_close_bound = True
        top = widget.winfo_toplevel()
        top.bind("<Button-1>", _close_context_menu, add="+")
        top.bind("<Button-2>", _close_context_menu, add="+")
        top.bind("<Escape>", _close_context_menu, add="+")
    menu = TkMenu(widget, tearoff=False)

    def _copy():
        _copy_selection(widget)

    def _select_all():
        _select_all_text(widget)
        return "break"

    def _copy_all():
        _copy_all_text(widget)

    menu.add_command(label=_("menu.copy"), command=_copy, accelerator="Ctrl+C")
    menu.add_command(label=_("menu.select_all"), command=_select_all, accelerator="Ctrl+A")
    menu.add_command(label=_("menu.copy_all"), command=_copy_all)

    def _show_menu(event):
        global _open_menu
        try:
            has_selection = bool(_inner_text(widget).tag_ranges("sel"))
        except Exception:
            has_selection = False
        menu.entryconfig(0, state="normal" if has_selection else "disabled")
        _open_menu = menu
        menu.post(event.x_root, event.y_root)

    widget.bind("<Button-3>", _show_menu)
    widget.bind("<Control-a>", _select_all)
    widget.bind("<Control-A>", _select_all)


# ── Main Application ────────────────────────────────────────────────────


class App(ctk.CTk):
    """Main GUI application."""

    def __init__(self) -> None:
        super().__init__()
        ctk.set_widget_scaling(1.1)

        # Apply the saved appearance mode before any widget is created, so the
        # first paint already uses it (with no saved choice we follow the system).
        saved_appearance = load_appearance()
        if saved_appearance:
            ctk.set_appearance_mode(saved_appearance)

        self.title("Chat Translate & Sum for Telegram")
        self.geometry("1200x850")
        self.minsize(1200, 850)
        # Apply the saved geometry deferred: setting it before the window is first mapped gets ignored by the WM, which falls back to minsize.
        saved_geometry = load_window_geometry()
        if saved_geometry:
            self.after(10, lambda: self.geometry(saved_geometry))
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._geometry_save_after_id: str | None = None
        self.bind("<Configure>", self._on_configure, add="+")

        # State
        self.chats: list[ChatInfo] = []
        self._current_chat: ChatInfo | None = None
        self._msg_frames: list[ctk.CTkFrame] = []
        self._photo_refs: list = []
        self._raw_msg_map: dict[int, object] = {}
        self._vlc_players: list = []
        self._translate_pending_filter: dict | None = None
        self._ask_history: list[dict] = []
        self._ask_context_ready = False
        self._ask_busy = False
        self._ask_sidebar_open = False
        self._ask_sidebar_width = 0
        self._ask_anim_after = None
        self._ask_animating = False
        self._ask_generation = 0
        cleanup_summary_context()

        # Layout
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        # don't let child content resize the window.
        self.grid_propagate(False)

        self.main_frame = ctk.CTkFrame(self)
        self.main_frame.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
        self.main_frame.grid_columnconfigure(0, weight=1)
        self.main_frame.grid_rowconfigure(1, weight=1)

        self._build_header()
        self._build_tabs()
        self._build_footer()

        # Set window icon from logo
        try:
            from PIL import Image
            icon_path = os.path.join(os.path.dirname(__file__), "assets", "logo.png")
            if os.path.exists(icon_path):
                icon_img = Image.open(icon_path)
                from tkinter import PhotoImage
                # Use CTkImage for taskbar/dock
                self.iconphoto(True, PhotoImage(file=icon_path))
        except Exception:
            pass

        # Re-apply language preference from .env (bypasses load_dotenv's no-override)
        lang = ""
        try:
            from dotenv import dotenv_values
            env_vals = {}
            for p in (Path.cwd() / ".env", APP_ENV_PATH):
                try:
                    env_vals.update(dotenv_values(p))
                except Exception:
                    pass
            lang = env_vals.get("LANGUAGE", "")
            if lang and lang != get_language():
                set_language(lang)
        except Exception:
            pass
        if lang:
            self._rebuild_ui()

        cached_chats = load_chats_cache()
        if cached_chats:
            self.chats = cached_chats
            self._all_chats = cached_chats
            self._populate_chat_tree()
            self.footer_label.configure(text=_("app.refreshing"))

        self.after(100, lambda: self.load_chats(background=bool(cached_chats)))

    # ── Header ───────────────────────────────────────────────────────

    def _build_header(self) -> None:
        header = ctk.CTkFrame(self.main_frame, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 8))
        header.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(header, text=_("app.title"), font=("", 20, "bold")).grid(
            row=0, column=0, padx=(0, 10))
        self.status_label = ctk.CTkLabel(header, text="", font=("", 12))
        self.status_label.grid(row=0, column=1, sticky="w")
        ctk.CTkButton(header, text=_("header.settings"), image=get("settings"), width=100,
                       command=self.open_settings).grid(row=0, column=2, padx=(10, 0))
        self.theme_btn = ctk.CTkButton(
            header, text="", image=self._theme_icon(), width=40, compound="left",
            command=self.toggle_appearance)
        self.theme_btn.grid(row=0, column=3, padx=(10, 0))

    def _build_footer(self) -> None:
        footer = ctk.CTkFrame(self.main_frame, fg_color="transparent", height=30)
        footer.grid(row=2, column=0, sticky="ew", padx=12, pady=(4, 8))
        footer.grid_columnconfigure(0, weight=1)
        self.footer_label = ctk.CTkLabel(footer, text="", font=("", 10))
        self.footer_label.grid(row=0, column=0, sticky="w")

    # ── Tabs ─────────────────────────────────────────────────────────

    def _build_tabs(self) -> None:
        self.tab_view = ctk.CTkTabview(self.main_frame)
        self.tab_view.grid(row=1, column=0, sticky="nsew", padx=12, pady=8)

        self.tab_chats = self.tab_view.add(_("tab.chats"))
        self.tab_translate = self.tab_view.add(_("tab.translate"))
        self.tab_summary = self.tab_view.add(_("tab.summary"))

        self._built_tabs: set[str] = set()
        self._build_chats_tab()
        self._built_tabs.add("chats")
        self._fix_tabview_race()
        self._hook_tab_build()

    def _ensure_tab_built(self, name: str) -> None:
        """Build a heavy tab only when it is first opened."""
        if name == _("tab.translate") and "translate" not in self._built_tabs:
            self._build_translate_tab()
            self._built_tabs.add("translate")
        elif name == _("tab.summary") and "summary" not in self._built_tabs:
            self._build_summary_tab()
            self._built_tabs.add("summary")

    def _hook_tab_build(self) -> None:
        """Build lazily-created tabs when the user clicks their tab button."""
        original = self.tab_view._segmented_button_callback

        def _on_tab(name):
            original(name)
            self._ensure_tab_built(name)

        self.tab_view._segmented_button.configure(command=_on_tab)

    def _fix_tabview_race(self) -> None:
        """Keep the active tab visible when tabs are switched quickly.

        CTkTabview.set() schedules _grid_forget_all_tabs() after 100 ms. An
        older scheduled call can run after a newer tab was selected and hide
        it, leaving a blank tab. Always exclude the current tab instead.
        """
        original = self.tab_view._grid_forget_all_tabs

        def _grid_forget_all_tabs(exclude_name=None):
            original(exclude_name=self.tab_view._current_name)

        self.tab_view._grid_forget_all_tabs = _grid_forget_all_tabs

    # ── Chats tab ────────────────────────────────────────────────────

    def _build_chats_tab(self) -> None:
        self.tab_chats.grid_columnconfigure(0, weight=1)
        self.tab_chats.grid_rowconfigure(1, weight=1)

        self.chat_search_var = ctk.StringVar()
        self.chat_search_entry = ctk.CTkEntry(self.tab_chats, textvariable=self.chat_search_var, placeholder_text=_("chats.search"))
        self.chat_search_entry.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 8))
        self.chat_search_entry.bind("<KeyRelease>", self._filter_chats)

        list_frame = ctk.CTkFrame(self.tab_chats, fg_color="transparent")
        list_frame.grid(row=1, column=0, sticky="nsew", padx=8, pady=(0, 4))
        list_frame.grid_columnconfigure(0, weight=1)
        list_frame.grid_rowconfigure(0, weight=1)

        self.chat_tree = ttk.Treeview(
            list_frame,
            columns=("name", "username", "unread"),
            show="tree headings",
            selectmode="browse",
            style="Chats.Treeview",
        )
        self.chat_tree.heading("#0", text="")
        self.chat_tree.heading("name", text=_("chats.column.name"))
        self.chat_tree.heading("username", text=_("chats.column.username"))
        self.chat_tree.heading("unread", text=_("chats.column.unread"))
        self.chat_tree.column("#0", width=44, minwidth=36, stretch=False, anchor="center")
        self.chat_tree.column("name", width=280, minwidth=140, stretch=True, anchor="w")
        self.chat_tree.column("username", width=170, minwidth=90, stretch=False, anchor="w")
        self.chat_tree.column("unread", width=72, minwidth=48, stretch=False, anchor="e")
        self.chat_tree.grid(row=0, column=0, sticky="nsew")

        self.chat_scrollbar = ctk.CTkScrollbar(list_frame, command=self.chat_tree.yview)
        self.chat_scrollbar.grid(row=0, column=1, sticky="ns")
        self.chat_tree.configure(yscrollcommand=self.chat_scrollbar.set)

        self._chat_by_id: dict[int, ChatInfo] = {}
        self._kind_images: dict[str, object] = {}
        self._selected_chat_id: int | None = None
        self.chat_tree.bind("<<TreeviewSelect>>", self._on_chat_tree_select)
        self.chat_tree.bind("<Double-1>", self._on_chat_tree_double_click)
        self._configure_chat_tree_style()

        btn_frame = ctk.CTkFrame(self.tab_chats, fg_color="transparent")
        btn_frame.grid(row=2, column=0, pady=(15, 5))
        btn_frame.grid_columnconfigure((0, 1, 2), weight=1)

        ctk.CTkButton(btn_frame, text=_("chats.button.translate"), image=get("translate"),
                       command=self.translate_selected).grid(row=0, column=0, padx=5)
        ctk.CTkButton(btn_frame, text=_("chats.button.summary"), image=get("read"),
                       command=self.summary_selected).grid(row=0, column=1, padx=5)
        ctk.CTkButton(btn_frame, text=_("chats.button.refresh"), image=get("refresh"),
                       command=self.load_chats).grid(row=0, column=2, padx=5)

    def _configure_chat_tree_style(self) -> None:
        c = _theme_colors()
        style = ttk.Style(self)
        try:
            if "clam" in style.theme_names():
                style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Chats.Treeview",
            background=c["bubble_bg"],
            fieldbackground=c["bubble_bg"],
            foreground=c["bubble_text"],
            borderwidth=0,
            relief="flat",
            rowheight=28,
            font=("TkDefaultFont", 12),
        )
        style.configure(
            "Chats.Treeview.Heading",
            background=c["bubble_border"],
            foreground=c["bubble_text"],
            relief="flat",
            font=("TkDefaultFont", 11, "bold"),
            padding=(4, 4),
        )
        style.map(
            "Chats.Treeview",
            background=[("selected", c["highlight_bg"])],
            foreground=[("selected", "white")],
        )
        style.map("Chats.Treeview.Heading", background=[("active", c["bubble_border"])])
        self.chat_tree.tag_configure(
            "unread",
            font=("TkDefaultFont", 12, "bold"),
            foreground=c["highlight_bg"],
        )

    def _kind_photo(self, kind: str):
        """Return the original SVG icon as a Treeview-compatible PhotoImage."""
        if kind in self._kind_images:
            return self._kind_images[kind]
        icon = get(kind, 18)
        if icon is None:
            return None
        try:
            from PIL import ImageTk
            photo = ImageTk.PhotoImage(icon._light_image)
        except Exception:
            return None
        self._kind_images[kind] = photo
        return photo

    def _insert_chat_row(self, chat: ChatInfo) -> None:
        uname = f"@{chat.username}" if chat.username else ""
        photo = self._kind_photo(chat.kind_icon)
        tags = ("unread",) if chat.unread_count else ()
        self.chat_tree.insert(
            "",
            "end",
            iid=str(chat.id),
            text="" if photo else chat.kind_icon[0].upper(),
            image=photo or "",
            values=(chat.name, uname, str(chat.unread_count) if chat.unread_count else ""),
            tags=tags,
        )

    def _render_chat_rows(self) -> int:
        query = self.chat_search_var.get().strip().lower()
        src = getattr(self, "_all_chats", self.chats)
        selected = self._selected_chat_id
        self._chat_by_id = {c.id: c for c in src}
        children = self.chat_tree.get_children()
        if children:
            self.chat_tree.delete(*children)
        shown = 0
        for c in src:
            if query and query not in c.name.lower() and query not in c.username.lower():
                continue
            self._insert_chat_row(c)
            shown += 1
        if selected is not None and self.chat_tree.exists(str(selected)):
            self._select_chat(selected)
        return shown

    def _populate_chat_tree(self) -> None:
        self._render_chat_rows()
        total = sum(c.unread_count for c in self.chats)
        self.status_label.configure(text=_("app.status_chats", count=len(self.chats), unread=total))
        self.footer_label.configure(text=_("app.loaded"))

    def _on_chat_tree_select(self, event=None) -> None:
        selection = self.chat_tree.selection()
        if selection:
            try:
                self._selected_chat_id = int(selection[0])
            except ValueError:
                self._selected_chat_id = None
        else:
            self._selected_chat_id = None

    def _on_chat_tree_double_click(self, event=None) -> None:
        if event is None:
            return
        item = self.chat_tree.identify_row(event.y)
        if item:
            self._select_chat(int(item))
            self.translate_selected()

    # ── Translate tab (bubble layout) ────────────────────────────────

    def _build_translate_tab(self) -> None:
        self.tab_translate.grid_columnconfigure(0, weight=1)
        self.tab_translate.grid_rowconfigure(2, weight=1)

        # Header
        self.translate_header = ctk.CTkLabel(
            self.tab_translate,
            text=_("translate.placeholder"),
            font=("", 14, "bold"),
        )
        self.translate_header.grid(row=0, column=0, sticky="w", pady=(0, 5))

        # Progress bar
        self.progress_bar = ctk.CTkProgressBar(self.tab_translate)
        self.progress_bar.grid(row=1, column=0, sticky="ew", pady=(0, 5))
        self.progress_bar.set(0)

# Two-column scrollable area with PanedWindow
        paned = ctk.CTkFrame(self.tab_translate)
        paned.grid(row=2, column=0, sticky="nsew")
        paned.grid_columnconfigure((0, 1), weight=1)
        paned.grid_rowconfigure(1, weight=1)  # give weight to scrollable rows, not headers

        # Left column: originals
        left_header = ctk.CTkLabel(paned, text=_("translate.header_original"), font=("", 12, "bold"))
        left_header.grid(row=0, column=0, sticky="w", pady=(0, 3))
        self.left_scroll = ctk.CTkScrollableFrame(paned)
        self.left_scroll.grid(row=1, column=0, sticky="nsew", padx=(0, 2))
        self.left_scroll.grid_columnconfigure(0, weight=1)

        # Right column: translations
        right_header = ctk.CTkLabel(paned, text=_("chats.button.translate"), image=get("translate"), font=("", 12, "bold"), compound="left")
        right_header.grid(row=0, column=1, sticky="w", pady=(0, 3))
        self.right_scroll = ctk.CTkScrollableFrame(paned)
        self.right_scroll.grid(row=1, column=1, sticky="nsew", padx=(2, 0))
        self.right_scroll.grid_columnconfigure(0, weight=1)

        # Sync scrolling: when one scrolls, the other follows
        def _sync_both(source, target):
            def _handler(*args):
                frac = source._parent_canvas.yview()
                # Update the other frame
                target._parent_canvas.yview_moveto(frac[0])
                # Also update the source's own scrollbar
                source._scrollbar.set(frac[0], frac[1])
            return _handler

        self.left_scroll._parent_canvas.configure(
            yscrollcommand=_sync_both(self.left_scroll, self.right_scroll))
        self.right_scroll._parent_canvas.configure(
            yscrollcommand=_sync_both(self.right_scroll, self.left_scroll))

        # Footer buttons
        action_frame = ctk.CTkFrame(self.tab_translate, fg_color="transparent")
        action_frame.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        action_frame.grid_columnconfigure((0, 1, 2), weight=1)

        self.mark_read_btn = ctk.CTkButton(
            action_frame, text=_("translate.mark_read"), image=get("read"),
            command=self.mark_current_read, state="disabled")
        self.mark_read_btn.grid(row=0, column=0, padx=5)

        self.copy_btn = ctk.CTkButton(
            action_frame, text=_("translate.copy"), image=get("copy"),
            command=self.copy_translations, state="disabled")
        self.copy_btn.grid(row=0, column=1, padx=5)

        retrans_btn = ctk.CTkButton(
            action_frame, text=_("translate.retranslate"), image=get("refresh"),
            command=self.retranslate, state="disabled"
        )
        retrans_btn.grid(row=0, column=2, padx=5)
        retrans_btn._is_retranslate = True

    # ── Summary tab ──────────────────────────────────────────────────

    def _build_summary_tab(self) -> None:
        """Build the summary tab and its optional Q&A sidebar."""
        self.tab_summary.grid_columnconfigure(0, weight=1)
        self.tab_summary.grid_columnconfigure(1, weight=0)
        self.tab_summary.grid_rowconfigure(2, weight=1)

        self.summary_header = ctk.CTkLabel(
            self.tab_summary,
            text=_("translate.placeholder"),
            font=("", 14, "bold"),
        )
        self.summary_header.grid(row=0, column=0, sticky="w", pady=(0, 5))

        self.summary_progress = ctk.CTkProgressBar(self.tab_summary)
        self.summary_progress.grid(row=1, column=0, sticky="ew", pady=(0, 5))
        self.summary_progress.set(0)

        self.summary_text = ctk.CTkTextbox(
            self.tab_summary, wrap="word", font=("", 16),
        )
        self.summary_text.grid(row=2, column=0, sticky="nsew", padx=0, pady=0)
        self.summary_text.insert("1.0", _("summary.placeholder") + "\n\n" + _("summary.hint") + "\n")
        _add_context_menu(self.summary_text)

        actions = ctk.CTkFrame(self.tab_summary, fg_color="transparent")
        actions.grid(row=3, column=0, sticky="ew", padx=10, pady=(10, 0))
        self.summary_mark_read_btn = ctk.CTkButton(
            actions, text=_("translate.mark_read"), image=get("read"),
            compound="left", state="disabled", command=self.summary_mark_read,
        )
        self.summary_mark_read_btn.pack(side="left")
        self.summary_ask_btn = ctk.CTkButton(
            actions, text=_("summary.ask"), state="disabled",
            command=self._toggle_ask_sidebar,
        )
        self.summary_ask_btn.pack(side="left", padx=(8, 0))

        self._build_ask_sidebar()
        self.tab_summary.bind("<Configure>", self._on_summary_tab_configure, add="+")

    def _build_ask_sidebar(self) -> None:
        """Create the Q&A sidebar; it stays hidden until the user asks."""
        self.ask_sidebar = ctk.CTkFrame(
            self.tab_summary, width=0, corner_radius=10,
            fg_color=_theme_colors()["bubble_bg"],
        )
        self.ask_sidebar.grid(row=0, column=1, rowspan=4, sticky="nsew", padx=(8, 0))
        self.ask_sidebar.grid_columnconfigure(0, weight=1)
        self.ask_sidebar.grid_rowconfigure(1, weight=1)
        self.ask_sidebar.grid_propagate(False)
        self.ask_sidebar.grid_remove()
        self._ask_sidebar_width = 0
        self._ask_sidebar_open = False
        self._ask_animating = False

        header = ctk.CTkFrame(self.ask_sidebar, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 4))
        header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            header, text=_("summary.ask_title"), font=("", 14, "bold"),
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            header, text="✕", width=28, height=28,
            command=self._close_ask_sidebar,
        ).grid(row=0, column=1, sticky="e")

        self.ask_chat_scroll = ctk.CTkScrollableFrame(
            self.ask_sidebar, fg_color="transparent",
        )
        self.ask_chat_scroll.grid(row=1, column=0, sticky="nsew", padx=4, pady=(2, 2))
        self._ask_placeholder = None
        self.ask_thinking_label = None
        self._ask_thinking_after = None
        self._ask_clear_conversation()

        input_frame = ctk.CTkFrame(self.ask_sidebar, fg_color="transparent")
        input_frame.grid(row=2, column=0, sticky="ew", padx=8, pady=(4, 10))
        input_frame.grid_columnconfigure(0, weight=1)
        self.ask_input = ctk.CTkTextbox(
            input_frame, height=68, wrap="word", font=("", 13),
        )
        self.ask_input.grid(row=0, column=0, sticky="ew")
        self.ask_input.bind("<Return>", self._on_ask_input_return)
        self.ask_send_btn = ctk.CTkButton(
            input_frame, text=_("summary.ask_send"), width=80,
            command=self._on_ask_button,
        )
        self.ask_send_btn.grid(row=0, column=1, padx=(6, 0), sticky="s")

    def _summary_sidebar_target(self) -> int:
        width = self.winfo_width()
        if width <= 1:
            width = self.tab_summary.winfo_width()
        if width <= 1:
            width = 1200
        return max(280, int(width * 0.33))

    def _toggle_ask_sidebar(self) -> None:
        if not self._ask_context_ready:
            return
        if self._ask_sidebar_open:
            self._animate_ask_sidebar(False)
        else:
            self._ask_animating = True
            self.ask_sidebar.grid()
            self.tab_summary.grid_columnconfigure(1, minsize=0)
            self._ask_sidebar_width = 0
            self.ask_sidebar.configure(width=0)
            self._ask_sidebar_open = True
            self._animate_ask_sidebar(True)

    def _close_ask_sidebar(self) -> None:
        self._animate_ask_sidebar(False)

    def _animate_ask_sidebar(self, opening: bool) -> None:
        """Slide the sidebar open/closed without blocking Tk."""
        if self._ask_anim_after is not None:
            try:
                self.after_cancel(self._ask_anim_after)
            except Exception:
                pass
            self._ask_anim_after = None
        target = self._summary_sidebar_target() if opening else 0
        current = self._ask_sidebar_width
        step = max(24, abs(target - current) // 8)
        self._ask_animating = True

        def tick():
            nonlocal current
            if current < target:
                current = min(current + step, target)
            else:
                current = max(current - step, target)
            self._ask_sidebar_width = current
            self.tab_summary.grid_columnconfigure(1, minsize=current)
            if current != target:
                self._ask_anim_after = self.after(15, tick)
            else:
                self._ask_anim_after = None
                self._ask_animating = False
                if target == 0:
                    self._ask_sidebar_open = False
                    self.ask_sidebar.grid_remove()
                    self.tab_summary.grid_columnconfigure(1, minsize=0)

        tick()

    def _on_summary_tab_configure(self, event=None) -> None:
        if (not self._ask_sidebar_open or self._ask_animating
                or self._ask_anim_after is not None):
            return
        target = self._summary_sidebar_target()
        if abs(target - self._ask_sidebar_width) > 2:
            self._ask_sidebar_width = target
            self.tab_summary.grid_columnconfigure(1, minsize=target)

    def _ask_clear_conversation(self) -> None:
        if not hasattr(self, "ask_chat_scroll"):
            return
        self._hide_ask_thinking()
        for child in self.ask_chat_scroll.winfo_children():
            child.destroy()
        self.ask_thinking_label = None
        self._ask_placeholder = ctk.CTkLabel(
            self.ask_chat_scroll,
            text=_("summary.ask_empty"),
            font=("", 12, "italic"),
            text_color=_theme_colors()["muted_fg"],
            wraplength=self._ask_bubble_wrap(),
            justify="left",
        )
        self._ask_placeholder.pack(anchor="w", padx=10, pady=10)

    def _ask_bubble_wrap(self) -> int:
        width = 0
        if hasattr(self, "ask_sidebar"):
            width = self.ask_sidebar.winfo_width()
        if width <= 1:
            width = self._summary_sidebar_target()
        return max(160, width - 70)

    def _ask_scroll_bottom(self) -> None:
        try:
            self.ask_chat_scroll._parent_canvas.yview_moveto(1.0)
        except Exception:
            pass

    def _ask_append(self, role: str, text: str) -> None:
        if not hasattr(self, "ask_chat_scroll"):
            return
        if self._ask_placeholder is not None:
            try:
                self._ask_placeholder.destroy()
            except Exception:
                pass
            self._ask_placeholder = None

        colors = _theme_colors()
        if role == "system":
            ctk.CTkLabel(
                self.ask_chat_scroll,
                text=text,
                font=("", 11, "italic"),
                text_color=colors["muted_fg"],
                wraplength=self._ask_bubble_wrap(),
                justify="left",
            ).pack(anchor="w", padx=12, pady=3)
        else:
            is_user = role == "user"
            row = ctk.CTkFrame(self.ask_chat_scroll, fg_color="transparent")
            row.pack(fill="x", padx=4, pady=3)
            bubble = ctk.CTkFrame(
                row,
                fg_color=(
                    colors["highlight_bg"] if is_user
                    else colors["agent_bubble_bg"]
                ),
                corner_radius=12,
            )
            bubble.pack(
                side="right" if is_user else "left",
                padx=(32, 0) if is_user else (0, 32),
            )
            if not is_user:
                ctk.CTkLabel(
                    bubble, text=_("summary.ask_agent"),
                    font=("", 10, "bold"), text_color=colors["muted_fg"],
                ).pack(anchor="w", padx=10, pady=(6, 0))
            ctk.CTkLabel(
                bubble,
                text=text,
                font=("", 12),
                text_color="white",
                wraplength=self._ask_bubble_wrap(),
                justify="left",
                anchor="w",
            ).pack(anchor="w", padx=10, pady=(2 if not is_user else 6, 6))
        self.after(10, self._ask_scroll_bottom)

    def _show_ask_thinking(self) -> None:
        self._hide_ask_thinking()
        if not hasattr(self, "ask_chat_scroll"):
            return
        self._ask_thinking_dots = 0
        if (self.ask_thinking_label is None
                or not self.ask_thinking_label.winfo_exists()):
            self.ask_thinking_label = ctk.CTkLabel(
                self.ask_chat_scroll,
                text=_("summary.ask_thinking") + ".",
                font=("", 11, "italic"),
                text_color=_theme_colors()["muted_fg"],
                anchor="w",
            )
        self.ask_thinking_label.pack(anchor="w", padx=14, pady=(4, 8))
        self._animate_ask_thinking()
        self.after(10, self._ask_scroll_bottom)

    def _animate_ask_thinking(self) -> None:
        if not self._ask_busy or self.ask_thinking_label is None:
            return
        dots = "." * (1 + (getattr(self, "_ask_thinking_dots", 0) % 3))
        try:
            self.ask_thinking_label.configure(text=_("summary.ask_thinking") + dots)
        except Exception:
            return
        self._ask_thinking_dots = getattr(self, "_ask_thinking_dots", 0) + 1
        self._ask_thinking_after = self.after(350, self._animate_ask_thinking)
        self._ask_scroll_bottom()

    def _hide_ask_thinking(self) -> None:
        if getattr(self, "_ask_thinking_after", None) is not None:
            try:
                self.after_cancel(self._ask_thinking_after)
            except Exception:
                pass
            self._ask_thinking_after = None
        if getattr(self, "ask_thinking_label", None) is not None:
            try:
                self.ask_thinking_label.pack_forget()
            except Exception:
                pass

    def _on_ask_input_return(self, event=None):
        if event is not None and (event.state & 0x0001):
            self.ask_input.insert("insert", "\n")
            return "break"
        self._send_ask_question()
        return "break"

    def _on_ask_button(self) -> None:
        if self._ask_busy:
            self._stop_ask()
        else:
            self._send_ask_question()

    def _reset_ask_state(self, clear_context: bool = False) -> None:
        self._ask_generation = getattr(self, "_ask_generation", 0) + 1
        self._ask_history = []
        self._ask_context_ready = False
        self._ask_busy = False
        self._ask_animating = False
        self._hide_ask_thinking()
        if hasattr(self, "summary_ask_btn"):
            self.summary_ask_btn.configure(state="disabled")
        if hasattr(self, "ask_chat_scroll"):
            self._ask_clear_conversation()
        if hasattr(self, "ask_input"):
            self.ask_input.delete("1.0", "end")
            self.ask_input.configure(state="normal")
        if hasattr(self, "ask_send_btn"):
            self.ask_send_btn.configure(state="normal", text=_("summary.ask_send"))
        if getattr(self, "_ask_sidebar_open", False):
            self._animate_ask_sidebar(False)
        if clear_context:
            clear_summary_context()

    def _restore_ask_inputs(self) -> None:
        self._ask_busy = False
        if hasattr(self, "ask_input"):
            self.ask_input.configure(state="normal")
        if hasattr(self, "ask_send_btn"):
            self.ask_send_btn.configure(state="normal", text=_("summary.ask_send"))

    def _stop_ask(self) -> None:
        if not self._ask_busy:
            return
        self._ask_generation += 1
        self._ask_busy = False
        self._hide_ask_thinking()
        if self._ask_history and self._ask_history[-1].get("role") == "user":
            self._ask_history.pop()
        self._ask_append("system", _("summary.ask_stopped"))
        self._restore_ask_inputs()
        if hasattr(self, "ask_input"):
            self.ask_input.focus_set()

    def _send_ask_question(self) -> None:
        if self._ask_busy or not self._ask_context_ready:
            return
        question = self.ask_input.get("1.0", "end-1c").strip()
        if not question:
            return
        provider, api_key, model = get_llm_config()
        if not api_key:
            self._ask_append("system", _(
                "error.api_key_not_found", env=provider.api_key_env,
                provider=provider.name,
            ))
            return
        context_text = load_summary_context()
        if not context_text:
            self._ask_append("system", _("summary.ask_context_empty"))
            self._ask_context_ready = False
            self.summary_ask_btn.configure(state="disabled")
            return

        self.ask_input.delete("1.0", "end")
        self._ask_append("user", question)
        self._ask_history.append({"role": "user", "content": question})
        history = list(self._ask_history[:-1])
        self._ask_busy = True
        self.ask_send_btn.configure(state="normal", text=_("summary.ask_stop"))
        self._show_ask_thinking()
        generation = self._ask_generation

        def _work():
            try:
                answer = ask_summary_agent(
                    context_text, history, question, api_key, model,
                    base_url=provider.base_url, headers=provider.headers,
                )
            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._on_ask_error(err, generation))
            else:
                self.after(0, lambda: self._on_ask_answer(answer, generation))

        threading.Thread(target=_work, daemon=True).start()

    def _on_ask_answer(self, answer: str, generation: int) -> None:
        if generation != self._ask_generation:
            return
        self._hide_ask_thinking()
        self._ask_history.append({"role": "assistant", "content": answer})
        self._ask_append("assistant", answer)
        self._restore_ask_inputs()
        if hasattr(self, "ask_input"):
            self.ask_input.focus_set()

    def _on_ask_error(self, error: str, generation: int) -> None:
        if generation != self._ask_generation:
            return
        self._hide_ask_thinking()
        if self._ask_history and self._ask_history[-1].get("role") == "user":
            self._ask_history.pop()
        self._ask_append("system", _("summary.ask_error", error=error))
        self._restore_ask_inputs()

    # ── Message bubbles (two-column) ─────────────────────────────────

    def _ask_yes_no(self, title, message, parent=None):
        res = None
        dlg = ctk.CTkToplevel(parent) if parent else ctk.CTkToplevel()
        dlg.title(title)
        dlg.geometry("400x150")
        dlg.resizable(False, False)
        if parent:
            x = parent.winfo_rootx() + parent.winfo_width() // 2 - 200
            y = parent.winfo_rooty() + parent.winfo_height() // 2 - 75
            dlg.geometry(f"+{x}+{y}")
        dlg.transient(parent)
        dlg.update_idletasks()
        dlg.grab_set()
        ctk.CTkLabel(dlg, text=message, wraplength=360, font=("", 12)).pack(pady=25)
        bf = ctk.CTkFrame(dlg, fg_color="transparent")
        bf.pack(pady=10)
        def _yes():
            nonlocal res
            res = True
            dlg.destroy()
        def _no():
            nonlocal res
            res = False
            dlg.destroy()
        def _cancel():
            nonlocal res
            res = None
            dlg.destroy()
        ctk.CTkButton(bf, text=_("dialog.yes"), width=70, command=_yes).pack(side="left", padx=8)
        ctk.CTkButton(bf, text=_("dialog.no"), width=70, command=_no).pack(side="left", padx=8)
        dlg.protocol("WM_DELETE_WINDOW", _cancel)
        if parent:
            parent.wait_window(dlg)
        return res

    def _ask_integer(self, title, prompt, minv=1, maxv=500, default=5):
        from tkinter import StringVar
        res = None
        dlg = ctk.CTkToplevel(self)
        dlg.title(title)
        dlg.geometry("400x180")
        dlg.resizable(False, False)
        dlg.transient(self)
        x = self.winfo_rootx() + self.winfo_width() // 2 - 200
        y = self.winfo_rooty() + self.winfo_height() // 2 - 90
        dlg.geometry(f"+{x}+{y}")
        dlg.update_idletasks()
        dlg.grab_set()
        ctk.CTkLabel(dlg, text=prompt, wraplength=360, font=("", 12)).pack(pady=20)
        var = StringVar(value="")
        entry = ctk.CTkEntry(dlg, textvariable=var, width=100, justify="center", font=("", 14))
        entry.pack(pady=10)
        entry.focus_set()
        entry.configure(state="normal")
        bf = ctk.CTkFrame(dlg, fg_color="transparent")
        bf.pack(pady=10)
        def _ok():
            nonlocal res
            try:
                v = int(var.get())
                if minv <= v <= maxv:
                    res = v
                dlg.destroy()
            except ValueError:
                pass
        def _cancel():
            dlg.destroy()
        ctk.CTkButton(bf, text=_("dialog.ok"), width=70, command=_ok).pack(side="left", padx=8)
        ctk.CTkButton(bf, text=_("dialog.cancel"), width=70, command=_cancel).pack(side="left", padx=8)
        entry.bind("<Return>", lambda e: _ok())
        entry.bind("<KP_Enter>", lambda e: _ok())
        dlg.protocol("WM_DELETE_WINDOW", _cancel)
        self.wait_window(dlg)
        return res

    def _show_translate_dialog(self, chat) -> None:
        """Show translate filter dialog using built-in dialogs."""
        self.after(100, lambda: _bind_arrows(self))
        choice = self._ask_yes_no(_("translate.dialog_title"), _("translate.dialog_unread_only"), parent=self)
        if choice is None:
            return
        if choice:
            self._do_translate(chat, True, 0)
        else:
            count = self._ask_integer(_("translate.dialog_count_title"), _("translate.dialog_count_prompt"), 1, 500, 50)
            if count:
                self._do_translate(chat, False, count)

    def _show_summary_dialog(self, chat) -> None:
        """Show summary filter dialog using built-in dialogs."""
        self.after(100, lambda: _bind_arrows(self))
        choice = self._ask_yes_no(_("summary.dialog_title"), _("summary.dialog_unread_only"), parent=self)
        if choice is None:
            return
        if choice:
            self._do_summary(chat, 50, True)
        else:
            count = self._ask_integer(_("summary.dialog_count_title"), _("summary.dialog_count_prompt"), 1, 500, 50)
            if count:
                self._do_summary(chat, count, False)

    def _do_translate(self, chat, only_unread, msg_count) -> None:
        self._translate_pending_filter = {"only_unread": only_unread, "msg_count": msg_count}
        provider, api_key, model = get_llm_config()
        if not api_key:
            _ctk_dialog(
                _("error.dialog_title"),
                _("error.api_key_not_found", env=provider.api_key_env, provider=provider.name),
                parent=self,
            )
            return
        self._current_chat = chat
        self._ensure_tab_built(_("tab.translate"))
        self.tab_view.set(_("tab.translate"))
        status = _("translate.status_unread", count=chat.unread_count) if only_unread else _("translate.status_msgs", count=msg_count)
        self.translate_header.configure(text=_("translate.header_title", chat=chat.name, status=status))
        self._clear_bubbles()
        self.progress_bar.set(0)
        self.footer_label.configure(text=_("translate.fetching", chat=chat.name))
        self.mark_read_btn.configure(state="disabled")
        self.copy_btn.configure(state="disabled")
        self._set_retranslate_state("disabled")

        def _fetch_phase():
            max_limit = msg_count if msg_count else 1000
            try:
                raw_msgs, photo_map = fetch_messages_with_photos_sync(
                    chat, max_limit, only_unread=only_unread
                )
            except Exception as err:
                self.after(0, lambda err=err: self._on_translate_error(err))
                return
            if not raw_msgs:
                self.after(0, lambda: self.footer_label.configure(text=_("translate.no_new")))
                self.after(0, lambda: self.progress_bar.set(1))
                return
            total = len(raw_msgs)


            # Group consecutive photo-only messages into single message
            grouped_msgs = []
            i = 0
            while i < len(raw_msgs):
                if raw_msgs[i].photo and not raw_msgs[i].text:
                    photos = [raw_msgs[i]]
                    j = i + 1
                    while j < len(raw_msgs) and raw_msgs[j].photo and not raw_msgs[j].text:
                        photos.append(raw_msgs[j])
                        j += 1
                    # Merge into one message with multiple photos
                    if len(photos) > 1:
                        merged = photos[0]
                        merged._extra_photos = photos[1:]
                        grouped_msgs.append(merged)
                        i = j
                        continue
                grouped_msgs.append(raw_msgs[i])
                i += 1
            raw_msgs = grouped_msgs
            total = len(raw_msgs)

            for i, msg in enumerate(raw_msgs):
                minfo = MessageInfo(msg, "")
                self._raw_msg_map[msg.id] = msg
                minfo.text = msg.text or ""
                extra = getattr(msg, "_extra_photos", None)
                if extra:
                    minfo.media_type = "Photo"
                elif msg.video:
                    dur = msg.video.duration if hasattr(msg.video, "duration") and msg.video.duration else ""
                    minfo.media_type = f"Video ({dur}s)" if dur else "Video"
                elif msg.photo:
                    minfo.media_type = "Photo"
                elif msg.voice:
                    dur = msg.voice.duration if hasattr(msg.voice, "duration") and msg.voice.duration else ""
                    minfo.media_type = f"Voice ({dur}s)" if dur else "Voice"
                elif msg.document:
                    minfo.media_type = "Document"
                elif msg.sticker:
                    minfo.media_type = "Sticker"
                else:
                    minfo.media_type = "Media"
                if extra:
                    photos = [photo_map.get(msg.id)] + [photo_map.get(m.id) for m in extra if m.photo]
                    photos = [p for p in photos if p]
                    self.after(0, lambda m=minfo, pbs=photos: self._add_bubble(m, pbs))
                elif msg.photo:
                    pb = photo_map.get(msg.id)
                    self.after(0, lambda m=minfo, pb=pb: self._add_bubble(m, pb))
                else:
                    self.after(0, lambda m=minfo: self._add_bubble(m))
                if i % 3 == 0:
                    self.after(0, lambda p=(i + 1) / total: self.progress_bar.set(p))

            self.after(0, lambda: self.footer_label.configure(text=_("translate.translating", count=total, model=model)))
            from .backend import translate_messages
            try:
                translations = translate_messages(
                    raw_msgs,
                    api_key,
                    model,
                    progress_callback=lambda n, t: self.after(0, lambda: self.progress_bar.set(n / t)),
                    base_url=provider.base_url,
                    headers=provider.headers,
                )
            except Exception as err:
                self.after(0, lambda err=err: self._show_translate_error(err, model))
                return
            self._translated_msgs = translations
            for i, minfo in enumerate(translations):
                t = minfo.translation
                self.after(0, lambda idx=i, t=t: self._update_bubble_translation(idx, t))
            total_chars = sum(len(m.text or "") for m in raw_msgs)
            est_cost = (total_chars / 4 / 1000) * 0.00015
            self.after(0, lambda: self.footer_label.configure(text=_("translate.done", count=total, cost=est_cost, model=model)))
            self.after(0, lambda: self.progress_bar.set(1))
            self.after(0, lambda: self.mark_read_btn.configure(state="normal"))
            self.after(0, lambda: self.copy_btn.configure(state="normal"))
            self.after(0, lambda: self._set_retranslate_state("normal"))

        threading.Thread(target=_fetch_phase, daemon=True).start()

    def _do_summary(self, chat, msg_count, only_unread=True) -> None:
        self._current_chat = chat
        self._ensure_tab_built(_("tab.summary"))
        self.tab_view.set(_("tab.summary"))
        self._reset_ask_state(clear_context=True)
        self.summary_text.configure(state="normal")
        self.summary_text.delete("1.0", "end")
        self.summary_text.insert("1.0", _("summary.running", chat=chat.name) + "\n")
        self.footer_label.configure(text=_("summary.running", chat=chat.name))
        status = _("translate.status_unread", count=chat.unread_count) if only_unread else _("translate.status_msgs", count=msg_count)
        self.summary_header.configure(text=_("translate.header_title", chat=chat.name, status=status))

        def _run():
            try:
                provider, api_key, model = get_llm_config()
                if not api_key:
                    missing = _(
                        "error.api_key_not_found",
                        env=provider.api_key_env,
                        provider=provider.name,
                    )
                    self.after(0, lambda: (self.summary_progress.stop(), self.summary_progress.set(0), self.summary_progress.configure(mode="determinate"), self.summary_text.configure(state="normal"), self.summary_text.delete("1.0", "end"), _insert_with_links(self.summary_text, missing), self.summary_text.configure(state="disabled"), self.footer_label.configure(text=_("summary.failed")), self._reset_ask_state(clear_context=True)))
                    return
                digest, count = summarize_chat_sync(
                    chat,
                    api_key,
                    model=model,
                    max_msgs=msg_count or MAX_PER_CHAT,
                    only_unread=only_unread,
                    progress_callback=lambda done, total: self.after(
                        0, lambda: (self.summary_progress.configure(mode="determinate"), self.summary_progress.set(done / total if total else 1), self.summary_progress.configure(maximum=1))
                    ),
                    base_url=provider.base_url,
                    headers=provider.headers,
                )
                display = digest if digest else _("summary.empty")
                self.after(0, lambda: (self.summary_progress.stop(), self.summary_progress.set(1), self.summary_progress.configure(mode="determinate"), self.summary_text.configure(state="normal"), self.summary_text.delete("1.0", "end"), _insert_with_links(self.summary_text, display), self.summary_text.configure(state="disabled"), self.footer_label.configure(text=_("summary.done")), self.summary_mark_read_btn.configure(state="normal"), self.summary_ask_btn.configure(state="normal" if count else "disabled"), setattr(self, "_ask_context_ready", bool(count))))
            except Exception as e:
                self.after(0, lambda err=str(e): (self.summary_progress.stop(), self.summary_progress.set(0), self.summary_progress.configure(mode="determinate"), self.summary_text.configure(state="normal"), self.summary_text.delete("1.0", "end"), _insert_with_links(self.summary_text, f"Error:\n{err}\n"), self.summary_text.configure(state="disabled"), self.footer_label.configure(text=_("summary.failed")), self._reset_ask_state(clear_context=True)))

        self.summary_progress.configure(mode="indeterminate")
        self.summary_progress.start()
        threading.Thread(target=_run, daemon=True).start()

    def _select_chat(self, chat_id: int) -> None:
        """Select a chat in the tree and keep it scrolled into view."""
        iid = str(chat_id)
        if self.chat_tree.exists(iid):
            self.chat_tree.selection_set(iid)
            self.chat_tree.focus(iid)
            self.chat_tree.see(iid)
        self._selected_chat_id = chat_id

    def _filter_chats(self, event=None) -> None:
        """Filter the chat list by search text."""
        self._render_chat_rows()

    def _clear_bubbles(self) -> None:
        """Destroy all bubbles in both columns."""
        for left, right, _, _ in self._msg_frames:
            left.destroy()
            right.destroy()
        self._msg_frames.clear()
        self._photo_refs.clear()

    def _make_bubble(self, parent, row):
        """Create an empty bubble frame in the given scrollable frame at row."""
        c = _theme_colors()
        bg = c["bubble_bg"]
        bubble = ctk.CTkFrame(parent, fg_color=bg, corner_radius=BUBBLE_RADIUS,
                              border_width=1, border_color=c["bubble_border"])
        bubble.grid(row=row, column=0, sticky="ew", padx=BUBBLE_PAD, pady=(0, BUBBLE_PAD))
        bubble.grid_columnconfigure(0, weight=1)
        return bubble, bg

    def _fill_left_bubble(self, bubble, bg, minfo: MessageInfo, photos=None):
        """Fill a left-column bubble with header, photo, and original text."""
        row_idx = 0
        c = _theme_colors()
        hdr_fg = c["header_fg"]
        ctk.CTkLabel(
            bubble, text=f"{minfo.sender} · {minfo.date}",
            font=("", 10), text_color=hdr_fg,
        ).grid(row=row_idx, column=0, sticky="w", padx=10, pady=(6, 0))
        row_idx += 1

        # Photos (single or list)
        if isinstance(photos, list):
            for pb in photos:
                if pb:
                    photo = _photo_from_bytes(pb)
                    if photo:
                        self._photo_refs.append(photo)
                        img_label = ctk.CTkLabel(bubble, image=photo, text="", cursor="hand2")
                        img_label.grid(row=row_idx, column=0, sticky="w", padx=10, pady=(2, 2))
                        img_label.bind("<Button-1>", lambda e, pb=pb: self._show_image_viewer(pb))
                        row_idx += 1
        elif photos:
            photo = _photo_from_bytes(photos)
            if photo:
                self._photo_refs.append(photo)
                img_label = ctk.CTkLabel(bubble, image=photo, text="", cursor="hand2")
                img_label.grid(row=row_idx, column=0, sticky="w", padx=10, pady=(4, 0))
                img_label.bind("<Button-1>", lambda e, pb=photos: self._show_image_viewer(pb))
                row_idx += 1
        elif minfo.media_type:
            ctk.CTkLabel(
                bubble, text=f"[{minfo.media_type}]",
                font=("", 11), text_color=c["muted_fg"],
            ).grid(row=row_idx, column=0, sticky="w", padx=10, pady=(4, 0))
            row_idx += 1
            # Video play button
            if "Video" in minfo.media_type:
                play_btn = ctk.CTkButton(
                    bubble, text="▶️ " + _("video.play"),
                    font=("", 11), width=100, height=28,
                    command=lambda mid=minfo.id: self._play_video_file(mid),
                )
                play_btn.grid(row=row_idx, column=0, sticky="w", padx=10, pady=(2, 0))
                row_idx += 1

        # Original text
        text_to_show = minfo.text or getattr(minfo, '_caption', '')
        if text_to_show:
            txt = Text(bubble, wrap="word", font=("TkDefaultFont", 12), fg=c["bubble_text"],
                       relief="flat", borderwidth=0, highlightthickness=0, takefocus=0, width=1, height=1, bg=bg, padx=5, pady=2)
            txt.grid(row=row_idx, column=0, sticky="ew", padx=10, pady=(2, 2))
            _apply_formatting(txt, text_to_show)
            _add_context_menu(txt)
            txt.update_idletasks()
            lines = txt.count("1.0", "end", "displaylines")[0] or 1
            txt.configure(height=int(lines) + 1, state="disabled")

        # ── Reaction bar (left bubble) ──
        self._add_reaction_bar(bubble, row_idx + 1, minfo.id)

    _REACTIONS = ["👍", "❤️", "😂", "😮", "😢", "😡", "🎉"]
    _ALL_REACTIONS = [
        "👍", "❤️", "😂", "😮", "😢", "😡", "🎉",
        "👎", "🔥", "💯", "🙏", "🥰", "🤣", "💔", "🕊️", "⚡",
    ]

    def _add_reaction_bar(self, parent, row, msg_id: int) -> None:
        """Add a row of reaction emoji buttons + ⋯ for more."""
        chat_id = self._current_chat.id if self._current_chat else 0
        bar = ctk.CTkFrame(parent, fg_color="transparent")
        bar.grid(row=row, column=0, sticky="w", padx=10, pady=(4, 6))
        for emoji in self._REACTIONS:
            btn = ctk.CTkButton(
                bar, text=emoji, width=32, height=28, font=("", 12),
                command=lambda c=chat_id, m=msg_id, r=emoji: self._on_reaction(c, m, r),
            )
            btn.pack(side="left", padx=1)
        # "More" button
        ctk.CTkButton(
            bar, text="⋯", width=28, height=28, font=("", 14),
            command=lambda c=chat_id, m=msg_id: self._show_more_reactions(c, m),
        ).pack(side="left", padx=2)

    def _on_reaction(self, chat_id: int, msg_id: int, reaction: str) -> None:
        """Send a reaction to Telegram in a background thread."""
        def _work():
            try:
                send_reaction_sync(chat_id, msg_id, reaction)
            except Exception as e:
                err = str(e)
                self.after(0, lambda err=err: _ctk_dialog(_("error.dialog_title"), err, parent=self))
        threading.Thread(target=_work, daemon=True).start()

    def _show_more_reactions(self, chat_id: int, msg_id: int) -> None:
        """Open a popup with all available reaction emoji."""
        top = ctk.CTkToplevel(self)
        top.title("")
        top.geometry("420x100")
        top.resizable(False, False)
        top.attributes("-topmost", True)
        # Position near cursor
        try:
            x = self.winfo_pointerx() - 200
            y = self.winfo_pointery() - 50
            top.geometry(f"+{x}+{y}")
        except Exception:
            pass
        frame = ctk.CTkFrame(top, fg_color="transparent")
        frame.pack(padx=10, pady=10)
        for i, emoji in enumerate(self._ALL_REACTIONS):
            btn = ctk.CTkButton(
                frame, text=emoji, width=36, height=32, font=("", 14),
                command=lambda r=emoji: (self._on_reaction(chat_id, msg_id, r), top.destroy()),
            )
            btn.grid(row=i // 6, column=i % 6, padx=2, pady=2)

    def _fill_right_bubble(self, bubble, bg, translation: str, photo_bytes=None, msg_id=0):
        """Fill a right-column bubble with translation text (or placeholder) + photo."""
        row_idx = 0
        c = _theme_colors()

        # Photo (same as left if present)
        if photo_bytes:
            photo = _photo_from_bytes(photo_bytes)
            if photo:
                self._photo_refs.append(photo)
                img_label = ctk.CTkLabel(bubble, image=photo, text="", cursor="hand2")
                img_label.grid(row=row_idx, column=0, sticky="w", padx=10, pady=(4, 0))
                img_label.bind("<Button-1>", lambda e, pb=photo_bytes: self._show_image_viewer(pb))
                row_idx += 1

        if translation and translation.strip() not in ("ήδη Ελληνικά", ""):
            txt = Text(bubble, wrap="word", font=("TkDefaultFont", 12), fg=c["bubble_text"],
                       relief="flat", borderwidth=0, highlightthickness=0, takefocus=0, width=1, height=1, bg=bg, padx=5, pady=2)
            txt.grid(row=row_idx, column=0, sticky="ew", padx=10, pady=(6, 6))
            _apply_formatting(txt, translation)
            _add_context_menu(txt)
            txt.update_idletasks()
            lines = txt.count("1.0", "end", "displaylines")[0] or 1
            txt.configure(height=int(lines) + 1, state="disabled")
        elif not photo_bytes:
            # Only show placeholder if it's truly pending (no photo, no translation)
            ctk.CTkLabel(
                bubble, text=_("translate.pending"),
                font=("", 12, "italic"), text_color=c["muted_fg"],
            ).grid(row=0, column=0, sticky="w", padx=10, pady=(10, 10))
        # ── Reaction bar (right bubble) ──
        self._add_reaction_bar(bubble, row_idx + 1, msg_id)

    def _add_bubble(self, minfo: MessageInfo, photo_bytes: bytes | None = None, pbs: list | None = None) -> None:
        """Create a pair of bubbles: left = original, right = translation (pending)."""
        pb = pbs or photo_bytes
        row = len(self._msg_frames)

        left_bubble, left_bg = self._make_bubble(self.left_scroll, row)
        self._fill_left_bubble(left_bubble, left_bg, minfo, pb)

        right_bubble, right_bg = self._make_bubble(self.right_scroll, row)
        self._fill_right_bubble(right_bubble, right_bg, "", msg_id=minfo.id)

        self._msg_frames.append((left_bubble, right_bubble, minfo, pb))

    def _update_bubble_translation(self, idx: int, translation: str) -> None:
        if idx >= len(self._msg_frames):
            return
        _, right_bubble, minfo, photo_bytes = self._msg_frames[idx]
        for child in right_bubble.winfo_children():
            child.destroy()
        self._fill_right_bubble(right_bubble, _theme_colors()["bubble_bg"], translation, photo_bytes, msg_id=minfo.id)
    def load_chats(self, background: bool = False) -> None:
        if background:
            self.footer_label.configure(text=_("app.refreshing"))
        else:
            self.status_label.configure(text=_("app.loading"))
            self.footer_label.configure(text=_("app.loading"))
        self._background_refresh = background

        def _work():
            try:
                chats = list_chats_sync(only_unread=False)
                save_chats_cache(chats)
                self.after(0, self._on_chats_loaded, chats, None)
            except Exception as e:
                self.after(0, self._on_chats_loaded, None, e)

        threading.Thread(target=_work, daemon=True).start()

    def _on_chats_loaded(self, chats, error):
        background = getattr(self, "_background_refresh", False)
        self._background_refresh = False
        if error:
            if self._handle_startup_error(error):
                return
            if background and self.chats:
                self.footer_label.configure(text=str(error), image=get("error", size=14), compound="left")
                return
            _ctk_dialog(_("error.dialog_title"), str(error), parent=self)
            self.footer_label.configure(text=str(error), image=get("error", size=14), compound="left")
            return
        selected = self._selected_chat_id
        self.chats = chats or []
        self._all_chats = self.chats
        self._selected_chat_id = selected
        self._populate_chat_tree()
        if selected is not None and not self.chat_tree.exists(str(selected)):
            self._selected_chat_id = None

    def _handle_startup_error(self, error) -> bool:
        """Open settings/login when the failure is a setup problem.

        Returns True when a recovery flow was started (it reloads the chats
        itself on success); False when the error should be shown as-is.
        """
        if isinstance(error, NotAuthorizedError):
            self._start_login_flow()
            return True
        ok, _msg = check_env()
        if not ok:
            if not getattr(self, "_recovery_open", False):
                self._prompt_settings_then_reload()
            return True
        return False

    def _start_login_flow(self) -> None:
        """Open the QR/SMS login window; reload chats when login succeeds."""
        from .login_window import run_login_flow

        # Release the session file before the login window opens its own client.
        close_telegram_service()
        self.status_label.configure(text=_("login.title"))
        if run_login_flow(parent=self):
            self.load_chats()
        else:
            self.footer_label.configure(
                text=_("error.not_authorized"), image=get("error", size=14), compound="left")

    def _prompt_settings_then_reload(self) -> None:
        """First-run flow: ask for API keys, then log in, then load chats."""
        if getattr(self, "_recovery_open", False):
            return
        self._recovery_open = True
        try:
            dialog = SettingsDialog(self)
            dialog.grab_set()
            self.wait_window(dialog)
            # API credentials may have changed; reconnect with the new ones.
            close_telegram_service()
            ok, _msg = check_env()
            if not ok:
                _ctk_dialog(_("error.dialog_title"), _("error.env_missing"), parent=self)
                self.footer_label.configure(
                    text=_("error.env_missing"), image=get("error", size=14), compound="left")
                return
            if not is_authorized_sync():
                self._start_login_flow()
                return
            self.load_chats()
        finally:
            self._recovery_open = False

    def _get_selected_chat(self) -> ChatInfo | None:
        if self._selected_chat_id is None:
            _ctk_dialog(_("chats.select_title"), _("chats.select_hint"), parent=self)
            return None
        src = getattr(self, "_all_chats", self.chats)
        for c in src:
            if c.id == self._selected_chat_id:
                return c
        return None

    def translate_selected(self) -> None:
        """Show translate filter dialog, then translate."""
        chat = self._get_selected_chat()
        if not chat:
            return
        self._show_translate_dialog(chat)

    def _on_translate_error(self, error) -> None:
        if isinstance(error, NotAuthorizedError):
            self._start_login_flow()
            return
        self.footer_label.configure(text=str(error), image=get("error", size=14), compound="left")

    def _show_translate_error(self, error, model: str = "") -> None:
        """Show the API error in the footer and re-enable retranslation."""
        detail = str(error).strip() or error.__class__.__name__
        self.footer_label.configure(
            text=_("translate.failed", model=model or MODEL, error=detail),
            image=get("error", size=14),
            compound="left",
        )
        self._set_retranslate_state("normal")

    def _set_retranslate_state(self, state: str) -> None:
        for child in self.tab_translate.winfo_children():
            if isinstance(child, ctk.CTkFrame):
                for btn in child.winfo_children():
                    if isinstance(btn, ctk.CTkButton) and getattr(btn, '_is_retranslate', False):
                        btn.configure(state=state)

    def _update_all_bubbles(self, new_msgs: list) -> None:
        """Update right bubbles with new translations after retranslate."""
        for i, (left_bubble, right_bubble, old_minfo, pb) in enumerate(self._msg_frames):
            if i < len(new_msgs):
                new_minfo = new_msgs[i]
                for child in right_bubble.winfo_children():
                    child.destroy()
                bg = _theme_colors()["bubble_bg"]
                self._fill_right_bubble(right_bubble, bg, new_minfo.translation, pb, msg_id=new_minfo.id)
                self._msg_frames[i] = (left_bubble, right_bubble, new_minfo, pb)

    def retranslate(self) -> None:
        """Re-translate already-loaded messages without fetching new ones."""
        if not self._msg_frames or not self._current_chat:
            return
        raw_msgs = []
        for _, _, minfo, _ in self._msg_frames:
            raw = self._raw_msg_map.get(minfo.id)
            if raw:
                raw_msgs.append(raw)
        if not raw_msgs:
            return
        provider, api_key, model = get_llm_config()
        if not api_key:
            _ctk_dialog(
                _("error.dialog_title"),
                _("error.api_key_not_found", env=provider.api_key_env, provider=provider.name),
                parent=self,
            )
            return
        self.mark_read_btn.configure(state="disabled")
        self.copy_btn.configure(state="disabled")
        self._set_retranslate_state("disabled")
        self.progress_bar.set(0)
        self.footer_label.configure(text=_("translate.translating", count=len(raw_msgs), model=model))

        def _work():
            try:
                from .backend import translate_messages
                new_msgs = translate_messages(
                    raw_msgs,
                    api_key,
                    model,
                    base_url=provider.base_url,
                    headers=provider.headers,
                )
                self.after(0, lambda: self._update_all_bubbles(new_msgs))
                self.after(0, lambda: self.progress_bar.set(1))
                self.after(0, lambda: self.footer_label.configure(text=_("translate.done", count=len(new_msgs), cost=0, model=model)))
                self.after(0, lambda: self._set_retranslate_state("normal"))
            except Exception as e:
                self.after(0, lambda e=e: self._show_translate_error(e, model))
        threading.Thread(target=_work, daemon=True).start()

    def summary_selected(self) -> None:
        """Show summary filter dialog, then summarize."""
        chat = self._get_selected_chat()
        if not chat:
            return
        self._show_summary_dialog(chat)

    def mark_current_read(self) -> None:
        if not hasattr(self, "_translated_msgs") or not self._translated_msgs or not self._current_chat:
            return
        last_id = self._translated_msgs[-1].id

        def _work():
            try:
                mark_read_sync(self._current_chat, last_id)
                self.after(0, self._on_marked_read)
            except Exception as e:
                self.after(0, lambda e=str(e): _ctk_dialog(_("error.dialog_title"), e, parent=self))

        threading.Thread(target=_work, daemon=True).start()

    def _on_marked_read(self) -> None:
        self.footer_label.configure(text=_("translate.mark_read_ok"))
        self.mark_read_btn.configure(state="disabled")
        self.after(500, lambda: self.load_chats(background=True))

    def summary_mark_read(self) -> None:
        """Mark the summarized chat as read without blocking the Tk thread."""
        chat = getattr(self, "_current_chat", None)
        if not chat:
            return
        self.summary_mark_read_btn.configure(state="disabled")

        def _work():
            try:
                mark_read_sync(chat, 0)
            except Exception as e:
                err = str(e)
                self.after(0, lambda err=err: self._on_summary_mark_read_error(err))
                return
            self.after(0, self._on_summary_marked_read)

        threading.Thread(target=_work, daemon=True).start()

    def _on_summary_marked_read(self) -> None:
        self.footer_label.configure(text=_("translate.mark_read_ok"))
        self.summary_mark_read_btn.configure(state="disabled")
        self.after(500, lambda: self.load_chats(background=True))

    def _on_summary_mark_read_error(self, error: str) -> None:
        self.summary_mark_read_btn.configure(state="normal")
        _ctk_dialog(_("error.dialog_title"), error, parent=self)

    def copy_translations(self) -> None:
        """Copy all translations from right-column bubbles."""
        texts = []
        for _, right_bubble, _, _ in self._msg_frames:
            for child in right_bubble.winfo_children():
                if isinstance(child, (Text, ctk.CTkTextbox)):
                    texts.append(child.get("1.0", "end-1c"))
        text = "\n".join(texts)
        self.clipboard_clear()
        self.clipboard_append(text)
        self.footer_label.configure(text=_("translate.copied"))

    # ── Settings ─────────────────────────────────────────────────────


    def _show_image_viewer(self, photo_bytes: bytes) -> None:
        """Open a popup window with the full-size image."""
        if not photo_bytes:
            return
        try:
            from PIL import Image
            img = Image.open(io.BytesIO(photo_bytes))
            w, h = img.size
            # Scale to fit screen if too large (max 90% of screen)
            screen_w = self.winfo_screenwidth()
            screen_h = self.winfo_screenheight()
            max_w = int(screen_w * 0.85)
            max_h = int(screen_h * 0.85)
            if w > max_w or h > max_h:
                ratio = min(max_w / w, max_h / h)
                img = img.resize((int(w * ratio), int(h * ratio)), Image.LANCZOS)

            viewer = ctk.CTkToplevel(self)
            viewer.title(_("image_viewer.title"))
            viewer.geometry(f"{img.size[0] + 40}x{img.size[1] + 60}")
            viewer.minsize(200, 200)

            ctk_img = ctk.CTkImage(img, size=img.size)
            viewer._ctk_img = ctk_img

            label = ctk.CTkLabel(viewer, image=ctk_img, text="")
            label.pack(padx=10, pady=10, fill="both", expand=True)

            close_btn = ctk.CTkButton(viewer, text=_("image_viewer.close"), image=get("close"),
                                       command=viewer.destroy, width=80)
            close_btn.pack(pady=(0, 10))
        except Exception as e:
            _ctk_dialog(_("error.dialog_title"), _("image_viewer.error_msg", error=str(e)), parent=self)

    # ── Video player ──────────────────────────────────────────────────

    def _play_video_file(self, msg_id: int) -> None:
        """Download a video (with a spinner) and open it in VLC or the default player."""
        raw = self._raw_msg_map.get(msg_id)
        if not raw:
            _ctk_dialog(_("error.dialog_title"), _("video.msg_not_found"), parent=self)
            return

        loading = _LoadingSpinner(self, _("video.downloading"))

        def _finish(path: str | None, error: str | None = None) -> None:
            if loading.cancelled:
                return
            loading.close()
            if error is not None:
                _ctk_dialog(_("error.dialog_title"), error, parent=self)
            elif path:
                self._show_vlc_viewer(path)
            else:
                _ctk_dialog(_("error.dialog_title"), _("video.download_failed"), parent=self)

        def _work():
            try:
                path = download_video_sync(raw)
            except Exception as e:
                err = str(e)
                self.after(0, lambda: _finish(None, err))
                return
            self.after(0, lambda: _finish(path))

        threading.Thread(target=_work, daemon=True).start()

    def _show_vlc_viewer(self, video_path: str) -> None:
        """Open an embedded VLC player, falling back to the OS default player."""
        if not os.path.isfile(video_path) or os.path.getsize(video_path) == 0:
            _ctk_dialog(_("error.dialog_title"), _("video.download_failed"), parent=self)
            return
        vlc_module = _load_vlc()
        if vlc_module is None:
            if not _open_default_player(video_path):
                _ctk_dialog(_("error.dialog_title"), _("video.player_not_found"), parent=self)
            return

        plugin_path = _vlc_plugin_path()
        if plugin_path:
            os.environ["VLC_PLUGIN_PATH"] = plugin_path

        instance = vlc_module.Instance("--no-video-title-show")
        if instance is None:
            if not _open_default_player(video_path):
                _ctk_dialog(_("error.dialog_title"), _("video.player_not_found"), parent=self)
            return

        top = ctk.CTkToplevel(self)
        top.title(_("video.viewer_title"))
        top.geometry("800x600")
        top.minsize(400, 300)

        player = instance.media_player_new()
        media = instance.media_new(video_path)
        player.set_media(media)

        # Use a plain Tk Frame (not CTkFrame) for native X window handle
        video_frame = TkFrame(top, bg="black")
        video_frame.pack(fill="both", expand=True, padx=5, pady=5)

        # Ensure the window is fully mapped before getting its XID
        top.update_idletasks()

        if sys.platform.startswith("linux"):
            player.set_xwindow(video_frame.winfo_id())
        elif sys.platform == "win32":
            player.set_hwnd(video_frame.winfo_id())
        elif sys.platform == "darwin":
            player.set_nsobject(int(video_frame.winfo_id()))

        player.play()

        def _cleanup():
            try:
                player.stop()
                player.release()
            finally:
                try:
                    self._vlc_players.remove(player)
                except ValueError:
                    pass
                top.destroy()

        # ── Control bar ──
        ctrl = ctk.CTkFrame(top, fg_color="transparent")
        ctrl.pack(fill="x", padx=10, pady=5)
        ctk.CTkButton(ctrl, text="⏸", width=40,
                      command=lambda: player.pause() if player.is_playing() else player.play()
                      ).pack(side="left", padx=2)
        ctk.CTkButton(ctrl, text="⏹", width=40, command=_cleanup).pack(side="left", padx=2)
        ctk.CTkButton(ctrl, text=_("video.close"), command=_cleanup).pack(side="right", padx=5)

        top.protocol("WM_DELETE_WINDOW", _cleanup)
        self._vlc_players.append(player)

    def _rebuild_ui(self) -> None:
        """Rebuild main window after language change — destroy & recreate all."""
        # Save current chat selection
        saved_chat = self._current_chat
        saved_selected = self._selected_chat_id
        self._ask_generation = getattr(self, "_ask_generation", 0) + 1
        self._ask_history = []
        self._ask_context_ready = False
        self._ask_busy = False
        if self._ask_anim_after is not None:
            try:
                self.after_cancel(self._ask_anim_after)
            except Exception:
                pass
            self._ask_anim_after = None
        if getattr(self, "_ask_thinking_after", None) is not None:
            try:
                self.after_cancel(self._ask_thinking_after)
            except Exception:
                pass
            self._ask_thinking_after = None
        self.ask_thinking_label = None
        self._ask_sidebar_open = False
        self._ask_sidebar_width = 0
        self._ask_animating = False
        clear_summary_context()
        # Drop references to widgets that are about to be destroyed; otherwise
        # theme switching, retranslate or copy would touch dead Tcl windows.
        self._msg_frames.clear()
        self._raw_msg_map.clear()
        self._photo_refs.clear()
        self._translated_msgs = []
        # Destroy all widgets inside main_frame
        for w in self.main_frame.winfo_children():
            w.destroy()
        # Rebuild everything (same order as __init__)
        self._build_header()
        self._build_tabs()
        self._build_footer()
        # Restore chat selection and repaint from the existing list/cache.
        self._current_chat = saved_chat
        self._selected_chat_id = saved_selected
        if self.chats:
            self._populate_chat_tree()

    # ── Appearance (light / dark) ──────────────────────────────────────

    def _theme_icon(self):
        """Icon for the toggle: it shows the mode a click will switch to."""
        return get("sun" if ctk.get_appearance_mode() == "Dark" else "moon", 18)

    def toggle_appearance(self) -> None:
        """Flip between light and dark mode, remember the choice, repaint."""
        mode = "light" if ctk.get_appearance_mode() == "Dark" else "dark"
        ctk.set_appearance_mode(mode)
        save_appearance(mode)
        self._refresh_theme()

    def _refresh_theme(self) -> None:
        """Re-apply the hand-picked colors CustomTkinter cannot restyle itself.

        Runs on the widgets that are already on screen so a theme switch does
        not throw away the loaded chats and translations.
        """
        c = _theme_colors()

        if getattr(self, "theme_btn", None) is not None:
            self.theme_btn.configure(image=self._theme_icon())

        if getattr(self, "ask_sidebar", None) is not None:
            self.ask_sidebar.configure(fg_color=c["bubble_bg"])

        # Chat list tree colors and unread tag.
        if getattr(self, "chat_tree", None) is not None:
            self._configure_chat_tree_style()
        if self._selected_chat_id is not None:
            self._select_chat(self._selected_chat_id)

        # Translation bubbles: repaint the frames and rebuild their inner widgets
        # (the inner tk.Text takes its background from the bubble color).
        # Photo refs only belong to these bubbles, so drop them and let the
        # rebuild repopulate the list instead of growing it on every toggle.
        self._photo_refs.clear()
        for left, right, minfo, pb in self._msg_frames:
            for bubble in (left, right):
                bubble.configure(fg_color=c["bubble_bg"], border_color=c["bubble_border"])
            for child in left.winfo_children():
                child.destroy()
            self._fill_left_bubble(left, c["bubble_bg"], minfo, pb)
            for child in right.winfo_children():
                child.destroy()
            self._fill_right_bubble(right, c["bubble_bg"], minfo.translation, pb, msg_id=minfo.id)

        # Inline code/pre tags of the summary text area.
        summary_tw = getattr(getattr(self, "summary_text", None), "_textbox", None)
        if summary_tw is not None:
            _restyle_inline_tags(summary_tw)

    def open_settings(self) -> None:
            dialog = SettingsDialog(self)
            dialog.grab_set()

    def _on_configure(self, event=None) -> None:
        # <Configure> on the root also fires for every child widget (Tk bindtags
        # include the toplevel), so ignore anything that isn't the window itself.
        if event is not None and event.widget is not self:
            return
        # Debounce: only persist once the window has stopped moving/resizing.
        if self._geometry_save_after_id is not None:
            self.after_cancel(self._geometry_save_after_id)
        self._geometry_save_after_id = self.after(500, self._save_geometry_now)

    def _save_geometry_now(self) -> None:
        self._geometry_save_after_id = None
        try:
            save_window_geometry(self.geometry())
        except Exception:
            pass

    def _on_close(self) -> None:
        self._save_geometry_now()
        clear_summary_context()
        self.destroy()

    def run(self) -> None:
        self.mainloop()


# ── Settings Dialog ─────────────────────────────────────────────────────


def _write_env_updates(path: Path, updates: dict[str, str]) -> None:
    """Update keys in an .env file without dropping comments or other keys."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    seen: set[str] = set()
    output: list[str] = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line else ""
        if key and not line.lstrip().startswith("#") and key in updates:
            output.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            output.append(line)
    missing = [key for key in updates if key not in seen]
    if missing:
        if output and output[-1].strip():
            output.append("")
        output.extend(f"{key}={updates[key]}" for key in missing)
    path.write_text("\n".join(output).rstrip("\n") + "\n", encoding="utf-8")


class _ScrollableComboBox(ctk.CTkComboBox):
    """ComboBox whose dropdown is a scrollable Listbox popup.

    CustomTkinter's dropdown is a tkinter.Menu. On X11 the mouse wheel is
    reported as Button-4/5 and Tk's Menu binding treats the matching button
    release as activating the hovered entry, so scrolling a long model list
    selected an entry instead. Keep the editable CTkComboBox entry but open a
    Listbox popup where wheel events scroll the list.
    """

    _MAX_VISIBLE_ROWS = 12

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._list_popup = None
        self._listbox = None
        self._popup_scrollbar = None
        self._popup_prev_grab = None

    def _clicked(self, event=None):
        if self._list_popup is not None:
            self._close_list_popup()
            return
        if self._state != "disabled" and len(self._values) > 0:
            self._open_dropdown_menu()

    def configure(self, require_redraw=False, **kwargs):
        if "values" in kwargs and self._list_popup is not None:
            self._close_list_popup()
        super().configure(require_redraw=require_redraw, **kwargs)

    def destroy(self):
        self._close_list_popup()
        super().destroy()

    def _close_list_popup(self, event=None):
        popup = self._list_popup
        previous_grab = self._popup_prev_grab
        self._list_popup = None
        self._listbox = None
        self._popup_scrollbar = None
        self._popup_prev_grab = None
        if popup is not None:
            try:
                popup.grab_release()
            except Exception:
                pass
            try:
                popup.destroy()
            except Exception:
                pass
        if previous_grab is not None:
            try:
                if previous_grab.winfo_exists():
                    previous_grab.grab_set()
            except Exception:
                pass

    def _open_dropdown_menu(self):
        self._close_list_popup()
        values = list(self.cget("values"))
        if not values:
            return

        colors = _theme_colors()
        bg = colors["bubble_bg"]
        fg = colors["bubble_text"]
        border = colors["bubble_border"]
        select_bg = colors["highlight_bg"]

        popup = TkToplevel(self)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.configure(bg=border)

        frame = TkFrame(
            popup,
            bg=bg,
            bd=0,
            highlightthickness=1,
            highlightbackground=border,
            highlightcolor=border,
        )
        frame.pack(fill="both", expand=True)

        listbox = TkListbox(
            frame,
            bg=bg,
            fg=fg,
            selectbackground=select_bg,
            selectforeground="white",
            activestyle="none",
            exportselection=False,
            highlightthickness=0,
            bd=0,
            relief="flat",
            selectmode="browse",
            font=("TkDefaultFont", 12),
            height=min(len(values), self._MAX_VISIBLE_ROWS),
            width=1,
            takefocus=True,
        )
        scrollbar = ctk.CTkScrollbar(
            frame,
            command=listbox.yview,
            width=12,
            bg_color=bg,
            fg_color=bg,
            button_color=border,
            button_hover_color=select_bg,
        )
        listbox.configure(yscrollcommand=scrollbar.set)
        listbox.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        listbox.insert("end", *values)
        current = self.get().strip()
        if current in values:
            index = values.index(current)
            listbox.selection_set(index)
            listbox.activate(index)
            listbox.see(index)

        popup.update_idletasks()
        width = max(self.winfo_width(), 260)
        height = popup.winfo_reqheight()
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        combo_x = self.winfo_rootx()
        combo_y = self.winfo_rooty()
        x = max(0, min(combo_x, screen_w - width))
        y = combo_y + self.winfo_height() + 2
        if y + height > screen_h and combo_y - height - 2 >= 0:
            y = combo_y - height - 2
        y = max(0, min(y, screen_h - height))
        popup.geometry(f"{width}x{height}+{x}+{y}")

        def choose(index):
            if not 0 <= index < len(values):
                return
            value = values[index]
            self._close_list_popup()
            self._dropdown_callback(value)
            try:
                self._entry.focus_set()
            except Exception:
                pass

        def on_click(event):
            index = listbox.nearest(event.y)
            if index < 0:
                return "break"
            bbox = listbox.bbox(index)
            if bbox and not (
                bbox[1] <= event.y < bbox[1] + bbox[3]
            ):
                return "break"
            listbox.selection_clear(0, "end")
            listbox.selection_set(index)
            listbox.activate(index)
            choose(index)
            return "break"

        def on_wheel(event):
            steps = 0
            if getattr(event, "num", None) == 4:
                steps = -3
            elif getattr(event, "num", None) == 5:
                steps = 3
            else:
                delta = getattr(event, "delta", 0)
                if delta:
                    steps = -3 if delta > 0 else 3
            if steps:
                listbox.yview_scroll(steps, "units")
            return "break"

        def move_selection(delta):
            size = listbox.size()
            if not size:
                return "break"
            selected = listbox.curselection()
            index = (selected[0] if selected else 0) + delta
            index = max(0, min(size - 1, index))
            listbox.selection_clear(0, "end")
            listbox.selection_set(index)
            listbox.activate(index)
            listbox.see(index)
            return "break"

        def on_return(event):
            selected = listbox.curselection()
            if selected:
                choose(selected[0])
            return "break"

        listbox.bind("<Button-1>", on_click)
        for sequence in ("<Button-4>", "<Button-5>", "<MouseWheel>"):
            listbox.bind(sequence, on_wheel)
            frame.bind(sequence, on_wheel)
            popup.bind(sequence, on_wheel)
        listbox.bind("<Up>", lambda e: move_selection(-1))
        listbox.bind("<Down>", lambda e: move_selection(1))
        listbox.bind(
            "<Prior>", lambda e: move_selection(-self._MAX_VISIBLE_ROWS)
        )
        listbox.bind(
            "<Next>", lambda e: move_selection(self._MAX_VISIBLE_ROWS)
        )
        listbox.bind("<Return>", on_return)
        listbox.bind(
            "<Escape>", lambda e: (self._close_list_popup(), "break")[1]
        )

        def on_popup_button(event):
            widget = event.widget
            try:
                if widget is listbox or str(widget).startswith(
                    str(scrollbar)
                ):
                    return None
            except Exception:
                pass
            self._close_list_popup()
            return "break"

        popup.bind("<Button>", on_popup_button)

        self._list_popup = popup
        self._listbox = listbox
        self._popup_scrollbar = scrollbar
        try:
            self._popup_prev_grab = self.grab_current()
        except Exception:
            self._popup_prev_grab = None
        popup.deiconify()
        popup.lift()
        try:
            popup.grab_set_global()
        except Exception:
            try:
                popup.grab_set()
            except Exception:
                pass
        try:
            listbox.focus_force()
        except Exception:
            pass


class SettingsDialog(ctk.CTkToplevel):
    """Settings window."""

    def __init__(self, parent: App) -> None:
        super().__init__(parent)
        self.parent = parent
        self.title(_("settings.title"))
        self.geometry("620x620")
        self.resizable(True, True)
        self.minsize(560, 520)

        self.current_api_id = os.environ.get("TG_API_ID", "")
        self.current_api_hash = os.environ.get("TG_API_HASH", "")
        self.current_provider = get_provider_id()
        self._api_keys = {
            provider.api_key_env: os.environ.get(provider.api_key_env, "")
            for provider in PROVIDERS.values()
        }
        self._models = {
            provider_id: get_model(provider)
            for provider_id, provider in PROVIDERS.items()
        }

        self.current_lang = get_language()
        self._models_fetch_generation = 0

        self._build_ui()

    def _fit_window(self) -> None:
        """Size the dialog to its content without clipping the input fields."""
        self.update_idletasks()
        width = max(620, self.winfo_reqwidth())
        height = min(max(620, self.winfo_reqheight() + 20), 900)
        self.geometry(f"{width}x{height}")
        self.minsize(min(width, 560), 520)

    def _provider(self):
        """Return the provider currently selected in the dialog."""
        return get_provider(self.current_provider)

    def _capture_current(self) -> None:
        """Remember the key/model edits before switching provider or rebuilding."""
        provider = self._provider()
        self._api_keys[provider.api_key_env] = self.api_key_entry.get()
        self._models[provider.id] = self.model_combo.get().strip() or provider.default_model

    def _api_key_label_text(self, provider) -> str:
        return _("settings.api_key_for", provider=provider.name)

    def _set_api_key_entry(self, provider) -> None:
        self.api_key_label.configure(text=self._api_key_label_text(provider))
        self.api_key_entry.configure(placeholder_text=provider.api_key_env)
        self.api_key_entry.delete(0, "end")
        key = self._api_keys.get(provider.api_key_env, "")
        if key:
            self.api_key_entry.insert(0, key)

    def _on_provider_change(self, choice: str) -> None:
        """Swap the API key and model fields to the selected provider."""
        self._capture_current()
        provider_id = next(
            (pid for pid, p in PROVIDERS.items() if p.name == choice),
            self.current_provider,
        )
        self.current_provider = provider_id
        provider = self._provider()
        self._set_api_key_entry(provider)
        self.model_combo.configure(values=list(provider.models))
        self.model_combo.set(self._models.get(provider.id, provider.default_model))
        self._refresh_models_async()

    def _refresh_models_async(self) -> None:
        """Fetch the active provider's current model catalog in background."""
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        provider = self._provider()
        if hasattr(self, "api_key_entry"):
            api_key = self.api_key_entry.get().strip()
            self._api_keys[provider.api_key_env] = api_key
        else:
            api_key = self._api_keys.get(provider.api_key_env, "").strip()
        if provider.id == "openai" and not api_key:
            if hasattr(self, "models_status_label"):
                self.models_status_label.configure(text="")
            return
        self._models_fetch_generation += 1
        generation = self._models_fetch_generation
        if hasattr(self, "models_status_label"):
            self.models_status_label.configure(text=_("settings.models_loading"))
        if hasattr(self, "models_refresh_btn"):
            self.models_refresh_btn.configure(state="disabled")

        def _work():
            try:
                models = fetch_models(provider, api_key)
                error = None
            except Exception as exc:
                models = []
                error = str(exc)
            try:
                self.after(
                    0,
                    lambda: self._on_models_loaded(
                        generation, provider.id, models, error
                    ),
                )
            except Exception:
                pass

        threading.Thread(target=_work, daemon=True).start()

    def _on_models_loaded(self, generation, provider_id, models, error) -> None:
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        if generation != self._models_fetch_generation:
            return
        if hasattr(self, "models_refresh_btn"):
            self.models_refresh_btn.configure(state="normal")
        if error or not models:
            if hasattr(self, "models_status_label"):
                self.models_status_label.configure(text=_("settings.models_error"))
            return
        if provider_id == self.current_provider:
            current = self.model_combo.get().strip()
            self.model_combo.configure(values=models)
            if current:
                self.model_combo.set(current)
            else:
                self.model_combo.set(
                    self._models.get(provider_id, self._provider().default_model)
                )
            self._models[provider_id] = (
                self.model_combo.get().strip()
                or self._models.get(provider_id, "")
            )
        if hasattr(self, "models_status_label"):
            self.models_status_label.configure(text="")

    def _on_lang_change(self, choice: str) -> None:
        """αλλαγή γλώσσας αμέσως"""
        self._capture_current()
        code = self._lang_map.get(choice, choice)
        set_language(code)
        self.current_lang = get_language()
        if hasattr(self, 'parent') and hasattr(self.parent, '_rebuild_ui'):
            self.parent._rebuild_ui()
        self.title(_("settings.title"))
        for w in self.winfo_children():
            w.destroy()
        self._build_ui()

    def _build_ui(self) -> None:
        base_pad = {"padx": 20, "pady": 6}
        provider = self._provider()
        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(self, text=_("settings.telegram"), font=("", 14, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=15, pady=(15, 5))

        ctk.CTkLabel(self, text=_("settings.api_id")).grid(row=1, column=0, sticky="e", **base_pad)
        self.api_id_entry = ctk.CTkEntry(self, width=300, show="*")
        self.api_id_entry.insert(0, self.current_api_id)
        self.api_id_entry.grid(row=1, column=1, sticky="ew", **base_pad)

        ctk.CTkLabel(self, text=_("settings.api_hash")).grid(row=2, column=0, sticky="e", **base_pad)
        self.api_hash_entry = ctk.CTkEntry(self, width=300, show="*")
        self.api_hash_entry.insert(0, self.current_api_hash)
        self.api_hash_entry.grid(row=2, column=1, sticky="ew", **base_pad)

        ctk.CTkLabel(self, text=_("settings.provider"), font=("", 14, "bold")).grid(
            row=3, column=0, columnspan=2, sticky="w", padx=15, pady=(15, 5))

        ctk.CTkLabel(self, text=_("settings.provider_label")).grid(
            row=4, column=0, sticky="e", **base_pad)
        self._provider_names = {p.name: pid for pid, p in PROVIDERS.items()}
        self.provider_combo = ctk.CTkOptionMenu(
            self, values=list(self._provider_names), width=200,
            command=self._on_provider_change,
        )
        self.provider_combo.set(provider.name)
        self.provider_combo.grid(row=4, column=1, sticky="w", **base_pad)

        self.api_key_label = ctk.CTkLabel(self, text=self._api_key_label_text(provider))
        self.api_key_label.grid(row=5, column=0, sticky="e", **base_pad)
        self.api_key_entry = ctk.CTkEntry(self, width=300, show="*")
        self.api_key_entry.grid(row=5, column=1, sticky="ew", **base_pad)
        self._set_api_key_entry(provider)

        ctk.CTkLabel(self, text=_("settings.translation"), font=("", 14, "bold")).grid(
            row=6, column=0, columnspan=2, sticky="w", padx=15, pady=(15, 5))

        ctk.CTkLabel(self, text=_("settings.model")).grid(row=7, column=0, sticky="e", **base_pad)
        model_frame = ctk.CTkFrame(self, fg_color="transparent")
        model_frame.grid(row=7, column=1, sticky="ew", **base_pad)
        model_frame.grid_columnconfigure(0, weight=1)
        self.model_combo = _ScrollableComboBox(
            model_frame, values=list(provider.models), width=260)
        self.model_combo.set(self._models.get(provider.id, provider.default_model))
        self.model_combo.grid(row=0, column=0, sticky="ew")
        self.models_refresh_btn = ctk.CTkButton(
            model_frame, text="↻", width=32, command=self._refresh_models_async,
        )
        self.models_refresh_btn.grid(row=0, column=1, padx=(6, 0))
        self.models_status_label = ctk.CTkLabel(
            model_frame, text="", font=("", 10), text_color="#888888",
            anchor="w", justify="left",
        )
        self.models_status_label.grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))

        # ── Language ──
        ctk.CTkLabel(self, text=_("settings.lang_section"), font=("", 14, "bold")).grid(
            row=8, column=0, columnspan=2, sticky="w", padx=15, pady=(15, 5))
        lang_list = available_languages()
        # Map display name -> language code
        self._lang_map = {name: code for code, name in lang_list}
        lang_names = list(self._lang_map.keys())
        ctk.CTkLabel(self, text=_("settings.language")).grid(row=9, column=0, sticky="e", **base_pad)
        # Find current name from current code
        current_name = next((n for c, n in lang_list if c == self.current_lang), lang_names[0])
        def _on_lang(val):
            self._on_lang_change(val)
        self.lang_combo = ctk.CTkOptionMenu(self, values=lang_names, width=200, command=_on_lang)
        self.lang_combo.set(current_name)
        self.lang_combo.grid(row=9, column=1, sticky="w", **base_pad)

        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.grid(row=10, column=0, columnspan=2, pady=(12, 4))
        btn_frame.grid_columnconfigure((0, 1), weight=1)

        ctk.CTkButton(btn_frame, text=_("settings.save"), command=self.save).grid(row=0, column=0, padx=10)
        ctk.CTkButton(
            btn_frame, text=_("settings.my_telegram"), image=get("link"),
            command=lambda: webbrowser.open("https://my.telegram.org"),
        ).grid(row=0, column=1, padx=10)

        # version indicator
        ctk.CTkLabel(self, text=f"v{APP_VERSION}", font=("", 10), text_color="#888888").grid(
            row=11, column=0, columnspan=2, pady=(2, 10))

        self._fit_window()
        self.after(150, self._refresh_models_async)

    def save(self) -> None:
        env_path = APP_ENV_PATH
        provider = self._provider()
        self._capture_current()
        updates = {
            "TG_API_ID": self.api_id_entry.get(),
            "TG_API_HASH": self.api_hash_entry.get(),
            "LLM_PROVIDER": provider.id,
            "TRANSLATE_MODEL": self._models[provider.id],
            "LANGUAGE": self._lang_map.get(self.lang_combo.get(), self.lang_combo.get()),
        }
        for env_key, value in self._api_keys.items():
            updates[env_key] = value
        for provider_id, model in self._models.items():
            updates[f"{provider_id.upper()}_MODEL"] = model
        try:
            env_path.parent.mkdir(parents=True, exist_ok=True)
            _write_env_updates(env_path, updates)
            try:
                os.chmod(env_path, 0o600)  # τα .env να μην είναι readable από άλλους
            except Exception:
                pass
            for key, value in updates.items():
                os.environ[key] = value
            self.destroy()
        except Exception as e:
            _ctk_dialog(_("error.dialog_title"), _("settings.save_error_msg", error=str(e)), parent=self)


# ── Entry point ─────────────────────────────────────────────────────────


def main() -> None:
    ok, msg = check_env()
    if not ok:
        print(_("main.env_hint", msg=msg))

    # The App handles an unauthorized/missing session by opening login itself.
    app = App()
    app.run()


if __name__ == "__main__":
    main()
