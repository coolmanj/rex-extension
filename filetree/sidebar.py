#!/usr/bin/env python3
"""File tree sidebar for Rex.

Runs in a pane docked to the right of a Rex window (see init.lua). It shows
the file tree of a terminal's working directory and follows it as it
changes; the directory comes from watch.lua, a `rex do` script that prints
one JSON line per change.

Mouse: click a folder to expand or collapse it, click a file to open it in
Rex, scroll with the wheel.
Keys:  j/k or arrows move, Enter/l open or toggle, h collapse, Space toggle,
       . hidden files, r refresh, c collapse all, o open with the default
       app, Esc/Tab back to the terminal, ? help, q close the sidebar.

Only the standard library is used, so any python3 >= 3.8 runs it.
"""

import argparse
import base64
import curses
import fcntl
import json
import locale
import os
import queue
import re
import select
import shlex
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import termios
import threading
import time
import tty
import unicodedata
import zlib

import lucide_icons

try:
    import gfx
except Exception:
    gfx = None

MAX_ENTRIES = 2000  # per directory; the rest is summarised in one row
REFRESH_SECONDS = 2.0
STATUS_SECONDS = 4.0
BINARY_SNIFF = 8192
OSC_STATUS_SET = "\x1b]7501;state=idle:app=fm\x1b\\"
OSC_STATUS_CLEAR = "\x1b]7501;state=clear\x1b\\"
VIM_NAMES = {"vim", "nvim", "vi", "mvim", "gvim"}
BROWSER_EXTENSIONS = {".html", ".htm", ".xhtml"}
VIEWER_GROUPS = {
    "image": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".tif", ".tiff", ".heic", ".ico"},
    "pdf": {".pdf"},
    "spreadsheet": {".xls", ".xlsx", ".xlsm", ".ods"},
    "document": {".doc", ".docx", ".odt", ".rtf", ".epub", ".ppt", ".pptx", ".odp"},
    "media": {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac", ".opus", ".glb", ".gltf", ".obj", ".stl", ".ply"},
}
LEAF_EXTENSIONS = {ext for exts in VIEWER_GROUPS.values() for ext in exts}
_EXT_TO_GROUP = {ext: grp for grp, exts in VIEWER_GROUPS.items() for ext in exts}


def _doc_group(path):
    return _EXT_TO_GROUP.get(os.path.splitext(path)[1].lower())


def _extract_new_block_id(out):
    """Extract the newly created block ID from `rex split/run --json` output.

    Must read `block_ids[0]` rather than regex-matching the text, because
    `rex split --json` emits `anchor_id` (the existing pane) before `block_ids`.
    """
    if not out:
        return None
    try:
        data = json.loads(out)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    block_ids = data.get("block_ids")
    if isinstance(block_ids, list) and block_ids and isinstance(block_ids[0], str):
        return block_ids[0]
    bid = data.get("block_id")
    if isinstance(bid, str):
        return bid
    return None

# Unified monochrome linear file-type icons (verified Menlo-Regular glyphs,
# single codepoint, 1-cell display width, subtle semantic tint via ICON_COLOR)
ICON_DIR_CLOSED = "\u25A2"   # ▢
ICON_DIR_OPEN = "\u25F0"     # ◰
ICON_IMAGE = "\u25F2"        # ◲
ICON_DESIGN = "\u2727"       # ✧
ICON_PDF = "\u25A3"          # ▣
ICON_BOOK = "\u25EB"         # ◫
ICON_SHEET = "\u25A6"        # ▦
ICON_SLIDE = "\u2750"        # ❐
ICON_DOC = "\u25A4"          # ▤
ICON_TEXT = "\u2261"         # ≡
ICON_HTML = "\u2295"         # ⊕
ICON_CODE = "\u2756"         # ❖
ICON_SCRIPT = "\u276F"       # ❯
ICON_CONFIG = "\u2699"       # ⚙
ICON_LOCK = "\u2298"         # ⊘
ICON_ARCHIVE = "\u2B1A"      # ⬚
ICON_AUDIO = "\u266A"        # ♪
ICON_VIDEO = "\u25B7"        # ▷
ICON_DB = "\u25CE"           # ◎
ICON_FONT = "\u00A7"         # §
ICON_MODEL3D = "\u25B3"      # △
ICON_LINK = "\u2197"         # ↗
ICON_FILE = "\u25AF"         # ▯

ICON_COLOR = {
    ICON_DIR_CLOSED: "dir",
    ICON_DIR_OPEN: "dir",
    ICON_DOC: "blue",
    ICON_BOOK: "blue",
    ICON_PDF: "error",
    ICON_SHEET: "green",
    ICON_SCRIPT: "green",
    ICON_SLIDE: "yellow",
    ICON_CONFIG: "yellow",
    ICON_LOCK: "yellow",
    ICON_ARCHIVE: "yellow",
    ICON_HTML: "cyan",
    ICON_CODE: "cyan",
    ICON_DB: "cyan",
    ICON_MODEL3D: "cyan",
    ICON_LINK: "cyan",
    ICON_IMAGE: "magenta",
    ICON_DESIGN: "magenta",
    ICON_AUDIO: "magenta",
    ICON_VIDEO: "magenta",
    ICON_TEXT: "dim",
    ICON_FONT: "dim",
    ICON_FILE: "dim",
}

_LUCIDE_TO_GLYPH = {
    ("folder", "folder"): ICON_DIR_CLOSED,
    ("folder-open", "folder"): ICON_DIR_OPEN,
    ("image", "image"): ICON_IMAGE,
    ("palette", "image"): ICON_DESIGN,
    ("file-text", "pdf"): ICON_PDF,
    ("book-open", "doc"): ICON_BOOK,
    ("file-spreadsheet", "sheet"): ICON_SHEET,
    ("presentation", "slide"): ICON_SLIDE,
    ("file-text", "doc"): ICON_DOC,
    ("file-text", "text"): ICON_TEXT,
    ("globe", "html"): ICON_HTML,
    ("file-code", "code"): ICON_CODE,
    ("terminal", "sheet"): ICON_SCRIPT,
    ("file-json", "config"): ICON_CONFIG,
    ("file-cog", "config"): ICON_CONFIG,
    ("lock", "config"): ICON_LOCK,
    ("file-archive", "archive"): ICON_ARCHIVE,
    ("file-audio", "image"): ICON_AUDIO,
    ("file-video", "image"): ICON_VIDEO,
    ("database", "code"): ICON_DB,
    ("type", "text"): ICON_FONT,
    ("box", "code"): ICON_MODEL3D,
    ("link-2", "error"): ICON_LINK,
}


def icon_for(node, expanded=False):
    if node.is_dir:
        return ICON_DIR_OPEN if expanded else ICON_DIR_CLOSED
    if node.broken:
        return ICON_LINK
    key = lucide_icons.lucide_icon_for(node, expanded=expanded)
    glyph = _LUCIDE_TO_GLYPH.get(key)
    if glyph is not None:
        return glyph
    if node.is_link:
        return ICON_LINK
    return ICON_FILE


# ---------------------------------------------------------------------------
# Text width helpers (CJK file names take two cells)


def char_width(ch):
    if unicodedata.combining(ch):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    if ord(ch) < 32 or ord(ch) == 127:
        return 0
    return 1


def display_width(text):
    if text.isascii() and text.isprintable():
        return len(text)
    return sum(char_width(c) for c in text)


def fit(text, width, ellipsis="…"):
    """Cut text to at most `width` cells, ending with an ellipsis when cut."""
    if width <= 0:
        return ""
    if display_width(text) <= width:
        return text
    out, used = [], 0
    limit = width - display_width(ellipsis)
    for ch in text:
        w = char_width(ch)
        if used + w > limit:
            break
        out.append(ch)
        used += w
    return "".join(out) + ellipsis


