# Compile this file for faster loading
local zshenv_path=$HOME/.zshenv
# Overwrite path when symbolic link
[[ -L $zshenv_path ]] && local zshenv_path=$(readlink $HOME/.zshenv)
if [[ ! -e $HOME/.zshenv.zwc ]] || [[ $zshenv_path -nt $HOME/.zshenv.zwc ]]; then
  zcompile $HOME/.zshenv
  [[ -n "$DEBUG_ZSHENV" ]] && echo "compiled $HOME/.zshenv"
fi

typeset -U path
typeset -U fpath

# GPG (only for interactive shells)
[[ -t 0 ]] && export GPG_TTY=$(tty)

# Editor
if (( $+commands[nvim] )); then
  export EDITOR=nvim
else
  export EDITOR=vim
fi

# XDG Base Directory
export XDG_CONFIG_HOME="$HOME/.config"

# dotfiles リポジトリのルート。環境ごとの配置差異を ~/.zsh の symlink から
# 動的に解決して吸収する (env で上書き可能)。
export DOTFILES="${DOTFILES:-${${:-$HOME/.zsh}:A:h}}"

if [ -f /opt/homebrew/bin/brew ]; then
  eval "$(/opt/homebrew/bin/brew shellenv)"
  export HOMEBREW_PREFIX=$(/opt/homebrew/bin/brew --prefix)
elif [ -f /usr/local/bin/brew ]; then
  eval "$(/usr/local/bin/brew shellenv)"
  export HOMEBREW_PREFIX=$(/usr/local/bin/brew --prefix)
elif [ -f /home/linuxbrew/.linuxbrew/bin/brew ]; then
  eval "$(/home/linuxbrew/.linuxbrew/bin/brew shellenv)"
  export HOMEBREW_PREFIX=$(/home/linuxbrew/.linuxbrew/bin/brew --prefix)
else
  # Homebrew 前提の macOS のみ警告する。Linux (omarchy 等) では system PATH を使う
  [[ "$(uname -s)" == "Darwin" && -t 0 ]] && echo "Warning: Homebrew not found. Using system PATH." >&2
fi

# additional path
local add_path_dirs=(
  /usr/local/sbin
  $HOME/.local/share/vim-lsp-settings/servers/bash-language-server
  $HOMEBREW_PREFIX/opt/python/libexec/bin
  $HOMEBREW_PREFIX/opt/gnu-sed/libexec/gnubin
  $HOMEBREW_PREFIX/opt/curl/bin
  $HOMEBREW_PREFIX/opt/mysql-client/bin
  $HOMEBREW_PREFIX/opt/libpq/bin
  $HOME/.lmstudio/bin
  $HOME/.local/bin
  $HOME/.codex/bin
  ${MISE_DATA_DIR:-$HOME/.local/share/mise}/shims
)
# Add GOPATH/bin only if GOPATH is defined (go 本体が無く, 呼び出し元から GOPATH を受け取った場合のため)
[[ -n "$GOPATH" && -d "$GOPATH/bin" ]] && add_path_dirs+=("$GOPATH/bin")
for dir in $add_path_dirs; do
  [[ -d "$dir" ]] && export PATH="$dir:$PATH"
done

# Go と pnpm。対話なしのシェル (rex run などの zsh -l -c) でも使うため, .zshrc ではなくここで設定する。
# go / pnpm は mise の shims にあるため, 上の PATH の追加の後で判定する。
# GOPATH は, go env -w で保存した値が GOENV のファイルにあるときだけ go env で取り, 無ければ既定値 ($HOME/go) にする。
# .zshenv は zsh を起動するたびに読まれ, shims 経由の go env GOPATH は 1 回 20ms ほどかかるため, 毎回は呼ばない。
if (( $+commands[go] )); then
  if [[ -z "$GOPATH" ]]; then
    local goenv_file="$GOENV"
    if [[ -z "$goenv_file" ]]; then
      # go の既定の GOENV (os.UserConfigDir()/go/env)
      if [[ "$OSTYPE" == darwin* ]]; then
        goenv_file="$HOME/Library/Application Support/go/env"
      else
        goenv_file="${XDG_CONFIG_HOME:-$HOME/.config}/go/env"
      fi
    fi
    if [[ -r "$goenv_file" && -n "${(M)${(f)"$(<$goenv_file)"}:#GOPATH=*}" ]]; then
      export GOPATH="$(go env GOPATH)"
    else
      export GOPATH="$HOME/go"
    fi
  fi
  export GOBIN="$GOPATH/bin"
  # PATH="..." の代入では typeset -U path が効かず, 入れ子の zsh で重複するため path=(...) で足す
  path=("$GOBIN" $path)
fi
if (( $+commands[pnpm] )); then
  export PNPM_HOME="$HOME/.local/share/pnpm"
  path=("$PNPM_HOME/bin" $path)
fi

# additional fpath
local add_fpath_dirs=(
  $HOMEBREW_PREFIX/share/zsh/site-functions
  $HOMEBREW_PREFIX/share/zsh-completions
  $HOME/.awsume/zsh-autocomplete
)
for dir in $add_fpath_dirs; do
  [[ -d "$dir" ]] && fpath=("$dir" $fpath)
done

# 非対話 zsh (fzf の execute など $SHELL -c) でも使う関数を autoload する。
# .zshrc は非対話シェルで読まれないため, ここで fpath と autoload を用意する。
fpath=($HOME/.zsh/functions $fpath)
autoload -Uz clip
