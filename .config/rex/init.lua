-- Rex の設定。キー操作は tmux (.tmux.conf) と herdr-app (.config/herdr-app/keys.json) から移植している。
-- 両者で割り当てが衝突するキーは herdr-app を優先し, tmux 側の機能は空いているキーへ退避する。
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
  if ok and type(proc) == "table" and proc.foreground and proc.foreground.cwd then
    return proc.foreground.cwd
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

-- tmux の display-popup / herdr-app の lazygit-popup 相当: 現在のディレクトリで lazygit をフロートで開く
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

---------------------------------------------------------------------------
-- prefix
---------------------------------------------------------------------------

-- tmux: bind C-z send-prefix (アプリへ ctrl+e そのものを送る)
rex.bind(p("ctrl+z"), "pane.send_key", { key = "ctrl+e" })

---------------------------------------------------------------------------
-- tabs (tmux の window / herdr-app の tab)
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

-- herdr-app: pane.swap (tmux の resize は prefix r の resize モードへ退避)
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
-- sessions (herdr-app の space)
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
rex.bind(p("shift+/"), "client.key_hints.show") -- ?
-- herdr-app は prefix p をパレットにしているが, vim / tmux に合わせて p は貼り付けにし,
-- パレットは vim のコマンドラインと同じ : (herdr-app の元の割り当て) に置く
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

-- フォントサイズ (herdr-app の zoom 相当。cmd 側は Rex の既定に任せる)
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

-- readline 向けの単語移動・削除 (herdr-app の send:...)
rex.bind("alt+left", send_bytes("\27b"))
rex.bind("alt+right", send_bytes("\27f"))
rex.bind("alt+backspace", send_bytes("\23"))
rex.bind("ctrl+left", send_bytes("\27b"))
rex.bind("ctrl+right", send_bytes("\27f"))
rex.bind("ctrl+backspace", send_bytes("\23"))
rex.bind("cmd+left", send_bytes("\1"))
rex.bind("cmd+right", send_bytes("\5"))
rex.bind("cmd+backspace", send_bytes("\21"))
