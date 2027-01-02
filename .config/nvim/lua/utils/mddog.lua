-- mddog (mdd) で現在の Markdown をターミナルの右側の分割に表示する。
-- 元は https://mddog.dev/docs/neovim の plugin/mddog.lua。
-- mdd は kitty graphics で描画するため Neovim の :terminal や quickrun の出力バッファでは表示できず,
-- tmux / Rex などのペイン分割に開く。カーソルは Neovim に残り, 保存すると mdd 側が再読み込みする。

local M = {}

local function run(cmd)
  local result = vim.system(cmd, { text = true }):wait()
  if result.code ~= 0 then
    error(result.stderr ~= '' and result.stderr or (cmd[1] .. ' failed'), 0)
  end
  return result.stdout
end

local function applescript_string(s)
  return '"' .. s:gsub('\\', '\\\\'):gsub('"', '\\"') .. '"'
end

-- 分割先のシェル (tmux サーバーや Rex) の PATH に mise の shim が無くても起動できるよう, 絶対パスで渡す
local function open_split(mdd_bin, file)
  local env = vim.env
  local mac = vim.fn.has('mac') == 1
  local mdd = vim.fn.shellescape(mdd_bin) .. ' ' .. vim.fn.shellescape(file)
  if env.TMUX then
    run({ 'tmux', 'split-window', '-h', '-d', mdd_bin, file })
  elseif env.HERDR_PANE_ID then
    local out = run({ 'herdr', 'pane', 'split', '--current', '--direction', 'right', '--no-focus' })
    run({ 'herdr', 'pane', 'run', vim.json.decode(out).result.pane.pane_id, mdd })
  elseif env.REX_BLOCK then
    run({ 'rex', 'split', '-b', env.REX_BLOCK, '--split=right', '--focus=false', '--', mdd_bin, file })
  elseif env.KITTY_WINDOW_ID then
    run({ 'kitten', '@', 'launch', '--location=vsplit', '--keep-focus', mdd_bin, file })
  elseif env.WEZTERM_PANE then
    run({ 'wezterm', 'cli', 'split-pane', '--right', '--', mdd_bin, file })
    run({ 'wezterm', 'cli', 'activate-pane', '--pane-id', env.WEZTERM_PANE })
  elseif mac and env.TERM_PROGRAM == 'ghostty' then
    run({ 'osascript', '-e', ([[
tell application "Ghostty"
  set t to focused terminal of selected tab of front window
  set c to new surface configuration
  set command of c to %s
  split t direction right with configuration c
  focus t
end tell]]):format(applescript_string(mdd)) })
  elseif mac and env.TERM_PROGRAM == 'iTerm.app' then
    run({ 'osascript', '-e', ([[
tell application "iTerm2"
  set s to current session of current window
  tell s to split vertically with default profile command %s
  tell s to select
end tell]]):format(applescript_string(mdd)) })
  else
    -- Linux の Ghostty はコマンドから分割できないため, tmux の中で Neovim を使う
    error('run Neovim inside tmux, Herdr, Rex, kitty, WezTerm, Ghostty or iTerm2', 0)
  end
end

--- 現在のバッファを保存し, mdd で分割表示する。
function M.preview()
  local file = vim.api.nvim_buf_get_name(0)
  if file == '' then
    return vim.notify('Mddog: save the buffer to a file first', vim.log.levels.WARN)
  end
  local mdd_bin = vim.fn.exepath('mdd')
  if mdd_bin == '' then
    return vim.notify('Mddog: mdd not found (mise install github:qu8n/mddog)', vim.log.levels.ERROR)
  end
  vim.cmd('silent! update')
  local ok, err = pcall(open_split, mdd_bin, file)
  if not ok then
    vim.notify('Mddog: ' .. err, vim.log.levels.ERROR)
  end
end

return M
