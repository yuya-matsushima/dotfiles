-- Scale, resolution and arrangement are set from the monitor panel in the top
-- bar, as are refresh rate and rotation, and saved for each monitor in
-- ~/.local/state/omarchy/monitors/settings. This file is for what the panel
-- doesn't cover, and it loads after Omarchy's defaults. A choice made in the
-- panel still wins for that monitor, unless the panel's choices are switched
-- off below.
--
-- See https://wiki.hypr.land/Configuring/Basics/Monitors/
-- List current monitors and supported resolutions with: hyprctl monitors all

-- Ignore the monitor panel's saved choices, so this file alone sets every
-- monitor, such as to keep the same setup in your dotfiles across machines.
-- The panel's changes then last only until Hyprland reloads. With the panel
-- off, match a monitor by its description rather than the port it's in:
-- hl.monitor({ output = "desc:Dell Inc. DELL U2723QE", mode = "preferred", position = "auto", scale = 1.5 })
-- omarchy_monitor_panel_settings = false

-- Scale every monitor without a choice of its own (Omarchy picks "auto").
-- hl.monitor({ output = "", mode = "preferred", position = "auto", scale = 1.6 })

-- GTK and XWayland scale, a whole number (Omarchy sets 2 until a scale is
-- chosen in the panel, then follows the lowest monitor scale).
-- hl.env("GDK_SCALE", "1")

-- Keep a monitor off, such as the phantom output an Apple 6K XDR can show.
-- hl.monitor({ output = "DP-3", disabled = true })

-- Run a mode the panel doesn't offer: a resolution below 1080p or of another
-- shape, a fast rate at a resolution other than the current one, or a scale
-- outside its presets.
-- hl.monitor({ output = "DP-2", mode = "2560x1440@144", position = "auto", scale = 1.5 })

-- 10-bit color.
-- hl.monitor({ output = "DP-2", mode = "preferred", position = "auto", scale = 1, bitdepth = 10 })

-- Variable refresh rate (0 = off, 1 = always, 2 = fullscreen only, 3 = fullscreen games/video).
-- hl.config({ misc = { vrr = 2 } })

-- GDK_SCALE は compositor の scale と揃える (食い違うと GTK/Chromium 系で
-- IME 候補ウィンドウの座標がずれる)。
local gdk_scale = 2
-- 注意: GDK_SCALE 用の変数名を Omarchy 既定の omarchy_gdk_scale にしない。
-- omarchy-hyprland-monitor-scaling は 4.5 でも `local omarchy_gdk_scale = ...` と
-- リテラルの hl.env("GDK_SCALE", "...") を sed -i で書き換える (誤爆で GDK_SCALE が
-- 2 → 1 に書き換わったことがある)。別名 + tostring() にしているためどちらの sed にも
-- 一致しない。なお同コマンドは 4.5 でモニターの hl.monitor ルールを直接書き換えて
-- 永続化する (persist_scale)。symlink は維持されるが, 直接実行すると本ファイルの
-- scale 値が更新される。ショートカットは誤爆防止のため unbind 済み。
-- モニター別スケール。同じ値に揃えると高 DPI の内蔵 (225 DPI) の文字が
-- 外部 4K (162 DPI) より小さく見えるため、内蔵を高めに振る。
-- 注意: Hyprland は「物理ピクセル ÷ scale が整数論理ピクセルになる」scale しか
-- 受け付けず、指定値は最も近い許容値に丸められる。2560x1600 の許容値に 1.8 は
-- 無く (隣は 5/3 と 2.0)、3840x2160 の許容値に 1.4 は無い (隣は 4/3 と 1.5)。
-- そのため内蔵 5/3 (≒1.667) / 外部 4/3 (≒1.333) を使う
-- (Hyprland #8117 / #16003, Omarchy #7559 参照)。
local external_scale = 4 / 3  -- 外部 (DP-3): 4K (≒1.333)
local internal_scale = 5 / 3  -- 内蔵 (eDP-1): 高 DPI (≒1.667)

hl.env("GDK_SCALE", tostring(gdk_scale))

-- 外部 (DP-3) と内蔵 (eDP-1) の monitor ルールは接続状態にかかわらず常に
-- 宣言する。Hyprland は未接続出力のルールを保持し、接続時に自動で適用する
-- ため、起動後に外部を挿しても画面順は崩れない。
--
-- 縦配置: 外部 (DP-3) を上 (Display 1, 0x0)、内蔵 (eDP-1) をその真下
-- (Display 2)。外部の論理高さ = 2160 / (4/3) = 1620px なので y=1620。
hl.monitor({ output = "DP-3", mode = "preferred", position = "0x0", scale = external_scale })
hl.monitor({ output = "eDP-1", mode = "preferred", position = "0x1620", scale = internal_scale })

-- ワークスペースをモニターへ固定しない。
-- Omarchy 4.5 以降は各モニターが 1-10 のワークスペースを持ち (内蔵が 1-10、
-- 次のモニターが 11-20 のブロック)、SUPER+1..0 はフォーカス中のモニターの
-- スロット 1..10 を選ぶ (default/hypr/monitor-workspaces.lua)。
-- 4.0.x 向けに SUPER+1..5 を外部、6..0 を内蔵へ固定していた workspace_rule は、
-- このブロック割り当てと競合して接続時にワークスペースを renumber させるため
-- 削除した。モニター間の移動は SUPER+SHIFT+ALT+矢印 (ワークスペース) /
-- SUPER+SHIFT+CTRL+矢印 (ウィンドウ) を使う。