def fit_left(text, width, ellipsis="…"):
    """Like fit, but keeps the end of the text (for paths)."""
    if display_width(text) <= width:
        return text
    if width <= 0:
        return ""
    out, used = [], 0
    limit = width - display_width(ellipsis)
    for ch in reversed(text):
        w = char_width(ch)
        if used + w > limit:
            break
        out.append(ch)
        used += w
    return ellipsis + "".join(reversed(out))


def pretty_path(path):
    home = os.path.expanduser("~")
    if path == home:
        return "~"
    if home and path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


def clean(text):
    """Replace control chars and surrogates so hostile/non-UTF-8 names won't crash curses."""
    if text.isascii() and text.isprintable():
        return text
    return "".join(
        c if (ord(c) >= 32 and ord(c) != 127 and not (0xD800 <= ord(c) <= 0xDFFF)) else "?"
        for c in text
    )


# ---------------------------------------------------------------------------
# The tree model


def describe_os_error(err):
    if isinstance(err, PermissionError):
        return "无权限访问"
    if isinstance(err, FileNotFoundError):
        return "目录不存在或已被删除"
    if isinstance(err, NotADirectoryError):
        return "不是目录"
    return err.strerror or str(err)


class Node(object):
    __slots__ = ("path", "name", "is_dir", "is_link", "broken", "children", "error", "stat_key", "more")

    def __init__(self, path, name, is_dir, is_link=False, broken=False):
        self.path = path
        self.name = name
        self.is_dir = is_dir
        self.is_link = is_link
        self.broken = broken
        self.children = None  # None until listed
        self.error = None
        self.stat_key = None
        self.more = 0


class Row(object):
    __slots__ = ("kind", "node", "depth", "text", "guides")

    def __init__(self, kind, node, depth, text="", guides=()):
        self.kind = kind  # "node", "empty", "error", "more"
        self.node = node
        self.depth = depth
        self.text = text
        self.guides = guides


class Tree(object):
    def __init__(self, root=None, show_hidden=False):
        self.show_hidden = show_hidden
        self.expanded = set()  # absolute paths, kept across re-rooting
        self.root = None
        if root:
            self.set_root(root)

    # -- loading

    def set_root(self, path):
        path = os.path.abspath(path)
        name = os.path.basename(path.rstrip(os.sep)) or path
        self.root = Node(path, name, True)
        self.load(self.root)

    def load(self, node):
        node.error = None
        node.more = 0
        try:
            st = os.stat(node.path)
            if not stat.S_ISDIR(st.st_mode):
                raise NotADirectoryError(20, "Not a directory", node.path)
            with os.scandir(node.path) as it:
                entries = list(it)
        except OSError as err:
            node.children = []
            node.error = describe_os_error(err)
            node.stat_key = None
            return
        node.stat_key = (st.st_mtime_ns, st.st_ctime_ns, st.st_mode)
        old = {c.name: c for c in (node.children or [])}
        children = []
        for entry in entries:
            name = entry.name
            if not self.show_hidden and name.startswith("."):
                continue
            try:
                is_link = entry.is_symlink()
            except OSError:
                is_link = False
            try:
                # Only follow symlinks on symlinks; regular entries use d_type with zero stat().
                is_dir = entry.is_dir(follow_symlinks=is_link)
            except OSError:
                is_dir = False
            broken = False
            if is_link and not is_dir:
                broken = not os.path.exists(entry.path)
            prev = old.get(name)
            if prev is not None and prev.is_dir == is_dir:
                prev.is_link, prev.broken = is_link, broken
                children.append(prev)  # keeps its loaded children
            else:
                children.append(Node(entry.path, name, is_dir, is_link, broken))
        children.sort(key=lambda n: (not n.is_dir, n.name.casefold(), n.name))
        if len(children) > MAX_ENTRIES:
            node.more = len(children) - MAX_ENTRIES
            children = children[:MAX_ENTRIES]
        node.children = children

    def reload_all(self):
        """Lists every shown directory again (manual refresh, hidden toggle)."""
        if self.root is None:
            return
        self._walk_loaded(self.root, force=True)

    def refresh_changed(self):
        """Lists again the shown directories whose contents changed. Returns True if any did."""
        if self.root is None:
            return False
        return self._walk_loaded(self.root, force=False)

    def _walk_loaded(self, node, force):
        changed = False
        if force:
            self.load(node)
            changed = True
        else:
            try:
                st = os.stat(node.path)
                stat_key = (st.st_mtime_ns, st.st_ctime_ns, st.st_mode)
            except OSError:
                stat_key = None
            if stat_key != node.stat_key or (node.error is not None and stat_key is not None):
                self.load(node)
                changed = True
        for child in node.children or []:
            if child.is_dir and child.path in self.expanded and child.children is not None:
                if self._walk_loaded(child, force):
                    changed = True
        return changed

    # -- state

    def is_expanded(self, node):
        return node.is_dir and node.path in self.expanded

    def toggle(self, node):
        if not node.is_dir:
            return
        if node.path in self.expanded:
            self.expanded.discard(node.path)
        else:
            self.expand(node)

    def expand(self, node):
        if not node.is_dir:
            return
        self.expanded.add(node.path)
        if node.children is None or node.error is not None:
            self.load(node)

    def collapse(self, node):
        self.expanded.discard(node.path)

    def collapse_all(self):
        self.expanded.clear()

    def rows(self):
        out = []
        if self.root is None:
            return out
        self._rows(self.root, 0, out, ())
        return out

    def _rows(self, node, depth, out, guides=()):
        children = node.children or []
        total = len(children)
        for idx, child in enumerate(children):
            has_next = (idx < total - 1) or bool(node.more)
            out.append(Row("node", child, depth, "", guides))
            if child.is_dir and child.path in self.expanded:
                if child.children is None:
                    self.load(child)
                child_guides = guides + (has_next,)
                if child.error:
                    out.append(Row("error", child, depth + 1, child.error, child_guides))
                elif not child.children and not child.more:
                    out.append(Row("empty", child, depth + 1, "（空）", child_guides))
                else:
                    self._rows(child, depth + 1, out, child_guides)
        if node.more:
            out.append(Row("more", node, depth, "… 还有 %d 项未显示" % node.more, guides))


def is_binary(path):
    try:
        with open(path, "rb") as f:
            chunk = f.read(BINARY_SNIFF)
    except OSError:
        return False
    return b"\0" in chunk


# ---------------------------------------------------------------------------
# Talking to Rex


