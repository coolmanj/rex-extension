"""High-DPI CoreGraphics + CoreText renderer and Kitty Graphics encoder.

Draws the Rex File Tree sidebar directly into an RGBA bitmap using macOS
CoreGraphics and CoreText, with authentic Lucide vector icons (14px logical,
1px logical stroke width) and exact 4px logical gaps between file rows.
Falls back cleanly to curses when CoreGraphics isn't available or the
terminal doesn't advertise Kitty Graphics support.
"""

import base64
import ctypes
import math
import struct
import sys
import time
import zlib

import lucide_icons

# ---------------------------------------------------------------------------
# macOS CoreGraphics / CoreText bindings

_LOADED = False
_OK = False
_cg = None
_ct = None
_cf = None
_kCTFontAttributeName = None
_kCTForegroundColorAttributeName = None
_kCFDictKeyCB = None
_kCFDictValCB = None


class CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class CGRect(ctypes.Structure):
    _fields_ = [("origin", CGPoint), ("size", CGSize)]


def _load_frameworks():
    global _LOADED, _OK, _cg, _ct, _cf
    global _kCTFontAttributeName, _kCTForegroundColorAttributeName
    global _kCFDictKeyCB, _kCFDictValCB
    if _LOADED:
        return _OK
    _LOADED = True
    if sys.platform != "darwin":
        return False
    try:
        cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        ct = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreText.framework/CoreText")
        cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")

        # CoreFoundation
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFDictionaryCreateMutable.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p]
        cf.CFDictionaryCreateMutable.restype = ctypes.c_void_p
        cf.CFDictionarySetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        cf.CFAttributedStringCreate.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        cf.CFAttributedStringCreate.restype = ctypes.c_void_p
        cf.CFRelease.argtypes = [ctypes.c_void_p]

        # CoreGraphics context & drawing
        cg.CGColorSpaceCreateDeviceRGB.restype = ctypes.c_void_p
        cg.CGColorSpaceRelease.argtypes = [ctypes.c_void_p]
        cg.CGBitmapContextCreate.argtypes = [
            ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t,
            ctypes.c_size_t, ctypes.c_void_p, ctypes.c_uint32,
        ]
        cg.CGBitmapContextCreate.restype = ctypes.c_void_p
        cg.CGContextRelease.argtypes = [ctypes.c_void_p]
        cg.CGContextSaveGState.argtypes = [ctypes.c_void_p]
        cg.CGContextRestoreGState.argtypes = [ctypes.c_void_p]
        cg.CGContextTranslateCTM.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_double]
        cg.CGContextScaleCTM.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_double]
        cg.CGContextSetAllowsAntialiasing.argtypes = [ctypes.c_void_p, ctypes.c_bool]
        cg.CGContextSetShouldAntialias.argtypes = [ctypes.c_void_p, ctypes.c_bool]
        cg.CGContextSetShouldSmoothFonts.argtypes = [ctypes.c_void_p, ctypes.c_bool]
        cg.CGContextSetRGBFillColor.argtypes = [
            ctypes.c_void_p, ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
        ]
        cg.CGContextSetRGBStrokeColor.argtypes = [
            ctypes.c_void_p, ctypes.c_double, ctypes.c_double, ctypes.c_double, ctypes.c_double,
        ]
        cg.CGContextSetLineWidth.argtypes = [ctypes.c_void_p, ctypes.c_double]
        cg.CGContextSetLineCap.argtypes = [ctypes.c_void_p, ctypes.c_int]
        cg.CGContextSetLineJoin.argtypes = [ctypes.c_void_p, ctypes.c_int]
        cg.CGContextFillRect.argtypes = [ctypes.c_void_p, CGRect]
        cg.CGContextFillEllipseInRect.argtypes = [ctypes.c_void_p, CGRect]
        cg.CGContextStrokeEllipseInRect.argtypes = [ctypes.c_void_p, CGRect]
        cg.CGContextClipToRect.argtypes = [ctypes.c_void_p, CGRect]
        cg.CGContextBeginPath.argtypes = [ctypes.c_void_p]
        cg.CGContextMoveToPoint.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_double]
        cg.CGContextAddLineToPoint.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_double]
        cg.CGContextAddCurveToPoint.argtypes = [
            ctypes.c_void_p,
            ctypes.c_double, ctypes.c_double,
            ctypes.c_double, ctypes.c_double,
            ctypes.c_double, ctypes.c_double,
        ]
        cg.CGContextAddQuadCurveToPoint.argtypes = [
            ctypes.c_void_p,
            ctypes.c_double, ctypes.c_double,
            ctypes.c_double, ctypes.c_double,
        ]
        cg.CGContextAddArc.argtypes = [
            ctypes.c_void_p,
            ctypes.c_double, ctypes.c_double, ctypes.c_double,
            ctypes.c_double, ctypes.c_double, ctypes.c_int,
        ]
        cg.CGContextClosePath.argtypes = [ctypes.c_void_p]
        cg.CGContextStrokePath.argtypes = [ctypes.c_void_p]
        cg.CGContextFillPath.argtypes = [ctypes.c_void_p]
        cg.CGContextDrawImage.argtypes = [ctypes.c_void_p, CGRect, ctypes.c_void_p]
        cg.CGBitmapContextCreateImage.argtypes = [ctypes.c_void_p]
        cg.CGBitmapContextCreateImage.restype = ctypes.c_void_p
        cg.CGImageRelease.argtypes = [ctypes.c_void_p]
        cg.CGContextSetTextPosition.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_double]
        cg.CGColorCreate.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_double)]
        cg.CGColorCreate.restype = ctypes.c_void_p
        cg.CGColorRelease.argtypes = [ctypes.c_void_p]

        # CoreText
        ct.CTFontCreateUIFontForLanguage.argtypes = [ctypes.c_uint32, ctypes.c_double, ctypes.c_void_p]
        ct.CTFontCreateUIFontForLanguage.restype = ctypes.c_void_p
        ct.CTFontCreateWithName.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_void_p]
        ct.CTFontCreateWithName.restype = ctypes.c_void_p
        ct.CTLineCreateWithAttributedString.argtypes = [ctypes.c_void_p]
        ct.CTLineCreateWithAttributedString.restype = ctypes.c_void_p
        ct.CTLineDraw.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        ct.CTLineGetTypographicBounds.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_double),
        ]
        ct.CTLineGetTypographicBounds.restype = ctypes.c_double

        _kCTFontAttributeName = ctypes.c_void_p.in_dll(ct, "kCTFontAttributeName")
        _kCTForegroundColorAttributeName = ctypes.c_void_p.in_dll(ct, "kCTForegroundColorAttributeName")
        _kCFDictKeyCB = ctypes.c_void_p.in_dll(cf, "kCFTypeDictionaryKeyCallBacks")
        _kCFDictValCB = ctypes.c_void_p.in_dll(cf, "kCFTypeDictionaryValueCallBacks")

        _cg, _ct, _cf = cg, ct, cf
        _OK = True
    except Exception:
        _OK = False
    return _OK


