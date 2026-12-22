#!/bin/bash

set -e

MODE=$1
if [[ $MODE == "" ]]; then
  MODE="link"
elif [[ $MODE != "unlink" ]]; then
  echo "link.sh: Invalid Argument"
  exit 1
fi

if [ ! -d "$HOME/.config" ]; then
  mkdir -p "$HOME/.config"
fi

CURRENT_DIR=$(pwd)
OS=$(uname -s)
# Linux (omarchy 等) では omarchy/ 配下の OS 別定義があればそちらを優先する
OVERLAY_DIR=$CURRENT_DIR/omarchy

TARGETS=( \
         ".gemrc" \
         ".config/mise/config.toml" \
         ".config/skills/skills.json" \
         ".gitconfig" \
         "_.gitignore" \
         ".tmux" \
         ".tmux.conf" \
         ".vim" \
         ".vimrc" \
         ".vimrc.minimal" \
         ".gvimrc" \
         ".zsh" \
         ".zshrc" \
         ".zshenv" \
         ".psqlrc" \
         ".config/hypr/input.lua" \
         ".config/hypr/bindings.lua" \
         ".config/hypr/autostart.lua" \
         ".config/hypr/envs.lua" \
         ".config/hypr/monitors.lua" \
         ".config/hypr/looknfeel.lua" \
         ".config/chromium-flags.conf" \
         ".config/ghostty" \
         ".local/bin/omarchy-screensaver" \
         ".local/bin/ime-toggle" \
         ".local/bin/omarchy-audio-stream-recover" \
         ".local/bin/omarchy-hyprland-monitor-resume" \
         ".local/bin/omarchy-1password-focus-guard" \
         ".local/bin/omarchy-dictation-hex" \
         ".local/bin/omarchy-install-dictation-hex" \
         ".config/nvim" \
         ".config/opencode" \
         ".config/herdr/config.toml" \
         ".config/systemd/user/herdr-slack-notify.service" \
         ".config/systemd/user/herdr-swayidle.service" \
         ".config/herdr-app/keys.json" \
         ".config/herdr-app/programs.json" \
         ".config/herdr-app/layouts/hub.json" \
         ".config/herdr-app/layouts/workbench.json" \
         ".config/herdr-app/mods/agent-cards" \
         ".config/herdr-app/mods/space-cards" \
         ".config/herdr-app/mods/repo-hub" \
         ".config/herdr-app/mods/repo-toggle" \
         ".config/herdr-app/mods/launcher-menu" \
         ".config/herdr-app/mods/tabs-plus" \
         ".config/herdr-app/mods/lazygit-popup" \
         ".hammerspoon" \
         ".markdownlint.yml" \
         ".claude/hooks" \
         ".claude/CLAUDE.md" \
         ".claude/statusline.sh" \
         ".codex/AGENTS.md" \
         ".codex/hooks" \
         ".agents/hooks" \
         ".pi/agent/settings.json" \
         ".pi/agent/keybindings.json" \
         ".pi/agent/AGENTS.md" \
         ".pi/agent/extensions/notify-sound.ts" \
         ".pi/agent/extensions/guard-force-push.ts" \
         ".pi/agent/extensions/pi-permission-system/config.json" \
       )

DARWIN_ONLY=( \
              ".hammerspoon" \
              ".gvimrc" \
            )

DARWIN_EXCLUDE=( \
                 ".pi/agent/settings.json" \
                 ".pi/agent/keybindings.json" \
                 ".pi/agent/AGENTS.md" \
                 ".pi/agent/extensions/notify-sound.ts" \
                 ".pi/agent/extensions/guard-force-push.ts" \
                 ".pi/agent/extensions/pi-permission-system/config.json" \
               )

