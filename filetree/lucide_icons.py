"""Official Lucide SVG icons (24x24 viewBox) and zero-dependency SVG path parser.

Icons are sourced from lucide-static (ISC license, https://lucide.dev/icons/).
Each icon parses into a list of drawing primitives consumed by gfx.py so we can
render crisp vector icons at exact 14px size and 1px stroke width on Retina displays.
"""

import math
import os
import re

# Raw inner SVG markup from lucide-static@latest (viewBox="0 0 24 24")
ICONS = {
    "folder": (
        '<path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9'
        'L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z" />'
    ),
    "folder-open": (
        '<path d="m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6'
        'a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9'
        'l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2" />'
    ),
    "chevron-right": '<path d="m9 18 6-6-6-6" />',
    "chevron-down": '<path d="m6 9 6 6 6-6" />',
    "image": (
        '<rect width="18" height="18" x="3" y="3" rx="2" ry="2" />'
        '<circle cx="9" cy="9" r="2" />'
        '<path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21" />'
    ),
    "palette": (
        '<path d="M12 22a1 1 0 0 1 0-20 10 9 0 0 1 10 9 5 5 0 0 1-5 5h-2.25'
        'a1.75 1.75 0 0 0-1.4 2.8l.3.4a1.75 1.75 0 0 1-1.4 2.8z" />'
        '<circle cx="13.5" cy="6.5" r=".5" fill="currentColor" />'
        '<circle cx="17.5" cy="10.5" r=".5" fill="currentColor" />'
        '<circle cx="6.5" cy="12.5" r=".5" fill="currentColor" />'
        '<circle cx="8.5" cy="7.5" r=".5" fill="currentColor" />'
    ),
    "file-text": (
        '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706'
        'l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z" />'
        '<path d="M14 2v5a1 1 0 0 0 1 1h5" />'
        '<path d="M10 9H8" />'
        '<path d="M16 13H8" />'
        '<path d="M16 17H8" />'
    ),
    "file-code": (
        '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706'
        'l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z" />'
        '<path d="M14 2v5a1 1 0 0 0 1 1h5" />'
        '<path d="M10 12.5 8 15l2 2.5" />'
        '<path d="m14 12.5 2 2.5-2 2.5" />'
    ),
    "file-spreadsheet": (
        '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706'
        'l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z" />'
        '<path d="M14 2v5a1 1 0 0 0 1 1h5" />'
        '<path d="M8 13h2" />'
        '<path d="M14 13h2" />'
        '<path d="M8 17h2" />'
        '<path d="M14 17h2" />'
    ),
    "file-archive": (
        '<path d="M13.659 22H18a2 2 0 0 0 2-2V8a2.4 2.4 0 0 0-.706-1.706'
        'l-3.588-3.588A2.4 2.4 0 0 0 14 2H6a2 2 0 0 0-2 2v11.5" />'
        '<path d="M14 2v5a1 1 0 0 0 1 1h5" />'
        '<path d="M8 12v-1" />'
        '<path d="M8 18v-2" />'
        '<path d="M8 7V6" />'
        '<circle cx="8" cy="20" r="2" />'
    ),
    "file-audio": (
        '<path d="M4 6.835V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.706.706'
        'l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2h-.343" />'
        '<path d="M14 2v5a1 1 0 0 0 1 1h5" />'
        '<path d="M2 19a2 2 0 0 1 4 0v1a2 2 0 0 1-4 0v-4a6 6 0 0 1 12 0v4a2 2 0 0 1-4 0v-1a2 2 0 0 1 4 0" />'
    ),
    "file-video": (
        '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706'
        'l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z" />'
        '<path d="M14 2v5a1 1 0 0 0 1 1h5" />'
        '<path d="M15.033 13.44a.647.647 0 0 1 0 1.12l-4.065 2.352'
        'a.645.645 0 0 1-.968-.56v-4.704a.645.645 0 0 1 .967-.56z" />'
    ),
    "file-json": (
        '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706'
        'l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z" />'
        '<path d="M14 2v5a1 1 0 0 0 1 1h5" />'
        '<path d="M10 12a1 1 0 0 0-1 1v1a1 1 0 0 1-1 1 1 1 0 0 1 1 1v1a1 1 0 0 0 1 1" />'
        '<path d="M14 18a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1 1 1 0 0 1-1-1v-1a1 1 0 0 0-1-1" />'
    ),
    "lock": (
        '<rect width="18" height="11" x="3" y="11" rx="2" ry="2" />'
        '<path d="M7 11V7a5 5 0 0 1 10 0v4" />'
    ),
    "globe": (
        '<circle cx="12" cy="12" r="10" />'
        '<path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20" />'
        '<path d="M2 12h20" />'
    ),
    "terminal": (
        '<path d="M12 19h8" />'
        '<path d="m4 17 6-6-6-6" />'
    ),
    "database": (
        '<ellipse cx="12" cy="5" rx="9" ry="3" />'
        '<path d="M3 5v14a9 3 0 0 0 18 0V5" />'
        '<path d="M3 12a9 3 0 0 0 18 0" />'
    ),
    "box": (
        '<path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4'
        'A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4'
        'A2 2 0 0 0 21 16Z" />'
        '<path d="m3.3 7 8.7 5 8.7-5" />'
        '<path d="M12 22V12" />'
    ),
    "link-2": (
        '<path d="M9 17H7A5 5 0 0 1 7 7h2" />'
        '<path d="M15 7h2a5 5 0 1 1 0 10h-2" />'
        '<line x1="8" x2="16" y1="12" y2="12" />'
    ),
    "book-open": (
        '<path d="M12 5v16" />'
        '<path d="M20.001 19A2 2 0 0 0 22 17V5a2 2 0 0 0-1.999-2'
        'L16 3.002A5 5 0 0 0 12 5a5 5 0 0 0-4-2H4a2 2 0 0 0-2 2v12'
        'a2 2 0 0 0 1.999 2H8a5 5 0 0 1 4 2 5 5 0 0 1 4-2z" />'
    ),
    "presentation": (
        '<path d="M2 3h20" />'
        '<path d="M21 3v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V3" />'
        '<path d="m7 21 5-5 5 5" />'
    ),
    "type": (
        '<path d="M12 4v16" />'
        '<path d="M4 7V5a1 1 0 0 1 1-1h14a1 1 0 0 1 1 1v2" />'
        '<path d="M9 20h6" />'
    ),
    "file": (
        '<path d="M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706'
        'l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z" />'
        '<path d="M14 2v5a1 1 0 0 0 1 1h5" />'
    ),
    "file-cog": (
        '<path d="M15 8a1 1 0 0 1-1-1V2a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8z" />'
        '<path d="M20 8v12a2 2 0 0 1-2 2h-4.182" />'
        '<path d="m3.305 19.53.923-.382" />'
        '<path d="M4 10.592V4a2 2 0 0 1 2-2h8" />'
        '<path d="m4.228 16.852-.924-.383" />'
        '<path d="m5.852 15.228-.383-.923" />'
        '<path d="m5.852 20.772-.383.924" />'
        '<path d="m8.148 15.228.383-.923" />'
        '<path d="m8.53 21.696-.382-.924" />'
        '<path d="m9.773 16.852.922-.383" />'
        '<path d="m9.773 19.148.922.383" />'
        '<circle cx="7" cy="18" r="3" />'
    ),
    "alert-triangle": (
        '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3" />'
        '<path d="M12 9v4" />'
        '<path d="M12 17h.01" />'
    ),
    "list-tree": (
        '<path d="M8 5h13" />'
        '<path d="M13 12h8" />'
        '<path d="M13 19h8" />'
        '<path d="M3 10a2 2 0 0 0 2 2h3" />'
        '<path d="M3 5v12a2 2 0 0 0 2 2h3" />'
    ),
}

