import json
import os
import pty
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "filetree"))

import sidebar  # noqa: E402
import lucide_icons  # noqa: E402
import gfx  # noqa: E402


class FakeScreen(object):
    def __init__(self, height=24, width=40):
        self.height = height
        self.width = width

    def getmaxyx(self):
        return self.height, self.width


def make_app(cwd, open_mode="preview", editor=None, leaf="/nonexistent/leaf",
             preview="/nonexistent/preview", preview_socket=None,
             show_hidden=False, no_reuse_editor=False):
    argv = [
        "--session", "test-session",
        "--target", "block:target-1",
        "--cwd", cwd,
        "--open-mode", open_mode,
        "--rex", "/nonexistent/rex",
    ]
    if editor:
        argv += ["--editor", editor]
    if leaf:
        argv += ["--leaf", leaf]
    if preview:
        argv += ["--preview", preview]
    if preview_socket:
        argv += ["--preview-socket", preview_socket]
    if show_hidden:
        argv += ["--show-hidden"]
    if no_reuse_editor:
        argv += ["--no-reuse-editor"]
    args = sidebar.parse_args(argv)
    app = sidebar.App(args)
    app.screen = FakeScreen(height=10, width=40)
    app.rebuild()
    return app


class TextHelperTests(unittest.TestCase):
    def test_cjk_display_width_and_fit(self):
        self.assertEqual(sidebar.display_width("abc"), 3)
        self.assertEqual(sidebar.display_width("中文a"), 5)
        self.assertEqual(sidebar.fit("中文测试文件.txt", 8), "中文测…")
        self.assertEqual(sidebar.fit("short", 10), "short")
        self.assertEqual(sidebar.fit_left("/Users/test/中文目录/file.py", 12), "…录/file.py")

    def test_clean_replaces_control_and_surrogates(self):
        self.assertEqual(sidebar.clean("a\x1b[31m\x7fb\ud800c\udfffd"), "a?[31m?b?c?d")


class IconTests(unittest.TestCase):
    def test_icon_categories_and_widths(self):
        cases = [
            (sidebar.Node("/x/d", "d", True), False, sidebar.ICON_DIR_CLOSED),
            (sidebar.Node("/x/d", "d", True), True, sidebar.ICON_DIR_OPEN),
            (sidebar.Node("/x/a.png", "a.png", False), False, sidebar.ICON_IMAGE),
            (sidebar.Node("/x/a.svg", "a.svg", False), False, sidebar.ICON_DESIGN),
            (sidebar.Node("/x/a.pdf", "a.pdf", False), False, sidebar.ICON_PDF),
            (sidebar.Node("/x/a.epub", "a.epub", False), False, sidebar.ICON_BOOK),
            (sidebar.Node("/x/a.xlsx", "a.xlsx", False), False, sidebar.ICON_SHEET),
            (sidebar.Node("/x/a.pptx", "a.pptx", False), False, sidebar.ICON_SLIDE),
            (sidebar.Node("/x/a.docx", "a.docx", False), False, sidebar.ICON_DOC),
            (sidebar.Node("/x/README.md", "README.md", False), False, sidebar.ICON_TEXT),
            (sidebar.Node("/x/index.html", "index.html", False), False, sidebar.ICON_HTML),
            (sidebar.Node("/x/main.py", "main.py", False), False, sidebar.ICON_CODE),
            (sidebar.Node("/x/Makefile", "Makefile", False), False, sidebar.ICON_SCRIPT),
            (sidebar.Node("/x/config.yaml", "config.yaml", False), False, sidebar.ICON_CONFIG),
            (sidebar.Node("/x/Cargo.lock", "Cargo.lock", False), False, sidebar.ICON_LOCK),
            (sidebar.Node("/x/app.zip", "app.zip", False), False, sidebar.ICON_ARCHIVE),
            (sidebar.Node("/x/song.mp3", "song.mp3", False), False, sidebar.ICON_AUDIO),
            (sidebar.Node("/x/clip.mp4", "clip.mp4", False), False, sidebar.ICON_VIDEO),
            (sidebar.Node("/x/data.sqlite", "data.sqlite", False), False, sidebar.ICON_DB),
            (sidebar.Node("/x/font.ttf", "font.ttf", False), False, sidebar.ICON_FONT),
            (sidebar.Node("/x/model.glb", "model.glb", False), False, sidebar.ICON_MODEL3D),
            (sidebar.Node("/x/bad", "bad", False, is_link=True, broken=True), False, sidebar.ICON_LINK),
            (sidebar.Node("/x/unknown.xyz", "unknown.xyz", False), False, sidebar.ICON_FILE),
        ]
        for node, expanded, expected in cases:
            icon = sidebar.icon_for(node, expanded=expanded)
            self.assertEqual(icon, expected, node.name)
            self.assertEqual(len(icon), 1, node.name)
            self.assertEqual(sidebar.display_width(icon), 1, node.name)
            self.assertIn(icon, sidebar.ICON_COLOR, node.name)