LINUX_ONLY=( \
              ".config/hypr/input.lua" \
              ".config/hypr/bindings.lua" \
              ".config/hypr/autostart.lua" \
              ".config/hypr/envs.lua" \
              ".config/hypr/monitors.lua" \
              ".config/hypr/looknfeel.lua" \
              ".config/chromium-flags.conf" \
              ".local/bin/omarchy-screensaver" \
              ".local/bin/ime-toggle" \
              ".local/bin/omarchy-audio-stream-recover" \
              ".local/bin/omarchy-hyprland-monitor-resume" \
              ".local/bin/omarchy-1password-focus-guard" \
              ".local/bin/omarchy-dictation-hex" \
              ".local/bin/omarchy-install-dictation-hex" \
            )

LINUX_EXCLUDE=( \
                ".config/ghostty" \
              )

is_darwin_only() {
  local target
  for target in "${DARWIN_ONLY[@]}"; do
    [ "$target" = "$1" ] && return 0
  done
  return 1
}

is_linux_only() {
  local target
  for target in "${LINUX_ONLY[@]}"; do
    [ "$target" = "$1" ] && return 0
  done
  return 1
}

is_darwin_excluded() {
  local target
  for target in "${DARWIN_EXCLUDE[@]}"; do
    [ "$target" = "$1" ] && return 0
  done
  return 1
}

is_linux_excluded() {
  local target
  for target in "${LINUX_EXCLUDE[@]}"; do
    [ "$target" = "$1" ] && return 0
  done
  return 1
}

for TARGET in "${TARGETS[@]}"
do
  if [ "$OS" != "Darwin" ] && is_darwin_only "$TARGET"; then
    echo "skip (macOS only): $TARGET"
    continue
  fi

  if [ "$OS" = "Darwin" ] && is_linux_only "$TARGET"; then
    echo "skip (Linux only): $TARGET"
    continue
  fi

  # unlink は残存リンクの掃除のため skip しない。
  if [ "$OS" = "Darwin" ] && [ "$MODE" = "link" ] && is_darwin_excluded "$TARGET"; then
    echo "skip (not used on macOS): $TARGET"
    continue
  fi

  # unlink は残存リンクの掃除のため skip しない。
  if [ "$OS" != "Darwin" ] && [ "$MODE" = "link" ] && is_linux_excluded "$TARGET"; then
    echo "skip (not used on Linux): $TARGET"
    continue
  fi

  SOURCE=$CURRENT_DIR/$TARGET
  if [ "$OS" != "Darwin" ] && [ -e "$OVERLAY_DIR/$TARGET" ]; then
    SOURCE=$OVERLAY_DIR/$TARGET
  fi

  # dangling symlink を作らない。unlink は残存リンクの掃除のため skip しない。
  if [ "$MODE" = "link" ] && [ ! -e "$SOURCE" ]; then
    echo "skip (source not found): $TARGET"
    continue
  fi

  DEST=$HOME/$TARGET
  if [[ ${TARGET:0:2} == "_." ]]; then
    DEST=$HOME/${TARGET:1}
  fi

  if [ "$TARGET" = ".gitconfig" ]; then
    DEST=$HOME/.config/git/config
  fi

  # tmux 3.7 以降は ~/.tmux.conf と ~/.config/tmux/tmux.conf の両方を読み, XDG 側が
  # 後に適用されるため, omarchy 既定を上書きするには XDG 側に置く必要がある。
  if [ "$TARGET" = ".tmux.conf" ] && [ "$OS" != "Darwin" ]; then
    DEST=$HOME/.config/tmux/tmux.conf
  fi

  if [[ $MODE == "link" ]]; then
    if [ -L "$DEST" ]; then
      if [ -e "$DEST" ]; then
        echo "exist: $DEST"
      else
        # リンク先が消えた残骸 (OS 別定義の削除など) は現行の SOURCE へ張り直す。
        echo "relink: $DEST -> $SOURCE"
        ln -sfn "$SOURCE" "$DEST"
      fi
    elif [ -e "$DEST" ]; then
      # 既存の実ファイル / 実ディレクトリは内容を失わないよう退避する。
      BACKUP="$DEST.bak.$(date +%Y%m%d%H%M%S)"
      echo "backup: $DEST -> $BACKUP"
      mv "$DEST" "$BACKUP"
      DEST_PARENT=$(dirname "$DEST")
      [ -d "$DEST_PARENT" ] || mkdir -p "$DEST_PARENT"
      echo "link: $DEST -> $SOURCE"
      ln -s "$SOURCE" "$DEST"
    else
      DEST_PARENT=$(dirname "$DEST")
      [ -d "$DEST_PARENT" ] || mkdir -p "$DEST_PARENT"
      echo "link: $DEST -> $SOURCE"
      ln -s "$SOURCE" "$DEST"
    fi
  else
    if [ -L "$DEST" ]; then
      echo "unlink: $DEST"
      unlink "$DEST"
    else
      echo "not-exist: $DEST"
    fi
  fi
