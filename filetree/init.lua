-- filetree for Rex: a sidebar on the right of the window that shows the file
-- tree of the terminal's working directory and follows it as it changes.
--
-- Load it from Rex's config (~/.config/rex/init.lua):
--
--   dofile("/path/to/plugins/filetree/init.lua").setup({})
--
-- Rex has no native panel API for plugins, so the sidebar is a regular pane
-- placed at the right edge of the whole window (split at the layout's root),
-- running a small curses program (sidebar.py). It never takes focus when it
-- opens, so typing in the terminal carries on undisturbed; a watcher script
-- (watch.lua, run with `rex do`) tells it the terminal's working directory.

local M = {}

local TERMINAL = "com.superlogical.terminal"
local SHELL = TERMINAL .. ".shell"
local LABEL = "File Tree"

-- The directory this file lives in, so sidebar.py and watch.lua are found
-- next to it wherever the plugin is installed. GopherLua omits the leading
-- "@" that PUC Lua puts on debug.getinfo().source.
local HERE = (function()
  local source = debug.getinfo(1, "S").source or ""
  local dir = source:match("^@?(.*)/[^/]*$")
  return (dir and dir ~= "") and dir or "."
end)()

local function exists(path)
  if type(path) ~= "string" or path == "" then return false end
  local f = io.open(path, "r")
  if f == nil then return false end
  f:close()
  return true
end

local function first_existing(list)
  for _, path in ipairs(list) do
    if exists(path) then return path end
  end
  return nil
end

local function find_python(opts)
  if opts.python ~= nil then return opts.python end
  return first_existing({
    "/opt/homebrew/bin/python3",
    "/usr/local/bin/python3",
    "/usr/bin/python3",
  }) or "python3"
end

-- Every block of a window, tiled or floating, as a list of tables with
-- block_id, label, creator_name and flavor.
local function window_blocks(window)
  local out = {}
  for _, layer in ipairs(window.layers or {}) do
    for _, block in ipairs(layer.blocks or {}) do out[#out + 1] = block end
  end
  return out
end

local function window_of(view, block_id)
  if type(view) ~= "table" then return nil end
  for _, window in ipairs(view.windows or {}) do
    if block_id ~= nil then
      for _, block in ipairs(window_blocks(window)) do
        if block.block_id == block_id then return window end
      end
    end
  end
  for _, window in ipairs(view.windows or {}) do
    if window.window_id == view.active_window_id then return window end
  end
  return (view.windows or {})[1]
end

local function block_in(window, block_id)
  for _, block in ipairs(window_blocks(window)) do
    if block.block_id == block_id then return block end
  end
  return nil
end

local function find_tree(window)
  for _, block in ipairs(window_blocks(window)) do
    if block.label == LABEL then return block.block_id end
  end
  return nil
end

local function is_terminal(block)
  return block ~= nil and block.creator_name == TERMINAL and block.label ~= LABEL
end

-- The terminal to follow: the pane the action came from, or else the
-- window's focused pane, or else its first terminal.
local function pick_target(window, block_id)
  local here = block_id and block_in(window, block_id)
  if is_terminal(here) then return here.block_id end
  local focused = window.focused_block_id and block_in(window, window.focused_block_id)
  if is_terminal(focused) then return focused.block_id end
  for _, block in ipairs(window_blocks(window)) do
    if is_terminal(block) then return block.block_id end
  end
  return nil
end

local function file_path(url)
  if type(url) ~= "string" then return nil end
  local path = url:match("^file://[^/]*(/.*)$")
  if path == nil then return nil end
  return (path:gsub("%%(%x%x)", function(hex) return string.char(tonumber(hex, 16)) end))
end

-- Where the program in front works; or the shell's directory; or what the
-- shell last reported with OSC 7.
local function cwd_of(block_id)
  if block_id == nil then return nil end
  local info = rex.block.call(TERMINAL, "process", { block_id = block_id })
  if type(info) == "table" then
    if type(info.foreground) == "table" and type(info.foreground.cwd) == "string"
      and info.foreground.cwd ~= "" then
      return info.foreground.cwd
    end
    for _, p in ipairs(info.ancestors or {}) do
      if type(p.cwd) == "string" and p.cwd ~= "" then return p.cwd end
    end
  end
  local pwd = rex.block.call(TERMINAL, "pwd", { block_id = block_id })
  if type(pwd) == "table" then return file_path(pwd.pwd) end
  return nil
end

local function tiled_layout(window)
  for _, layer in ipairs(window.layers or {}) do
    if layer.kind == "tiled" and type(layer.layout) == "table" then
      return layer.layout
    end
  end
  return nil
end

-- The root of the window's tiled layout: splitting it puts the sidebar at
-- the right edge of the whole window rather than beside one pane.
local function layout_root(window)
  local layout = tiled_layout(window)
  if layout ~= nil then return layout.split_id or layout.block_id end
  return nil
end

local function layout_leaves(node, out)
  if type(node) ~= "table" then return end
  if type(node.block_id) == "string" then
    local w = type(node.rect) == "table" and tonumber(node.rect[3]) or 0
    if w > 0 then
      out[#out + 1] = { block_id = node.block_id, width = w }
    end
    return
  end
  if type(node.split) == "table" then
    layout_leaves(node.split.before, out)
    layout_leaves(node.split.after, out)
  end
end

local function window_width_px(window)
  local layout = tiled_layout(window)
  if layout == nil then return nil end
  local leaves = {}
  layout_leaves(layout, leaves)
  local fallback = nil
  for _, leaf in ipairs(leaves) do
    local sz = rex.block.call(TERMINAL, "size", { block_id = leaf.block_id })
    if type(sz) == "table" then
      local cols = tonumber(sz.columns) or 0
      local cw = tonumber(sz.cell_width_px) or 0
      if cols > 0 and cw > 0 then
        local total = (cols * cw) / leaf.width
        if sz.owner ~= nil then return total end
        if fallback == nil then fallback = total end
      end
    end
  end
  return fallback
end

local function clamp(value, lo, hi)
  if value < lo then return lo end
  if value > hi then return hi end
  return value
end

local function sidebar_ratio(window, opts)
  if opts.width_px == nil and opts.width ~= nil then
    return clamp(tonumber(opts.width) or 0.22, 0.08, 0.6)
  end
  local target_px = tonumber(opts.width_px) or 500
  local total_px = window_width_px(window)
  if total_px ~= nil and total_px > 0 then
    return clamp(target_px / total_px, 0.08, 0.5)
  end
  return clamp(tonumber(opts.width) or 0.22, 0.08, 0.6)
end

function M.setup(opts)
  opts = opts or {}
  local python = find_python(opts)

  local function command(session_id, target, cwd)
    local width_px
    if opts.width_px ~= nil then
      width_px = tonumber(opts.width_px)
    elseif opts.width == nil then
      width_px = 500
    else
      width_px = 0
    end
    local argv = {
      python, HERE .. "/sidebar.py",
      "--session", session_id,
      "--target", target or "",
      "--watch", HERE .. "/watch.lua",
      "--label", LABEL,
      "--open-mode", opts.open_mode or "preview",
    }
    if width_px and width_px > 0 then
      argv[#argv + 1] = "--width-px"
      argv[#argv + 1] = tostring(math.floor(width_px))
    else
      argv[#argv + 1] = "--width-px"
      argv[#argv + 1] = "0"
    end
    if opts.row_gap ~= nil then
      argv[#argv + 1] = "--row-gap"
      argv[#argv + 1] = tostring(opts.row_gap)
    end
    if opts.row_gap_px ~= nil then
      argv[#argv + 1] = "--row-gap-px"
      argv[#argv + 1] = tostring(opts.row_gap_px)
    end
    if opts.render ~= nil then
      argv[#argv + 1] = "--render"
      argv[#argv + 1] = tostring(opts.render)
    end
    if cwd ~= nil then argv[#argv + 1] = "--cwd"; argv[#argv + 1] = cwd end
    if opts.editor ~= nil then argv[#argv + 1] = "--editor"; argv[#argv + 1] = opts.editor end
    if opts.leaf ~= nil then argv[#argv + 1] = "--leaf"; argv[#argv + 1] = opts.leaf end
    if opts.preview ~= nil then argv[#argv + 1] = "--preview"; argv[#argv + 1] = opts.preview end
    if opts.rex ~= nil then argv[#argv + 1] = "--rex"; argv[#argv + 1] = opts.rex end
    if opts.show_hidden then argv[#argv + 1] = "--show-hidden" end
    if opts.follow_focus == false then argv[#argv + 1] = "--no-follow-focus" end
    if opts.reuse_editor == false then argv[#argv + 1] = "--no-reuse-editor" end
    return argv
  end

  local function check_local(ctx)
    if ctx.server ~= nil then
      error("filetree: the sidebar reads files on this Mac, so it isn't available in a session"
        .. " on a remote host.", 0)
    end
  end

  -- Opens the sidebar in ctx's window; returns its block ID.
  local function open(ctx, view, window, focus)
    local target = pick_target(window, ctx.block_id)
    local anchor = layout_root(window)
    if anchor == nil then error("filetree: this window has no tiled layout to dock a sidebar to.", 0) end
    if window.tiled_zoomed_block_id ~= nil then
      rex.session.zoom_block{
        session_id = ctx.session_id,
        block_id = window.tiled_zoomed_block_id,
        zoom = false,
      }
    end
    local cwd = cwd_of(target)
    local frac = sidebar_ratio(window, opts)
    local options = { command = command(ctx.session_id, target, cwd) }
    if cwd ~= nil then options.cwd = cwd end
    local result, err = rex.session.new_split{
      session_id = ctx.session_id,
      anchor_id = anchor,
      direction = "horizontal",
      side = "after",
      ratio = 1 - frac,
      focus = focus == true,
      layout = { block = { flavor = SHELL, label = LABEL, options = options } },
    }
    if err ~= nil then error("filetree: couldn't open the sidebar: " .. tostring(err), 0) end
    -- new_split with focus=false keeps the focus where it was, so the
    -- terminal keeps receiving keys.
    return result and result.block_ids and result.block_ids[1]
  end

  local function context(ctx)
    check_local(ctx)
    local view, err = rex.session.view{ session_id = ctx.session_id }
    if view == nil then error("filetree: couldn't read the session: " .. tostring(err), 0) end
    local window = window_of(view, ctx.block_id)
    if window == nil then error("filetree: no window to show the sidebar in.", 0) end
    return view, window
  end

  rex.action{
    name = "filetree_toggle",
    title = "File Tree: Toggle Sidebar",
    description = "Show or hide a file tree of the terminal's working directory on the right of the window."
      .. " It follows the directory as it changes; click a file to open it in a standalone preview window.",
    category = "File Tree",
    keywords = "file tree explorer sidebar files folder directory browse project nerdtree",
    run = function(ctx)
      local view, window = context(ctx)
      local tree = find_tree(window)
      if tree ~= nil then
        local _, err = rex.call("block.close", { session_id = ctx.session_id, block_id = tree })
        if err ~= nil then error("filetree: couldn't close the sidebar: " .. tostring(err), 0) end
        return { closed = tree }
      end
      return { opened = open(ctx, view, window, false) }
    end,
  }

  rex.action{
    name = "filetree_focus",
    title = "File Tree: Focus Sidebar",
    description = "Move the keyboard focus to the file tree, opening it first when it isn't shown."
      .. " Press Esc there to go back to the terminal.",
    category = "File Tree",
    keywords = "file tree explorer sidebar focus reveal keyboard",
    run = function(ctx)
      local view, window = context(ctx)
      local tree = find_tree(window)
      if tree == nil then return { opened = open(ctx, view, window, true) } end
      rex.session.focus_block{ session_id = ctx.session_id, block_id = tree }
      return { focused = tree }
    end,
  }

  local key = opts.key
  if key == nil then key = "shift+cmd+e" end
  if key then rex.bind(key, "filetree_toggle") end
  if opts.focus_key then rex.bind(opts.focus_key, "filetree_focus") end
end

return M