# ---------------------------------------------------------------------------
# SVG primitive & path parser

_TAG_RE = re.compile(r"<(path|rect|circle|ellipse|line)\b([^>]*)/>", re.S)
_ATTR_RE = re.compile(r'([a-zA-Z0-9_-]+)\s*=\s*"([^"]*)"')
_NUM_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_SEP_RE = re.compile(r"[\s,]+")


def _arc_to_beziers(x1, y1, rx, ry, phi_deg, large_arc, sweep, x2, y2):
    """W3C SVG 1.1 Appendix F.6 elliptical arc to cubic Bezier segments."""
    if x1 == x2 and y1 == y2:
        return []
    rx = abs(rx)
    ry = abs(ry)
    if rx == 0 or ry == 0:
        return [("L", x2, y2)]

    phi = math.radians(phi_deg % 360.0)
    cos_p = math.cos(phi)
    sin_p = math.sin(phi)

    dx2 = (x1 - x2) * 0.5
    dy2 = (y1 - y2) * 0.5
    x1p = cos_p * dx2 + sin_p * dy2
    y1p = -sin_p * dx2 + cos_p * dy2

    # Ensure radii are large enough
    rx2 = rx * rx
    ry2 = ry * ry
    x1p2 = x1p * x1p
    y1p2 = y1p * y1p
    lam = x1p2 / rx2 + y1p2 / ry2
    if lam > 1.0:
        s = math.sqrt(lam)
        rx *= s
        ry *= s
        rx2 = rx * rx
        ry2 = ry * ry

    num = max(0.0, rx2 * ry2 - rx2 * y1p2 - ry2 * x1p2)
    den = rx2 * y1p2 + ry2 * x1p2
    factor = math.sqrt(num / den) if den > 0 else 0.0
    if large_arc == sweep:
        factor = -factor

    cxp = factor * (rx * y1p / ry)
    cyp = factor * (-ry * x1p / rx)

    cx = cos_p * cxp - sin_p * cyp + (x1 + x2) * 0.5
    cy = sin_p * cxp + cos_p * cyp + (y1 + y2) * 0.5

    def vec_angle(ux, uy, vx, vy):
        dot = ux * vx + uy * vy
        n = math.sqrt((ux * ux + uy * uy) * (vx * vx + vy * vy))
        if n == 0:
            return 0.0
        c = max(-1.0, min(1.0, dot / n))
        ang = math.acos(c)
        return -ang if (ux * vy - uy * vx) < 0 else ang

    ux = (x1p - cxp) / rx
    uy = (y1p - cyp) / ry
    vx = (-x1p - cxp) / rx
    vy = (-y1p - cyp) / ry

    theta1 = vec_angle(1.0, 0.0, ux, uy)
    dtheta = vec_angle(ux, uy, vx, vy)
    if not sweep and dtheta > 0:
        dtheta -= 2.0 * math.pi
    elif sweep and dtheta < 0:
        dtheta += 2.0 * math.pi

    segs = max(1, int(math.ceil(abs(dtheta) / (math.pi * 0.5))))
    step = dtheta / segs
    t = (4.0 / 3.0) * math.tan(step * 0.25)

    ops = []
    a = theta1
    for _ in range(segs):
        a2 = a + step
        ca, sa = math.cos(a), math.sin(a)
        cb, sb = math.cos(a2), math.sin(a2)

        p1x = ca - t * sa
        p1y = sa + t * ca
        p2x = cb + t * sb
        p2y = sb - t * cb

        c1x = cx + cos_p * (rx * p1x) - sin_p * (ry * p1y)
        c1y = cy + sin_p * (rx * p1x) + cos_p * (ry * p1y)
        c2x = cx + cos_p * (rx * p2x) - sin_p * (ry * p2y)
        c2y = cy + sin_p * (rx * p2x) + cos_p * (ry * p2y)
        ex = cx + cos_p * (rx * cb) - sin_p * (ry * sb)
        ey = cy + sin_p * (rx * cb) + cos_p * (ry * sb)
        ops.append(("C", c1x, c1y, c2x, c2y, ex, ey))
        a = a2
    return ops


