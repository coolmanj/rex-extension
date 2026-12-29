-- Watcher for the filetree sidebar, run by sidebar.py with `rex do`:
--
--   rex do -s SESSION watch.lua self=BLOCK target=BLOCK label="File Tree" follow=1
--
-- It prints one JSON object per line whenever what the sidebar should show
-- changes:
--
--   {"type":"state","target":"block:…","cwd":"/path","error":null}
--   {"type":"closed"}            the sidebar's own pane is gone
--
-- The terminal's directory comes from its foreground process, so it is right
-- even for shells that don't report OSC 7. Polling is cheap (two local calls)
-- and events make the common cases immediate.

local TERMINAL = "com.superlogical.terminal"
local args = rex.args or {}

local function str(v)
  if v == nil then return nil end
  v = tostring(v)
  if v == "" then return nil end
  return v
end

local self_id = str(args.self)
local target = str(args.target)
local label = str(args.label) or "File Tree"
local follow = tostring(args.follow or "1") ~= "0"
local interval = tonumber(args.interval) or 0.5
local width_px = tonumber(args.width_px) or 0

local last = nil
local busy = false
local finished = false -- set when the sidebar is gone; rex.stop runs outside pcall
local last_sig = nil
local last_total_px = nil
local enforce_until = 0
local enforce_calls = 0
local started_enforce = false

local function emit(value)
  local line = rex.json.encode(value)
  local ok = io.stdout:write(line, "\n")
  if not ok or not io.stdout:flush() then finished = true end
end