def available():
    return _load_frameworks()


def _cfstr(text):
    return _cf.CFStringCreateWithCString(None, text.encode("utf-8", "replace"), 0x08000100)


# ---------------------------------------------------------------------------
# Theme (adapts to Rex's live OSC 10 / OSC 11 colors)


def _mix(a, b, t):
    return (
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t,
        1.0,
    )


def _lum(rgb):
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


class Theme(object):
    def __init__(self, fg, bg, is_light):
        self.bg = (bg[0], bg[1], bg[2], 1.0)
        self.fg = (fg[0], fg[1], fg[2], 1.0)
        self.is_light = is_light
        self.muted = _mix(bg, fg, 0.50)
        self.subtle = _mix(bg, fg, 0.34)
        self.divider = _mix(bg, fg, 0.12 if not is_light else 0.14)
        self.guide = _mix(bg, fg, 0.15 if not is_light else 0.18)
        self.sel_focused = _mix(bg, fg, 0.13 if not is_light else 0.09)
        self.sel_unfocused = _mix(bg, fg, 0.07 if not is_light else 0.05)
        self.scroll_thumb = _mix(bg, fg, 0.24)
        if is_light:
            self.accent = (0.18, 0.44, 0.85, 1.0)
            self.error = (0.78, 0.18, 0.20, 1.0)
            self.icons = {
                "folder": (0.20, 0.45, 0.82, 1.0),
                "image": (0.64, 0.24, 0.68, 1.0),
                "pdf": (0.78, 0.20, 0.22, 1.0),
                "doc": (0.20, 0.44, 0.78, 1.0),
                "sheet": (0.14, 0.55, 0.32, 1.0),
                "slide": (0.74, 0.42, 0.08, 1.0),
                "html": (0.08, 0.52, 0.68, 1.0),
                "code": (0.10, 0.52, 0.64, 1.0),
                "config": (0.62, 0.46, 0.12, 1.0),
                "archive": (0.62, 0.44, 0.14, 1.0),
                "text": _mix(bg, fg, 0.58),
                "error": self.error,
            }
        else:
            self.accent = (0.44, 0.68, 0.96, 1.0)
            self.error = (0.93, 0.42, 0.44, 1.0)
            self.icons = {
                "folder": (0.49, 0.71, 0.95, 1.0),
                "image": (0.80, 0.56, 0.88, 1.0),
                "pdf": (0.92, 0.46, 0.48, 1.0),
                "doc": (0.52, 0.72, 0.95, 1.0),
                "sheet": (0.45, 0.78, 0.58, 1.0),
                "slide": (0.90, 0.66, 0.40, 1.0),
                "html": (0.44, 0.78, 0.88, 1.0),
                "code": (0.46, 0.76, 0.84, 1.0),
                "config": (0.86, 0.72, 0.44, 1.0),
                "archive": (0.84, 0.68, 0.42, 1.0),
                "text": _mix(bg, fg, 0.62),
                "error": self.error,
            }

    @classmethod
    def from_colors(cls, fg_rgb=None, bg_rgb=None):
        bg = bg_rgb if bg_rgb is not None else (0.11, 0.13, 0.14)
        is_light = _lum(bg) > 0.55
        if fg_rgb is not None:
            fg = fg_rgb
        else:
            fg = (0.15, 0.17, 0.19) if is_light else (0.86, 0.89, 0.90)
        return cls(fg, bg, is_light)


# ---------------------------------------------------------------------------
# Exact logical pixel layout metrics