done

# skills.sh は manifest と同じ ~/.config/skills 配下から実行できるように link する。
# グローバルの mise タスク ($HOME からでも実行可能) がこのパスを呼ぶ。
SKILLS_SCRIPT_SOURCE=$CURRENT_DIR/bin/skills.sh
SKILLS_SCRIPT_DEST=$HOME/.config/skills/skills.sh
if [[ $MODE == "link" ]]; then
  mkdir -p "$(dirname "$SKILLS_SCRIPT_DEST")"
  if [ -L "$SKILLS_SCRIPT_DEST" ] || [ ! -e "$SKILLS_SCRIPT_DEST" ]; then
    echo "link: $SKILLS_SCRIPT_DEST -> $SKILLS_SCRIPT_SOURCE"
    ln -sfn "$SKILLS_SCRIPT_SOURCE" "$SKILLS_SCRIPT_DEST"
  else
    echo "skip (exists): $SKILLS_SCRIPT_DEST"
  fi
else
  if [ -L "$SKILLS_SCRIPT_DEST" ]; then
    echo "unlink: $SKILLS_SCRIPT_DEST"
    unlink "$SKILLS_SCRIPT_DEST"
  fi
fi

# Herdr の状態通知スクリプトは systemd unit から ~/.local/bin 経由で起動する。
HERDR_NOTIFY_SOURCE=$CURRENT_DIR/bin/herdr-slack-notify.sh
HERDR_NOTIFY_DEST=$HOME/.local/bin/herdr-slack-notify
if [[ $MODE == "link" ]]; then
  mkdir -p "$(dirname "$HERDR_NOTIFY_DEST")"
  if [ -L "$HERDR_NOTIFY_DEST" ] || [ ! -e "$HERDR_NOTIFY_DEST" ]; then
    echo "link: $HERDR_NOTIFY_DEST -> $HERDR_NOTIFY_SOURCE"
    ln -sfn "$HERDR_NOTIFY_SOURCE" "$HERDR_NOTIFY_DEST"
  else
    echo "skip (exists): $HERDR_NOTIFY_DEST"
  fi
else
  if [ -L "$HERDR_NOTIFY_DEST" ]; then
    echo "unlink: $HERDR_NOTIFY_DEST"
    unlink "$HERDR_NOTIFY_DEST"
  fi
fi

# Herdr は symlink 先や絶対パスの SVG を描画しない (アプリディレクトリ外の扱いになる)。
# repo-hub のアイコンだけは symlink せず実ファイルとしてコピーする。
HERDR_ICON_SOURCE=$CURRENT_DIR/.config/herdr-app/mods/repo-hub/icons
HERDR_ICON_DEST=$HOME/.config/herdr-app/repo-hub-icons
if [[ $MODE == "link" ]]; then
  mkdir -p "$HERDR_ICON_DEST"
  for ICON in "$HERDR_ICON_SOURCE"/*.svg; do
    echo "copy: $ICON -> $HERDR_ICON_DEST/"
    cp "$ICON" "$HERDR_ICON_DEST/"
  done
elif [ -d "$HERDR_ICON_DEST" ]; then
  echo "remove: $HERDR_ICON_DEST"
  rm -f "$HERDR_ICON_DEST"/*.svg
  rmdir "$HERDR_ICON_DEST"
fi
