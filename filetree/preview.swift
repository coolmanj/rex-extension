import AppKit
import Darwin
import Foundation
import ImageIO
import PDFKit
import QuickLookUI
import WebKit

// MARK: - File type routing

enum ViewerKind: String {
    case pdf
    case image
    case markdown
    case table
    case code
    case quicklook
}

private let imageExtensions: Set<String> = [
    "png", "jpg", "jpeg", "gif", "webp", "bmp", "ico",
    "tiff", "tif", "heic", "heif", "avif", "svg",
]

private let markdownExtensions: Set<String> = [
    "md", "markdown", "mdx", "mkd",
]

private let tableExtensions: Set<String> = [
    "csv", "tsv",
]

private let quickLookPreferredExtensions: Set<String> = [
    "docx", "doc", "xlsx", "xls", "pptx", "ppt",
    "pages", "numbers", "key", "rtf", "rtfd", "odt", "ods", "odp",
    "mp3", "wav", "m4a", "aac", "ogg", "opus", "flac", "aiff",
    "mp4", "mov", "m4v", "webm", "avi", "mkv",
    "usdz", "obj", "dae", "scn", "glb", "gltf",
    "zip", "tar", "gz", "tgz", "bz2", "xz", "7z", "rar",
    "dmg", "pkg", "epub", "ttf", "otf", "woff", "woff2",
]

private let codeExtensions: Set<String> = [
    "py", "pyi", "pyw", "js", "mjs", "cjs", "jsx", "ts", "mts", "cts", "tsx",
    "swift", "m", "mm", "h", "hpp", "hh", "c", "cc", "cpp", "cxx",
    "rs", "go", "java", "kt", "kts", "scala", "rb", "php", "pl", "pm",
    "lua", "sh", "bash", "zsh", "fish", "ksh", "ps1", "bat", "cmd",
    "sql", "graphql", "gql", "proto", "thrift",
    "json", "jsonc", "json5", "yaml", "yml", "toml", "ini", "cfg", "conf", "env",
    "xml", "plist", "html", "htm", "xhtml", "css", "scss", "sass", "less",
    "vue", "svelte", "astro", "zig", "nim", "ex", "exs", "erl", "hrl",
    "clj", "cljs", "hs", "ml", "mli", "fs", "fsx", "r", "jl", "dart",
    "tf", "tfvars", "hcl", "nix", "vim", "el", "cmake", "gradle", "sbt",
    "txt", "log", "diff", "patch", "gitignore", "gitattributes", "editorconfig",
    "dockerfile", "makefile", "rakefile", "gemfile", "podfile", "procfile",
    "lock", "sum", "mod", "license", "readme", "authors", "changelog", "todo",
]

private let codeFilenames: Set<String> = [
    "makefile", "dockerfile", "containerfile", "rakefile", "gemfile", "podfile",
    "procfile", "brewfile", "vagrantfile", "justfile", "cmakelists.txt",
    ".gitignore", ".gitattributes", ".editorconfig", ".zshrc", ".bashrc",
    ".zprofile", ".bash_profile", ".vimrc", ".env", ".env.local",
    ".env.example", ".prettierrc", ".eslintrc", "license", "readme",
]

private let maxTextBytes = 2 * 1024 * 1024

func detectViewerKind(url: URL) -> ViewerKind {
    let ext = url.pathExtension.lowercased()
    let name = url.lastPathComponent.lowercased()
    if ext == "pdf" { return .pdf }
    if imageExtensions.contains(ext) { return .image }
    if markdownExtensions.contains(ext) { return .markdown }
    if tableExtensions.contains(ext) { return .table }
    if quickLookPreferredExtensions.contains(ext) { return .quicklook }
    if codeExtensions.contains(ext) || codeFilenames.contains(name) { return .code }
    if isLikelyUTF8Text(url: url) { return .code }
    return .quicklook
}

func isLikelyUTF8Text(url: URL) -> Bool {
    guard let handle = try? FileHandle(forReadingFrom: url) else { return false }
    defer { try? handle.close() }
    guard let data = try? handle.read(upToCount: 8192), !data.isEmpty else {
        // Empty file is safely viewable as text
        return true
    }
    if data.contains(0) { return false }
    var ctrl = 0
    for byte in data {
        if byte < 0x20 && byte != 0x09 && byte != 0x0A && byte != 0x0D {
            ctrl += 1
        }
    }
    return Double(ctrl) / Double(data.count) < 0.05
}

func formatBytes(_ bytes: Int64) -> String {
    if bytes < 1024 { return "\(bytes) B" }
    let kb = Double(bytes) / 1024.0
    if kb < 1024 { return String(format: "%.1f KB", kb) }
    let mb = kb / 1024.0
    if mb < 1024 { return String(format: "%.1f MB", mb) }
    return String(format: "%.2f GB", mb / 1024.0)
}

func abbreviatePath(_ path: String) -> String {
    let home = NSHomeDirectory()
    if path.hasPrefix(home) {
        return "~" + path.dropFirst(home.count)
    }
    return path
}

func htmlEscape(_ s: String) -> String {
    var out = ""
    out.reserveCapacity(s.count)
    for ch in s.unicodeScalars {
        switch ch {
        case "&": out += "&amp;"
        case "<": out += "&lt;"
        case ">": out += "&gt;"
        case "\"": out += "&quot;"
        case "'": out += "&#39;"
        default: out.unicodeScalars.append(ch)
        }
    }
    return out
}

func jsonStringLiteral(_ s: String) -> String {
    guard let data = try? JSONSerialization.data(withJSONObject: [s], options: []),
          let arr = String(data: data, encoding: .utf8),
          arr.count >= 2
    else { return "\"\"" }
    return String(arr.dropFirst().dropLast())
}

// MARK: - Read text helper

struct LoadedText {
    let text: String
    let truncated: Bool
    let totalBytes: Int64
}

func readTextFile(url: URL) -> LoadedText {
    let attrs = (try? FileManager.default.attributesOfItem(atPath: url.path)) ?? [:]
    let totalBytes = (attrs[.size] as? Int64) ?? 0
    guard let handle = try? FileHandle(forReadingFrom: url) else {
        return LoadedText(text: "无法读取文件", truncated: false, totalBytes: totalBytes)
    }
    defer { try? handle.close() }
    let data = (try? handle.read(upToCount: maxTextBytes)) ?? Data()
    let truncated = totalBytes > Int64(maxTextBytes)
    if let s = String(data: data, encoding: .utf8) {
        return LoadedText(text: s, truncated: truncated, totalBytes: totalBytes)
    }
    if let s = String(data: data, encoding: .utf16) {
        return LoadedText(text: s, truncated: truncated, totalBytes: totalBytes)
    }
    if let s = String(data: data, encoding: .isoLatin1) {
        return LoadedText(text: s, truncated: truncated, totalBytes: totalBytes)
    }
    return LoadedText(text: String(decoding: data, as: UTF8.self), truncated: truncated, totalBytes: totalBytes)
}

func readImageDimensions(url: URL) -> (Int, Int)? {
    guard let src = CGImageSourceCreateWithURL(url as CFURL, nil),
          let props = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any],
          let w = props[kCGImagePropertyPixelWidth] as? Int,
          let h = props[kCGImagePropertyPixelHeight] as? Int
    else { return nil }
    return (w, h)
}

// MARK: - Offline HTML Generators