local function blocks_of(window)
  local out = {}
  for _, layer in ipairs(window.layers or {}) do
    for _, block in ipairs(layer.blocks or {}) do out[#out + 1] = block end
  end
  return out
end

local function find(view, block_id)
  if block_id == nil then return nil end
  for _, window in ipairs(view.windows or {}) do
    for _, block in ipairs(blocks_of(window)) do
      if block.block_id == block_id then return window, block end
    end
  end
  return nil
end

local function is_terminal(block)
  return block ~= nil and block.creator_name == TERMINAL and block.label ~= label
    and block.block_id ~= self_id
end

local function file_path(url)
  if type(url) ~= "string" then return nil end
  local path = url:match("^file://[^/]*(/.*)$")
  if path == nil then return nil end
  return (path:gsub("%%(%x%x)", function(hex) return string.char(tonumber(hex, 16)) end))
end

local function cwd_of(block_id)
  local info, err = rex.block.call(TERMINAL, "process", { block_id = block_id })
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
  if type(pwd) == "table" then
    local path = file_path(pwd.pwd)
    if path then return path end
  end
  return nil, err and tostring(err) or "the terminal's working directory is unknown"
end

local function clamp(value, lo, hi)
  if value < lo then return lo end
  if value > hi then return hi end
  return value
end

local function tiled_layout(window)
  for _, layer in ipairs(window.layers or {}) do
    if layer.kind == "tiled" and type(layer.layout) == "table" then
      return layer.layout
    end
  end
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

local function first_leaf(node)
  if type(node) ~= "table" then return nil end
  if type(node.block_id) == "string" then return node.block_id end
  if type(node.split) == "table" then
    return first_leaf(node.split.before) or first_leaf(node.split.after)
  end
  return nil
end

local function contains_block(node, target_id)
  if type(node) ~= "table" or target_id == nil then return false end
  if node.block_id == target_id then return true end
  if type(node.split) == "table" then
    return contains_block(node.split.before, target_id)
      or contains_block(node.split.after, target_id)
  end
  return false
end

local function find_sidebar_split(node, target_id)
  if type(node) ~= "table" or type(node.split) ~= "table" then return nil end
  local s = node.split
  local s_w = type(node.rect) == "table" and tonumber(node.rect[3]) or 1
  if s.direction == "horizontal" and contains_block(s.after, target_id) then
    if type(s.after) == "table" and s.after.block_id == target_id then
      return s, s_w, first_leaf(s.before)
    end
    local deeper, dw, db = find_sidebar_split(s.after, target_id)
    if deeper ~= nil then return deeper, dw, db end
    return s, s_w, first_leaf(s.before)
  end
  local left, lw, lb = find_sidebar_split(s.before, target_id)
  if left ~= nil then return left, lw, lb end
  return find_sidebar_split(s.after, target_id)
end

local function measure_total_px(layout, s_node)
  local root_w = type(layout.rect) == "table" and tonumber(layout.rect[3]) or 1
  if layout.split == s_node and root_w == 1
    and type(s_node.before) == "table" and type(s_node.before.block_id) == "string"
    and type(s_node.after) == "table" and type(s_node.after.block_id) == "string" then
    local bsz = rex.block.call(TERMINAL, "size", { block_id = s_node.before.block_id })
    local asz = rex.block.call(TERMINAL, "size", { block_id = s_node.after.block_id })
    if type(bsz) == "table" and type(asz) == "table" and bsz.owner == asz.owner then
      local bc, bcw = tonumber(bsz.columns) or 0, tonumber(bsz.cell_width_px) or 0
      local ac, acw = tonumber(asz.columns) or 0, tonumber(asz.cell_width_px) or 0
      local laid_out = (bsz.owner ~= nil) or (bsz.rows == asz.rows and bcw == acw)
      if laid_out and bc > 0 and bcw > 0 and ac > 0 and acw > 0 then
        return bc * bcw + ac * acw, acw
      end
    end
  end
  local leaves = {}
  layout_leaves(layout, leaves)
  local fallback, fallback_cw = nil, nil
  for _, leaf in ipairs(leaves) do
    local sz = rex.block.call(TERMINAL, "size", { block_id = leaf.block_id })
    if type(sz) == "table" then
      local cols = tonumber(sz.columns) or 0
      local cw = tonumber(sz.cell_width_px) or 0
      if cols > 0 and cw > 0 then
        local total = (cols * cw) / leaf.width
        if sz.owner ~= nil then return total, cw end
        if fallback == nil then fallback, fallback_cw = total, cw end
      end
    end
  end
  return fallback, fallback_cw
end

local check

local last_self_sig = nil

local function enforce_width(window, blocks, self_size)
  if width_px <= 0 or self_id == nil then return end
  local ids = {}
  for _, block in ipairs(blocks) do
    if block.block_id ~= nil then ids[#ids + 1] = block.block_id end
  end
  table.sort(ids)
  local sig = table.concat(ids, ",")
  local self_sig = self_size and (self_size.columns .. "x" .. self_size.rows .. "@" .. self_size.cell_width_px) or ""
  local now = os.time()
  local sig_changed = (not started_enforce) or (sig ~= last_sig)
  local size_changed = (last_self_sig ~= nil and self_sig ~= last_self_sig)
  if sig_changed then
    started_enforce = true
    last_sig = sig
    enforce_until = now + 3
    enforce_calls = 0
    rex.after(0.15, function() check() end)
    rex.after(0.45, function() check() end)
  elseif size_changed then
    enforce_until = now + 2
    enforce_calls = 0
  end
  last_self_sig = self_sig

  if now > enforce_until or enforce_calls >= 8 then return end

  local layout = tiled_layout(window)
  if layout == nil then return end
  local s_node, split_w, before_id = find_sidebar_split(layout, self_id)
  if s_node == nil or before_id == nil or split_w <= 0 then return end

  local total_px, cw = measure_total_px(layout, s_node)
  if total_px == nil or total_px <= 0 then return end
  cw = cw or 8
  if last_total_px ~= nil and math.abs(total_px - last_total_px) >= (cw * 2) then
    enforce_until = now + 2
    enforce_calls = 0
  end
  last_total_px = total_px

  local split_px = total_px * split_w
  local frac = clamp(width_px / split_px, 0.08, 0.5)
  local desired_ratio = 1 - frac
  if math.abs((s_node.ratio or 0.5) - desired_ratio) > 0.015 then
    enforce_calls = enforce_calls + 1
    rex.session.resize_pane{
      direction = "horizontal",
      before_block_id = before_id,
      after_block_id = self_id,
      ratio = desired_ratio,
    }
  end
end

check = function()
  if busy then return end
  busy = true
  local ok, failure = pcall(function()
    local view, err = rex.session.view{}
    if view == nil then
      local state = { type = "state", target = target, cwd = nil, error = "rex: " .. tostring(err) }
      local key = rex.json.encode(state)
      if key ~= last then last = key; emit(state) end
      return
    end

    -- Find our own pane; without an ID, the labelled pane in the target's window.
    local window
    local blocks
    if self_id ~= nil then
      window = find(view, self_id)
      if window == nil then emit({ type = "closed" }); finished = true; return end
      blocks = blocks_of(window)
    else
      window = find(view, target)
      if window ~= nil then
        blocks = blocks_of(window)
        for _, block in ipairs(blocks) do
          if block.label == label then self_id = block.block_id end
        end
      end
    end
    if window == nil then
      window = (view.windows or {})[1]
      if window == nil then return end
      blocks = blocks_of(window)
    end

    local self_size = nil
    if self_id ~= nil then
      local ssz = rex.block.call(TERMINAL, "size", { block_id = self_id })
      if type(ssz) == "table"
        and (tonumber(ssz.columns) or 0) > 0
        and (tonumber(ssz.cell_width_px) or 0) > 0
        and (tonumber(ssz.cell_height_px) or 0) > 0 then
        self_size = {
          columns = tonumber(ssz.columns),
          rows = tonumber(ssz.rows) or 0,
          cell_width_px = tonumber(ssz.cell_width_px),
          cell_height_px = tonumber(ssz.cell_height_px),
        }
      end
    end

    enforce_width(window, blocks, self_size)

    -- Follow the focused terminal of our window.
    if follow and window.focused_block_id ~= nil and window.focused_block_id ~= self_id then
      local w2, focused = find(view, window.focused_block_id)
      if is_terminal(focused) and w2 == window then target = focused.block_id end
    end

    -- The target closed or moved away: pick another terminal in this window.
    local tw, tb = find(view, target)
    if tw ~= window or not is_terminal(tb) then
      target = nil
      local _, focused = find(view, window.focused_block_id)
      if is_terminal(focused) then
        target = focused.block_id
      else
        for _, block in ipairs(blocks) do
          if is_terminal(block) then target = block.block_id; break end
        end
      end
    end

    local state
    if target == nil then
      state = { type = "state", target = nil, cwd = nil, error = "no_terminal", self_size = self_size }
    else
      local cwd, why = cwd_of(target)
      state = {
        type = "state",
        target = target,
        cwd = cwd,
        error = cwd == nil and why or nil,
        self_size = self_size,
      }
    end
    local key = rex.json.encode(state)
    if key ~= last then
      last = key
      emit(state)
    end
  end)
  busy = false
  if finished then rex.stop(0) end
  if not ok then
    local state = { type = "state", target = target, cwd = nil, error = "watch: " .. tostring(failure) }
    local key = rex.json.encode(state)
    if key ~= last then last = key; emit(state) end
    if finished then rex.stop(0) end
  end
end

check()
rex.every(interval, check)
rex.on("session_view_changed", function() check() end)
rex.on("terminal.pwd_changed", function() check() end)
