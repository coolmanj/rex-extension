#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_DIR="$SCRIPT_DIR/filetree"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/rex"
PLUGINS_DIR="$CONFIG_DIR/plugins"
DEST_DIR="$PLUGINS_DIR/filetree"
INIT_LUA="$CONFIG_DIR/init.lua"
MODE="${1:-install}"

find_rex() {
  local candidates=()
  if [[ -n "${REX_BIN_DIR:-}" ]]; then
    candidates+=("$REX_BIN_DIR/rex")
  fi
  if command -v rex >/dev/null 2>&1; then
    candidates+=("$(command -v rex)")
  fi
  candidates+=(
    "$HOME/Library/Application Support/com.superlogical.rex/RexServer/Versions/Current/Rex Server.app/Contents/MacOS/rex"
    "/Applications/Rex.app/Contents/Helpers/Rex Server.rex/Contents/MacOS/rex"
  )
  for p in "${candidates[@]}"; do
    if [[ -n "$p" && -x "$p" ]]; then
      echo "$p"
      return 0
    fi
  done
  return 1
}

update_init_lua() {
  local action="$1"
  local plugin_init="$2"
  python3 - "$INIT_LUA" "$action" "$plugin_init" <<'PY'
import os
import re
import sys

init_path, action, plugin_init = sys.argv[1], sys.argv[2], sys.argv[3]
START = "-- >>> filetree >>>"
END = "-- <<< filetree <<<"

if os.path.exists(init_path):
    with open(init_path, "r", encoding="utf-8") as f:
        content = f.read()
else:
    content = ""

pattern = re.compile(
    r"(?m)^" + re.escape(START) + r"\n.*?^" + re.escape(END) + r"\n?",
    re.DOTALL,
)

if action == "remove":
    updated = pattern.sub("", content)
    updated = re.sub(r"\n{3,}", "\n\n", updated)
    if updated and not updated.endswith("\n"):
        updated += "\n"
else:
    escaped = plugin_init.replace("\\", "\\\\").replace('"', '\\"')
    block = (
        f"{START}\n"
        f"-- Managed by filetree/install.sh; run `./install.sh uninstall` to remove.\n"
        f'dofile("{escaped}").setup({{}})\n'
        f"{END}\n"
    )
    if pattern.search(content):
        updated = pattern.sub(lambda _: block, content, count=1)
    else:
        if content and not content.endswith("\n"):
            content += "\n"
        updated = content + block

os.makedirs(os.path.dirname(init_path), exist_ok=True)
with open(init_path, "w", encoding="utf-8") as f:
    f.write(updated)
PY
}

check_and_reload() {
  local rex_bin=""
  if rex_bin="$(find_rex)"; then
    echo "Checking config with: $rex_bin config check"
    "$rex_bin" config check
    echo "Reloading Rex config..."
    "$rex_bin" config reload || echo "Warning: rex config reload failed (is Rex server running?)"
  else
    echo "Note: rex CLI not found; run 'rex config reload' after starting Rex."
  fi
}

stop_preview_daemon() {
  local sock="/tmp/rex-filetree-preview-$(id -u).sock"
  if [[ -S "$sock" ]]; then
    python3 - "$sock" <<'PY' >/dev/null 2>&1 || true
import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(0.4)
try:
    s.connect(sys.argv[1])
    s.sendall(b'{"action":"quit"}\n')
    s.recv(1024)
except OSError:
    pass
finally:
    s.close()
PY
  fi
}

build_preview() {
  if [[ "$(uname -s)" != "Darwin" ]]; then
    return 0
  fi
  local src="$SRC_DIR/preview.swift"
  local bin="$SRC_DIR/filetree-preview"
  if [[ ! -f "$src" ]]; then
    return 0
  fi
  if ! command -v swiftc >/dev/null 2>&1; then
    echo "Warning: swiftc not found; standalone preview helper will not be built." >&2
    return 0
  fi
  if [[ ! -x "$bin" || "$src" -nt "$bin" ]]; then
    echo "Building standalone preview helper: $bin"
    swiftc -O "$src" -o "$bin" \
      -framework AppKit -framework WebKit -framework PDFKit -framework QuickLookUI
  fi
  chmod +x "$bin"
}

case "$MODE" in
  install|"")
    build_preview
    stop_preview_daemon
    mkdir -p "$PLUGINS_DIR"
    rm -rf "$DEST_DIR"
    cp -R "$SRC_DIR" "$DEST_DIR"
    chmod +x "$DEST_DIR/sidebar.py"
    if [[ -f "$DEST_DIR/filetree-preview" ]]; then
      chmod +x "$DEST_DIR/filetree-preview"
    fi
    update_init_lua install "$DEST_DIR/init.lua"
    echo "Installed filetree plugin to $DEST_DIR"
    echo "Updated $INIT_LUA"
    check_and_reload
    ;;
  --link)
    build_preview
    stop_preview_daemon
    mkdir -p "$PLUGINS_DIR"
    rm -rf "$DEST_DIR"
    ln -s "$SRC_DIR" "$DEST_DIR"
    chmod +x "$SRC_DIR/sidebar.py"
    update_init_lua install "$DEST_DIR/init.lua"
    echo "Linked filetree plugin: $DEST_DIR -> $SRC_DIR"
    echo "Updated $INIT_LUA"
    check_and_reload
    ;;
  uninstall)
    stop_preview_daemon
    update_init_lua remove ""
    rm -rf "$DEST_DIR"
    echo "Removed filetree plugin from $DEST_DIR"
    echo "Updated $INIT_LUA"
    check_and_reload
    ;;
  *)
    echo "Usage: $0 [install|--link|uninstall]" >&2
    exit 1
    ;;
esac