def parse_path_d(d):
    """Parse an SVG path `d` string into M/L/C/Q/Z drawing commands."""
    ops = []
    pos = 0
    n = len(d)
    cmd = None
    cx = cy = sx = sy = 0.0
    last_ctrl = None
    last_cmd = None

    def skip_sep():
        nonlocal pos
        m = _SEP_RE.match(d, pos)
        if m:
            pos = m.end()

    def read_num():
        nonlocal pos
        skip_sep()
        m = _NUM_RE.match(d, pos)
        if not m:
            return None
        pos = m.end()
        return float(m.group(0))

    def read_flag():
        nonlocal pos
        skip_sep()
        if pos < n and d[pos] in ("0", "1"):
            val = 1 if d[pos] == "1" else 0
            pos += 1
            return val
        return None

    while pos < n:
        skip_sep()
        if pos >= n:
            break
        ch = d[pos]
        if ch.isalpha():
            cmd = ch
            pos += 1
        elif cmd is None:
            raise ValueError("SVG path missing initial command: %r" % d)

        if cmd in ("M", "m"):
            x, y = read_num(), read_num()
            if x is None or y is None:
                break
            if cmd == "m":
                x += cx
                y += cy
            ops.append(("M", x, y))
            cx, cy = x, y
            sx, sy = x, y
            last_ctrl = None
            last_cmd = cmd
            # Implicit subsequent coordinate pairs are treated as L/l
            cmd = "l" if cmd == "m" else "L"
        elif cmd in ("L", "l"):
            x, y = read_num(), read_num()
            if x is None or y is None:
                break
            if cmd == "l":
                x += cx
                y += cy
            ops.append(("L", x, y))
            cx, cy = x, y
            last_ctrl = None
            last_cmd = cmd
        elif cmd in ("H", "h"):
            x = read_num()
            if x is None:
                break
            if cmd == "h":
                x += cx
            ops.append(("L", x, cy))
            cx = x
            last_ctrl = None
            last_cmd = cmd
        elif cmd in ("V", "v"):
            y = read_num()
            if y is None:
                break
            if cmd == "v":
                y += cy
            ops.append(("L", cx, y))
            cy = y
            last_ctrl = None
            last_cmd = cmd
        elif cmd in ("C", "c"):
            vals = [read_num() for _ in range(6)]
            if any(v is None for v in vals):
                break
            x1, y1, x2, y2, x, y = vals
            if cmd == "c":
                x1 += cx; y1 += cy
                x2 += cx; y2 += cy
                x += cx; y += cy
            ops.append(("C", x1, y1, x2, y2, x, y))
            last_ctrl = (x2, y2)
            cx, cy = x, y
            last_cmd = cmd
        elif cmd in ("S", "s"):
            vals = [read_num() for _ in range(4)]
            if any(v is None for v in vals):
                break
            x2, y2, x, y = vals
            if cmd == "s":
                x2 += cx; y2 += cy
                x += cx; y += cy
            if last_cmd in ("C", "c", "S", "s") and last_ctrl is not None:
                x1 = 2 * cx - last_ctrl[0]
                y1 = 2 * cy - last_ctrl[1]
            else:
                x1, y1 = cx, cy
            ops.append(("C", x1, y1, x2, y2, x, y))
            last_ctrl = (x2, y2)
            cx, cy = x, y
            last_cmd = cmd
        elif cmd in ("Q", "q"):
            vals = [read_num() for _ in range(4)]
            if any(v is None for v in vals):
                break
            x1, y1, x, y = vals
            if cmd == "q":
                x1 += cx; y1 += cy
                x += cx; y += cy
            ops.append(("Q", x1, y1, x, y))
            last_ctrl = (x1, y1)
            cx, cy = x, y
            last_cmd = cmd
        elif cmd in ("A", "a"):
            rx = read_num()
            ry = read_num()
            rot = read_num()
            la = read_flag()
            sw = read_flag()
            x = read_num()
            y = read_num()
            if None in (rx, ry, rot, la, sw, x, y):
                break
            if cmd == "a":
                x += cx
                y += cy
            ops.extend(_arc_to_beziers(cx, cy, rx, ry, rot, la, sw, x, y))
            cx, cy = x, y
            last_ctrl = None
            last_cmd = cmd
        elif cmd in ("Z", "z"):
            ops.append(("Z",))
            cx, cy = sx, sy
            last_ctrl = None
            last_cmd = cmd
            cmd = None
        else:
            raise ValueError("Unsupported SVG command %r in %r" % (cmd, d))
    return ops