enum HTMLBuilder {
    static let baseCSS = """
    :root {
      color-scheme: light dark;
      --bg: #ffffff;
      --bg-alt: #f6f7f9;
      --fg: #1f2328;
      --muted: #636c76;
      --border: #d8dee4;
      --accent: #0969da;
      --code-bg: #f3f4f6;
      --kw: #cf222e;
      --str: #0a3069;
      --num: #0550ae;
      --cmt: #6e7781;
      --fn: #8250df;
      --tag: #116329;
      --attr: #0550ae;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #16181c;
        --bg-alt: #1e2127;
        --fg: #e6edf3;
        --muted: #8b949e;
        --border: #30363d;
        --accent: #58a6ff;
        --code-bg: #1f242c;
        --kw: #ff7b72;
        --str: #a5d6ff;
        --num: #79c0ff;
        --cmt: #8b949e;
        --fn: #d2a8ff;
        --tag: #7ee787;
        --attr: #79c0ff;
      }
    }
    * { box-sizing: border-box; }
    html, body {
      margin: 0;
      padding: 0;
      background: var(--bg);
      color: var(--fg);
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", sans-serif;
      font-size: 14px;
      line-height: 1.65;
      -webkit-font-smoothing: antialiased;
    }
    .banner {
      padding: 8px 16px;
      font-size: 12px;
      color: var(--muted);
      background: var(--bg-alt);
      border-bottom: 1px solid var(--border);
    }
    .search-bar {
      display: none;
      position: fixed;
      top: 10px;
      right: 16px;
      z-index: 999;
      background: var(--bg-alt);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 4px 8px;
      box-shadow: 0 4px 16px rgba(0,0,0,0.18);
      align-items: center;
      gap: 6px;
    }
    .search-bar.open { display: flex; }
    .search-bar input {
      background: var(--bg);
      color: var(--fg);
      border: 1px solid var(--border);
      border-radius: 5px;
      padding: 3px 7px;
      font-size: 12px;
      width: 180px;
      outline: none;
    }
    .search-bar button {
      background: transparent;
      color: var(--fg);
      border: 1px solid var(--border);
      border-radius: 5px;
      padding: 2px 7px;
      font-size: 11px;
      cursor: pointer;
    }
    .search-bar .count {
      font-size: 11px;
      color: var(--muted);
      min-width: 34px;
      text-align: center;
    }
    """

    static let searchJS = """
    (function() {
      const bar = document.createElement('div');
      bar.className = 'search-bar';
      bar.innerHTML = '<input type="text" placeholder="查找..." /><span class="count"></span><button data-dir="-1">↑</button><button data-dir="1">↓</button><button data-close="1">×</button>';
      document.body.appendChild(bar);
      const input = bar.querySelector('input');
      const countEl = bar.querySelector('.count');
      window.__ftOpenSearch = function() {
        bar.classList.add('open');
        input.focus();
        input.select();
      };
      window.__ftCloseSearch = function() {
        bar.classList.remove('open');
        if (window.getSelection) window.getSelection().removeAllRanges();
        countEl.textContent = '';
      };
      function findNext(back) {
        const q = input.value;
        if (!q) return;
        const ok = window.find(q, false, back, true, false, false, false);
        countEl.textContent = ok ? '✓' : '无匹配';
      }
      input.addEventListener('keydown', function(e) {
        if (e.key === 'Enter') { e.preventDefault(); findNext(e.shiftKey); }
        else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); window.__ftCloseSearch(); }
      });
      bar.querySelectorAll('button').forEach(function(btn) {
        btn.addEventListener('click', function() {
          if (btn.dataset.close) window.__ftCloseSearch();
          else findNext(btn.dataset.dir === '-1');
        });
      });
    })();
    """

    static func imageHTML(url: URL, dims: (Int, Int)?) -> String {
        let src = url.absoluteString
        let dimLabel = dims.map { "\($0.0) × \($0.1)" } ?? ""
        return """
        <!doctype html>
        <html lang="zh-CN">
        <head>
        <meta charset="utf-8" />
        <style>
        \(baseCSS)
        html, body {
          width: 100%;
          height: 100%;
          overflow: auto;
          background:
            linear-gradient(45deg, rgba(128,128,128,0.08) 25%, transparent 25%),
            linear-gradient(-45deg, rgba(128,128,128,0.08) 25%, transparent 25%),
            linear-gradient(45deg, transparent 75%, rgba(128,128,128,0.08) 75%),
            linear-gradient(-45deg, transparent 75%, rgba(128,128,128,0.08) 75%),
            var(--bg);
          background-size: 20px 20px;
          background-position: 0 0, 0 10px, 10px -10px, -10px 0;
        }
        #stage {
          min-width: 100%;
          min-height: 100%;
          display: flex;
          align-items: center;
          justify-content: center;
          padding: 20px;
        }
        img {
          display: block;
          max-width: calc(100vw - 40px);
          max-height: calc(100vh - 40px);
          object-fit: contain;
          border-radius: 4px;
          box-shadow: 0 6px 28px rgba(0, 0, 0, 0.22);
          cursor: zoom-in;
          transition: transform 0.12s ease;
        }
        body.zoomed img {
          max-width: none;
          max-height: none;
          cursor: zoom-out;
        }
        #badge {
          position: fixed;
          right: 14px;
          bottom: 12px;
          padding: 3px 8px;
          border-radius: 6px;
          background: rgba(0, 0, 0, 0.55);
          color: #fff;
          font-size: 11px;
          font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
          pointer-events: none;
        }
        </style>
        </head>
        <body>
        <div id="stage"><img id="pic" src="\(htmlEscape(src))" alt="\(htmlEscape(url.lastPathComponent))" /></div>
        \(dimLabel.isEmpty ? "" : "<div id=\"badge\">\(dimLabel) · 适应</div>")
        <script>
        const img = document.getElementById('pic');
        const badge = document.getElementById('badge');
        let scale = 0; // 0 = fit
        const dim = \(jsonStringLiteral(dimLabel));
        function apply() {
          if (scale === 0) {
            document.body.classList.remove('zoomed');
            img.style.width = '';
            img.style.height = '';
            if (badge) badge.textContent = (dim ? dim + ' · ' : '') + '适应';
          } else {
            document.body.classList.add('zoomed');
            const nw = img.naturalWidth || img.width;
            img.style.width = Math.max(16, Math.round(nw * scale)) + 'px';
            img.style.height = 'auto';
            if (badge) badge.textContent = (dim ? dim + ' · ' : '') + Math.round(scale * 100) + '%';
          }
        }
        window.__ftZoom = function(delta) {
          if (delta === 0) { scale = 0; }
          else {
            if (scale === 0) scale = 1.0;
            scale = Math.max(0.1, Math.min(8.0, scale + delta));
          }
          apply();
        };
        img.addEventListener('click', function() {
          scale = (scale === 0) ? 1.0 : 0;
          apply();
        });
        </script>
        </body>
        </html>
        """
    }