class LayoutMetrics(object):
    def __init__(self, scale=2.0, row_gap_px=4):
        self.scale = float(scale)
        self.header_h = 56.0
        self.footer_h = 30.0
        self.body_pad_top = 6.0
        self.body_pad_bottom = 6.0
        self.row_height = 24.0
        self.row_gap = float(max(0, row_gap_px))
        self.row_pitch = self.row_height + self.row_gap
        self.icon_size = 14.0
        self.icon_stroke = 1.0
        self.chevron_size = 11.0
        self.indent_w = 16.0
        self.pad_x = 12.0
        self.item_pad_x = 6.0

    @property
    def body_top_pt(self):
        return self.header_h + self.body_pad_top

    def body_height_pt(self, height_px):
        h_pt = height_px / self.scale
        return max(self.row_height, h_pt - self.header_h - self.footer_h - self.body_pad_top - self.body_pad_bottom)

    def visible_rows(self, height_px):
        bh = self.body_height_pt(height_px)
        return max(1, int((bh + self.row_gap) // self.row_pitch))

    def row_at_y_px(self, y_px, height_px, scroll, total_rows):
        y_pt = y_px / self.scale
        top = self.body_top_pt
        bh = self.body_height_pt(height_px)
        if y_pt < top or y_pt >= top + bh:
            return None
        rel = y_pt - top
        slot = int(rel // self.row_pitch)
        offset = rel - slot * self.row_pitch
        if offset >= self.row_height:
            # Inside the 4px gap between items
            return None
        index = scroll + slot
        if 0 <= index < total_rows:
            return index
        return None


# ---------------------------------------------------------------------------
# Sidebar CoreGraphics + CoreText Renderer


class SidebarRenderer(object):
    def __init__(self, theme=None, row_gap_px=4):
        if not _load_frameworks():
            raise RuntimeError("CoreGraphics/CoreText unavailable")
        self.theme = theme or Theme.from_colors()
        self.row_gap_px = max(0, int(row_gap_px))
        self._cs = _cg.CGColorSpaceCreateDeviceRGB()
        self._fonts = {}
        self._colors = {}
        self._sprite_cache = {}
        self._line_cache = {}
        self._buf = None
        self._ctx = None
        self._buf_size = (0, 0)
        self._band_sigs = {}
        self._band_geom = None
        self._theme_gen = 0
        self._sidebar_helpers = None

    def _clear_sprite_cache(self):
        for img in self._sprite_cache.values():
            if img:
                _cg.CGImageRelease(img)
        self._sprite_cache.clear()

    def _clear_line_cache(self):
        for item in self._line_cache.values():
            _cf.CFRelease(item[0])
        self._line_cache.clear()

    def set_theme(self, theme):
        self.theme = theme
        self._theme_gen += 1
        self._band_sigs.clear()
        self._clear_sprite_cache()
        self._clear_line_cache()

    def _get_sidebar_helpers(self):
        if self._sidebar_helpers is None:
            from sidebar import HELP, clean, pretty_path
            self._sidebar_helpers = (HELP, clean, pretty_path)
        return self._sidebar_helpers

    def _ensure_context(self, w, h):
        if self._ctx is not None and self._buf_size == (w, h):
            return self._ctx, self._buf
        if self._ctx is not None:
            _cg.CGContextRelease(self._ctx)
        buf = (ctypes.c_ubyte * (w * h * 4))()
        ctx = _cg.CGBitmapContextCreate(buf, w, h, 8, w * 4, self._cs, 1)
        _cg.CGContextSetAllowsAntialiasing(ctx, True)
        _cg.CGContextSetShouldAntialias(ctx, True)
        _cg.CGContextSetShouldSmoothFonts(ctx, True)
        # Flip to top-down pixel coordinates
        _cg.CGContextTranslateCTM(ctx, 0.0, float(h))
        _cg.CGContextScaleCTM(ctx, 1.0, -1.0)
        self._buf = buf
        self._ctx = ctx
        self._buf_size = (w, h)
        self._band_sigs.clear()
        return ctx, buf

    def _color(self, rgba):
        key = tuple(round(c, 4) for c in rgba)
        c = self._colors.get(key)
        if c is None:
            arr = (ctypes.c_double * 4)(*key)
            c = _cg.CGColorCreate(self._cs, arr)
            self._colors[key] = c
        return c

    def _font(self, kind, size_px):
        key = (kind, round(size_px, 2))
        f = self._fonts.get(key)
        if f is None:
            if kind == "title":
                f = _ct.CTFontCreateWithName(_cfstr("SFProText-Semibold"), size_px, None)
                if not f:
                    f = _ct.CTFontCreateUIFontForLanguage(2, size_px, None)
            elif kind == "mono":
                f = _ct.CTFontCreateWithName(_cfstr("Menlo-Regular"), size_px, None)
                if not f:
                    f = _ct.CTFontCreateUIFontForLanguage(2, size_px, None)
            else:
                f = _ct.CTFontCreateWithName(_cfstr("SFProText-Regular"), size_px, None)
                if not f:
                    f = _ct.CTFontCreateUIFontForLanguage(2, size_px, None)
            self._fonts[key] = f
        return f

    # -- low-level drawing primitives

    def _fill_rect(self, ctx, x, y, w, h, rgba):
        _cg.CGContextSetRGBFillColor(ctx, rgba[0], rgba[1], rgba[2], rgba[3])
        _cg.CGContextFillRect(ctx, CGRect(CGPoint(x, y), CGSize(w, h)))

    def _rounded_rect_path(self, ctx, x, y, w, h, r):
        r = max(0.0, min(r, w * 0.5, h * 0.5))
        _cg.CGContextBeginPath(ctx)
        if r == 0:
            _cg.CGContextMoveToPoint(ctx, x, y)
            _cg.CGContextAddLineToPoint(ctx, x + w, y)
            _cg.CGContextAddLineToPoint(ctx, x + w, y + h)
            _cg.CGContextAddLineToPoint(ctx, x, y + h)
            _cg.CGContextClosePath(ctx)
            return
        hp = math.pi * 0.5
        _cg.CGContextMoveToPoint(ctx, x + r, y)
        _cg.CGContextAddLineToPoint(ctx, x + w - r, y)
        _cg.CGContextAddArc(ctx, x + w - r, y + r, r, -hp, 0.0, 0)
        _cg.CGContextAddLineToPoint(ctx, x + w, y + h - r)
        _cg.CGContextAddArc(ctx, x + w - r, y + h - r, r, 0.0, hp, 0)
        _cg.CGContextAddLineToPoint(ctx, x + r, y + h)
        _cg.CGContextAddArc(ctx, x + r, y + h - r, r, hp, math.pi, 0)
        _cg.CGContextAddLineToPoint(ctx, x, y + r)
        _cg.CGContextAddArc(ctx, x + r, y + r, r, math.pi, math.pi * 1.5, 0)
        _cg.CGContextClosePath(ctx)

    def _fill_rounded_rect(self, ctx, x, y, w, h, r, rgba):
        _cg.CGContextSetRGBFillColor(ctx, rgba[0], rgba[1], rgba[2], rgba[3])
        self._rounded_rect_path(ctx, x, y, w, h, r)
        _cg.CGContextFillPath(ctx)

    def _draw_line(self, ctx, x1, y1, x2, y2, width, rgba):
        _cg.CGContextSetRGBStrokeColor(ctx, rgba[0], rgba[1], rgba[2], rgba[3])
        _cg.CGContextSetLineWidth(ctx, width)
        _cg.CGContextSetLineCap(ctx, 0)
        _cg.CGContextBeginPath(ctx)
        _cg.CGContextMoveToPoint(ctx, x1, y1)
        _cg.CGContextAddLineToPoint(ctx, x2, y2)
        _cg.CGContextStrokePath(ctx)

    def _get_lucide_sprite(self, name, size_px, stroke_px, rgba):
        key = (name, round(size_px, 2), round(stroke_px, 2), tuple(round(c, 3) for c in rgba))
        img = self._sprite_cache.get(key)
        if img is not None:
            return img
        if len(self._sprite_cache) >= 256:
            self._clear_sprite_cache()
        dim = max(2, int(math.ceil(size_px)) + 2)
        sbuf = (ctypes.c_ubyte * (dim * dim * 4))()
        sctx = _cg.CGBitmapContextCreate(sbuf, dim, dim, 8, dim * 4, self._cs, 1)
        _cg.CGContextSetAllowsAntialiasing(sctx, True)
        _cg.CGContextSetShouldAntialias(sctx, True)
        # Keep sprite context unflipped (bottom-up) so drawing directly into
        # our flipped main context puts SVG y=0 at the visual top.
        ops = lucide_icons.get_icon_ops(name)
        s = size_px / 24.0
        _cg.CGContextTranslateCTM(sctx, 1.0, 1.0)
        _cg.CGContextScaleCTM(sctx, s, s)
        _cg.CGContextSetLineWidth(sctx, stroke_px / s)
        _cg.CGContextSetLineCap(sctx, 1)   # round
        _cg.CGContextSetLineJoin(sctx, 1)  # round
        _cg.CGContextSetRGBStrokeColor(sctx, rgba[0], rgba[1], rgba[2], rgba[3])
        _cg.CGContextSetRGBFillColor(sctx, rgba[0], rgba[1], rgba[2], rgba[3])
        for shape in ops:
            kind = shape[0]
            if kind == "path":
                _, cmds, filled = shape
                _cg.CGContextBeginPath(sctx)
                for c in cmds:
                    op = c[0]
                    if op == "M":
                        _cg.CGContextMoveToPoint(sctx, c[1], c[2])
                    elif op == "L":
                        _cg.CGContextAddLineToPoint(sctx, c[1], c[2])
                    elif op == "C":
                        _cg.CGContextAddCurveToPoint(sctx, c[1], c[2], c[3], c[4], c[5], c[6])
                    elif op == "Q":
                        _cg.CGContextAddQuadCurveToPoint(sctx, c[1], c[2], c[3], c[4])
                    elif op == "Z":
                        _cg.CGContextClosePath(sctx)
                if filled:
                    _cg.CGContextFillPath(sctx)
                else:
                    _cg.CGContextStrokePath(sctx)
            elif kind == "rect":
                _, rx0, ry0, rw, rh, rx, ry, filled = shape
                self._rounded_rect_path(sctx, rx0, ry0, rw, rh, max(rx, ry))
                if filled:
                    _cg.CGContextFillPath(sctx)
                else:
                    _cg.CGContextStrokePath(sctx)
            elif kind == "ellipse":
                _, ex, ey, ew, eh, filled = shape
                rect = CGRect(CGPoint(ex, ey), CGSize(ew, eh))
                if filled:
                    _cg.CGContextFillEllipseInRect(sctx, rect)
                else:
                    _cg.CGContextStrokeEllipseInRect(sctx, rect)
        img = _cg.CGBitmapContextCreateImage(sctx)
        _cg.CGContextRelease(sctx)
        self._sprite_cache[key] = img
        return img

    def _draw_lucide(self, ctx, name, x, y, size_px, stroke_px, rgba):
        img = self._get_lucide_sprite(name, size_px, stroke_px, rgba)
        dim = max(2, int(math.ceil(size_px)) + 2)
        _cg.CGContextDrawImage(ctx, CGRect(CGPoint(x - 1.0, y - 1.0), CGSize(float(dim), float(dim))), img)

    def _make_ctline(self, text, font, cg_color):
        attrs = _cf.CFDictionaryCreateMutable(None, 2, ctypes.byref(_kCFDictKeyCB), ctypes.byref(_kCFDictValCB))
        _cf.CFDictionarySetValue(attrs, _kCTFontAttributeName, font)
        _cf.CFDictionarySetValue(attrs, _kCTForegroundColorAttributeName, cg_color)
        s = _cfstr(text)
        astr = _cf.CFAttributedStringCreate(None, s, attrs)
        line = _ct.CTLineCreateWithAttributedString(astr)
        _cf.CFRelease(astr)
        _cf.CFRelease(s)
        _cf.CFRelease(attrs)
        return line

    def _measure_line(self, line):
        asc = ctypes.c_double()
        desc = ctypes.c_double()
        lead = ctypes.c_double()
        w = _ct.CTLineGetTypographicBounds(line, ctypes.byref(asc), ctypes.byref(desc), ctypes.byref(lead))
        return w, asc.value, desc.value

    def _get_cached_line(self, text, font, rgba, max_width=None, left_ellipsis=False):
        ck = tuple(round(c, 3) for c in rgba)
        mw = int(round(max_width)) if (max_width is not None and max_width > 0) else -1
        key = (text, id(font), ck, mw, bool(left_ellipsis))
        entry = self._line_cache.get(key)
        if entry is not None:
            return entry
        if len(self._line_cache) >= 512:
            self._clear_line_cache()
        cg_color = self._color(rgba)
        line = self._make_ctline(text, font, cg_color)
        w, asc, desc = self._measure_line(line)
        if mw > 0 and w > max_width:
            _cf.CFRelease(line)
            ell = "…"
            lo, hi = 0, len(text)
            best = ell
            while lo < hi:
                mid = (lo + hi + 1) // 2
                cand = (ell + text[-mid:]) if left_ellipsis else (text[:mid] + ell)
                tl = self._make_ctline(cand, font, cg_color)
                tw, _, _ = self._measure_line(tl)
                _cf.CFRelease(tl)
                if tw <= max_width:
                    best = cand
                    lo = mid
                else:
                    hi = mid - 1
            line = self._make_ctline(best, font, cg_color)
            w, asc, desc = self._measure_line(line)
        entry = (line, w, asc, desc)
        self._line_cache[key] = entry
        return entry

    def _draw_text(self, ctx, text, x, y_center, font, rgba, max_width=None, align="left", left_ellipsis=False):
        if not text:
            return 0.0
        line, w, asc, desc = self._get_cached_line(text, font, rgba, max_width=max_width, left_ellipsis=left_ellipsis)
        tx = (x - w) if align == "right" else x
        # Baseline vertically centered in the flipped (y-down) context
        baseline_y = y_center + (asc - desc) * 0.5
        _cg.CGContextSaveGState(ctx)
        _cg.CGContextTranslateCTM(ctx, tx, baseline_y)
        _cg.CGContextScaleCTM(ctx, 1.0, -1.0)
        _cg.CGContextSetTextPosition(ctx, 0.0, 0.0)
        _ct.CTLineDraw(line, ctx)
        _cg.CGContextRestoreGState(ctx)
        return w

    # -- full / clipped region render

    def metrics_for_cell(self, cell_h):
        scale = 2.0 if (cell_h and cell_h >= 22) else 1.0
        return LayoutMetrics(scale=scale, row_gap_px=self.row_gap_px)

    def _paint(self, ctx, app, w, h, m, clip_y0=None, clip_y1=None):
        HELP, clean, pretty_path = self._get_sidebar_helpers()
        s = m.scale
        th = self.theme
        has_clip = clip_y0 is not None and clip_y1 is not None

        if has_clip:
            _cg.CGContextSaveGState(ctx)
            _cg.CGContextClipToRect(ctx, CGRect(CGPoint(0, clip_y0), CGSize(w, max(1.0, clip_y1 - clip_y0))))
            self._fill_rect(ctx, 0, clip_y0, w, max(1.0, clip_y1 - clip_y0), th.bg)
        else:
            self._fill_rect(ctx, 0, 0, w, h, th.bg)

        font_title = self._font("title", 13.5 * s)
        font_item = self._font("regular", 13.0 * s)
        font_meta = self._font("regular", 11.0 * s)

        pad_x = m.pad_x * s
        header_h = m.header_h * s
        footer_h = m.footer_h * s
        icon_sz = m.icon_size * s
        icon_stroke = m.icon_stroke * s
        chev_sz = m.chevron_size * s
        footer_y = h - footer_h

        # Header
        root = app.tree.root
        if not has_clip or clip_y0 < header_h:
            title = clean(root.name) if root else "File Tree"
            path_text = clean(pretty_path(root.path)) if root else ""
            count_text = ""
            if root is not None and not root.error:
                n_nodes = getattr(app, "node_count", None)
                if n_nodes is None:
                    n_nodes = sum(1 for r in app.rows if r.kind == "node")
                count_text = "%d 项" % n_nodes

            self._draw_lucide(ctx, "list-tree", pad_x, (22.0 - m.icon_size * 0.5) * s,
                              icon_sz, icon_stroke, th.icons["folder"])
            count_w = 0.0
            if count_text:
                count_w = self._draw_text(ctx, count_text, w - pad_x, 22.0 * s, font_meta, th.subtle, align="right") + 8 * s
            title_x = pad_x + (m.icon_size + 7.0) * s
            self._draw_text(ctx, title, title_x, 22.0 * s, font_title, th.fg,
                            max_width=max(10.0, w - title_x - pad_x - count_w))
            self._draw_text(ctx, path_text, pad_x, 42.0 * s, font_meta, th.muted,
                            max_width=max(10.0, w - pad_x * 2), left_ellipsis=True)
            self._draw_line(ctx, 0, header_h - 0.5 * s, w, header_h - 0.5 * s, max(1.0, 0.5 * s), th.divider)

        # Body clip region
        body_top = m.body_top_pt * s
        body_bottom = h - footer_h - m.body_pad_bottom * s
        body_h = max(m.row_height * s, body_bottom - body_top)

        if not has_clip or (clip_y1 > header_h and clip_y0 < footer_y):
            _cg.CGContextSaveGState(ctx)
            _cg.CGContextClipToRect(ctx, CGRect(CGPoint(0, header_h), CGSize(w, max(1.0, h - header_h - footer_h))))

            if app.show_help:
                y = body_top + 8 * s
                for line in HELP:
                    if y > body_bottom:
                        break
                    if not has_clip or (y + 20 * s >= clip_y0 and y <= clip_y1):
                        self._draw_text(ctx, line, pad_x, y + 9 * s, font_meta, th.fg, max_width=w - pad_x * 2)
                    y += 20 * s
            elif root is not None and root.error:
                path_text = clean(pretty_path(root.path)) if root else ""
                cy = body_top + 22 * s
                self._draw_lucide(ctx, "alert-triangle", pad_x, cy - icon_sz * 0.5,
                                  icon_sz, icon_stroke, th.error)
                self._draw_text(ctx, root.error, pad_x + (m.icon_size + 8) * s, cy,
                                font_item, th.error, max_width=w - pad_x * 2 - icon_sz - 8 * s)
                self._draw_text(ctx, path_text, pad_x, cy + 26 * s, font_meta, th.muted,
                                max_width=w - pad_x * 2, left_ellipsis=True)
                self._draw_text(ctx, "目录恢复后会自动刷新", pad_x, cy + 48 * s, font_meta, th.subtle,
                                max_width=w - pad_x * 2)
            elif not app.rows:
                self._draw_text(ctx, "（空目录）", pad_x, body_top + 16 * s, font_item, th.muted)
            else:
                vis = m.visible_rows(h)
                if app.selected < app.scroll:
                    app.scroll = app.selected
                elif app.selected >= app.scroll + vis:
                    app.scroll = app.selected - vis + 1
                app.scroll = max(0, min(app.scroll, max(0, len(app.rows) - vis)))

                pitch_px = m.row_pitch * s
                row_h_px = m.row_height * s
                indent_px = m.indent_w * s
                pill_margin = 6.0 * s
                pill_w = max(20.0, w - pill_margin * 2 - (4 * s if len(app.rows) > vis else 0))

                for i in range(vis + 1):
                    index = app.scroll + i
                    if index >= len(app.rows):
                        break
                    ry = body_top + i * pitch_px
                    if ry >= footer_y:
                        break
                    if has_clip and (ry + pitch_px < clip_y0 or ry > clip_y1):
                        continue
                    row = app.rows[index]
                    mid_y = ry + row_h_px * 0.5

                    # Vertical tree indent guides (continuous across the 4px row gap)
                    for level, has_line in enumerate(row.guides):
                        if has_line:
                            gx = pad_x + level * indent_px + chev_sz * 0.5
                            gy_end = ry + (pitch_px if (index + 1 < len(app.rows)) else row_h_px * 0.5)
                            self._draw_line(ctx, gx, ry, gx, gy_end, max(1.0, 0.5 * s), th.guide)

                    # Selection pill
                    if index == app.selected and row.kind == "node":
                        pill_col = th.sel_focused if app.focused else th.sel_unfocused
                        self._fill_rounded_rect(ctx, pill_margin, ry, pill_w, row_h_px, 6.0 * s, pill_col)
                        if app.focused:
                            self._fill_rounded_rect(ctx, pill_margin, ry + 5 * s, 2.5 * s, row_h_px - 10 * s,
                                                    1.25 * s, th.accent)

                    x = pad_x + len(row.guides) * indent_px
                    if row.kind != "node":
                        tx = x + 1.0 * s
                        if row.kind == "error":
                            self._draw_lucide(ctx, "alert-triangle", tx, mid_y - icon_sz * 0.5,
                                              icon_sz, icon_stroke, th.error)
                            self._draw_text(ctx, row.text, tx + icon_sz + 6 * s, mid_y, font_meta, th.error,
                                            max_width=w - tx - icon_sz - pad_x)
                        else:
                            self._draw_text(ctx, row.text, tx, mid_y, font_meta, th.subtle,
                                            max_width=w - tx - pad_x)
                        continue

                    node = row.node
                    expanded = app.tree.is_expanded(node)
                    if node.is_dir:
                        chev_name = "chevron-down" if expanded else "chevron-right"
                        self._draw_lucide(ctx, chev_name, x, mid_y - chev_sz * 0.5,
                                          chev_sz, icon_stroke, th.muted)
                        icon_x = x + (m.chevron_size + 5.0) * s
                    else:
                        icon_x = x + (m.chevron_size + 5.0 - 15.0) * s  # x + 1.0 * s (exact 15px left shift)
                    icon_name, role = lucide_icons.lucide_icon_for(node, expanded=expanded)
                    icon_col = th.icons.get(role, th.muted)
                    self._draw_lucide(ctx, icon_name, icon_x, mid_y - icon_sz * 0.5,
                                      icon_sz, icon_stroke, icon_col)

                    name_x = icon_x + icon_sz + 7.0 * s
                    name = clean(node.name) + (" →" if node.is_link else "")
                    if node.broken:
                        name_col = th.error
                    elif node.is_link:
                        name_col = th.accent
                    else:
                        name_col = th.fg
                    self._draw_text(ctx, name, name_x, mid_y, font_item, name_col,
                                    max_width=max(10.0, w - name_x - pad_x - 4 * s))

                # Subtle scrollbar thumb
                if len(app.rows) > vis:
                    track_h = body_h
                    thumb_h = max(24.0 * s, track_h * (vis / float(len(app.rows))))
                    max_scroll = max(1, len(app.rows) - vis)
                    thumb_y = body_top + (track_h - thumb_h) * (app.scroll / float(max_scroll))
                    if not has_clip or (thumb_y + thumb_h >= clip_y0 and thumb_y <= clip_y1):
                        self._fill_rounded_rect(ctx, w - 5 * s, thumb_y, 2.5 * s, thumb_h, 1.25 * s, th.scroll_thumb)

            _cg.CGContextRestoreGState(ctx)

        # Footer
        if not has_clip or clip_y1 > footer_y:
            self._draw_line(ctx, 0, footer_y + 0.5 * s, w, footer_y + 0.5 * s, max(1.0, 0.5 * s), th.divider)
            status_text = None
            status_col = th.subtle
            if app.status and app.status[2] > time.time():
                status_text = app.status[0]
                status_col = th.error if app.status[1] else th.fg
            elif app.notice:
                status_text = app.notice
                status_col = th.error
                self._draw_lucide(ctx, "alert-triangle", pad_x, footer_y + footer_h * 0.5 - 6 * s,
                                  12 * s, icon_stroke, th.error)
                self._draw_text(ctx, status_text, pad_x + 17 * s, footer_y + footer_h * 0.5, font_meta,
                                status_col, max_width=w - pad_x * 2 - 17 * s)
                status_text = None
            else:
                app.status = None
                status_text = "? 帮助  ·  . 隐藏文件" + (" (开)" if app.tree.show_hidden else "")
            if status_text is not None:
                self._draw_text(ctx, status_text, pad_x, footer_y + footer_h * 0.5, font_meta,
                                status_col, max_width=w - pad_x * 2)

        if has_clip:
            _cg.CGContextRestoreGState(ctx)

    def render(self, app, width_px, height_px, cell_h=28):
        w = max(32, int(width_px))
        h = max(32, int(height_px))
        m = self.metrics_for_cell(cell_h)
        ctx, buf = self._ensure_context(w, h)
        self._paint(ctx, app, w, h, m)
        return bytes(buf), w, h

    def _band_signature(self, app, m, h, y0, y1):
        s = m.scale
        header_h = m.header_h * s
        footer_h = m.footer_h * s
        footer_y = h - footer_h
        parts = [self._theme_gen]
        root = app.tree.root
        if y0 < header_h:
            n_nodes = getattr(app, "node_count", len(app.rows))
            parts.append(("H", root.path if root else None, root.name if root else None,
                          root.error if root else None, n_nodes))
        if y1 > header_h and y0 < footer_y:
            if app.show_help:
                parts.append(("HELP",))
            elif root is not None and root.error:
                parts.append(("ERR", root.path, root.error))
            elif not app.rows:
                parts.append(("EMPTY",))
            else:
                vis = m.visible_rows(h)
                pitch_px = m.row_pitch * s
                body_top = m.body_top_pt * s
                body_h = m.body_height_pt(h) * s
                has_sb = len(app.rows) > vis
                if has_sb:
                    thumb_h = max(24.0 * s, body_h * (vis / float(len(app.rows))))
                    max_scroll = max(1, len(app.rows) - vis)
                    thumb_y = body_top + (body_h - thumb_h) * (app.scroll / float(max_scroll))
                    if thumb_y + thumb_h >= y0 and thumb_y <= y1:
                        parts.append(("SB", round(thumb_y, 1), round(thumb_h, 1)))
                row_sig = []
                for i in range(vis + 1):
                    idx = app.scroll + i
                    if idx >= len(app.rows):
                        break
                    ry = body_top + i * pitch_px
                    if ry >= footer_y:
                        break
                    if ry + pitch_px < y0 or ry > y1:
                        continue
                    row = app.rows[idx]
                    is_sel = (idx == app.selected and row.kind == "node")
                    has_next_row = (idx + 1 < len(app.rows))
                    if row.kind == "node":
                        n = row.node
                        row_sig.append((
                            idx, n.path, n.name, n.is_dir, n.is_link, n.broken,
                            app.tree.is_expanded(n), row.guides, has_next_row,
                            is_sel, app.focused if is_sel else False,
                        ))
                    else:
                        row_sig.append((idx, row.kind, row.text, row.guides, has_next_row))
                parts.append(("B", tuple(row_sig)))
        if y1 > footer_y:
            st = (app.status[0], app.status[1]) if (app.status and app.status[2] > time.time()) else None
            parts.append(("F", st, app.notice, app.tree.show_hidden))
        return tuple(parts)

    def render_kitty_delta(self, app, width_px, height_px, cols, rows, cell_h=28, use_zlib=True, band_rows=4):
        """Render only dirty horizontal terminal-row bands as Kitty Graphics chunks."""
        w = max(32, int(width_px))
        h = max(32, int(height_px))
        geom = (w, h, cols, rows, cell_h, self._theme_gen)
        reset = False
        if geom != self._band_geom:
            self._band_geom = geom
            self._band_sigs.clear()
            reset = True

        m = self.metrics_for_cell(cell_h)
        ctx, buf = self._ensure_context(w, h)
        # Ensure scroll clamping matches visible rows before computing band signatures
        if app.rows and not app.show_help and not (app.tree.root and app.tree.root.error):
            vis = m.visible_rows(h)
            if app.selected < app.scroll:
                app.scroll = app.selected
            elif app.selected >= app.scroll + vis:
                app.scroll = app.selected - vis + 1
            app.scroll = max(0, min(app.scroll, max(0, len(app.rows) - vis)))

        stride = w * 4
        mv = memoryview(buf)
        parts = []
        chunk_size = 4096
        band_idx = 0
        for r0 in range(0, rows, band_rows):
            r1 = min(rows, r0 + band_rows)
            y0 = r0 * cell_h
            y1 = min(h, r1 * cell_h)
            if y1 <= y0:
                continue
            sig = self._band_signature(app, m, h, y0, y1)
            if not reset and self._band_sigs.get(band_idx) == sig:
                band_idx += 1
                continue
            self._band_sigs[band_idx] = sig
            self._paint(ctx, app, w, h, m, clip_y0=y0, clip_y1=y1)
            bh = y1 - y0
            band_bytes = mv[y0 * stride:y1 * stride]
            if use_zlib:
                payload = zlib.compress(band_bytes, 1)
                comp = ",o=z"
            else:
                payload = band_bytes
                comp = ""
            b64 = base64.b64encode(payload)
            total = len(b64)
            offset = 0
            first = True
            img_id = 10 + band_idx
            parts.append(("\x1b[%d;1H" % (r0 + 1)).encode("ascii"))
            while offset < total or first:
                chunk = b64[offset:offset + chunk_size]
                offset += chunk_size
                more = 1 if offset < total else 0
                if first:
                    header = (
                        "\x1b_Ga=T,i=%d,p=1,f=32%s,s=%d,v=%d,c=%d,r=%d,C=1,q=2,m=%d;"
                        % (img_id, comp, w, bh, cols, r1 - r0, more)
                    ).encode("ascii")
                    first = False
                else:
                    header = ("\x1b_Gm=%d;" % more).encode("ascii")
                parts.append(header)
                parts.append(chunk)
                parts.append(b"\x1b\\")
            band_idx += 1

        if not parts and not reset:
            return b""
        prefix = [b"\x1b[?2026h"]
        if reset:
            prefix.append(b"\x1b_Ga=d,d=A,q=2\x1b\\")
        return b"".join(prefix + parts + [b"\x1b[?2026l"])


# ---------------------------------------------------------------------------
# Kitty Graphics Protocol & PNG helpers


def encode_kitty_frame(rgba_bytes, width, height, cols, rows, image_id=1, use_zlib=True):
    """Encode an RGBA bitmap as synchronized Kitty Graphics chunks."""
    if use_zlib:
        payload = zlib.compress(rgba_bytes, 1)
        comp = ",o=z"
    else:
        payload = rgba_bytes
        comp = ""
    b64 = base64.b64encode(payload)
    chunk_size = 4096
    parts = [b"\x1b[?2026h\x1b[H"]
    total = len(b64)
    offset = 0
    first = True
    while offset < total or first:
        chunk = b64[offset:offset + chunk_size]
        offset += chunk_size
        more = 1 if offset < total else 0
        if first:
            header = (
                "\x1b_Ga=T,i=%d,p=1,f=32%s,s=%d,v=%d,c=%d,r=%d,C=1,q=2,m=%d;"
                % (image_id, comp, width, height, cols, rows, more)
            ).encode("ascii")
            first = False
        else:
            header = ("\x1b_Gm=%d;" % more).encode("ascii")
        parts.append(header)
        parts.append(chunk)
        parts.append(b"\x1b\\")
    parts.append(b"\x1b[?2026l")
    return b"".join(parts)


def save_png(rgba_bytes, width, height, path):
    """Write an RGBA byte buffer as a standard PNG file (stdlib only)."""
    def chunk(tag, data):
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    stride = width * 4
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter type 0 (None)
        raw.extend(rgba_bytes[y * stride:(y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)
