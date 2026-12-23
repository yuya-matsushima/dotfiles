-- Rex の設定。キー操作は tmux (.tmux.conf) から移植している。
-- 反映: rex config reload / 確認: rex config check, rex keymap
-- 利用できる action は `rex -C <client> actions` で確認できる。
--
-- キー表記は US 配列の unshifted キー + shift で書く (& = shift+7, ( = shift+9, $ = shift+4, ? = shift+/)。

local prefix = "ctrl+e"

local function p(key)
  return prefix .. ">" .. key
end

-- init.lua の action / キー関数の中では rex.block が関数ではなく { call = ... } だけを持つため,
-- フォーカス中のペインへのメソッド呼び出しは rex.block.call(creator, method, args) で行う。
local TERMINAL = "com.superlogical.terminal"

-- 現在のペインの前面プロセスの作業ディレクトリ (取れなければ $HOME)
local function current_cwd()
  local ok, proc = pcall(rex.block.call, TERMINAL, "process", {})
  if ok and type(proc) == "table" then
    -- Codex は自分の cwd を読ませないので, 起動元のシェルで補う
    for _, entry in ipairs({ proc.foreground or {}, proc.child or {} }) do
      if entry.cwd then
        return entry.cwd
      end
    end
  end
  return os.getenv("HOME")
end

-- 端末へバイト列を直接書き込む (readline 向けの単語移動・行削除など)
local function send_bytes(data)
  return function()
    rex.block.call(TERMINAL, "write", { data = data })
    return true
  end
end

---------------------------------------------------------------------------
-- custom actions
---------------------------------------------------------------------------

-- tmux の display-popup 相当: 現在のディレクトリで lazygit をフロートで開く
rex.action({
  name = "lazygit_float",
  title = "Lazygit (Floating)",
  run = function(ctx)
    rex.session.new_layer({
      -- tmux の display-popup -w98% -h98% と同じ大きさ (bounds は必須)
      bounds = { 0.01, 0.01, 0.98, 0.98 },
      focus = true,
      layout = rex.layout.block({
        flavor = "com.superlogical.terminal.shell",
        -- interactive: ~/.zshrc の mise activate を通して PATH を揃える
        options = { command = { "lazygit" }, cwd = current_cwd(), interactive = true },
      }),
    })
  end,
})

-- 右ペインの左側が占める割合。右ペインの幅は 1 - この値 (40%)
local SIDE_PANE_LEFT = 0.6

-- Rex の Autobalance splits がオンだと, 開いた直後にアプリが均等割りへ直す。
-- それを待ってから幅を指定し直す (後から動かした境界線は均等割りの対象外になる)。
local function keep_side_pane_width(window_id, left_id, right_id)
  for _ = 1, 20 do
    rex.exec({ "sleep", "0.05" }) -- action の中では rex.sleep が使えない
    local view = rex.session.view({})
    for _, window in ipairs(view and view.windows or {}) do
      for _, layer in ipairs(window.window_id == window_id and window.layers or {}) do
        local split = layer.kind == "tiled" and layer.layout and layer.layout.split
        if split and math.abs(split.ratio - SIDE_PANE_LEFT) > 0.001 then
          local _, err = rex.session.resize_pane({
            direction = "horizontal",
            before_block_id = left_id,
            after_block_id = right_id,
            ratio = SIDE_PANE_LEFT,
          })
          if err then
            error(err, 0)
          end
          return
        end
      end
    end
  end
end

-- .zsh/bin 配下の TUI を右ペインで開閉する。script は ~/.zsh/bin からの相対パス
local function toggle_side_pane(label, script)
  return function(ctx)
    local view, err = rex.session.view({})
    if not view then
      error(err, 0)
    end

    -- label はタブ間で重複するので, 表示中の window だけを調べる
    local anchor_id, left_id
    for _, window in ipairs(view.windows) do
      if window.window_id == view.active_window_id then
        for _, layer in ipairs(window.layers) do
          for _, block in ipairs(layer.blocks) do
            if block.label == label then
              local _, close_err =
                rex.call("block.close", { session_id = ctx.session_id, block_id = block.block_id })
              if close_err then
                error(close_err, 0)
              end
              return
            end
          end
          -- タブ全体の右端に列を足すため, タイル層の最上位の split を分割する
          if layer.kind == "tiled" and layer.layout then
            anchor_id = layer.layout.split and layer.layout.split.split_id or layer.layout.block_id
            left_id = layer.blocks[1].block_id
          end
        end
      end
    end

    -- $HOME はペインを実行する host で展開する (このファイルは手元の Mac で動くことがある)
    local command = { "sh", "-c", 'exec uv run --script "$HOME/.zsh/bin/' .. script .. '"' }
    local created, split_err = rex.session.new_split({
      anchor_id = anchor_id,
      direction = "horizontal",
      side = "after",
      ratio = SIDE_PANE_LEFT,
      focus = true,
      layout = rex.layout.block({
        flavor = "com.superlogical.terminal.shell",
        label = label,
        -- interactive: lazygit_float と同じく PATH を揃える
        options = { command = command, cwd = current_cwd(), interactive = true },
      }),
    })
    if split_err then
      error(split_err, 0)
    end
    if left_id then
      keep_side_pane_width(view.active_window_id, left_id, created.block_ids[1])
    end
  end
end

-- 今のリポジトリの PR / Issue
rex.action({
  name = "repo_hub_toggle",
  title = "Repo Hub (PR / Issues)",
  run = toggle_side_pane("repo-hub", "repo-hub/repo_hub.py"),
})

-- 同じプロジェクトで動くコーディングエージェントの進捗
rex.action({
  name = "progress_board_toggle",
  title = "進捗ボード (Agents)",
  run = toggle_side_pane("progress-board", "progress-board/progress_board.py"),
})

---------------------------------------------------------------------------
-- prefix
---------------------------------------------------------------------------

-- tmux: bind C-z send-prefix (アプリへ ctrl+e そのものを送る)
rex.bind(p("ctrl+z"), "pane.send_key", { key = "ctrl+e" })

---------------------------------------------------------------------------
-- tabs (tmux の window)
---------------------------------------------------------------------------

rex.bind(p("c"), "client.tab.new")
rex.bind(p("n"), "client.tab.next")
rex.bind(p("ctrl+n"), "client.tab.next")
rex.bind(p("ctrl+p"), "client.tab.previous")
for i = 1, 9 do
  rex.bind(p(tostring(i)), "client.tab.goto", { index = i })
end
rex.bind(p(","), "client.tab.rename")
rex.bind(p("shift+7"), "client.tab.close") -- &

rex.bind("ctrl+tab", "client.tab.next")
rex.bind("ctrl+shift+tab", "client.tab.previous")
rex.bind("f2", "client.tab.rename")

---------------------------------------------------------------------------
-- panes
---------------------------------------------------------------------------

rex.bind(p("\\"), "pane.split", { direction = "right" })
rex.bind(p("-"), "pane.split", { direction = "down" })

rex.bind(p("h"), "pane.focus", { direction = "left" })
rex.bind(p("j"), "pane.focus", { direction = "down" })
rex.bind(p("k"), "pane.focus", { direction = "up" })
rex.bind(p("l"), "pane.focus", { direction = "right" })

-- pane.move (tmux の resize は prefix r の resize モードへ退避)
rex.bind(p("shift+h"), "pane.move", { direction = "left" })
rex.bind(p("shift+j"), "pane.move", { direction = "down" })
rex.bind(p("shift+k"), "pane.move", { direction = "up" })
rex.bind(p("shift+l"), "pane.move", { direction = "right" })

rex.bind(p("x"), "pane.close")
rex.bind(p("z"), "pane.close")
rex.bind(p("m"), "pane.zoom")

-- tmux: bind F new-pane (スクラッチ用のフローティングペイン)
rex.bind(p("shift+f"), "pane.new_floating")

-- tmux: bind -r H/J/K/L resize-pane の連打を resize モードで再現する。
-- prefix r で入り, h/j/k/l (shift 付きも可) で連続リサイズ, enter / escape で抜ける。
rex.mode("resize", { exclusive = true })
rex.bind(p("r"), "client.mode.enter", { name = "resize" })
rex.bind("resize/enter", "client.mode.exit")
rex.bind("resize/escape", "client.mode.exit")
for key, dir in pairs({ h = "left", j = "down", k = "up", l = "right" }) do
  rex.bind("resize/" .. key, "pane.resize", { amount = 5, direction = dir })
  rex.bind("resize/shift+" .. key, "pane.resize", { amount = 5, direction = dir })
end
rex.bind("resize/=", "pane.balance")

---------------------------------------------------------------------------
-- sessions
---------------------------------------------------------------------------

rex.bind(p("w"), "session.switch")
rex.bind(p("s"), "session.switch")
rex.bind(p("shift+9"), "session.previous") -- (
rex.bind(p("shift+0"), "session.next") -- )
rex.bind(p("shift+4"), "session.rename") -- $
rex.bind(p("shift+n"), "session.new")
rex.bind(p("shift+d"), "session.close")
rex.bind("shift+f2", "session.rename")

---------------------------------------------------------------------------
-- tools / UI
---------------------------------------------------------------------------

rex.bind(p("g"), "lazygit_float")
rex.bind(p("i"), "repo_hub_toggle")
rex.bind(p("a"), "progress_board_toggle")
rex.bind("ctrl+shift+a", "progress_board_toggle")
rex.bind(p("shift+/"), "client.key_hints.show") -- ?
-- vim / tmux に合わせて prefix p は貼り付けにし,
-- パレットは vim のコマンドラインと同じ : に置く
rex.bind(p("shift+;"), "client.palette.toggle") -- :
rex.bind(p("b"), "client.sidebar.toggle")
rex.bind(p("[Slash]"), "client.find.open")
rex.bind(p("shift+o"), "pane.go_to")
rex.bind(p("shift+s"), "client.settings")
rex.bind(p("shift+r"), "client.config.reload") -- tmux: prefix r (reload)

-- tmux: prefix y (copy-mode)
rex.bind(p("y"), "pane.copy_mode.enter")
-- tmux: prefix p (paste-buffer)
rex.bind(p("p"), "pane.paste")

rex.bind("ctrl+,", "client.settings")

-- フォントサイズ (cmd 側は Rex の既定に任せる)
rex.bind("ctrl+=", "client.font.increase")
rex.bind("ctrl+shift+=", "client.font.increase")
rex.bind("ctrl+-", "client.font.decrease")
rex.bind("ctrl+0", "client.font.reset")

---------------------------------------------------------------------------
-- terminal
---------------------------------------------------------------------------

rex.bind("ctrl+shift+c", "pane.copy")
rex.bind("ctrl+shift+v", "pane.paste")
rex.bind("ctrl+shift+f", "client.find.open")

-- readline 向けの単語移動・削除
rex.bind("alt+left", send_bytes("\27b"))
rex.bind("alt+right", send_bytes("\27f"))
rex.bind("alt+backspace", send_bytes("\23"))
rex.bind("ctrl+left", send_bytes("\27b"))
rex.bind("ctrl+right", send_bytes("\27f"))
rex.bind("ctrl+backspace", send_bytes("\23"))
rex.bind("cmd+left", send_bytes("\1"))
rex.bind("cmd+right", send_bytes("\5"))
rex.bind("cmd+backspace", send_bytes("\21"))