class LucideAndGfxTests(unittest.TestCase):
    def test_all_lucide_icons_parse(self):
        self.assertGreaterEqual(len(lucide_icons.ICONS), 20)
        self.assertIn("list-tree", lucide_icons.ICONS)
        for name in lucide_icons.ICONS:
            ops = lucide_icons.get_icon_ops(name)
            self.assertTrue(ops, f"empty ops for {name}")
        tree_ops = lucide_icons.get_icon_ops("list-tree")
        self.assertTrue(all(op[0] == "path" for op in tree_ops))

    def test_lucide_mapping(self):
        cases = [
            (sidebar.Node("/x/d", "d", True), False, ("folder", "folder")),
            (sidebar.Node("/x/d", "d", True), True, ("folder-open", "folder")),
            (sidebar.Node("/x/a.png", "a.png", False), False, ("image", "image")),
            (sidebar.Node("/x/a.svg", "a.svg", False), False, ("palette", "image")),
            (sidebar.Node("/x/a.pdf", "a.pdf", False), False, ("file-text", "pdf")),
            (sidebar.Node("/x/a.xlsx", "a.xlsx", False), False, ("file-spreadsheet", "sheet")),
            (sidebar.Node("/x/a.docx", "a.docx", False), False, ("file-text", "doc")),
            (sidebar.Node("/x/a.pptx", "a.pptx", False), False, ("presentation", "slide")),
            (sidebar.Node("/x/README.md", "README.md", False), False, ("file-text", "text")),
            (sidebar.Node("/x/index.html", "index.html", False), False, ("globe", "html")),
            (sidebar.Node("/x/main.py", "main.py", False), False, ("file-code", "code")),
            (sidebar.Node("/x/Makefile", "Makefile", False), False, ("terminal", "sheet")),
            (sidebar.Node("/x/data.json", "data.json", False), False, ("file-json", "config")),
            (sidebar.Node("/x/config.yaml", "config.yaml", False), False, ("file-cog", "config")),
            (sidebar.Node("/x/Cargo.lock", "Cargo.lock", False), False, ("lock", "config")),
            (sidebar.Node("/x/app.zip", "app.zip", False), False, ("file-archive", "archive")),
            (sidebar.Node("/x/song.mp3", "song.mp3", False), False, ("file-audio", "image")),
            (sidebar.Node("/x/clip.mp4", "clip.mp4", False), False, ("file-video", "image")),
            (sidebar.Node("/x/data.db", "data.db", False), False, ("database", "code")),
            (sidebar.Node("/x/font.ttf", "font.ttf", False), False, ("type", "text")),
            (sidebar.Node("/x/model.glb", "model.glb", False), False, ("box", "code")),
            (sidebar.Node("/x/bad", "bad", False, is_link=True, broken=True), False, ("link-2", "error")),
            (sidebar.Node("/x/unknown.xyz", "unknown.xyz", False), False, ("file", "text")),
        ]
        for node, expanded, expected in cases:
            self.assertEqual(lucide_icons.lucide_icon_for(node, expanded=expanded), expected, node.name)

    def test_layout_metrics_4px_gap_and_hit_testing(self):
        m = gfx.LayoutMetrics(scale=2.0, row_gap_px=4)
        self.assertEqual(m.icon_size, 14.0)
        self.assertEqual(m.icon_stroke, 1.0)
        self.assertEqual(m.row_gap, 4.0)
        top_px = m.body_top_pt * 2.0
        # Inside row 0
        self.assertEqual(m.row_at_y_px(top_px + 20, 900, 0, 10), 0)
        # Inside the 4px gap between row 0 (24pt) and row 1 (28pt)
        self.assertIsNone(m.row_at_y_px(top_px + 25.5 * 2.0, 900, 0, 10))
        # Inside row 1
        self.assertEqual(m.row_at_y_px(top_px + 30.0 * 2.0, 900, 0, 10), 1)

    @unittest.skipUnless(gfx.available(), "CoreGraphics unavailable")
    def test_render_rgba_and_kitty_encode(self):
        tmp = tempfile.mkdtemp(prefix="rex-ft-gfx-")
        self.addCleanup(shutil.rmtree, tmp, True)
        os.makedirs(os.path.join(tmp, "sub_dir"))
        with open(os.path.join(tmp, "sub_dir", "main.py"), "w", encoding="utf-8") as f:
            f.write("print(1)\n")
        with open(os.path.join(tmp, "report.pdf"), "w", encoding="utf-8") as f:
            f.write("%PDF-1.4\n")
        app = make_app(tmp)
        app.tree.expand(app.rows[0].node)
        app.rebuild()

        renderer = gfx.SidebarRenderer(theme=gfx.Theme.from_colors(), row_gap_px=4)
        # Verify RGBA byte order with a solid red rect
        import ctypes
        buf = (ctypes.c_ubyte * (4 * 4 * 4))()
        ctx = gfx._cg.CGBitmapContextCreate(buf, 4, 4, 8, 16, renderer._cs, 1)
        renderer._fill_rect(ctx, 0, 0, 4, 4, (1.0, 0.0, 0.0, 1.0))
        gfx._cg.CGContextRelease(ctx)
        self.assertEqual(bytes(buf[:4]), b"\xff\x00\x00\xff")

        # Verify file icons/names are shifted 15px left vs directory icons/names
        icon_calls = []
        orig_draw_lucide = renderer._draw_lucide
        def track_lucide(ctx, name, x, y, size_px, stroke_px, rgba):
            icon_calls.append((name, x, y))
            return orig_draw_lucide(ctx, name, x, y, size_px, stroke_px, rgba)
        renderer._draw_lucide = track_lucide
        text_calls = []
        orig_draw_text = renderer._draw_text
        def track_text(ctx, text, x, y_center, font, rgba, max_width=None, align="left", left_ellipsis=False):
            text_calls.append((text, x, y_center))
            return orig_draw_text(ctx, text, x, y_center, font, rgba, max_width=max_width, align=align, left_ellipsis=left_ellipsis)
        renderer._draw_text = track_text

        rgba, w, h = renderer.render(app, 500, 900, cell_h=28)
        self.assertEqual((w, h, len(rgba)), (500, 900, 500 * 900 * 4))
        self.assertGreater(len(set(rgba[:40000])), 2)

        # Header uses list-tree logo
        self.assertEqual(icon_calls[0][0], "list-tree")
        # At scale=2.0: pad_x=12pt(24px); dir icon_x=28pt(56px), dir name_x=49pt(98px);
        # root file icon_x=13pt(26px), root file name_x=34pt(68px) -> 15pt(30px) left of dir!
        dir_x = next(x for t, x, _ in text_calls if t == "sub_dir")
        root_file_x = next(x for t, x, _ in text_calls if t == "report.pdf")
        nested_file_x = next(x for t, x, _ in text_calls if t == "main.py")
        self.assertAlmostEqual(dir_x - root_file_x, 15.0 * 2.0, places=3)
        self.assertAlmostEqual(nested_file_x - root_file_x, 16.0 * 2.0, places=3)

        # Light theme renders cleanly too
        renderer.set_theme(gfx.Theme.from_colors(bg_rgb=(0.97, 0.97, 0.96)))
        rgba_light, wl, hl = renderer.render(app, 500, 900, cell_h=28)
        self.assertEqual((wl, hl, len(rgba_light)), (500, 900, 500 * 900 * 4))

        encoded = gfx.encode_kitty_frame(rgba, w, h, 35, 32, use_zlib=True)
        self.assertTrue(encoded.startswith(b"\x1b[?2026h\x1b[H\x1b_Ga=T,"))
        self.assertIn(b"o=z", encoded)
        self.assertTrue(encoded.endswith(b"\x1b[?2026l"))

    @unittest.skipUnless(gfx.available(), "CoreGraphics unavailable")
    def test_render_kitty_delta_skips_unchanged_and_minimizes_move(self):
        tmp = tempfile.mkdtemp(prefix="rex-ft-delta-")
        self.addCleanup(shutil.rmtree, tmp, True)
        for i in range(30):
            with open(os.path.join(tmp, "item_%02d.py" % i), "w", encoding="utf-8") as f:
                f.write("x\n")
        app = make_app(tmp)
        app.focused = True
        renderer = gfx.SidebarRenderer(theme=gfx.Theme.from_colors(), row_gap_px=4)

        full = renderer.render_kitty_delta(app, 1000, 1400, 71, 50, cell_h=28, use_zlib=True)
        self.assertTrue(full.startswith(b"\x1b[?2026h\x1b_Ga=d,d=A,q=2\x1b\\"))
        self.assertTrue(full.endswith(b"\x1b[?2026l"))

        # Unchanged frame sends 0 bytes!
        noop = renderer.render_kitty_delta(app, 1000, 1400, 71, 50, cell_h=28, use_zlib=True)
        self.assertEqual(noop, b"")

        # Moving selection by 1 row sends only 1-2 dirty bands (much smaller than full frame)
        app.selected = 1
        delta = renderer.render_kitty_delta(app, 1000, 1400, 71, 50, cell_h=28, use_zlib=True)
        self.assertTrue(delta.startswith(b"\x1b[?2026h"))
        self.assertNotIn(b"a=d,d=A", delta)
        self.assertLess(len(delta), len(full) * 0.25)


class TreeModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rex-ft-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _touch(self, *parts, data=b"hello"):
        path = os.path.join(self.tmp, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_sort_and_hidden_toggle(self):
        os.makedirs(os.path.join(self.tmp, "b_dir"))
        os.makedirs(os.path.join(self.tmp, "A_dir"))
        os.makedirs(os.path.join(self.tmp, ".hidden_dir"))
        self._touch("z.txt")
        self._touch("a.txt")
        self._touch(".dotfile")

        tree = sidebar.Tree(self.tmp, show_hidden=False)
        names = [r.node.name for r in tree.rows()]
        self.assertEqual(names, ["A_dir", "b_dir", "a.txt", "z.txt"])

        tree.show_hidden = True
        tree.reload_all()
        names = [r.node.name for r in tree.rows()]
        self.assertEqual(names, [".hidden_dir", "A_dir", "b_dir", ".dotfile", "a.txt", "z.txt"])

    def test_expand_collapse_and_preserve_state(self):
        sub = os.path.join(self.tmp, "sub")
        nested = os.path.join(sub, "nested")
        os.makedirs(nested)
        self._touch("sub", "nested", "leaf.txt")
        self._touch("root.txt")

        tree = sidebar.Tree(self.tmp)
        sub_node = tree.rows()[0].node
        tree.toggle(sub_node)
        self.assertTrue(tree.is_expanded(sub_node))
        self.assertEqual([r.node.name for r in tree.rows()], ["sub", "nested", "root.txt"])

        nested_node = tree.rows()[1].node
        tree.expand(nested_node)
        self.assertEqual([r.node.name for r in tree.rows()], ["sub", "nested", "leaf.txt", "root.txt"])

        tree.reload_all()
        self.assertEqual([r.node.name for r in tree.rows()], ["sub", "nested", "leaf.txt", "root.txt"])

        self._touch("sub", "new.txt")
        self.assertTrue(tree.refresh_changed())
        self.assertIn("new.txt", [r.node.name for r in tree.rows()])

        tree.collapse(sub_node)
        self.assertEqual([r.node.name for r in tree.rows()], ["sub", "root.txt"])

        tree.expand(sub_node)
        tree.collapse_all()
        self.assertEqual([r.node.name for r in tree.rows()], ["sub", "root.txt"])

    def test_missing_root_and_recovery(self):
        missing = os.path.join(self.tmp, "does-not-exist")
        tree = sidebar.Tree(missing)
        self.assertEqual(tree.root.error, "目录不存在或已被删除")
        self.assertEqual(tree.rows(), [])

        os.makedirs(missing)
        with open(os.path.join(missing, "back.txt"), "w", encoding="utf-8") as f:
            f.write("ok")
        self.assertTrue(tree.refresh_changed())
        self.assertIsNone(tree.root.error)
        self.assertEqual([r.node.name for r in tree.rows()], ["back.txt"])

    def test_permission_denied_root_and_recovery(self):
        locked = os.path.join(self.tmp, "locked")
        os.makedirs(locked)
        with open(os.path.join(locked, "secret.txt"), "w", encoding="utf-8") as f:
            f.write("secret")
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o755)

        if os.geteuid() == 0:
            self.skipTest("running as root bypasses chmod 000")

        tree = sidebar.Tree(locked)
        self.assertEqual(tree.root.error, "无权限访问")
        self.assertEqual(tree.rows(), [])

        os.chmod(locked, 0o755)
        self.assertTrue(tree.refresh_changed())
        self.assertIsNone(tree.root.error)
        self.assertEqual([r.node.name for r in tree.rows()], ["secret.txt"])

    def test_permission_denied_subdir_inline_error(self):
        locked = os.path.join(self.tmp, "noperm")
        os.makedirs(locked)
        self._touch("sibling.txt")
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o755)

        if os.geteuid() == 0:
            self.skipTest("running as root bypasses chmod 000")

        tree = sidebar.Tree(self.tmp)
        noperm_node = tree.rows()[0].node
        tree.expand(noperm_node)
        rows = tree.rows()
        self.assertEqual([r.kind for r in rows], ["node", "error", "node"])
        self.assertEqual(rows[1].text, "无权限访问")
        self.assertEqual(rows[2].node.name, "sibling.txt")

    def test_empty_subdir_row(self):
        os.makedirs(os.path.join(self.tmp, "empty_dir"))
        tree = sidebar.Tree(self.tmp)
        tree.expand(tree.rows()[0].node)
        rows = tree.rows()
        self.assertEqual([(r.kind, r.text) for r in rows], [("node", ""), ("empty", "（空）")])

    def test_symlinks_broken_and_dir(self):
        real_dir = os.path.join(self.tmp, "real_dir")
        os.makedirs(real_dir)
        os.symlink(real_dir, os.path.join(self.tmp, "dir_link"))
        os.symlink(os.path.join(self.tmp, "missing_target"), os.path.join(self.tmp, "bad_link"))

        tree = sidebar.Tree(self.tmp)
        by_name = {r.node.name: r.node for r in tree.rows()}
        self.assertTrue(by_name["dir_link"].is_dir)
        self.assertTrue(by_name["dir_link"].is_link)
        self.assertFalse(by_name["dir_link"].broken)
        self.assertFalse(by_name["bad_link"].is_dir)
        self.assertTrue(by_name["bad_link"].is_link)
        self.assertTrue(by_name["bad_link"].broken)

    def test_max_entries_summary_row(self):
        for i in range(6):
            self._touch("file_%d.txt" % i)
        with mock.patch.object(sidebar, "MAX_ENTRIES", 3):
            tree = sidebar.Tree(self.tmp)
            rows = tree.rows()
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[-1].kind, "more")
        self.assertIn("3", rows[-1].text)


class AppInteractionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rex-ft-app-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _touch(self, name, data=b"hello\n"):
        path = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_open_file_error_cases_and_fifo(self):
        app = make_app(self.tmp, editor="vim")
        # Missing file
        missing_node = sidebar.Node(os.path.join(self.tmp, "gone.txt"), "gone.txt", False)
        app.open_file(missing_node)
        self.assertTrue(app.status[1])
        self.assertIn("目录不存在或已被删除", app.status[0])

        # Broken symlink
        bad = os.path.join(self.tmp, "broken_link")
        os.symlink(os.path.join(self.tmp, "nowhere"), bad)
        bad_node = sidebar.Node(bad, "broken_link", False, is_link=True, broken=True)
        app.open_file(bad_node)
        self.assertTrue(app.status[1])
        self.assertIn("broken_link", app.status[0])

        # Unreadable file
        if os.geteuid() != 0:
            secret = self._touch("unreadable.txt")
            os.chmod(secret, 0)
            self.addCleanup(os.chmod, secret, 0o644)
            sec_node = sidebar.Node(secret, "unreadable.txt", False)
            app.open_file(sec_node)
            self.assertTrue(app.status[1])
            self.assertIn("无权限读取", app.status[0])

        # FIFO special file must NOT block
        fifo = os.path.join(self.tmp, "pipe")
        os.mkfifo(fifo)
        fifo_node = sidebar.Node(fifo, "pipe", False)
        t0 = time.time()
        app.open_file(fifo_node)
        self.assertLess(time.time() - t0, 1.0)
        self.assertTrue(app.status[1])
        self.assertIn("无法打开特殊文件", app.status[0])

    def test_extract_new_block_id_skips_anchor_id(self):
        out = json.dumps({
            "anchor_id": "block:00000000-anchor",
            "block_ids": ["block:11111111-newpane"],
            "split_ids": ["split:22222222"],
            "revision": 3,
        })
        self.assertEqual(sidebar._extract_new_block_id(out), "block:11111111-newpane")
        self.assertIsNone(sidebar._extract_new_block_id("not json"))

    def test_open_file_text_vs_binary_and_reuse(self):
        text_path = self._touch("notes.md", b"hi\n")
        bin_path = self._touch("blob.bin", b"\x00\x01\x02binary")
        html_path = self._touch("index.html", b"<h1>hi</h1>\n")
        app = make_app(self.tmp, open_mode="split", editor="nvim")
        app.rex.binary = "/fake/rex"

        calls = []
        app.rex.background = lambda fn, *a: fn(*a)

        def fake_run(args, timeout=15):
            calls.append(args)
            if args[0] == "split":
                # Include anchor_id before block_ids just like real `rex split --json`
                return True, json.dumps({
                    "anchor_id": "block:target-1",
                    "block_ids": ["block:12345678-1234"],
                }), ""
            if args[:2] == ["block", "call"] and args[-1] == "process":
                return True, json.dumps({"foreground": {"name": "nvim"}}), ""
            return True, "", ""

        app.rex.run = fake_run

        # HTML opens directly in system browser, no Rex pane created
        local_calls = []
        app._run_local = lambda argv, timeout=30: (local_calls.append(argv) or True, "")
        app.open_file(sidebar.Node(html_path, "index.html", False), focus_opened=False)
        self.assertEqual(calls, [])
        self.assertEqual(len(local_calls), 1)
        self.assertEqual(local_calls[0][-1], html_path)

        # Text file opens via split with --focus=false on mouse click and extracts block_ids[0]
        text_node = sidebar.Node(text_path, "notes.md", False)
        app.open_file(text_node, focus_opened=False)
        self.assertEqual(calls[0][0], "split")
        self.assertIn("--focus=false", calls[0])
        self.assertEqual(app.editor_block, "block:12345678-1234")

        # Second text file reuses existing nvim pane and relabels it without stealing focus
        calls.clear()
        other = self._touch("other.md", b"more\n")
        app.open_file(sidebar.Node(other, "other.md", False), focus_opened=False)
        self.assertEqual(calls[0][-1], "process")
        self.assertEqual(calls[1][-2], "write")
        self.assertEqual(calls[2][:3], ["api", "call", "session.set_block_label"])
        self.assertEqual(len(calls), 3)

        # Keyboard activation (focus_opened=True) focuses the reused pane
        calls.clear()
        app.open_file(sidebar.Node(other, "other.md", False), focus_opened=True)
        self.assertEqual(calls[-1][0], "focus")

        # Non-vim foreground replaces editor pane via split + block close
        calls.clear()
        def fake_run_shell(args, timeout=15):
            calls.append(args)
            if args[:2] == ["block", "call"] and args[-1] == "process":
                return True, json.dumps({"foreground": {"name": "zsh"}}), ""
            return True, json.dumps({
                "anchor_id": "block:12345678-1234",
                "block_ids": ["block:99999999-9999"],
            }), ""

        app.rex.run = fake_run_shell
        app.open_file(text_node, focus_opened=False)
        self.assertEqual(calls[0][-1], "process")
        self.assertEqual(calls[1][0], "split")
        self.assertEqual(calls[2][:3], ["block", "close", "-s"])
        self.assertEqual(calls[2][-1], "block:12345678-1234")
        self.assertEqual(app.editor_block, "block:99999999-9999")

        # Binary file (.bin) opens with local OS opener, NOT `rex open`
        calls.clear()
        local_calls.clear()
        app.open_file(sidebar.Node(bin_path, "blob.bin", False))
        self.assertEqual(calls, [])
        self.assertEqual(len(local_calls), 1)
        self.assertEqual(local_calls[0][-1], bin_path)

    def test_open_file_leaf_viewer_and_replace_and_system_fallback(self):
        pdf1 = self._touch("report1.pdf", b"%PDF-1.4\n")
        pdf2 = self._touch("report2.pdf", b"%PDF-1.4\n")
        png1 = self._touch("pic1.png", b"\x89PNG\r\n\x1a\n")
        png2 = self._touch("pic2.png", b"\x89PNG\r\n\x1a\n")
        xls_path = self._touch("sheet.xls", b"\xd0\xcf\x11\xe0")
        app = make_app(self.tmp, open_mode="split", editor="nvim")
        app.rex.binary = "/fake/rex"
        app.leaf_bin = "/fake/leaf"
        app.rex.background = lambda fn, *a: fn(*a)

        calls = []
        seq = [0]

        def fake_run(args, timeout=15):
            calls.append(args)
            if args[0] == "split":
                seq[0] += 1
                anchor = args[args.index("-b") + 1]
                return True, json.dumps({
                    "anchor_id": anchor,
                    "block_ids": ["block:aaaaaaaa-000%d" % seq[0]],
                }), ""
            if args[:2] == ["block", "call"] and args[-1] == "process":
                return True, json.dumps({"foreground": {"name": "leaf"}}), ""
            return True, "", ""

        app.rex.run = fake_run

        # First PDF opens leaf in a new split with --focus=false
        app.open_file(sidebar.Node(pdf1, "report1.pdf", False), focus_opened=False)
        self.assertEqual(calls[0][0], "split")
        self.assertIn("--focus=false", calls[0])
        self.assertEqual(calls[0][-3:], ["/fake/leaf", "open", pdf1])
        self.assertEqual(app.viewer_blocks["pdf"], "block:aaaaaaaa-0001")

        # Second PDF replaces the SAME "pdf" pane in place
        calls.clear()
        app.open_file(sidebar.Node(pdf2, "report2.pdf", False), focus_opened=False)
        self.assertEqual(calls[0][-1], "process")
        self.assertEqual(calls[1][0], "split")
        self.assertEqual(calls[1][4], "block:aaaaaaaa-0001")
        self.assertEqual(calls[1][-3:], ["/fake/leaf", "open", pdf2])
        self.assertEqual(calls[2][:3], ["block", "close", "-s"])
        self.assertEqual(calls[2][-1], "block:aaaaaaaa-0001")
        self.assertEqual(app.viewer_blocks["pdf"], "block:aaaaaaaa-0002")

        # First PNG opens its own "image" pane (different document type)
        calls.clear()
        app.open_file(sidebar.Node(png1, "pic1.png", False), focus_opened=False)
        self.assertEqual(calls[0][0], "split")
        self.assertEqual(app.viewer_blocks["image"], "block:aaaaaaaa-0003")

        # Second PNG replaces the SAME "image" pane, leaving "pdf" pane untouched
        calls.clear()
        app.open_file(sidebar.Node(png2, "pic2.png", False), focus_opened=False)
        self.assertEqual(calls[1][4], "block:aaaaaaaa-0003")
        self.assertEqual(calls[2][-1], "block:aaaaaaaa-0003")
        self.assertEqual(app.viewer_blocks["image"], "block:aaaaaaaa-0004")
        self.assertEqual(app.viewer_blocks["pdf"], "block:aaaaaaaa-0002")

        # Explicit system=True always uses local OS opener, never rex open
        calls.clear()
        local_calls = []
        app._run_local = lambda argv, timeout=30: (local_calls.append(argv) or True, "")
        app.open_file(sidebar.Node(xls_path, "sheet.xls", False), system=True)
        self.assertEqual(calls, [])
        self.assertEqual(len(local_calls), 1)
        self.assertEqual(local_calls[0][-1], xls_path)

        # Without leaf binary, .pdf/.png/.xls fall back to local OS opener, never rex open
        app.leaf_bin = None
        for p, n in ((pdf1, "report1.pdf"), (png1, "pic1.png"), (xls_path, "sheet.xls")):
            calls.clear()
            local_calls.clear()
            app.open_file(sidebar.Node(p, n, False))
            self.assertEqual(calls, [])
            self.assertEqual(len(local_calls), 1)
            self.assertEqual(local_calls[0][-1], p)

    def test_sgr_mouse_click_and_wheel(self):
        os.makedirs(os.path.join(self.tmp, "alpha"))
        self._touch("alpha/inside.txt")
        for i in range(20):
            self._touch("f_%02d.txt" % i)
        app = make_app(self.tmp, editor="vim")
        app.screen = FakeScreen(height=16, width=40)  # body_height=11 -> stride=2 (row_gap=1)
        app.open_file = mock.Mock()
        self.assertEqual(app.body_top, 3)
        self.assertEqual(app.row_stride(), 2)

        # Release WITHOUT prior press recovers a swallowed focus-click (toggles once)
        app.handle_sgr_mouse(0, 2, app.body_top, "m")
        self.assertTrue(app.tree.is_expanded(app.rows[0].node))

        # Press + release triggers ONLY once (collapses back, does not double-toggle)
        app.handle_sgr_mouse(0, 2, app.body_top, "M")
        app.handle_sgr_mouse(0, 2, app.body_top, "m")
        self.assertFalse(app.tree.is_expanded(app.rows[0].node))

        # Left click directory row (y=body_top) expands it
        app.handle_sgr_mouse(0, 2, app.body_top, "M")
        app.handle_sgr_mouse(0, 2, app.body_top, "m")
        self.assertTrue(app.tree.is_expanded(app.rows[0].node))
        self.assertEqual(app.rows[1].node.name, "inside.txt")

        # Left click spacer row (y=body_top+1) is ignored
        app.handle_sgr_mouse(0, 2, app.body_top + 1, "M")
        app.handle_sgr_mouse(0, 2, app.body_top + 1, "m")
        self.assertTrue(app.tree.is_expanded(app.rows[0].node))
        app.open_file.assert_not_called()

        # Left click child file row (y=body_top+2) opens it without stealing focus
        app.handle_sgr_mouse(0, 2, app.body_top + 2, "M")
        app.handle_sgr_mouse(0, 2, app.body_top + 2, "m")
        app.open_file.assert_called_once()
        self.assertEqual(app.open_file.call_args[0][0].name, "inside.txt")
        self.assertFalse(app.open_file.call_args[1]["focus_opened"])

        # Left click directory again collapses it
        app.handle_sgr_mouse(0, 2, app.body_top, "M")
        self.assertFalse(app.tree.is_expanded(app.rows[0].node))

        # Wheel down / up scroll
        app.handle_sgr_mouse(65, 2, app.body_top, "M")
        self.assertEqual(app.scroll, 3)
        app.handle_sgr_mouse(64, 2, app.body_top, "M")
        self.assertEqual(app.scroll, 0)

    def test_on_watch_states(self):
        other = tempfile.mkdtemp(prefix="rex-ft-other-")
        self.addCleanup(shutil.rmtree, other, True)
        with open(os.path.join(other, "moved.txt"), "w", encoding="utf-8") as f:
            f.write("x")

        app = make_app(self.tmp)
        app.on_watch({"type": "state", "target": "block:t2", "cwd": other, "error": None})
        self.assertEqual(app.target, "block:t2")
        self.assertEqual(app.tree.root.path, os.path.abspath(other))
        self.assertEqual([r.node.name for r in app.rows], ["moved.txt"])
        self.assertIsNone(app.notice)

        app.on_watch({"type": "state", "target": None, "cwd": None, "error": "no_terminal"})
        self.assertEqual(app.notice, "窗口中没有可跟随的终端")

        app.on_watch({"type": "closed"})
        self.assertFalse(app.running)

    def test_default_open_mode_is_preview_no_rex_pane(self):
        files = {
            "app.py": b"print('hi')\n",
            "README.md": b"# Hello\n",
            "doc.pdf": b"%PDF-1.4\n",
            "pic.png": b"\x89PNG\r\n\x1a\n",
            "sheet.xlsx": b"PK\x03\x04",
            "data.bin": b"\x00\x01\x02",
        }
        paths = {name: self._touch(name, data) for name, data in files.items()}
        html_path = self._touch("page.html", b"<h1>hi</h1>\n")

        args = sidebar.parse_args(["--cwd", self.tmp, "--rex", "/nonexistent/rex"])
        self.assertEqual(args.open_mode, "preview")

        app = make_app(self.tmp)
        app.rex.binary = "/fake/rex"
        app.rex.background = lambda fn, *a: fn(*a)
        rex_calls = []
        app.rex.run = lambda argv, timeout=15: (rex_calls.append(argv) or True, "", "")
        preview_calls = []
        system_calls = []
        app._open_preview = lambda p: preview_calls.append(p)
        app._open_system = lambda p: system_calls.append(p)

        for name, p in paths.items():
            app.open_file(sidebar.Node(p, name, False), focus_opened=False)
        self.assertEqual(rex_calls, [])
        self.assertEqual(system_calls, [])
        self.assertEqual(preview_calls, [paths[n] for n in files])

        app.open_file(sidebar.Node(html_path, "page.html", False), focus_opened=False)
        self.assertEqual(rex_calls, [])
        self.assertEqual(system_calls, [html_path])

    def test_preview_ipc_reuses_daemon_and_spawns_when_absent(self):
        import socket as _socket
        import threading as _threading

        sock_path = os.path.join(self.tmp, "preview.sock")
        sample = self._touch("note.md", b"# Test\n")
        fake_bin = self._touch("fake-preview", b"#!/bin/sh\nexit 0\n")
        os.chmod(fake_bin, 0o755)

        app = make_app(self.tmp, preview=fake_bin, preview_socket=sock_path)

        # Case 1: no daemon running -> spawns helper with --socket and --file
        with mock.patch("sidebar.subprocess.Popen") as popen_mock:
            app._open_preview(sample)
            popen_mock.assert_called_once()
            cmd = popen_mock.call_args[0][0]
            self.assertEqual(cmd, [fake_bin, "--socket", sock_path, "--file", sample])

        # Case 2: daemon listening on AF_UNIX -> sends open IPC without spawning
        received = []
        srv = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
        srv.bind(sock_path)
        srv.listen(2)

        def serve_one():
            conn, _ = srv.accept()
            data = conn.recv(4096)
            received.append(json.loads(data.decode("utf-8")))
            conn.sendall(b'{"ok":true,"viewer":"markdown"}\n')
            conn.close()

        t = _threading.Thread(target=serve_one, daemon=True)
        t.start()
        try:
            with mock.patch("sidebar.subprocess.Popen") as popen_mock:
                app._open_preview(sample)
                popen_mock.assert_not_called()
            t.join(timeout=2.0)
            self.assertEqual(received, [{"action": "open", "path": sample}])
        finally:
            srv.close()