def find_rex(explicit=None):
    if explicit:
        return explicit if os.path.isfile(explicit) and os.access(explicit, os.X_OK) else None
    candidates = []
    bin_dir = os.environ.get("REX_BIN_DIR")
    if bin_dir:
        candidates.append(os.path.join(bin_dir, "rex"))
    found = shutil.which("rex")
    if found:
        candidates.append(found)
    home = os.path.expanduser("~")
    candidates += [
        os.path.join(home, "Library/Application Support/com.superlogical.rex/RexServer/Versions/Current/"
                     "Rex Server.app/Contents/MacOS/rex"),
        "/Applications/Rex.app/Contents/Helpers/Rex Server.rex/Contents/MacOS/rex",
        "/usr/local/bin/rex",
        "/opt/homebrew/bin/rex",
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def find_leaf(explicit=None):
    if explicit:
        return explicit if os.path.isfile(explicit) and os.access(explicit, os.X_OK) else None
    found = shutil.which("leaf")
    if found:
        return found
    home = os.path.expanduser("~")
    for path in (
        os.path.join(home, ".local/bin/leaf"),
        os.path.join(home, ".cargo/bin/leaf"),
        "/opt/homebrew/bin/leaf",
        "/usr/local/bin/leaf",
    ):
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def find_preview(explicit=None):
    if explicit:
        return explicit if os.path.isfile(explicit) and os.access(explicit, os.X_OK) else None
    here = os.path.dirname(os.path.abspath(__file__))
    local = os.path.join(here, "filetree-preview")
    if os.path.isfile(local) and os.access(local, os.X_OK):
        return local
    return None


class Rex(object):
    """Runs rex commands in the background and posts their results to `events`."""

    def __init__(self, binary, session, events):
        self.binary = binary
        self.session = session
        self.events = events

    def argv(self, *args):
        out = [self.binary]
        out += list(args)
        return out

    def run(self, args, timeout=15):
        """Runs rex synchronously (call from a worker thread). Returns (ok, stdout, stderr)."""
        if not self.binary:
            return False, "", "找不到 rex 命令"
        try:
            proc = subprocess.run(self.argv(*args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, timeout=timeout, universal_newlines=True)
        except (OSError, subprocess.SubprocessError) as err:
            return False, "", str(err)
        return proc.returncode == 0, proc.stdout, proc.stderr.strip()

    def background(self, fn, *args):
        t = threading.Thread(target=fn, args=args)
        t.daemon = True
        t.start()

    def focus(self, block_id):
        if block_id:
            self.background(lambda: self.run(["focus", "-s", self.session, block_id]))


class Watcher(object):
    """Keeps `rex do watch.lua` running and turns its lines into events."""

    def __init__(self, rex, script, self_id, label, follow, events, width_px=0):
        self.rex = rex
        self.script = script
        self.self_id = self_id
        self.label = label
        self.follow = follow
        self.events = events
        self.width_px = width_px or 0
        self.proc = None
        self.stopping = False

    def start(self, target):
        if not self.rex.binary:
            self.events.put(("watch_exit", None, "找不到 rex 命令，无法跟随终端目录"))
            return
        args = self.rex.argv("do", "-s", self.rex.session, self.script,
                             "self=" + (self.self_id or ""),
                             "target=" + (target or ""),
                             "label=" + self.label,
                             "follow=" + ("1" if self.follow else "0"),
                             "width_px=" + str(int(self.width_px)))
        try:
            self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, universal_newlines=True, bufsize=1)
        except OSError as err:
            self.events.put(("watch_exit", None, str(err)))
            return
        proc = self.proc
        tail = []

        def read_err():
            for line in proc.stderr:
                line = line.strip()
                if line and not line.startswith("running:"):
                    tail.append(line)
                    del tail[:-5]

        def read_out():
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    self.events.put(("watch", msg))
            proc.wait()
            if not self.stopping and proc is self.proc:
                self.events.put(("watch_exit", proc.returncode, " ".join(tail)))

        for fn in (read_err, read_out):
            t = threading.Thread(target=fn)
            t.daemon = True
            t.start()

    def stop(self):
        self.stopping = True
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


# ---------------------------------------------------------------------------
# The UI


HELP = [
    "鼠标  单击文件夹：展开/折叠",
    "      单击文件：弹出独立预览窗口",
    "      滚轮：滚动",
    "j/k ↑/↓   移动",
    "Enter/l   预览文件 / 展开目录",
    "h ←       折叠 / 跳到上级",
    "Space     展开/折叠目录",
    "o         用默认应用打开",
    ".         显示/隐藏隐藏文件",
    "r         刷新   c  全部折叠",
    "g/G       顶部/底部",
    "Esc/Tab   回到终端",
    "q         关闭侧栏",
    "?         关闭帮助",
    "",
    "预览窗口：⌘↩ 最大化/还原，Esc/⌘W 关闭，⌘O 默认应用",
]


class App(object):
    def __init__(self, args):
        self.args = args
        self.events = queue.Queue()
        self.self_id = os.environ.get("REX_BLOCK") or None
        self.target = args.target or None
        self.rex = Rex(find_rex(args.rex), args.session, self.events)
        self.leaf_bin = find_leaf(args.leaf)
        self.preview_bin = find_preview(getattr(args, "preview", None))
        self.preview_socket = (
            getattr(args, "preview_socket", None)
            or "/tmp/rex-filetree-preview-%d.sock" % os.getuid()
        )
        self.watcher = Watcher(self.rex, args.watch, self.self_id, args.label,
                               not args.no_follow_focus, self.events, width_px=args.width_px)
        start = args.cwd or os.getcwd()
        self.tree = Tree(start, show_hidden=args.show_hidden)
        self.rows = []
        self.node_count = 0
        self.selected = 0
        self.selected_path = None
        self.scroll = 0
        self.focused = False
        self.show_help = False
        self.status = None  # (text, is_error, until)
        self.notice = None  # persistent warning such as "no terminal"
        self.editor_block = None
        self.viewer_blocks = {}  # doc_group -> block_id
        self._open_lock = threading.Lock()
        self._mouse_pressed = False
        self.running = True
        self.dirty = True
        self.last_refresh = time.time()
        self.retry_at = None
        self.retry_delay = 1.0
        self.colors = {}
        self.body_top = 3
        self.row_gap = max(0, int(getattr(args, "row_gap", 1)))
        self.row_gap_px = max(0, int(getattr(args, "row_gap_px", 4)))
        self.term_size = None  # (cols, rows, cell_w_px, cell_h_px)
        self.gfx_renderer = None
        self.gfx_active = False
        self.pixel_mouse = False
        self.gfx_use_zlib = True
        self.theme_fg = None
        self.theme_bg = None
        if not self.rex.binary:
            self.notice = "找不到 rex 命令，目录不会自动跟随"

    # -- status

    def say(self, text, error=False):
        self.status = (text, error, time.time() + STATUS_SECONDS)
        self.dirty = True

    # -- rows and selection

    def rebuild(self):
        self.rows = self.tree.rows()
        self.node_count = sum(1 for r in self.rows if r.kind == "node")
        index = None
        if self.selected_path is not None:
            for i, row in enumerate(self.rows):
                if row.kind == "node" and row.node.path == self.selected_path:
                    index = i
                    break
        if index is None:
            index = min(self.selected, max(0, len(self.rows) - 1))
        self.select(index)
        self.dirty = True

    def select(self, index):
        if not self.rows:
            self.selected, self.selected_path = 0, None
            return
        index = max(0, min(index, len(self.rows) - 1))
        self.selected = index
        row = self.rows[index]
        self.selected_path = row.node.path if row.kind == "node" else self.selected_path
        self.dirty = True

    def current(self):
        if 0 <= self.selected < len(self.rows):
            row = self.rows[self.selected]
            if row.kind == "node":
                return row.node
        return None

    def parent_index(self, index):
        depth = self.rows[index].depth
        for i in range(index - 1, -1, -1):
            if self.rows[i].kind == "node" and self.rows[i].depth < depth:
                return i
        return None

    # -- following the terminal

    def on_watch(self, msg):
        kind = msg.get("type")
        if kind == "closed":
            self.running = False
            return
        if kind != "state":
            return
        self.retry_delay = 1.0
        self_size = msg.get("self_size")
        if isinstance(self_size, dict):
            cols = int(self_size.get("columns") or 0)
            rows = int(self_size.get("rows") or 0)
            cw = int(self_size.get("cell_width_px") or 0)
            ch = int(self_size.get("cell_height_px") or 0)
            if cols > 0 and rows > 0 and cw > 0 and ch > 0:
                new_size = (cols, rows, cw, ch)
                if new_size != self.term_size:
                    self.term_size = new_size
                    self.dirty = True
        target = msg.get("target")
        if target:
            self.target = target
        cwd = msg.get("cwd")
        error = msg.get("error")
        if error == "no_terminal":
            self.notice = "窗口中没有可跟随的终端"
        elif cwd is None and error:
            self.notice = "无法获取终端目录：" + str(error)
        else:
            self.notice = None
        if cwd and (self.tree.root is None or os.path.abspath(cwd) != self.tree.root.path):
            self.tree.set_root(cwd)
            self.selected, self.selected_path, self.scroll = 0, None, 0
            self.rebuild()
        self.dirty = True

    def on_watch_exit(self, code, detail):
        if not self.running:
            return
        message = "与 Rex 的连接已断开"
        if detail:
            message += "：" + detail
        self.notice = message + "（正在重试）"
        self.retry_at = time.time() + self.retry_delay
        self.retry_delay = min(self.retry_delay * 2, 10.0)
        self.dirty = True

    # -- actions

    def activate(self, node, focus_opened=True):
        if node.is_dir:
            self.tree.toggle(node)
            self.selected_path = node.path
            self.rebuild()
        else:
            self.open_file(node, focus_opened=focus_opened)

    def editor_command(self):
        editor = (self.args.editor or os.environ.get("REX_FILETREE_EDITOR")
                  or os.environ.get("VISUAL") or os.environ.get("EDITOR"))
        if editor:
            try:
                argv = shlex.split(editor)
            except ValueError:
                argv = [editor]
            if argv:
                return argv
        for name in ("nvim", "vim", "vi"):
            if shutil.which(name):
                return [name]
        return None

    def open_file(self, node, system=False, focus_opened=True):
        path = node.path
        try:
            st = os.stat(path)
        except OSError as err:
            self.say(describe_os_error(err) + "：" + node.name, error=True)
            self.tree.refresh_changed()
            self.rebuild()
            return
        if stat.S_ISDIR(st.st_mode):
            node.is_dir = True
            self.activate(node, focus_opened=focus_opened)
            return
        if not stat.S_ISREG(st.st_mode):
            self.say("无法打开特殊文件：" + node.name, error=True)
            return
        if not os.access(path, os.R_OK):
            self.say("无权限读取：" + node.name, error=True)
            return
        mode = self.args.open_mode
        if system or mode == "system":
            self.say("用默认应用打开 " + node.name)
            self.rex.background(self._open_system, path)
            return
        ext = os.path.splitext(path)[1].lower()
        if ext in BROWSER_EXTENSIONS:
            self.say("用默认浏览器打开 " + node.name)
            self.rex.background(self._open_system, path)
            return
        if mode == "preview":
            self.say("预览 " + node.name)
            self.rex.background(self._open_preview, path)
            return
        group = _doc_group(path)
        if group is not None:
            if self.leaf_bin:
                self.say("打开 " + node.name)
                self.rex.background(self._open_viewer, path, mode, group, focus_opened)
            else:
                self.say("用默认应用打开 " + node.name)
                self.rex.background(self._open_system, path)
            return
        if is_binary(path):
            self.say("用默认应用打开 " + node.name)
            self.rex.background(self._open_system, path)
            return
        editor = self.editor_command()
        if editor:
            self.say("打开 " + node.name)
            self.rex.background(self._open_editor, path, editor, mode, focus_opened)
        elif self.leaf_bin:
            self.say("打开 " + node.name)
            self.rex.background(self._open_viewer, path, mode, "document", focus_opened)
        else:
            self.say("用默认应用打开 " + node.name)
            self.rex.background(self._open_system, path)

    def _report(self, ok, err, what):
        if not ok:
            self.events.put(("status", "%s失败：%s" % (what, err or "未知错误"), True))

    def _run_local(self, argv, timeout=30):
        try:
            proc = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
                universal_newlines=True,
            )
        except (OSError, subprocess.SubprocessError) as err:
            return False, str(err)
        return proc.returncode == 0, proc.stderr.strip()

    def _open_system(self, path):
        if sys.platform == "darwin":
            opener = "/usr/bin/open" if os.path.isfile("/usr/bin/open") else shutil.which("open")
            if opener:
                ok, err = self._run_local([opener, path])
                self._report(ok, err, "打开")
                return
        else:
            opener = shutil.which("xdg-open")
            if opener:
                ok, err = self._run_local([opener, path])
                self._report(ok, err, "打开")
                return
        ok, _, err = self.rex.run(["open", path], timeout=60)
        self._report(ok, err, "打开")

    def _send_preview_ipc(self, payload, timeout=0.35):
        sock_path = self.preview_socket
        if not sock_path or not os.path.exists(sock_path):
            return None
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(timeout)
            s.connect(sock_path)
            s.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            buf = b""
            while True:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
                if b"\n" in buf or len(buf) > 65536:
                    break
            line = buf.split(b"\n", 1)[0].strip()
            if not line:
                return None
            data = json.loads(line.decode("utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None
        finally:
            try:
                s.close()
            except OSError:
                pass

    def _open_preview(self, path):
        with self._open_lock:
            resp = self._send_preview_ipc({"action": "open", "path": path})
            if resp and resp.get("ok"):
                return
            if self.preview_bin and os.path.isfile(self.preview_bin) and os.access(self.preview_bin, os.X_OK):
                try:
                    subprocess.Popen(
                        [self.preview_bin, "--socket", self.preview_socket, "--file", path],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                    return
                except OSError as err:
                    self._report(False, str(err), "预览")
                    return
            self._open_system(path)

    def _block_alive(self, block):
        ok, _, _ = self.rex.run(["block", "call", "-s", self.rex.session, "-b", block, "process"])
        return ok

    def _open_viewer(self, path, mode, group, focus_opened=True):
        with self._open_lock:
            name = os.path.basename(path)
            cwd = self.tree.root.path if self.tree.root and self.tree.root.error is None else os.path.dirname(path)
            cmd = [self.leaf_bin, "open", path]
            focus_flag = "--focus=true" if focus_opened else "--focus=false"
            old_block = (
                self.viewer_blocks.get(group)
                if (not self.args.no_reuse_editor and mode != "tab")
                else None
            )
            if old_block and not self._block_alive(old_block):
                self.viewer_blocks.pop(group, None)
                old_block = None
            if old_block:
                args = ["split", "-s", self.rex.session, "-b", old_block, "--split", "right",
                        focus_flag, "--cwd", cwd, "--label", name, "--json", "--"]
                ok, out, err = self.rex.run(args + cmd)
                if ok:
                    new_id = _extract_new_block_id(out)
                    if new_id:
                        self.viewer_blocks[group] = new_id
                    else:
                        self.viewer_blocks.pop(group, None)
                    self.rex.run(["block", "close", "-s", self.rex.session, old_block])
                self._report(ok, err, "打开")
                return
            if mode == "tab" or not self.target:
                args = ["run", "-s", self.rex.session, focus_flag, "--cwd", cwd, "--label", name, "--json", "--"]
            else:
                direction = "below" if mode == "split-below" else "right"
                args = ["split", "-s", self.rex.session, "-b", self.target, "--split", direction,
                        focus_flag, "--cwd", cwd, "--label", name, "--json", "--"]
            ok, out, err = self.rex.run(args + cmd)
            if ok:
                new_id = _extract_new_block_id(out)
                if new_id:
                    self.viewer_blocks[group] = new_id
            self._report(ok, err, "打开")

    def _try_reuse(self, path, editor, focus_opened=True):
        """Opens path in the vim pane we opened before, if it is still there."""
        block = self.editor_block
        if not block or self.args.no_reuse_editor:
            return False
        if os.path.basename(editor[0]) not in VIM_NAMES:
            return False
        ok, out, _ = self.rex.run(["block", "call", "-s", self.rex.session, "-b", block, "process"])
        if not ok:
            self.editor_block = None
            return False
        try:
            info = json.loads(out)
        except ValueError:
            return False
        front = (info or {}).get("foreground") or {}
        if front.get("name") not in VIM_NAMES:
            return False
        quoted = path.replace("'", "''")
        # Ctrl-\ Ctrl-N reaches Normal mode from any mode without Esc's timing games.
        data = "\x1c\x0e:execute 'drop' fnameescape('%s')\r" % quoted
        ok, _, _ = self.rex.run(["block", "call", "-s", self.rex.session, "-b", block, "write",
                                 json.dumps({"data": data})])
        if not ok:
            return False
        label = os.path.basename(path)
        self.rex.run([
            "api", "call", "session.set_block_label",
            json.dumps({"session_id": self.rex.session, "block_id": block, "label": label}),
        ])
        if focus_opened:
            self.rex.run(["focus", "-s", self.rex.session, block])
        return True

    def _open_editor(self, path, editor, mode, focus_opened=True):
        with self._open_lock:
            if self._try_reuse(path, editor, focus_opened=focus_opened):
                return
            name = os.path.basename(path)
            cwd = self.tree.root.path if self.tree.root and self.tree.root.error is None else os.path.dirname(path)
            focus_flag = "--focus=true" if focus_opened else "--focus=false"
            old_block = (
                self.editor_block
                if (not self.args.no_reuse_editor and mode != "tab" and self.editor_block)
                else None
            )
            if old_block and os.path.basename(editor[0]) not in VIM_NAMES and not self._block_alive(old_block):
                self.editor_block = None
                old_block = None
            if old_block:
                args = ["split", "-s", self.rex.session, "-b", old_block, "--split", "right",
                        focus_flag, "--cwd", cwd, "--label", name, "--json", "--"]
                ok, out, err = self.rex.run(args + editor + [path])
                if ok:
                    new_id = _extract_new_block_id(out)
                    self.editor_block = new_id
                    self.rex.run(["block", "close", "-s", self.rex.session, old_block])
                self._report(ok, err, "打开")
                return
            if mode == "tab" or not self.target:
                args = ["run", "-s", self.rex.session, focus_flag, "--cwd", cwd, "--label", name, "--json", "--"]
            else:
                direction = "below" if mode == "split-below" else "right"
                args = ["split", "-s", self.rex.session, "-b", self.target, "--split", direction,
                        focus_flag, "--cwd", cwd, "--label", name, "--json", "--"]
            ok, out, err = self.rex.run(args + editor + [path])
            if ok:
                new_id = _extract_new_block_id(out)
                if new_id:
                    self.editor_block = new_id
            self._report(ok, err, "打开")

    def back_to_terminal(self):
        if self.target:
            self.rex.focus(self.target)

    def toggle_hidden(self):
        self.tree.show_hidden = not self.tree.show_hidden
        self.tree.reload_all()
        self.rebuild()
        self.say("显示隐藏文件" if self.tree.show_hidden else "隐藏隐藏文件")

    # -- input

    def handle_key(self, key):
        self.focused = True
        if key in ("q", "Q"):
            self.running = False
            return
        if key == "?":
            self.show_help = not self.show_help
            self.dirty = True
            return
        if self.show_help and key not in (curses.KEY_RESIZE,):
            self.show_help = False
            self.dirty = True
            if key in ("\x1b",):
                return
        node = self.current()
        if key in ("j", curses.KEY_DOWN, "\x0e"):
            self.select(self.selected + 1)
        elif key in ("k", curses.KEY_UP, "\x10"):
            self.select(self.selected - 1)
        elif key in ("g", curses.KEY_HOME):
            self.select(0)
        elif key in ("G", curses.KEY_END):
            self.select(len(self.rows) - 1)
        elif key in (curses.KEY_NPAGE, "\x06", "\x04"):
            self.select(self.selected + max(1, self.visible_rows() - 1))
        elif key in (curses.KEY_PPAGE, "\x02", "\x15"):
            self.select(self.selected - max(1, self.visible_rows() - 1))
        elif key in ("\n", "\r", curses.KEY_ENTER):
            if node is not None:
                self.activate(node)
        elif key in ("l", curses.KEY_RIGHT):
            if node is not None:
                if node.is_dir:
                    if not self.tree.is_expanded(node):
                        self.tree.expand(node)
                        self.rebuild()
                    elif self.selected + 1 < len(self.rows):
                        self.select(self.selected + 1)
                else:
                    self.open_file(node)
        elif key in ("h", curses.KEY_LEFT):
            if node is not None and self.tree.is_expanded(node):
                self.tree.collapse(node)
                self.rebuild()
            elif self.rows:
                parent = self.parent_index(self.selected)
                if parent is not None:
                    self.select(parent)
        elif key == " ":
            if node is not None and node.is_dir:
                self.activate(node)
        elif key == "o":
            if node is not None and not node.is_dir:
                self.open_file(node, system=True)
        elif key == ".":
            self.toggle_hidden()
        elif key == "r":
            self.tree.reload_all()
            self.rebuild()
            self.say("已刷新")
        elif key == "c":
            self.tree.collapse_all()
            self.selected_path = None
            self.select(0)
            self.rebuild()
        elif key in ("\x1b", "\t"):
            self.back_to_terminal()
        elif key == curses.KEY_RESIZE:
            self.dirty = True

    def click_at(self, y):
        self.focused = True
        if self.show_help:
            self.show_help = False
            self.dirty = True
            return
        if y < self.body_top or y >= self.body_top + self.body_height():
            return
        stride = self.row_stride()
        rel = y - self.body_top
        if stride > 1 and (rel % stride) != 0:
            return
        index = self.scroll + (rel // stride)
        if 0 <= index < len(self.rows) and self.rows[index].kind == "node":
            self.select(index)
            self.activate(self.rows[index].node, focus_opened=False)

    def handle_sgr_mouse(self, b, x, y, final):
        if b & 32:
            return
        if final == "M":
            if b == 64:
                self.scroll_by(-3)
                return
            if b == 65:
                self.scroll_by(3)
                return
            if (b & 64) == 0 and (b & 3) == 0:
                self._mouse_pressed = True
                self.click_at(y)
        elif final == "m" and (b & 64) == 0 and (b & 3) == 0:
            if not self._mouse_pressed:
                self.click_at(y)
            else:
                self._mouse_pressed = False

    def handle_mouse(self):
        try:
            _, x, y, _, bstate = curses.getmouse()
        except curses.error:
            return
        wheel_up = getattr(curses, "BUTTON4_PRESSED", 0)
        wheel_down = getattr(curses, "BUTTON5_PRESSED", 0) | 0x200000 | curses.REPORT_MOUSE_POSITION
        if wheel_up and bstate & wheel_up:
            self.scroll_by(-3)
            return
        if wheel_down and bstate & wheel_down:
            self.scroll_by(3)
            return
        if not bstate & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED):
            return
        self.click_at(y)

    def scroll_by(self, delta):
        vis = self.visible_rows()
        top = max(0, len(self.rows) - vis)
        self.scroll = max(0, min(self.scroll + delta, top))
        if self.selected < self.scroll:
            self.select(self.scroll)
        elif self.selected >= self.scroll + vis:
            self.select(self.scroll + vis - 1)
        self.dirty = True

    def read_escape(self, win):
        """After an Esc, reads a focus report (CSI I / CSI O) or SGR mouse event."""
        win.timeout(15)
        try:
            try:
                first = win.get_wch()
            except curses.error:
                return "\x1b"
            if first != "[":
                try:
                    win.unget_wch(first)
                except Exception:
                    pass
                return None
            try:
                second = win.get_wch()
            except curses.error:
                return None
            if second == "I":
                self.focused = True
                self.dirty = True
                return None
            if second == "O":
                self.focused = False
                self.dirty = True
                return None
            if second == "<":
                buf = []
                for _ in range(32):
                    try:
                        ch = win.get_wch()
                    except curses.error:
                        break
                    if ch in ("M", "m"):
                        parts = "".join(str(c) for c in buf).split(";")
                        if len(parts) == 3:
                            try:
                                b, x, y = int(parts[0]), int(parts[1]), int(parts[2])
                            except ValueError:
                                return None
                            self.handle_sgr_mouse(b, x - 1, y - 1, ch)
                        return None
                    buf.append(ch)
                return None
            for ch in (second, first):
                try:
                    win.unget_wch(ch)
                except Exception:
                    pass
            return None
        finally:
            win.timeout(100)

    # -- drawing

    def body_height(self):
        if self.gfx_active and self.gfx_renderer and self.term_size:
            _, rows, _, ch = self.term_size
            return self.gfx_renderer.metrics_for_cell(ch).visible_rows(rows * ch)
        try:
            h, _ = self.screen.getmaxyx()
        except Exception:
            return 10
        return max(1, h - self.body_top - 2)

    def row_stride(self):
        if self.gfx_active:
            return 1
        return (1 + self.row_gap) if (self.row_gap > 0 and self.body_height() >= 6) else 1

    def visible_rows(self):
        if self.gfx_active and self.gfx_renderer and self.term_size:
            _, rows, _, ch = self.term_size
            return self.gfx_renderer.metrics_for_cell(ch).visible_rows(rows * ch)
        stride = self.row_stride()
        return max(1, (self.body_height() + stride - 1) // stride)

    def put(self, y, x, text, attr=0):
        h, w = self.screen.getmaxyx()
        if y < 0 or y >= h or x >= w:
            return
        text = fit(text, w - x)
        try:
            self.screen.addstr(y, x, text, attr)
        except curses.error:
            pass  # writing the bottom-right cell raises; the text is drawn anyway

    def setup_colors(self):
        self.colors = {
            "dir": curses.A_BOLD,
            "link": 0,
            "error": curses.A_BOLD,
            "dim": curses.A_DIM,
            "green": 0,
            "yellow": 0,
            "magenta": 0,
            "blue": 0,
            "cyan": 0,
        }
        if not curses.has_colors():
            return
        try:
            curses.start_color()
            curses.use_default_colors()
            bg = -1
        except curses.error:
            bg = curses.COLOR_BLACK
        pairs = [
            ("dir", curses.COLOR_BLUE, curses.A_BOLD),
            ("link", curses.COLOR_CYAN, 0),
            ("error", curses.COLOR_RED, 0),
            ("green", curses.COLOR_GREEN, 0),
            ("yellow", curses.COLOR_YELLOW, 0),
            ("magenta", curses.COLOR_MAGENTA, 0),
            ("blue", curses.COLOR_BLUE, 0),
            ("cyan", curses.COLOR_CYAN, 0),
        ]
        for i, (name, fg, extra) in enumerate(pairs, start=1):
            try:
                curses.init_pair(i, fg, bg)
                self.colors[name] = curses.color_pair(i) | extra
            except curses.error:
                pass

    def draw(self):
        scr = self.screen
        scr.erase()
        h, w = scr.getmaxyx()
        root = self.tree.root
        title = clean(root.name) if root else "File Tree"
        count_text = ""
        if root is not None and not root.error:
            count_text = "%d 项" % self.node_count
        header_left = " " + ICON_DIR_OPEN + " " + title
        if count_text:
            cw = display_width(count_text)
            max_left = max(1, w - cw - 2)
            header_left = fit(header_left, max_left)
            self.put(0, 0, header_left, curses.A_BOLD)
            if w > cw + 1:
                self.put(0, w - cw - 1, count_text, self.colors["dim"])
        else:
            self.put(0, 0, header_left, curses.A_BOLD)
        self.put(1, 0, " " + fit_left(clean(pretty_path(root.path)) if root else "", max(0, w - 1)),
                 self.colors["dim"])
        divider = "─" * max(0, w)
        if h > 2:
            self.put(2, 0, divider, self.colors["dim"])
        height = self.body_height()
        top = self.body_top
        stride = self.row_stride()
        vis = self.visible_rows()

        if self.show_help:
            for i, line in enumerate(HELP[:height]):
                self.put(top + i, 0, " " + line)
        elif root is not None and root.error:
            self.put(top, 0, " ⚠ " + root.error, self.colors["error"])
            self.put(top + 1, 0, " " + fit_left(clean(pretty_path(root.path)), max(0, w - 2)), self.colors["dim"])
            self.put(top + 2, 0, " 目录恢复后会自动刷新", self.colors["dim"])
        elif not self.rows:
            self.put(top, 0, " （空目录）", self.colors["dim"])
        else:
            if self.selected < self.scroll:
                self.scroll = self.selected
            elif self.selected >= self.scroll + vis:
                self.scroll = self.selected - vis + 1
            self.scroll = max(0, min(self.scroll, max(0, len(self.rows) - vis)))
            for i in range(vis):
                index = self.scroll + i
                if index >= len(self.rows):
                    break
                y = top + i * stride
                if y >= top + height:
                    break
                self.draw_row(y, self.rows[index], index == self.selected, w)
                if stride > 1 and index + 1 < len(self.rows):
                    next_guides = self.rows[index + 1].guides
                    if next_guides:
                        guide_str = " " + "".join("│ " if g else "  " for g in next_guides)
                        for gy in range(y + 1, min(y + stride, top + height)):
                            self.put(gy, 0, guide_str, self.colors["dim"])

        # Bottom chrome: hairline divider and status/hint line.
        if h > 1:
            self.put(h - 2, 0, divider, self.colors["dim"])
        line, attr = None, self.colors["dim"]
        if self.status and self.status[2] > time.time():
            line = self.status[0]
            attr = self.colors["error"] if self.status[1] else 0
        elif self.notice:
            line, attr = "⚠ " + self.notice, self.colors["error"]
        else:
            self.status = None
            line = "? 帮助  ·  . 隐藏文件" + (" (开)" if self.tree.show_hidden else "")
        self.put(h - 1, 0, " " + line, attr)
        scr.noutrefresh()
        curses.doupdate()
        self.dirty = False

    def draw_row(self, y, row, selected, width):
        guide_str = "".join("│ " if g else "  " for g in row.guides)
        if row.kind != "node":
            attr = self.colors["error"] if row.kind == "error" else self.colors["dim"]
            if guide_str:
                self.put(y, 0, " " + guide_str, self.colors["dim"])
            body = "  " + ("⚠ " if row.kind == "error" else "") + row.text
            self.put(y, 1 + len(row.guides) * 2, body, attr)
            return
        node = row.node
        expanded = self.tree.is_expanded(node)
        if node.is_dir:
            marker = "▾ " if expanded else "▸ "
            name_attr = self.colors["dir"]
        else:
            marker = "  "
            name_attr = 0
        if node.is_link:
            name_attr = self.colors["link"]
        if node.broken:
            name_attr = self.colors["error"]
        icon = icon_for(node, expanded=expanded)
        icon_attr = self.colors["error"] if node.broken else self.colors.get(ICON_COLOR.get(icon, "dim"), 0)
        name = clean(node.name)
        suffix = " →" if node.is_link else ""
        if selected:
            lead = "▎" if self.focused else " "
            text = lead + guide_str + marker + icon + " " + name + suffix
            text = fit(text, width)
            text = text + " " * max(0, width - display_width(text))
            sel = curses.A_REVERSE if self.focused else curses.A_REVERSE | curses.A_DIM
            self.put(y, 0, text, name_attr | sel)
        else:
            base_x = 1 + len(row.guides) * 2
            if guide_str:
                self.put(y, 0, " " + guide_str, self.colors["dim"])
            self.put(y, base_x, marker, self.colors["dim"])
            self.put(y, base_x + 2, icon, icon_attr)
            self.put(y, base_x + 3, " " + name + suffix, name_attr)

    # -- main loop

    def drain(self):
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                return
            kind = event[0]
            if kind == "watch":
                self.on_watch(event[1])
            elif kind == "watch_exit":
                self.on_watch_exit(event[1], event[2])
            elif kind == "status":
                self.say(event[1], error=event[2])

    def run(self, screen):
        self.screen = screen
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        self.setup_colors()
        screen.keypad(True)
        screen.timeout(100)
        curses.mousemask(
            curses.BUTTON1_PRESSED
            | curses.BUTTON1_CLICKED
            | getattr(curses, "BUTTON4_PRESSED", 0)
            | getattr(curses, "BUTTON5_PRESSED", 0x200000)
            | curses.REPORT_MOUSE_POSITION
        )
        curses.mouseinterval(0)
        sys.stdout.write("\x1b[?1006h\x1b[?1004h\x1b]2;File Tree\x07" + OSC_STATUS_SET)  # SGR mouse, focus reports, title, OSC 7501
        sys.stdout.flush()
        self.rebuild()
        self.watcher.start(self.target)
        try:
            while self.running:
                self.drain()
                now = time.time()
                if self.retry_at is not None and now >= self.retry_at:
                    self.retry_at = None
                    self.watcher.start(self.target)
                if now - self.last_refresh >= REFRESH_SECONDS:
                    self.last_refresh = now
                    if self.tree.refresh_changed():
                        self.rebuild()
                if self.status and self.status[2] <= now:
                    self.status = None
                    self.dirty = True
                if self.dirty:
                    self.draw()
                try:
                    key = screen.get_wch()
                except curses.error:
                    continue
                if key == curses.KEY_MOUSE:
                    self.handle_mouse()
                    continue
                if key == "\x1b":
                    key = self.read_escape(screen)
                    if key is None:
                        continue
                self.handle_key(key)
        finally:
            self.watcher.stop()
            sys.stdout.write("\x1b[?1006l\x1b[?1004l" + OSC_STATUS_CLEAR)
            sys.stdout.flush()

    # -- Kitty Graphics + CoreGraphics renderer

    @staticmethod
    def _parse_osc_rgb(body):
        m = re.match(r"rgb:([0-9a-fA-F]+)/([0-9a-fA-F]+)/([0-9a-fA-F]+)", body)
        if not m:
            return None
        vals = []
        for g in m.groups():
            denom = float((1 << (len(g) * 4)) - 1)
            vals.append(int(g, 16) / denom)
        return tuple(vals)

    @staticmethod
    def _read_winsz(fd):
        try:
            packed = fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\x00" * 8)
            rows, cols, xpx, ypx = struct.unpack("HHHH", packed)
            return rows, cols, xpx, ypx
        except OSError:
            return 0, 0, 0, 0

    def _current_gfx_geometry(self, fd):
        rows, cols, xpx, ypx = self._read_winsz(fd)
        cw = ch = 0
        if rows > 0 and cols > 0 and xpx > 0 and ypx > 0:
            cw = xpx // cols
            ch = ypx // rows
        if self.term_size:
            t_cols, t_rows, t_cw, t_ch = self.term_size
            if cols <= 0:
                cols = t_cols
            if rows <= 0:
                rows = t_rows
            if cw <= 0 or ch <= 0:
                cw, ch = t_cw, t_ch
        if cols <= 0:
            cols = 36
        if rows <= 0:
            rows = 40
        if cw <= 0:
            cw = 14
        if ch <= 0:
            ch = 28
        return cols, rows, cw, ch

    def _probe_kitty(self, fd_in, fd_out):
        zlib_px = base64.b64encode(zlib.compress(b"\x00\x00\x00")).decode("ascii")
        probe = (
            b"\x1b_Gi=31,s=1,v=1,a=q,t=d,f=24;AAAA\x1b\\"
            + ("\x1b_Gi=32,s=1,v=1,a=q,t=d,f=24,o=z;%s\x1b\\" % zlib_px).encode("ascii")
            + b"\x1b[16t"
            + b"\x1b]10;?\x1b\\"
            + b"\x1b]11;?\x1b\\"
            + b"\x1b[?1016$p"
            + b"\x1b[c"
        )
        os.write(fd_out, probe)
        buf = b""
        deadline = time.time() + 0.28
        while time.time() < deadline:
            rem = max(0.01, deadline - time.time())
            r, _, _ = select.select([fd_in], [], [], rem)
            if not r:
                break
            try:
                chunk = os.read(fd_in, 4096)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            # DA1 reply ends with \x1b[?...c
            if re.search(rb"\x1b\[\?[0-9;]*c", buf):
                break

        kitty_ok = b"i=31;OK" in buf
        self.gfx_use_zlib = b"i=32;OK" in buf
        m16 = re.search(rb"\x1b\[6;(\d+);(\d+)t", buf)
        if m16:
            ch, cw = int(m16.group(1)), int(m16.group(2))
            rows, cols, _, _ = self._read_winsz(fd_out)
            if cw > 0 and ch > 0:
                self.term_size = (cols or 36, rows or 40, cw, ch)
        m10 = re.search(rb"\x1b\]10;(rgb:[0-9a-fA-F/]+)(?:\x07|\x1b\\)", buf)
        if m10:
            self.theme_fg = self._parse_osc_rgb(m10.group(1).decode("ascii", "ignore"))
        m11 = re.search(rb"\x1b\]11;(rgb:[0-9a-fA-F/]+)(?:\x07|\x1b\\)", buf)
        if m11:
            self.theme_bg = self._parse_osc_rgb(m11.group(1).decode("ascii", "ignore"))
        m1016 = re.search(rb"\x1b\[\?1016;(\d+)\$y", buf)
        if m1016 and int(m1016.group(1)) in (1, 2):
            self.pixel_mouse = True
        return kitty_ok

    def _kitty_click_px(self, x_px, y_px, height_px, cell_h):
        self.focused = True
        if self.show_help:
            self.show_help = False
            self.dirty = True
            return
        m = self.gfx_renderer.metrics_for_cell(cell_h)
        idx = m.row_at_y_px(y_px, height_px, self.scroll, len(self.rows))
        if idx is not None and self.rows[idx].kind == "node":
            self.select(idx)
            self.activate(self.rows[idx].node, focus_opened=False)

    def _parse_kitty_input(self, data, height_px, cell_h):
        """Parse raw bytes into key/mouse/focus events. Returns unconsumed tail bytes."""
        i = 0
        n = len(data)
        while i < n:
            b = data[i]
            if b == 0x1B:
                if i + 1 >= n:
                    return data[i:]
                nxt = data[i + 1]
                if nxt == ord("["):
                    # CSI sequence
                    j = i + 2
                    if j < n and data[j] == ord("<"):
                        k = j + 1
                        while k < n and data[k] not in (ord("M"), ord("m")):
                            k += 1
                        if k >= n:
                            return data[i:]
                        payload = data[j + 1:k].decode("ascii", "ignore")
                        final = chr(data[k])
                        parts = payload.split(";")
                        if len(parts) == 3:
                            try:
                                btn, x_val, y_val = int(parts[0]), int(parts[1]), int(parts[2])
                            except ValueError:
                                btn = None
                            if btn is not None and not (btn & 32):
                                if final == "M":
                                    if btn == 64:
                                        self.scroll_by(-3)
                                    elif btn == 65:
                                        self.scroll_by(3)
                                    elif (btn & 64) == 0 and (btn & 3) == 0:
                                        self._mouse_pressed = True
                                        if self.pixel_mouse:
                                            self._kitty_click_px(x_val, y_val, height_px, cell_h)
                                        else:
                                            self._kitty_click_px(x_val, (y_val - 0.5) * cell_h, height_px, cell_h)
                                elif final == "m" and (btn & 64) == 0 and (btn & 3) == 0:
                                    if not self._mouse_pressed:
                                        if self.pixel_mouse:
                                            self._kitty_click_px(x_val, y_val, height_px, cell_h)
                                        else:
                                            self._kitty_click_px(x_val, (y_val - 0.5) * cell_h, height_px, cell_h)
                                    else:
                                        self._mouse_pressed = False
                        i = k + 1
                        continue
                    # Standard CSI
                    k = j
                    while k < n and not (0x40 <= data[k] <= 0x7E):
                        k += 1
                    if k >= n:
                        return data[i:]
                    seq = data[j:k + 1].decode("ascii", "ignore")
                    if seq == "I":
                        self.focused = True
                        self.dirty = True
                    elif seq == "O":
                        self.focused = False
                        self.dirty = True
                    elif seq == "A":
                        self.handle_key(curses.KEY_UP)
                    elif seq == "B":
                        self.handle_key(curses.KEY_DOWN)
                    elif seq == "C":
                        self.handle_key(curses.KEY_RIGHT)
                    elif seq == "D":
                        self.handle_key(curses.KEY_LEFT)
                    elif seq == "H":
                        self.handle_key(curses.KEY_HOME)
                    elif seq == "F":
                        self.handle_key(curses.KEY_END)
                    elif seq == "5~":
                        self.handle_key(curses.KEY_PPAGE)
                    elif seq == "6~":
                        self.handle_key(curses.KEY_NPAGE)
                    i = k + 1
                    continue
                elif nxt == ord("]"):
                    # OSC reply arriving late (e.g. OSC 10/11)
                    end = data.find(b"\x07", i + 2)
                    end2 = data.find(b"\x1b\\", i + 2)
                    if end == -1 and end2 == -1:
                        return data[i:]
                    if end == -1 or (end2 != -1 and end2 < end):
                        body = data[i + 2:end2].decode("ascii", "ignore")
                        i = end2 + 2
                    else:
                        body = data[i + 2:end].decode("ascii", "ignore")
                        i = end + 1
                    if body.startswith("10;"):
                        rgb = self._parse_osc_rgb(body[3:])
                        if rgb and self.gfx_renderer:
                            self.theme_fg = rgb
                            self.gfx_renderer.set_theme(gfx.Theme.from_colors(self.theme_fg, self.theme_bg))
                            self.dirty = True
                    elif body.startswith("11;"):
                        rgb = self._parse_osc_rgb(body[3:])
                        if rgb and self.gfx_renderer:
                            self.theme_bg = rgb
                            self.gfx_renderer.set_theme(gfx.Theme.from_colors(self.theme_fg, self.theme_bg))
                            self.dirty = True
                    continue
                elif nxt == ord("_"):
                    end = data.find(b"\x1b\\", i + 2)
                    if end == -1:
                        return data[i:]
                    i = end + 2
                    continue
                else:
                    # Unknown escape pair; treat as bare Esc fallback
                    self.handle_key("\x1b")
                    i += 1
                    continue
            elif b in (0x0D, 0x0A):
                self.handle_key("\r")
            elif b == 0x09:
                self.handle_key("\t")
            elif b == 0x03:
                self.running = False
            elif b == 0x0E:
                self.handle_key("\x0e")
            elif b == 0x10:
                self.handle_key("\x10")
            elif b == 0x06:
                self.handle_key("\x06")
            elif b == 0x04:
                self.handle_key("\x04")
            elif b == 0x02:
                self.handle_key("\x02")
            elif b == 0x15:
                self.handle_key("\x15")
            elif 32 <= b < 127:
                self.handle_key(chr(b))
            i += 1
        return b""

    def run_kitty(self):
        """Run high-DPI Kitty Graphics mode. Returns False if unsupported (caller falls back to curses)."""
        if not gfx or not gfx.available():
            return False
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            return False
        fd_in = sys.stdin.fileno()
        fd_out = sys.stdout.fileno()
        old_attr = termios.tcgetattr(fd_in)
        tty.setraw(fd_in)
        try:
            kitty_ok = self._probe_kitty(fd_in, fd_out)
            if not kitty_ok and self.args.render != "kitty":
                termios.tcsetattr(fd_in, termios.TCSADRAIN, old_attr)
                return False

            self.gfx_renderer = gfx.SidebarRenderer(
                theme=gfx.Theme.from_colors(self.theme_fg, self.theme_bg),
                row_gap_px=self.row_gap_px,
            )
            self.gfx_active = True
            self.rebuild()

            mouse_enable = b"\x1b[?1000h\x1b[?1006h" + (b"\x1b[?1016h" if self.pixel_mouse else b"")
            os.write(fd_out, b"\x1b[?1049h\x1b[?25l\x1b[?1004h\x1b]2;File Tree\x07" + OSC_STATUS_SET.encode("ascii") + mouse_enable)

            def on_winch(signum, frame):
                self.dirty = True

            try:
                signal.signal(signal.SIGWINCH, on_winch)
            except (ValueError, OSError):
                pass

            self.watcher.start(self.target)
            pending = b""
            esc_deadline = None
            last_geom = None
            cols, rows, cw, ch = self._current_gfx_geometry(fd_out)
            try:
                while self.running:
                    self.drain()
                    now = time.time()
                    if self.retry_at is not None and now >= self.retry_at:
                        self.retry_at = None
                        self.watcher.start(self.target)
                    if now - self.last_refresh >= REFRESH_SECONDS:
                        self.last_refresh = now
                        if self.tree.refresh_changed():
                            self.rebuild()
                    if self.status and self.status[2] <= now:
                        self.status = None
                        self.dirty = True

                    geom = self._current_gfx_geometry(fd_out)
                    if geom != last_geom:
                        last_geom = geom
                        cols, rows, cw, ch = geom
                        self.dirty = True

                    if self.dirty:
                        w_px = max(32, cols * cw)
                        h_px = max(32, rows * ch)
                        frame = self.gfx_renderer.render_kitty_delta(
                            self, w_px, h_px, cols, rows, cell_h=ch, use_zlib=self.gfx_use_zlib
                        )
                        if frame:
                            os.write(fd_out, frame)
                        self.dirty = False

                    r, _, _ = select.select([fd_in], [], [], 0.05)
                    if r:
                        chunks = []
                        while True:
                            chunk = os.read(fd_in, 4096)
                            if not chunk:
                                break
                            chunks.append(chunk)
                            # Coalesce rapid scroll/key events already queued in the PTY
                            r2, _, _ = select.select([fd_in], [], [], 0.0)
                            if not r2:
                                break
                        if not chunks:
                            break
                        pending = self._parse_kitty_input(pending + b"".join(chunks), rows * ch, ch)
                        esc_deadline = (time.time() + 0.03) if pending == b"\x1b" else None
                    elif pending == b"\x1b" and esc_deadline is not None and time.time() >= esc_deadline:
                        pending = b""
                        esc_deadline = None
                        self.handle_key("\x1b")
            finally:
                self.gfx_active = False
                self.watcher.stop()
                os.write(fd_out, b"\x1b_Ga=d,d=A,q=2\x1b\\\x1b[?1016l\x1b[?1006l\x1b[?1000l\x1b[?1004l\x1b[?25h\x1b[?1049l" + OSC_STATUS_CLEAR.encode("ascii"))
        finally:
            try:
                termios.tcsetattr(fd_in, termios.TCSADRAIN, old_attr)
            except Exception:
                pass
        return True


def parse_args(argv):
    p = argparse.ArgumentParser(description="File tree sidebar for Rex")
    p.add_argument("--session", default=os.environ.get("REX_SESSION", ""))
    p.add_argument("--target", default="", help="terminal block to follow")
    p.add_argument("--watch", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "watch.lua"))
    p.add_argument("--label", default="File Tree")
    p.add_argument("--cwd", default=None, help="directory to show until the watcher reports")
    p.add_argument("--open-mode", default="preview", choices=["preview", "split", "split-below", "tab", "system"])
    p.add_argument("--width-px", type=int, default=500, help="target sidebar width in pixels (0 disables)")
    p.add_argument("--row-gap", type=int, default=1, help="blank rows between items (text fallback)")
    p.add_argument("--row-gap-px", type=int, default=4, help="pixel gap between items (kitty graphics mode)")
    p.add_argument("--render", default="auto", choices=["auto", "kitty", "text"], help="rendering backend")
    p.add_argument("--editor", default=None)
    p.add_argument("--leaf", default=None, help="path of the leaf viewer command")
    p.add_argument("--preview", default=None, help="path of the standalone preview helper")
    p.add_argument("--preview-socket", default=None, help="unix socket path for the standalone preview helper")
    p.add_argument("--rex", default=None, help="path of the rex command")
    p.add_argument("--show-hidden", action="store_true")
    p.add_argument("--no-follow-focus", action="store_true")
    p.add_argument("--no-reuse-editor", action="store_true")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if not args.session and os.environ.get("REX_BLOCK"):
        args.session = os.environ["REX_BLOCK"]  # a block ID also names its session
    locale.setlocale(locale.LC_ALL, "")
    os.environ.setdefault("ESCDELAY", "25")
    app = App(args)

    def stop(signum, frame):
        raise SystemExit(0)

    for sig in (signal.SIGTERM, signal.SIGHUP):
        try:
            signal.signal(sig, stop)
        except (ValueError, OSError):
            pass
    try:
        if args.render != "text" and gfx is not None and gfx.available():
            if app.run_kitty():
                return 0
        curses.wrapper(app.run)
    except KeyboardInterrupt:
        pass
    finally:
        app.watcher.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