def _parse_svg(svg):
    shapes = []
    for tag, raw_attrs in _TAG_RE.findall(svg):
        attrs = dict(_ATTR_RE.findall(raw_attrs))
        filled = attrs.get("fill", "none") != "none"
        if tag == "path":
            ops = parse_path_d(attrs["d"])
            shapes.append(("path", ops, filled))
        elif tag == "rect":
            x = float(attrs.get("x", 0))
            y = float(attrs.get("y", 0))
            w = float(attrs["width"])
            h = float(attrs["height"])
            rx = float(attrs.get("rx", attrs.get("ry", 0)))
            ry = float(attrs.get("ry", rx))
            shapes.append(("rect", x, y, w, h, rx, ry, filled))
        elif tag == "circle":
            cx = float(attrs.get("cx", 0))
            cy = float(attrs.get("cy", 0))
            r = float(attrs["r"])
            shapes.append(("ellipse", cx - r, cy - r, r * 2, r * 2, filled))
        elif tag == "ellipse":
            cx = float(attrs.get("cx", 0))
            cy = float(attrs.get("cy", 0))
            rx = float(attrs["rx"])
            ry = float(attrs["ry"])
            shapes.append(("ellipse", cx - rx, cy - ry, rx * 2, ry * 2, filled))
        elif tag == "line":
            x1 = float(attrs["x1"])
            y1 = float(attrs["y1"])
            x2 = float(attrs["x2"])
            y2 = float(attrs["y2"])
            shapes.append(("path", [("M", x1, y1), ("L", x2, y2)], False))
    return shapes