    static func codeHTML(text: String, ext: String, truncated: Bool, totalBytes: Int64) -> String {
        let banner = truncated
            ? "<div class=\"banner\">文件较大（\(formatBytes(totalBytes))），仅显示前 2.0 MB 内容。</div>"
            : ""
        let rawEsc = htmlEscape(text)
        return #"""
        <!doctype html>
        <html lang="zh-CN">
        <head>
        <meta charset="utf-8" />
        <style>
        \#(baseCSS)
        body {
          font-family: ui-monospace, "SF Mono", Menlo, monospace;
          font-size: 12.5px;
          line-height: 1.55;
        }
        pre.code {
          margin: 0;
          padding: 12px 18px 24px 0;
          white-space: pre;
          tab-size: 4;
          flex: 1;
          overflow-x: auto;
        }
        body.softwrap pre.code {
          white-space: pre-wrap;
          word-break: break-word;
          overflow-x: hidden;
        }
        table.lines {
          border-collapse: collapse;
          width: 100%;
          table-layout: auto;
        }
        table.lines td {
          vertical-align: top;
          padding: 0;
        }
        table.lines td.ln {
          width: 1%;
          min-width: 44px;
          padding: 0 12px 0 14px;
          text-align: right;
          color: var(--muted);
          user-select: none;
          -webkit-user-select: none;
          opacity: 0.65;
          border-right: 1px solid var(--border);
        }
        table.lines td.src {
          padding-left: 14px;
          padding-right: 18px;
          white-space: pre;
        }
        body.softwrap table.lines td.src {
          white-space: pre-wrap;
          word-break: break-word;
        }
        .kw { color: var(--kw); font-weight: 500; }
        .str { color: var(--str); }
        .num { color: var(--num); }
        .cmt { color: var(--cmt); font-style: italic; }
        .tag { color: var(--tag); }
        .attr { color: var(--attr); }
        </style>
        </head>
        <body>
        \#(banner)
        <pre id="raw" style="display:none">\#(rawEsc)</pre>
        <div id="mount" style="padding: 8px 0 24px 0;"></div>
        <script>
        (function() {
          const ext = \#(jsonStringLiteral(ext.lowercased()));
          const raw = document.getElementById('raw').textContent;
          const esc = s => s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
          const KW = new Set((
            'if else elif fi then for while do done in break continue return yield async await ' +
            'def class struct enum protocol extension trait impl fn func function var let const ' +
            'import from export package module public private protected internal static final override ' +
            'try catch finally except throw throws new delete typeof instanceof nil null None true false True False ' +
            'self super this match switch case default guard defer where typealias interface implements extends ' +
            'and or not mut ref pub use as local end repeat until'
          ).split(/\s+/));

          function highlightLine(line) {
            if (!line) return '';
            const isHashCmt = /^(py|pyi|sh|bash|zsh|fish|rb|pl|yaml|yml|toml|ini|cfg|conf|r|makefile|dockerfile)$/i.test(ext);
            const isSlashCmt = /^(js|mjs|cjs|jsx|ts|tsx|swift|c|cc|cpp|h|hpp|m|mm|rs|go|java|kt|scala|php|css|scss|less|dart|zig)$/i.test(ext);
            const isJson = ext === 'json' || ext === 'jsonc' || ext === 'json5';
            if (isHashCmt && /^\s*#/.test(line)) return '<span class="cmt">' + esc(line) + '</span>';
            if (isSlashCmt && /^\s*\/\//.test(line)) return '<span class="cmt">' + esc(line) + '</span>';
            if ((ext === 'sql' || ext === 'lua') && /^\s*--/.test(line)) return '<span class="cmt">' + esc(line) + '</span>';
            if (line.length > 600) return esc(line);

            const re = /(\/\/.*$|#.*$|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g;
            let out = '';
            let last = 0;
            let m;
            while ((m = re.exec(line)) !== null) {
              out += esc(line.slice(last, m.index));
              const tok = m[0];
              if (tok.startsWith('//') && isSlashCmt) {
                out += '<span class="cmt">' + esc(tok) + '</span>';
              } else if (tok.startsWith('#') && isHashCmt) {
                out += '<span class="cmt">' + esc(tok) + '</span>';
              } else if (tok[0] === '"' || tok[0] === "'" || tok[0] === '`') {
                if (isJson && /^\s*:/.test(line.slice(m.index + tok.length))) {
                  out += '<span class="attr">' + esc(tok) + '</span>';
                } else {
                  out += '<span class="str">' + esc(tok) + '</span>';
                }
              } else if (/^\d/.test(tok)) {
                out += '<span class="num">' + esc(tok) + '</span>';
              } else if (KW.has(tok)) {
                out += '<span class="kw">' + esc(tok) + '</span>';
              } else {
                out += esc(tok);
              }
              last = m.index + tok.length;
            }
            out += esc(line.slice(last));
            return out;
          }

          const lines = raw.split(/\r?\n/);
          const maxRendered = 15000;
          const useSimple = lines.length > maxRendered;
          const mount = document.getElementById('mount');
          if (useSimple) {
            const pre = document.createElement('pre');
            pre.className = 'code';
            pre.style.paddingLeft = '16px';
            pre.textContent = raw;
            mount.appendChild(pre);
          } else {
            const tbl = document.createElement('table');
            tbl.className = 'lines';
            const tbody = document.createElement('tbody');
            tbl.appendChild(tbody);
            mount.appendChild(tbl);
            const buildChunk = (start, end) => {
              const frag = [];
              for (let i = start; i < end; i++) {
                frag.push('<tr><td class="ln">' + (i + 1) + '</td><td class="src">' + highlightLine(lines[i]) + '</td></tr>');
              }
              return frag.join('');
            };
            const firstEnd = Math.min(lines.length, 150);
            tbody.insertAdjacentHTML('beforeend', buildChunk(0, firstEnd));
            let next = firstEnd;
            const step = () => {
              if (next >= lines.length) return;
              const end = Math.min(lines.length, next + 400);
              tbody.insertAdjacentHTML('beforeend', buildChunk(next, end));
              next = end;
              if (next < lines.length) requestAnimationFrame(step);
            };
            if (next < lines.length) requestAnimationFrame(step);
          }

          window.__ftToggleWrap = function() {
            document.body.classList.toggle('softwrap');
            return document.body.classList.contains('softwrap');
          };
          window.__ftRawText = raw;
        })();
        </script>
        <script>\#(searchJS)</script>
        </body>
        </html>
        """#
    }

    static func markdownHTML(text: String, baseDirURL: URL, truncated: Bool, totalBytes: Int64) -> String {
        let banner = truncated
            ? "<div class=\"banner\">文件较大（\(formatBytes(totalBytes))），仅显示前 2.0 MB 内容。</div>"
            : ""
        let baseHref = baseDirURL.absoluteString.hasSuffix("/")
            ? baseDirURL.absoluteString
            : (baseDirURL.absoluteString + "/")
        let rawEsc = htmlEscape(text)
        return #"""
        <!doctype html>
        <html lang="zh-CN">
        <head>
        <meta charset="utf-8" />
        <base href="\#(htmlEscape(baseHref))" />
        <style>
        \#(baseCSS)
        #md {
          max-width: 860px;
          margin: 0 auto;
          padding: 28px 36px 56px;
        }
        #raw-view {
          display: none;
          margin: 0;
          padding: 18px 24px 48px;
          font-family: ui-monospace, "SF Mono", Menlo, monospace;
          font-size: 12.5px;
          line-height: 1.55;
          white-space: pre-wrap;
          word-break: break-word;
        }
        body.source #md { display: none; }
        body.source #raw-view { display: block; }
        #md h1, #md h2, #md h3, #md h4 { margin: 1.4em 0 0.6em; line-height: 1.3; font-weight: 600; }
        #md h1 { font-size: 1.9em; padding-bottom: 0.3em; border-bottom: 1px solid var(--border); }
        #md h2 { font-size: 1.45em; padding-bottom: 0.25em; border-bottom: 1px solid var(--border); }
        #md h3 { font-size: 1.2em; }
        #md p, #md ul, #md ol, #md blockquote, #md pre, #md table { margin: 0 0 1em; }
        #md a { color: var(--accent); text-decoration: none; }
        #md a:hover { text-decoration: underline; }
        #md code {
          font-family: ui-monospace, "SF Mono", Menlo, monospace;
          font-size: 0.9em;
          background: var(--code-bg);
          padding: 0.15em 0.4em;
          border-radius: 5px;
        }
        #md pre {
          background: var(--code-bg);
          border: 1px solid var(--border);
          border-radius: 8px;
          padding: 14px 16px;
          overflow-x: auto;
        }
        #md pre code {
          background: transparent;
          padding: 0;
          font-size: 12.5px;
          line-height: 1.55;
        }
        #md blockquote {
          border-left: 3px solid var(--accent);
          padding: 0.2em 1em;
          color: var(--muted);
          margin-left: 0;
        }
        #md table {
          border-collapse: collapse;
          width: 100%;
          display: block;
          overflow-x: auto;
        }
        #md th, #md td {
          border: 1px solid var(--border);
          padding: 6px 12px;
          text-align: left;
        }
        #md th { background: var(--bg-alt); font-weight: 600; }
        #md hr { border: 0; border-top: 1px solid var(--border); margin: 1.6em 0; }
        #md img { max-width: 100%; border-radius: 6px; }
        #md li.task { list-style: none; margin-left: -1.3em; }
        </style>
        </head>
        <body>
        \#(banner)
        <article id="md"></article>
        <pre id="raw-view">\#(rawEsc)</pre>
        <script>
        (function() {
          const raw = document.getElementById('raw-view').textContent;
          const esc = s => s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');

          function inline(s) {
            const codes = [];
            s = s.replace(/`([^`]+)`/g, (_, c) => { codes.push('<code>' + esc(c) + '</code>'); return '\u0000' + (codes.length - 1) + '\u0000'; });
            s = esc(s);
            s = s.replace(/!\[([^\]]*)\]\(([^)]+)\)/g, (_, alt, u) => '<img alt="' + alt + '" src="' + u + '" />');
            s = s.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, u) => '<a href="' + u + '">' + label + '</a>');
            s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
            s = s.replace(/__([^_]+)__/g, '<strong>$1</strong>');
            s = s.replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
            s = s.replace(/~~([^~]+)~~/g, '<del>$1</del>');
            s = s.replace(/\u0000(\d+)\u0000/g, (_, i) => codes[+i]);
            return s;
          }

          function render(md) {
            const lines = md.replace(/\r\n/g, '\n').split('\n');
            const out = [];
            let i = 0;
            while (i < lines.length) {
              const line = lines[i];
              if (/^```/.test(line)) {
                const lang = line.slice(3).trim();
                const buf = [];
                i++;
                while (i < lines.length && !/^```/.test(lines[i])) { buf.push(lines[i]); i++; }
                i++;
                out.push('<pre><code class="lang-' + esc(lang) + '">' + esc(buf.join('\n')) + '</code></pre>');
                continue;
              }
              if (/^\s*$/.test(line)) { i++; continue; }
              const hm = line.match(/^(#{1,6})\s+(.*)$/);
              if (hm) {
                const lvl = hm[1].length;
                out.push('<h' + lvl + '>' + inline(hm[2]) + '</h' + lvl + '>');
                i++; continue;
              }
              if (/^(\*\s*\*\s*\*|-\s*-\s*-|_\s*_\s*_)\s*$/.test(line)) {
                out.push('<hr />'); i++; continue;
              }
              if (/^>\s?/.test(line)) {
                const buf = [];
                while (i < lines.length && /^>\s?/.test(lines[i])) { buf.push(lines[i].replace(/^>\s?/, '')); i++; }
                out.push('<blockquote>' + buf.map(inline).join('<br />') + '</blockquote>');
                continue;
              }
              if (line.includes('|') && i + 1 < lines.length && /^\s*\|?\s*:?-{3,}/.test(lines[i + 1])) {
                const splitRow = r => r.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
                const heads = splitRow(line);
                i += 2;
                const rows = [];
                while (i < lines.length && lines[i].includes('|') && !/^\s*$/.test(lines[i])) {
                  rows.push(splitRow(lines[i])); i++;
                }
                let t = '<table><thead><tr>' + heads.map(h => '<th>' + inline(h) + '</th>').join('') + '</tr></thead><tbody>';
                for (const r of rows) {
                  t += '<tr>' + r.map(c => '<td>' + inline(c) + '</td>').join('') + '</tr>';
                }
                out.push(t + '</tbody></table>');
                continue;
              }
              if (/^\s*[-*+]\s+/.test(line)) {
                const items = [];
                while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
                  const content = lines[i].replace(/^\s*[-*+]\s+/, '');
                  const tm = content.match(/^\[( |x|X)\]\s+(.*)$/);
                  if (tm) {
                    const checked = tm[1].toLowerCase() === 'x' ? 'checked ' : '';
                    items.push('<li class="task"><input type="checkbox" disabled ' + checked + '/> ' + inline(tm[2]) + '</li>');
                  } else {
                    items.push('<li>' + inline(content) + '</li>');
                  }
                  i++;
                }
                out.push('<ul>' + items.join('') + '</ul>');
                continue;
              }
              if (/^\s*\d+\.\s+/.test(line)) {
                const items = [];
                while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
                  items.push('<li>' + inline(lines[i].replace(/^\s*\d+\.\s+/, '')) + '</li>');
                  i++;
                }
                out.push('<ol>' + items.join('') + '</ol>');
                continue;
              }
              const para = [];
              while (i < lines.length && !/^\s*$/.test(lines[i]) && !/^(#{1,6}\s|```|>\s?|\s*[-*+]\s+|\s*\d+\.\s+)/.test(lines[i])) {
                para.push(lines[i]); i++;
              }
              out.push('<p>' + inline(para.join(' ')) + '</p>');
            }
            return out.join('\n');
          }

          document.getElementById('md').innerHTML = render(raw);
          window.__ftToggleMode = function() {
            document.body.classList.toggle('source');
            return document.body.classList.contains('source');
          };
          window.__ftRawText = raw;
        })();
        </script>
        <script>\#(searchJS)</script>
        </body>
        </html>
        """#
    }

    static func tableHTML(text: String, delimiter: Character, truncated: Bool, totalBytes: Int64) -> String {
        let banner = truncated
            ? "<div class=\"banner\">文件较大（\(formatBytes(totalBytes))），仅显示前 2.0 MB 内容。</div>"
            : ""
        let rawEsc = htmlEscape(text)
        let delimStr = String(delimiter)
        return #"""
        <!doctype html>
        <html lang="zh-CN">
        <head>
        <meta charset="utf-8" />
        <style>
        \#(baseCSS)
        #tbl-wrap { width: 100%; overflow: auto; }
        table.data {
          border-collapse: collapse;
          width: 100%;
          font-size: 12.5px;
          font-family: ui-monospace, "SF Mono", Menlo, monospace;
        }
        table.data th, table.data td {
          border: 1px solid var(--border);
          padding: 6px 10px;
          text-align: left;
          white-space: nowrap;
          max-width: 420px;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        table.data thead th {
          position: sticky;
          top: 0;
          background: var(--bg-alt);
          font-weight: 600;
          z-index: 2;
        }
        table.data tbody tr:nth-child(even) { background: rgba(128,128,128,0.05); }
        table.data td.rn, table.data th.rn { color: var(--muted); text-align: right; min-width: 42px; }
        #raw-view {
          display: none;
          margin: 0;
          padding: 16px 20px;
          font-family: ui-monospace, "SF Mono", Menlo, monospace;
          font-size: 12.5px;
          white-space: pre;
        }
        body.source #tbl-wrap { display: none; }
        body.source #raw-view { display: block; }
        </style>
        </head>
        <body>
        \#(banner)
        <div id="note" class="banner" style="display:none"></div>
        <div id="tbl-wrap"></div>
        <pre id="raw-view">\#(rawEsc)</pre>
        <script>
        (function() {
          const raw = document.getElementById('raw-view').textContent;
          const delim = \#(jsonStringLiteral(delimStr));
          const esc = s => s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
          function parseCSV(str, sep) {
            const rows = [];
            let row = [];
            let field = '';
            let inQuotes = false;
            for (let i = 0; i < str.length; i++) {
              const c = str[i];
              if (inQuotes) {
                if (c === '"') {
                  if (str[i + 1] === '"') { field += '"'; i++; }
                  else inQuotes = false;
                } else field += c;
              } else {
                if (c === '"') inQuotes = true;
                else if (c === sep) { row.push(field); field = ''; }
                else if (c === '\r') { if (str[i + 1] === '\n') i++; row.push(field); rows.push(row); row = []; field = ''; }
                else if (c === '\n') { row.push(field); rows.push(row); row = []; field = ''; }
                else field += c;
              }
            }
            if (field.length > 0 || row.length > 0) { row.push(field); rows.push(row); }
            return rows;
          }
          const rows = parseCSV(raw, delim);
          const cap = 5000;
          const shown = rows.slice(0, cap);
          if (rows.length > cap) {
            const n = document.getElementById('note');
            n.style.display = 'block';
            n.textContent = '共 ' + rows.length + ' 行，已显示前 ' + cap + ' 行。';
          }
          if (shown.length > 0) {
            const head = shown[0];
            const wrap = document.getElementById('tbl-wrap');
            wrap.innerHTML = '<table class="data"><thead><tr><th class="rn">#</th>' + head.map(c => '<th>' + esc(c) + '</th>').join('') + '</tr></thead><tbody></tbody></table>';
            const tbody = wrap.querySelector('tbody');
            const buildRows = (start, end) => {
              const frag = [];
              for (let i = start; i < end; i++) {
                frag.push('<tr><td class="rn">' + i + '</td>' + shown[i].map(c => '<td>' + esc(c) + '</td>').join('') + '</tr>');
              }
              return frag.join('');
            };
            const firstEnd = Math.min(shown.length, 151);
            if (firstEnd > 1) tbody.insertAdjacentHTML('beforeend', buildRows(1, firstEnd));
            let next = firstEnd;
            const step = () => {
              if (next >= shown.length) return;
              const end = Math.min(shown.length, next + 400);
              tbody.insertAdjacentHTML('beforeend', buildRows(next, end));
              next = end;
              if (next < shown.length) requestAnimationFrame(step);
            };
            if (next < shown.length) requestAnimationFrame(step);
          }
          window.__ftToggleMode = function() {
            document.body.classList.toggle('source');
            return document.body.classList.contains('source');
          };
          window.__ftRawText = raw;
        })();
        </script>
        <script>\#(searchJS)</script>
        </body>
        </html>
        """#
    }
}

// MARK: - Header Bar View

@MainActor
final class HeaderBarView: NSView {
    var onDoubleClick: (() -> Void)?

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        wantsLayer = true
    }

    required init?(coder: NSCoder) {
        super.init(coder: coder)
        wantsLayer = true
    }

    override var mouseDownCanMoveWindow: Bool { true }

    override func updateLayer() {
        layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor
    }

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        needsDisplay = true
    }

    override func mouseDown(with event: NSEvent) {
        if event.clickCount == 2 {
            onDoubleClick?()
            return
        }
        window?.performDrag(with: event)
    }

    override func draw(_ dirtyRect: NSRect) {
        NSColor.windowBackgroundColor.setFill()
        dirtyRect.fill()
        NSColor.separatorColor.setFill()
        NSRect(x: 0, y: 0, width: bounds.width, height: 1.0).fill()
    }
}

// MARK: - Toolbar Button (uniform hover & press feedback)

@MainActor
final class ToolbarButton: NSButton {
    private var isHovered = false
    private var isPressed = false
    private var area: NSTrackingArea?

    var baseTintColor: NSColor = .secondaryLabelColor {
        didSet { updateVisualState() }
    }

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        setup()
    }

    required init?(coder: NSCoder) {
        super.init(coder: coder)
        setup()
    }

    private func setup() {
        bezelStyle = .accessoryBarAction
        isBordered = false
        wantsLayer = true
        layer?.cornerRadius = 6
        if let bc = cell as? NSButtonCell {
            bc.highlightsBy = []
        }
        updateVisualState()
    }

    override var intrinsicContentSize: NSSize {
        let base = super.intrinsicContentSize
        if title.isEmpty {
            return NSSize(width: 28, height: 28)
        }
        return NSSize(width: base.width + 12, height: 28)
    }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let existing = area {
            removeTrackingArea(existing)
        }
        let next = NSTrackingArea(
            rect: .zero,
            options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect],
            owner: self,
            userInfo: nil
        )
        addTrackingArea(next)
        area = next
    }

    override func mouseEntered(with event: NSEvent) {
        isHovered = true
        updateVisualState()
    }

    override func mouseExited(with event: NSEvent) {
        isHovered = false
        updateVisualState()
    }

    override func mouseDown(with event: NSEvent) {
        isPressed = true
        updateVisualState()
        super.mouseDown(with: event)
        isPressed = false
        if let win = window {
            let pt = convert(win.mouseLocationOutsideOfEventStream, from: nil)
            isHovered = bounds.contains(pt)
        } else {
            isHovered = false
        }
        updateVisualState()
    }

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        updateVisualState()
    }

    private func updateVisualState() {
        if isPressed {
            layer?.backgroundColor = NSColor.labelColor.withAlphaComponent(0.16).cgColor
            contentTintColor = .labelColor
        } else if isHovered {
            layer?.backgroundColor = NSColor.labelColor.withAlphaComponent(0.08).cgColor
            contentTintColor = .labelColor
        } else {
            layer?.backgroundColor = NSColor.clear.cgColor
            contentTintColor = baseTintColor
        }
    }
}

// MARK: - Custom Window (handles Esc & shortcuts)

@MainActor
final class PreviewWindow: NSWindow {
    var onCloseShortcut: (() -> Void)?
    var onMaximizeShortcut: (() -> Void)?
    var onExternalShortcut: (() -> Void)?
    var onFindShortcut: (() -> Void)?
    var onZoomShortcut: ((Double) -> Void)?

    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { true }

    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        let flags = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        let chars = event.charactersIgnoringModifiers?.lowercased() ?? ""
        if flags == .command {
            if chars == "w" { onCloseShortcut?(); return true }
            if chars == "o" { onExternalShortcut?(); return true }
            if chars == "f" { onFindShortcut?(); return true }
            if chars == "\r" { onMaximizeShortcut?(); return true }
            if chars == "=" || chars == "+" { onZoomShortcut?(0.25); return true }
            if chars == "-" { onZoomShortcut?(-0.25); return true }
            if chars == "0" { onZoomShortcut?(0); return true }
        }
        if flags == [.command, .shift], chars == "f" {
            onMaximizeShortcut?()
            return true
        }
        if flags.isEmpty && event.keyCode == 53 { // Esc
            onCloseShortcut?()
            return true
        }
        return super.performKeyEquivalent(with: event)
    }
}

// MARK: - Preview Window Controller

@MainActor
final class PreviewWindowController: NSObject, NSWindowDelegate, WKNavigationDelegate {
    private let headerHeight: CGFloat = 44.0
    private let window: PreviewWindow
    private let header = HeaderBarView()
    private let titleLabel = NSTextField(labelWithString: "预览")
    private let subtitleLabel = NSTextField(labelWithString: "")
    private let contentContainer = NSView()

    private static let symbolConfig = NSImage.SymbolConfiguration(pointSize: 13.0, weight: .regular)
    private static var symbolCache: [String: NSImage] = [:]

    private static func uniformSymbolImage(_ name: String, box: CGFloat = 14.0, accessibility: String) -> NSImage? {
        let key = "\(name)@\(box)"
        if let cached = symbolCache[key] {
            return cached
        }
        guard let raw = NSImage(systemSymbolName: name, accessibilityDescription: accessibility)?
            .withSymbolConfiguration(symbolConfig)
        else { return nil }
        let src = raw.size
        let maxSide = max(src.width, src.height, 1.0)
        let scale = box / maxSide
        let dw = src.width * scale
        let dh = src.height * scale
        let canvas = NSImage(size: NSSize(width: box, height: box))
        canvas.lockFocus()
        raw.draw(
            in: NSRect(x: (box - dw) * 0.5, y: (box - dh) * 0.5, width: dw, height: dh),
            from: .zero,
            operation: .sourceOver,
            fraction: 1.0
        )
        canvas.unlockFocus()
        canvas.isTemplate = true
        canvas.accessibilityDescription = accessibility
        symbolCache[key] = canvas
        return canvas
    }

    // Right toolbar controls
    private let contextStack = NSStackView()
    private lazy var externalBtn = makeHeaderButton(symbol: "arrow.up.forward.app", title: nil, tooltip: "用默认应用打开 (⌘O)", action: #selector(openExternal))
    private lazy var maximizeBtn = makeHeaderButton(symbol: "arrow.up.left.and.arrow.down.right", title: nil, tooltip: "最大化 / 还原 (⌘↩)", action: #selector(toggleMaximizeAction))
    private lazy var closeBtn = makeHeaderButton(symbol: "xmark", title: nil, tooltip: "关闭 (Esc / ⌘W)", action: #selector(closeAction))

    // Content viewers
    private lazy var pdfView: PDFView = {
        let v = PDFView()
        v.autoScales = true
        v.displayMode = .singlePageContinuous
        v.displaysPageBreaks = true
        v.backgroundColor = .windowBackgroundColor
        return v
    }()

    private lazy var webView: WKWebView = {
        let cfg = WKWebViewConfiguration()
        cfg.defaultWebpagePreferences.allowsContentJavaScript = true
        let v = WKWebView(frame: .zero, configuration: cfg)
        v.navigationDelegate = self
        v.setValue(false, forKey: "drawsBackground")
        return v
    }()

    private lazy var qlView: QLPreviewView = {
        let v = QLPreviewView(frame: .zero, style: .normal)!
        v.autostarts = true
        return v
    }()

    private var activeView: NSView?
    private var currentURL: URL?
    private var currentKind: ViewerKind?
    private var isMaximized = false
    private var savedNormalFrame: NSRect?
    private var tempHTMLURL: URL {
        URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("rex-filetree-preview-\(getpid()).html")
    }

    override init() {
        let initialRect = PreviewWindowController.defaultFrame()
        window = PreviewWindow(
            contentRect: initialRect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        super.init()
        configureWindow()
        configureLayout()
    }

    private static func defaultFrame() -> NSRect {
        let screen = NSScreen.main ?? NSScreen.screens.first
        let vis = screen?.visibleFrame ?? NSRect(x: 100, y: 100, width: 1440, height: 900)
        let w = min(max(780, vis.width * 0.68), 1180)
        let h = min(max(560, vis.height * 0.78), 860)
        let x = vis.midX - w * 0.5
        let y = vis.midY - h * 0.5
        return NSRect(x: x, y: y, width: w, height: h)
    }

    private func configureWindow() {
        window.delegate = self
        window.title = "File Tree Preview"
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.isReleasedWhenClosed = false
        window.collectionBehavior = [.fullScreenPrimary, .moveToActiveSpace]
        window.minSize = NSSize(width: 480, height: 340)
        window.isMovableByWindowBackground = false
        window.backgroundColor = .windowBackgroundColor

        window.onCloseShortcut = { [weak self] in self?.closeWindow() }
        window.onMaximizeShortcut = { [weak self] in _ = self?.toggleMaximize() }
        window.onExternalShortcut = { [weak self] in self?.openExternal() }
        window.onFindShortcut = { [weak self] in self?.triggerFind() }
        window.onZoomShortcut = { [weak self] delta in self?.adjustZoom(delta) }
    }

    private func makeHeaderButton(symbol: String, title: String? = nil, tooltip: String, action: Selector) -> ToolbarButton {
        let btn = ToolbarButton()
        btn.target = self
        btn.action = action
        btn.toolTip = tooltip
        btn.title = title ?? ""
        btn.imagePosition = title == nil ? .imageOnly : .imageLeading
        btn.image = Self.uniformSymbolImage(symbol, box: 14.0, accessibility: tooltip)
        if title != nil {
            btn.font = .systemFont(ofSize: 11.5, weight: .medium)
        }
        btn.translatesAutoresizingMaskIntoConstraints = false
        btn.setContentHuggingPriority(.required, for: .horizontal)
        btn.setContentCompressionResistancePriority(.required, for: .horizontal)
        if title == nil {
            NSLayoutConstraint.activate([
                btn.widthAnchor.constraint(equalToConstant: 28),
                btn.heightAnchor.constraint(equalToConstant: 28),
            ])
        } else {
            btn.heightAnchor.constraint(equalToConstant: 28).isActive = true
        }
        return btn
    }

    private func configureLayout() {
        guard let root = window.contentView else { return }
        header.translatesAutoresizingMaskIntoConstraints = false
        contentContainer.translatesAutoresizingMaskIntoConstraints = false
        root.addSubview(header)
        root.addSubview(contentContainer)

        header.onDoubleClick = { [weak self] in _ = self?.toggleMaximize() }

        titleLabel.font = .systemFont(ofSize: 13, weight: .semibold)
        titleLabel.textColor = .labelColor
        titleLabel.lineBreakMode = .byTruncatingMiddle
        titleLabel.alignment = .left

        subtitleLabel.font = .systemFont(ofSize: 11, weight: .regular)
        subtitleLabel.textColor = .secondaryLabelColor
        subtitleLabel.lineBreakMode = .byTruncatingMiddle
        subtitleLabel.alignment = .left

        let titleStack = NSStackView(views: [titleLabel, subtitleLabel])
        titleStack.orientation = .vertical
        titleStack.alignment = .leading
        titleStack.spacing = 0
        titleStack.translatesAutoresizingMaskIntoConstraints = false
        titleStack.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)

        contextStack.orientation = .horizontal
        contextStack.alignment = .centerY
        contextStack.spacing = 4
        contextStack.translatesAutoresizingMaskIntoConstraints = false

        let divider = NSBox()
        divider.boxType = .separator
        divider.translatesAutoresizingMaskIntoConstraints = false

        let rightStack = NSStackView(views: [contextStack, divider, externalBtn, maximizeBtn, closeBtn])
        rightStack.orientation = .horizontal
        rightStack.alignment = .centerY
        rightStack.spacing = 4
        rightStack.translatesAutoresizingMaskIntoConstraints = false

        header.addSubview(titleStack)
        header.addSubview(rightStack)

        NSLayoutConstraint.activate([
            header.topAnchor.constraint(equalTo: root.topAnchor),
            header.leadingAnchor.constraint(equalTo: root.leadingAnchor),
            header.trailingAnchor.constraint(equalTo: root.trailingAnchor),
            header.heightAnchor.constraint(equalToConstant: headerHeight),

            contentContainer.topAnchor.constraint(equalTo: header.bottomAnchor),
            contentContainer.leadingAnchor.constraint(equalTo: root.leadingAnchor),
            contentContainer.trailingAnchor.constraint(equalTo: root.trailingAnchor),
            contentContainer.bottomAnchor.constraint(equalTo: root.bottomAnchor),

            // Leave 78pt on left for native macOS traffic lights
            titleStack.leadingAnchor.constraint(equalTo: header.leadingAnchor, constant: 78),
            titleStack.centerYAnchor.constraint(equalTo: header.centerYAnchor),
            titleStack.trailingAnchor.constraint(lessThanOrEqualTo: rightStack.leadingAnchor, constant: -12),

            rightStack.trailingAnchor.constraint(equalTo: header.trailingAnchor, constant: -12),
            rightStack.centerYAnchor.constraint(equalTo: header.centerYAnchor),

            divider.heightAnchor.constraint(equalToConstant: 16),
        ])
    }

    private func rebuildContextButtons(for kind: ViewerKind) {
        for v in contextStack.arrangedSubviews {
            contextStack.removeArrangedSubview(v)
            v.removeFromSuperview()
        }
        switch kind {
        case .markdown:
            contextStack.addArrangedSubview(makeHeaderButton(symbol: "doc.plaintext", title: "源码", tooltip: "切换预览 / 源码", action: #selector(toggleWebMode)))
            contextStack.addArrangedSubview(makeHeaderButton(symbol: "doc.on.doc", title: nil, tooltip: "复制内容", action: #selector(copyRawText)))
        case .table:
            contextStack.addArrangedSubview(makeHeaderButton(symbol: "tablecells", title: "源码", tooltip: "切换表格 / 源码", action: #selector(toggleWebMode)))
            contextStack.addArrangedSubview(makeHeaderButton(symbol: "doc.on.doc", title: nil, tooltip: "复制内容", action: #selector(copyRawText)))
        case .code:
            contextStack.addArrangedSubview(makeHeaderButton(symbol: "text.word.spacing", title: "换行", tooltip: "切换自动换行", action: #selector(toggleWrap)))
            contextStack.addArrangedSubview(makeHeaderButton(symbol: "doc.on.doc", title: nil, tooltip: "复制内容", action: #selector(copyRawText)))
        case .pdf, .image:
            contextStack.addArrangedSubview(makeHeaderButton(symbol: "minus.magnifyingglass", title: nil, tooltip: "缩小 (⌘-)", action: #selector(zoomOut)))
            contextStack.addArrangedSubview(makeHeaderButton(symbol: "plus.magnifyingglass", title: nil, tooltip: "放大 (⌘+)", action: #selector(zoomIn)))
            contextStack.addArrangedSubview(makeHeaderButton(symbol: "viewfinder", title: nil, tooltip: "适应窗口 (⌘0)", action: #selector(zoomFit)))
        case .quicklook:
            break
        }
    }

    private func clearActiveMedia() {
        qlView.previewItem = nil
        pdfView.document = nil
        webView.loadHTMLString("", baseURL: nil)
    }

    private func showContentView(_ view: NSView) {
        if activeView === view { return }
        activeView?.removeFromSuperview()
        view.translatesAutoresizingMaskIntoConstraints = false
        contentContainer.addSubview(view)
        NSLayoutConstraint.activate([
            view.topAnchor.constraint(equalTo: contentContainer.topAnchor),
            view.leadingAnchor.constraint(equalTo: contentContainer.leadingAnchor),
            view.trailingAnchor.constraint(equalTo: contentContainer.trailingAnchor),
            view.bottomAnchor.constraint(equalTo: contentContainer.bottomAnchor),
        ])
        activeView = view
    }

    private func loadHTMLViaTempFile(_ html: String) {
        do {
            try html.write(to: tempHTMLURL, atomically: true, encoding: .utf8)
            webView.loadFileURL(tempHTMLURL, allowingReadAccessTo: URL(fileURLWithPath: "/"))
        } catch {
            webView.loadHTMLString(html, baseURL: currentURL?.deletingLastPathComponent())
        }
    }

    func openFile(path: String) -> [String: Any] {
        let url = URL(fileURLWithPath: path).standardizedFileURL
        guard FileManager.default.fileExists(atPath: url.path) else {
            return ["ok": false, "error": "file not found: \(path)"]
        }
        let kind = detectViewerKind(url: url)
        currentURL = url
        currentKind = kind

        let attrs = (try? FileManager.default.attributesOfItem(atPath: url.path)) ?? [:]
        let fileSize = (attrs[.size] as? Int64) ?? 0
        titleLabel.stringValue = url.lastPathComponent
        window.title = url.lastPathComponent
        var metaParts = [abbreviatePath(url.deletingLastPathComponent().path), formatBytes(fileSize)]

        // Release previous viewer media before loading the new file
        if kind != .quicklook { qlView.previewItem = nil }
        if kind != .pdf { pdfView.document = nil }
        if kind == .quicklook || kind == .pdf {
            webView.loadHTMLString("", baseURL: nil)
        }

        rebuildContextButtons(for: kind)

        switch kind {
        case .pdf:
            if let doc = PDFDocument(url: url) {
                pdfView.document = doc
                pdfView.autoScales = true
                metaParts.append("\(doc.pageCount) 页")
                showContentView(pdfView)
            } else {
                showContentView(qlView)
                qlView.previewItem = url as NSURL
            }
        case .image:
            let dims = readImageDimensions(url: url)
            if let dims = dims {
                metaParts.append("\(dims.0) × \(dims.1)")
            }
            loadHTMLViaTempFile(HTMLBuilder.imageHTML(url: url, dims: dims))
            showContentView(webView)
        case .markdown:
            let loaded = readTextFile(url: url)
            loadHTMLViaTempFile(HTMLBuilder.markdownHTML(
                text: loaded.text,
                baseDirURL: url.deletingLastPathComponent(),
                truncated: loaded.truncated,
                totalBytes: loaded.totalBytes
            ))
            showContentView(webView)
        case .table:
            let loaded = readTextFile(url: url)
            let sep: Character = url.pathExtension.lowercased() == "tsv" ? "\t" : ","
            webView.loadHTMLString(HTMLBuilder.tableHTML(
                text: loaded.text,
                delimiter: sep,
                truncated: loaded.truncated,
                totalBytes: loaded.totalBytes
            ), baseURL: nil)
            showContentView(webView)
        case .code:
            let loaded = readTextFile(url: url)
            webView.loadHTMLString(HTMLBuilder.codeHTML(
                text: loaded.text,
                ext: url.pathExtension,
                truncated: loaded.truncated,
                totalBytes: loaded.totalBytes
            ), baseURL: nil)
            showContentView(webView)
        case .quicklook:
            showContentView(qlView)
            qlView.previewItem = url as NSURL
            qlView.refreshPreviewItem()
        }

        subtitleLabel.stringValue = metaParts.joined(separator: "  ·  ")
        updateMaximizeButton()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        return [
            "ok": true,
            "viewer": kind.rawValue,
            "path": url.path,
            "visible": window.isVisible,
            "maximized": isMaximized,
        ]
    }

    private func updateMaximizeButton() {
        let sym = isMaximized ? "arrow.down.right.and.arrow.up.left" : "arrow.up.left.and.arrow.down.right"
        let tip = isMaximized ? "还原窗口 (⌘↩)" : "最大化 (⌘↩)"
        maximizeBtn.image = Self.uniformSymbolImage(sym, box: 14.0, accessibility: tip)
        maximizeBtn.toolTip = tip
    }

    func setMaximized(_ want: Bool) -> [String: Any] {
        let screen = window.screen ?? NSScreen.main ?? NSScreen.screens.first
        let vis = screen?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        if want && !isMaximized {
            savedNormalFrame = window.frame
            window.setFrame(vis, display: true, animate: false)
            isMaximized = true
        } else if !want && isMaximized {
            let restore = savedNormalFrame ?? PreviewWindowController.defaultFrame()
            window.setFrame(restore, display: true, animate: false)
            isMaximized = false
        }
        updateMaximizeButton()
        let f = window.frame
        return [
            "ok": true,
            "maximized": isMaximized,
            "frame": [Double(f.origin.x), Double(f.origin.y), Double(f.size.width), Double(f.size.height)],
        ]
    }

    func toggleMaximize() -> [String: Any] {
        return setMaximized(!isMaximized)
    }

    func closeWindow() {
        clearActiveMedia()
        window.orderOut(nil)
        NSApp.hide(nil)
    }

    func statusDict() -> [String: Any] {
        let f = window.frame
        return [
            "ok": true,
            "visible": window.isVisible,
            "maximized": isMaximized,
            "path": currentURL?.path ?? "",
            "viewer": currentKind?.rawValue ?? "",
            "frame": [Double(f.origin.x), Double(f.origin.y), Double(f.size.width), Double(f.size.height)],
        ]
    }

    func cleanupTempFile() {
        try? FileManager.default.removeItem(at: tempHTMLURL)
    }

    // MARK: - Actions

    @objc private func toggleMaximizeAction() { _ = toggleMaximize() }
    @objc private func closeAction() { closeWindow() }

    @objc private func openExternal() {
        guard let url = currentURL else { return }
        NSWorkspace.shared.open(url)
    }

    @objc private func toggleWebMode() {
        webView.evaluateJavaScript("window.__ftToggleMode && window.__ftToggleMode()") { [weak self] res, _ in
            guard let self = self, let isSource = res as? Bool else { return }
            if let btn = self.contextStack.arrangedSubviews.first as? NSButton {
                if self.currentKind == .table {
                    btn.title = isSource ? "表格" : "源码"
                } else {
                    btn.title = isSource ? "预览" : "源码"
                }
            }
        }
    }

    @objc private func toggleWrap() {
        webView.evaluateJavaScript("window.__ftToggleWrap && window.__ftToggleWrap()") { [weak self] res, _ in
            guard let self = self, let wrapped = res as? Bool else { return }
            if let btn = self.contextStack.arrangedSubviews.first as? ToolbarButton {
                btn.baseTintColor = wrapped ? .controlAccentColor : .secondaryLabelColor
            }
        }
    }

    @objc private func copyRawText() {
        webView.evaluateJavaScript("window.__ftRawText") { res, _ in
            guard let text = res as? String else { return }
            let pb = NSPasteboard.general
            pb.clearContents()
            pb.setString(text, forType: .string)
        }
    }

    @objc private func zoomIn() { adjustZoom(0.25) }
    @objc private func zoomOut() { adjustZoom(-0.25) }
    @objc private func zoomFit() { adjustZoom(0) }

    private func adjustZoom(_ delta: Double) {
        if currentKind == .pdf {
            if delta == 0 {
                pdfView.autoScales = true
            } else {
                pdfView.autoScales = false
                let next = max(0.25, min(6.0, pdfView.scaleFactor + CGFloat(delta)))
                pdfView.scaleFactor = next
            }
        } else if currentKind == .image {
            webView.evaluateJavaScript("window.__ftZoom && window.__ftZoom(\(delta))", completionHandler: nil)
        }
    }

    private func triggerFind() {
        if currentKind == .markdown || currentKind == .table || currentKind == .code {
            webView.evaluateJavaScript("window.__ftOpenSearch && window.__ftOpenSearch()", completionHandler: nil)
        }
    }

    // MARK: - NSWindowDelegate

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        closeWindow()
        return false
    }

    func windowDidResize(_ notification: Notification) {
        guard isMaximized, let vis = window.screen?.visibleFrame else { return }
        if abs(window.frame.width - vis.width) > 12 || abs(window.frame.height - vis.height) > 12 {
            isMaximized = false
            updateMaximizeButton()
        }
    }

    // MARK: - WKNavigationDelegate

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if navigationAction.navigationType == .linkActivated, let url = navigationAction.request.url {
            if url.scheme == "http" || url.scheme == "https" || url.scheme == "mailto" {
                NSWorkspace.shared.open(url)
                decisionHandler(.cancel)
                return
            }
            if url.isFileURL && FileManager.default.fileExists(atPath: url.path) {
                _ = openFile(path: url.path)
                decisionHandler(.cancel)
                return
            }
        }
        decisionHandler(.allow)
    }
}

// MARK: - Unix Domain Socket IPC Server

final class IPCServer: @unchecked Sendable {
    private let socketPath: String
    private let handler: ([String: Any]) -> [String: Any]
    private var serverFD: Int32 = -1
    private var running = false
    private let queue = DispatchQueue(label: "rex.filetree.preview.ipc", qos: .userInitiated)

    init(socketPath: String, handler: @escaping ([String: Any]) -> [String: Any]) {
        self.socketPath = socketPath
        self.handler = handler
    }

    func start() -> Bool {
        unlink(socketPath)
        let fd = Darwin.socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }

        var addr = sockaddr_un()
        addr.sun_family = sa_family_t(AF_UNIX)
        let maxLen = MemoryLayout.size(ofValue: addr.sun_path)
        let utf8 = socketPath.utf8CString
        guard utf8.count <= maxLen else {
            Darwin.close(fd)
            return false
        }
        withUnsafeMutableBytes(of: &addr.sun_path) { raw in
            for (idx, byte) in utf8.enumerated() {
                raw[idx] = UInt8(bitPattern: byte)
            }
        }

        let len = socklen_t(MemoryLayout<sockaddr_un>.size)
        let bindRes = withUnsafePointer(to: &addr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sa in
                Darwin.bind(fd, sa, len)
            }
        }
        guard bindRes == 0 else {
            Darwin.close(fd)
            return false
        }
        chmod(socketPath, 0o600)
        guard Darwin.listen(fd, 8) == 0 else {
            Darwin.close(fd)
            unlink(socketPath)
            return false
        }

        serverFD = fd
        running = true
        queue.async { [weak self] in
            self?.acceptLoop()
        }
        return true
    }

    private func acceptLoop() {
        while running {
            let clientFD = Darwin.accept(serverFD, nil, nil)
            if clientFD < 0 {
                if !running { break }
                if errno == EINTR { continue }
                break
            }
            handleClient(clientFD)
        }
    }

    private func handleClient(_ fd: Int32) {
        defer { Darwin.close(fd) }
        var data = Data()
        var buf = [UInt8](repeating: 0, count: 4096)
        while true {
            let n = Darwin.read(fd, &buf, buf.count)
            if n <= 0 { break }
            data.append(contentsOf: buf[0..<n])
            if data.contains(0x0A) || data.count > 65536 { break }
        }
        let lineData = data.prefix(while: { $0 != 0x0A })
        guard let obj = (try? JSONSerialization.jsonObject(with: Data(lineData))) as? [String: Any] else {
            writeJSON(["ok": false, "error": "invalid json"], to: fd)
            return
        }
        let resp = handler(obj)
        writeJSON(resp, to: fd)
    }

    private func writeJSON(_ obj: [String: Any], to fd: Int32) {
        guard var data = try? JSONSerialization.data(withJSONObject: obj, options: []) else { return }
        data.append(0x0A)
        data.withUnsafeBytes { raw in
            guard let base = raw.baseAddress else { return }
            var sent = 0
            while sent < raw.count {
                let n = Darwin.write(fd, base.advanced(by: sent), raw.count - sent)
                if n <= 0 { break }
                sent += n
            }
        }
    }

    func stop() {
        running = false
        if serverFD >= 0 {
            Darwin.shutdown(serverFD, SHUT_RDWR)
            Darwin.close(serverFD)
            serverFD = -1
        }
        unlink(socketPath)
    }
}

// MARK: - App Delegate & Main

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let controller = PreviewWindowController()
    let socketPath: String
    let initialFile: String?
    var server: IPCServer?

    init(socketPath: String, initialFile: String?) {
        self.socketPath = socketPath
        self.initialFile = initialFile
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        setupMainMenu()
        server = IPCServer(socketPath: socketPath) { [weak self] req in
            guard let self = self else { return ["ok": false, "error": "shutting down"] }
            let action = (req["action"] as? String) ?? ""
            if action == "quit" {
                DispatchQueue.main.async {
                    self.controller.cleanupTempFile()
                    self.server?.stop()
                    NSApp.terminate(nil)
                }
                return ["ok": true]
            }
            var reply: [String: Any] = ["ok": false, "error": "unknown action"]
            let sem = DispatchSemaphore(value: 0)
            let pathArg = req["path"] as? String
            let valueArg = req["value"] as? Bool
            DispatchQueue.main.async {
                switch action {
                case "open":
                    if let p = pathArg {
                        reply = self.controller.openFile(path: p)
                    } else {
                        reply = ["ok": false, "error": "missing path"]
                    }
                case "maximize":
                    if let v = valueArg {
                        reply = self.controller.setMaximized(v)
                    } else {
                        reply = self.controller.toggleMaximize()
                    }
                case "close":
                    self.controller.closeWindow()
                    reply = ["ok": true, "visible": false]
                case "status":
                    reply = self.controller.statusDict()
                default:
                    reply = ["ok": false, "error": "unknown action: \(action)"]
                }
                sem.signal()
            }
            sem.wait()
            return reply
        }
        _ = server?.start()
        if let file = initialFile {
            _ = controller.openFile(path: file)
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        controller.cleanupTempFile()
        server?.stop()
    }

    private func setupMainMenu() {
        let mainMenu = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "退出预览", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        mainMenu.addItem(appItem)

        let editItem = NSMenuItem()
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu
        mainMenu.addItem(editItem)

        let winItem = NSMenuItem()
        let winMenu = NSMenu(title: "窗口")
        winMenu.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        winItem.submenu = winMenu
        mainMenu.addItem(winItem)

        NSApp.mainMenu = mainMenu
    }
}

// Parse CLI args
var cliSocket = "/tmp/rex-filetree-preview-\(getuid()).sock"
var cliFile: String? = nil
var idx = 1
while idx < CommandLine.arguments.count {
    let arg = CommandLine.arguments[idx]
    if arg == "--socket", idx + 1 < CommandLine.arguments.count {
        cliSocket = CommandLine.arguments[idx + 1]
        idx += 2
    } else if arg == "--file", idx + 1 < CommandLine.arguments.count {
        cliFile = CommandLine.arguments[idx + 1]
        idx += 2
    } else {
        idx += 1
    }
}

// Ignore SIGPIPE from disconnected IPC clients
signal(SIGPIPE, SIG_IGN)

MainActor.assumeIsolated {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let delegate = AppDelegate(socketPath: cliSocket, initialFile: cliFile)
    app.delegate = delegate
    app.run()
}