class PreviewWindowIntegrationTest(unittest.TestCase):
    PREVIEW_BIN = os.path.join(ROOT, "filetree", "filetree-preview")

    @unittest.skipUnless(
        sys.platform == "darwin" and os.path.isfile(PREVIEW_BIN) and os.access(PREVIEW_BIN, os.X_OK),
        "filetree-preview binary unavailable",
    )
    def test_preview_window_ipc_open_maximize_close_quit(self):
        import socket as _socket

        tmp = tempfile.mkdtemp(prefix="rex-ft-prevtest-")
        self.addCleanup(shutil.rmtree, tmp, True)
        sock = os.path.join(tmp, "p.sock")

        md_path = os.path.join(tmp, "readme.md")
        with open(md_path, "w", encoding="utf-8") as f:
            f.write("# Title\n\nHello **Rex**.\n")
        py_path = os.path.join(tmp, "demo.py")
        with open(py_path, "w", encoding="utf-8") as f:
            f.write("def greet(name):\n    return f'hi {name}'\n")
        csv_path = os.path.join(tmp, "data.csv")
        with open(csv_path, "w", encoding="utf-8") as f:
            f.write("id,name\n1,alpha\n2,beta\n")
        # Minimal valid 1x1 PNG
        png_path = os.path.join(tmp, "dot.png")
        with open(png_path, "wb") as f:
            f.write(
                b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
                b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
                b"\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
            )

        def ipc(payload, timeout=3.0):
            s = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
            s.settimeout(timeout)
            try:
                s.connect(sock)
                s.sendall((json.dumps(payload) + "\n").encode("utf-8"))
                buf = b""
                while b"\n" not in buf:
                    chunk = s.recv(4096)
                    if not chunk:
                        break
                    buf += chunk
                return json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
            finally:
                s.close()

        proc = subprocess.Popen(
            [self.PREVIEW_BIN, "--socket", sock, "--file", md_path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        try:
            deadline = time.time() + 5.0
            st = None
            while time.time() < deadline:
                if os.path.exists(sock):
                    try:
                        st = ipc({"action": "status"}, timeout=1.0)
                        break
                    except OSError:
                        pass
                time.sleep(0.05)
            self.assertIsNotNone(st, "preview helper socket did not come up")
            self.assertTrue(st["ok"])
            self.assertTrue(st["visible"])
            self.assertEqual(st["viewer"], "markdown")
            self.assertFalse(st["maximized"])
            normal_frame = st["frame"]

            # Switch file types in the same window
            for path, expected_viewer in [
                (py_path, "code"),
                (csv_path, "table"),
                (png_path, "image"),
            ]:
                r = ipc({"action": "open", "path": path})
                self.assertTrue(r["ok"])
                self.assertEqual(r["viewer"], expected_viewer)
                self.assertTrue(r["visible"])

            # Maximize
            m1 = ipc({"action": "maximize"})
            self.assertTrue(m1["ok"])
            self.assertTrue(m1["maximized"])
            self.assertGreaterEqual(m1["frame"][2], normal_frame[2])
            self.assertGreaterEqual(m1["frame"][3], normal_frame[3])

            # Restore
            m2 = ipc({"action": "maximize"})
            self.assertTrue(m2["ok"])
            self.assertFalse(m2["maximized"])
            self.assertAlmostEqual(m2["frame"][2], normal_frame[2], delta=4.0)
            self.assertAlmostEqual(m2["frame"][3], normal_frame[3], delta=4.0)

            # Close (hides window)
            c = ipc({"action": "close"})
            self.assertTrue(c["ok"])
            self.assertFalse(c["visible"])
            st2 = ipc({"action": "status"})
            self.assertFalse(st2["visible"])

            # Quit cleanly
            q = ipc({"action": "quit"})
            self.assertTrue(q["ok"])
            self.assertEqual(proc.wait(timeout=4.0), 0)
            self.assertFalse(os.path.exists(sock))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


class PtySmokeTest(unittest.TestCase):
    def test_render_sgr_click_expand_and_quit(self):
        tmp = tempfile.mkdtemp(prefix="rex-ft-pty-")
        self.addCleanup(shutil.rmtree, tmp, True)
        os.makedirs(os.path.join(tmp, "alpha_dir"))
        with open(os.path.join(tmp, "alpha_dir", "nested_file.txt"), "w", encoding="utf-8") as f:
            f.write("hi")
        with open(os.path.join(tmp, "root_file.txt"), "w", encoding="utf-8") as f:
            f.write("hi")

        script = os.path.join(ROOT, "filetree", "sidebar.py")
        master, slave = pty.openpty()
        env = dict(os.environ, TERM="xterm-256color")
        proc = subprocess.Popen(
            [sys.executable, script, "--cwd", tmp, "--rex", "/nonexistent/rex"],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            env=env,
        )
        os.close(slave)

        def read_until(needle, timeout=4.0):
            buf = b""
            deadline = time.time() + timeout
            while time.time() < deadline:
                rem = max(0.05, deadline - time.time())
                r, _, _ = select.select([master], [], [], rem)
                if not r:
                    continue
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                if needle in buf:
                    return buf
            return buf

        try:
            initial = read_until(b"root_file.txt")
            self.assertIn(b"alpha_dir", initial)
            self.assertIn(b"root_file.txt", initial)
            self.assertIn(sidebar.ICON_DIR_CLOSED.encode("utf-8"), initial)
            self.assertIn(sidebar.ICON_TEXT.encode("utf-8"), initial)

            # Click row 4 (1-based y=4 -> 0-based y=3 == body_top) to expand alpha_dir
            os.write(master, b"\x1b[<0;3;4M")
            expanded = read_until(b"nested_file.txt")
            self.assertIn(b"nested_file.txt", expanded)
            self.assertIn(sidebar.ICON_DIR_OPEN.encode("utf-8"), expanded)

            # Quit cleanly while draining the PTY so tcsetattr(TCSADRAIN) does not block
            os.write(master, b"q")
            deadline = time.time() + 4.0
            while proc.poll() is None and time.time() < deadline:
                r, _, _ = select.select([master], [], [], 0.05)
                if r:
                    try:
                        if not os.read(master, 4096):
                            break
                    except OSError:
                        break
            code = proc.wait(timeout=1.0)
            self.assertEqual(code, 0)
        finally:
            os.close(master)
            if proc.poll() is None:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    unittest.main()