_CACHE = {}


def get_icon_ops(name):
    if name not in _CACHE:
        svg = ICONS.get(name, ICONS["file"])
        _CACHE[name] = _parse_svg(svg)
    return _CACHE[name]


# ---------------------------------------------------------------------------
# File extension / name -> (lucide_icon_name, color_role)

_BY_NAME = {
    "makefile": ("terminal", "sheet"),
    "dockerfile": ("terminal", "sheet"),
    "justfile": ("terminal", "sheet"),
    "rakefile": ("terminal", "sheet"),
    "gemfile": ("terminal", "sheet"),
    "vagrantfile": ("terminal", "sheet"),
    "package.json": ("file-json", "config"),
    "go.mod": ("file-cog", "config"),
    "go.sum": ("file-cog", "config"),
    "cargo.toml": ("file-cog", "config"),
    "pyproject.toml": ("file-cog", "config"),
    ".editorconfig": ("file-cog", "config"),
    ".gitignore": ("file-cog", "config"),
    ".gitattributes": ("file-cog", "config"),
    ".dockerignore": ("file-cog", "config"),
    ".npmrc": ("file-cog", "config"),
    ".env": ("file-cog", "config"),
    "package-lock.json": ("lock", "config"),
    "yarn.lock": ("lock", "config"),
    "pnpm-lock.yaml": ("lock", "config"),
    "cargo.lock": ("lock", "config"),
    "poetry.lock": ("lock", "config"),
}

_GROUPS = (
    ("image", "image", {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".ico", ".raw"}),
    ("palette", "image", {".svg", ".psd", ".ai", ".fig", ".sketch", ".css", ".scss", ".sass", ".less"}),
    ("file-text", "pdf", {".pdf"}),
    ("book-open", "doc", {".epub", ".mobi"}),
    ("file-spreadsheet", "sheet", {".xls", ".xlsx", ".xlsm", ".ods", ".csv", ".tsv", ".numbers"}),
    ("presentation", "slide", {".ppt", ".pptx", ".odp", ".key"}),
    ("file-text", "doc", {".doc", ".docx", ".odt", ".rtf", ".pages"}),
    ("file-text", "text", {".md", ".mdx", ".markdown", ".rst", ".txt", ".org", ".log"}),
    ("globe", "html", {".html", ".htm", ".xhtml", ".xml", ".vue", ".svelte", ".astro"}),
    ("file-code", "code", {
        ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs",
        ".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".java", ".kt", ".kts",
        ".swift", ".rb", ".php", ".lua", ".cs", ".scala", ".dart", ".zig",
        ".ex", ".exs", ".hs", ".sql", ".graphql", ".gql", ".r", ".m", ".mm",
        ".pl", ".clj",
    }),
    ("terminal", "sheet", {".sh", ".bash", ".zsh", ".fish", ".ps1", ".bat", ".cmd"}),
    ("file-json", "config", {".json", ".jsonc"}),
    ("file-cog", "config", {".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env", ".plist", ".properties"}),
    ("lock", "config", {".lock", ".pem", ".key", ".crt", ".cer", ".pub", ".p12"}),
    ("file-archive", "archive", {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".zst", ".dmg", ".pkg", ".iso", ".deb", ".rpm", ".jar", ".war", ".whl"}),
    ("file-audio", "image", {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac", ".opus", ".wma"}),
    ("file-video", "image", {".mp4", ".mov", ".mkv", ".avi", ".webm", ".flv", ".m4v", ".wmv"}),
    ("database", "code", {".db", ".sqlite", ".sqlite3", ".duckdb"}),
    ("type", "text", {".ttf", ".otf", ".woff", ".woff2", ".ttc"}),
    ("box", "code", {".glb", ".gltf", ".obj", ".stl", ".ply"}),
)

_BY_EXT = {ext: (icon, role) for icon, role, exts in _GROUPS for ext in exts}


def lucide_icon_for(node, expanded=False):
    """Return (lucide_icon_name, color_role) for a tree Node."""
    if node.is_dir:
        return ("folder-open" if expanded else "folder", "folder")
    if node.broken:
        return ("link-2", "error")
    lower = node.name.lower()
    if lower in _BY_NAME:
        return _BY_NAME[lower]
    ext = os.path.splitext(lower)[1]
    if ext in _BY_EXT:
        return _BY_EXT[ext]
    if node.is_link:
        return ("link-2", "code")
    return ("file", "text")
