[ -n "$ZSH_PROFILE" ] && zmodload zsh/zprof && zprof
export LANG=ja_JP.UTF-8
case ${UID} in
0)
    LANG=C
    ;;
esac

local zshrc_path=$HOME/.zshrc
# overwrite path when symbolic link
[ -L $zshrc_path ] && local zshrc_path=$(readlink $HOME/.zshrc)

# compile zshrc (silent unless DEBUG is set)
if [ ! -e $HOME/.zshrc.zwc ] || [ $zshrc_path -nt $HOME/.zshrc.zwc ]; then
  zcompile $HOME/.zshrc
  [ -n "$DEBUG_ZSHRC" ] && echo "compiled the \$HOME/.zshrc file.: .zshrc is changed"
fi

autoload colors && colors

# ============================================================
# 実行環境 (ホスト / Docker / Apple Container) の判定
#
# - Docker:          /.dockerenv が存在する (Docker 公式のマーカー)
# - Apple Container: /proc/cmdline に init=/sbin/vminitd を含む
#                    (vminitd は Apple Container 固有のゲスト init で、
#                     Docker Desktop は使用しない)
# - ホスト (macOS):  どちらにも該当しない
#
# 注: /proc/device-tree/hypervisor/compatible の
#     apple,virtualization-generic-platform は、Docker Desktop も
#     Apple Virtualization.framework を使うため両者の区別には使えない。
# ============================================================
if [[ -f /.dockerenv ]]; then
    ZSH_CONTAINER_RUNTIME="docker"
elif [[ -r /proc/cmdline ]] && [[ "$(</proc/cmdline)" == *init=/sbin/vminitd* ]]; then
    ZSH_CONTAINER_RUNTIME="apple"
else
    ZSH_CONTAINER_RUNTIME=""
fi
# プロンプト用バッジは Nerd Font アイコンで区別する (モノクロ)
# Docker: nf-linux-docker (U+F308) / Apple Container: nf-fa-apple (U+F179)
case "$ZSH_CONTAINER_RUNTIME" in
docker) ZSH_CONTAINER_BADGE=" " ;;
apple)  ZSH_CONTAINER_BADGE=" " ;;
*)      ZSH_CONTAINER_BADGE="" ;;
esac

case ${UID} in
0)
    PROMPT="${ZSH_CONTAINER_BADGE}%{${fg[cyan]}%}$(echo ${HOST%%.*} | tr '[a-z]' '[A-Z]') %B%{${fg[red]}%}%30<~<%/%%%{${reset_color}%}%b "
    PROMPT2="%B%{${fg[red]}%}%_#%{${reset_color}%}%b "
    SPROMPT="%B%{${fg[white]}%}%r is correct? [n,y,a,e]:%{${reset_color}%}%b "
    ;;
*)
    PROMPT="${ZSH_CONTAINER_BADGE}%{${fg[cyan]}%}%30<~<%/%%%{${reset_color}%} "
    PROMPT2="%{${fg[red]}%}%_%%%{${reset_color}%} "
    SPROMPT="%{${fg[red]}%}%r is correct? [n,y,a,e]:%{${reset_color}%} "
    [ -n "${REMOTEHOST}${SSH_CONNECTION}" ] &&
        PROMPT="%{${fg[red]}%}$(echo ${HOST%%.*} | tr '[a-z]' '[A-Z]') ${PROMPT}"
    ;;
esac

# auto change directory
setopt auto_cd

# auto directory pushd that you can get dirs list by cd -[tab]
setopt auto_pushd

# command correct edition before each completion attempt
setopt correct

# compacked complete list display
setopt list_packed

# no remove postfix slash of command line
setopt noautoremoveslash

# no beep sound when complete list displayed
setopt nolistbeep
setopt nobeep

# enable extended globbing
setopt extendedglob


# Keybind configuration
bindkey -d
bindkey -v

# start vi comannd mode: ESC&ESC
bindkey '\e\e' vi-cmd-mode

# move locator
bindkey '^a' beginning-of-line
bindkey '^e' end-of-line

# historical backward/forward search with linehead string binded to ^P/^N
autoload history-search-end
zle -N history-beginning-search-backward-end history-search-end
zle -N history-beginning-search-forward-end history-search-end
bindkey "^p" history-beginning-search-backward-end
bindkey "^n" history-beginning-search-forward-end
# reverse menu completion binded to Shift-Tab
bindkey "\e[Z" reverse-menu-complete

# history
HISTFILE=${HOME}/.zsh_history
HISTSIZE=250000
SAVEHIST=250000
setopt hist_ignore_dups     # ignore duplication command history list
setopt share_history        # share command history data

# load credentials (only for interactive shells)
if [[ $- == *i* ]]; then
  [[ -f "$HOME/.zsh/credentials.zsh" ]] && source "$HOME/.zsh/credentials.zsh"
fi

# load extensions
if [[ -d $HOME/.zsh/extensions ]]; then
  for file in $HOME/.zsh/extensions/*(.N); do
    [[ -r "$file" ]] && source "$file"
  done
fi

# load functions
fpath=($HOME/.zsh/functions $fpath)
if [[ -d $HOME/.zsh/functions ]]; then
  for file in $HOME/.zsh/functions/^_*(.N); do
    [[ -r "$file" && ${file:t} != *.zsh ]] && autoload -Uz ${file:t}
  done
fi
# activate completion
autoload bashcompinit && bashcompinit
autoload -Uz compinit && compinit -u

## zsh editor
autoload zed

## alias
setopt complete_aliases     # aliased ls needs if file/dir completions work

case "${OSTYPE}" in
freebsd*|darwin*)
    if (( $+commands[eza] )); then
      alias ls="eza --time-style=long-iso"
      alias la="eza -a --time-style=long-iso"
      alias ll="eza -l --time-style=long-iso"
      alias lt="eza --sort=modified --time-style=long-iso"
    else
      alias ls="ls -G -w"
      alias la="ls -a"
      alias ll="ls -l"
      alias lt="ls -t"
    fi
    ;;
linux*)
    if (( $+commands[eza] )); then
      alias ls="eza --time-style=long-iso"
      alias la="eza -a --time-style=long-iso"
      alias ll="eza -l --time-style=long-iso"
      alias lt="eza --sort=modified --time-style=long-iso"
    else
      alias ls="ls --color"
      alias la="ls -a"
      alias ll="ls -l"
      alias lt="ls -t"
    fi
    ;;
esac
alias l="ls"
alias j="jobs -l"
if (( $+commands[erd] )); then
  alias tree='erd --color=auto'
  alias treeless='erd --color=force | less -R'
fi
(( $+commands[rg] )) && alias rgless='rg --pcre2 --pretty --context 2 --no-heading --color=always'

# URL (? や * を含む) を引数に取りたい関数は noglob で zsh の glob 展開を抑止する
alias domain-checker='noglob domain-checker'
(( $+commands[colordiff] )) && alias diff="colordiff -u"
(( $+commands[delta] )) && alias gitdiff="git diff --no-index"
(( $+commands[mise] )) && eval "$(mise activate zsh)"
(( $+commands[awsume] )) && alias awsume="source awsume"
(( $+commands[direnv] )) && eval "$(direnv hook zsh)"
# zoxide: 非対話シェル (Claude Code 等) での __zoxide_z エラーを回避するため対話シェルでのみ初期化
[[ $- == *i* ]] && (( $+commands[zoxide] )) && eval "$(zoxide init zsh --cmd cd)"
# Use GNU grep if available (for personal use only)
(( $+commands[ggrep] )) && alias ggrep="$HOMEBREW_PREFIX/bin/ggrep"
if (( $+commands[git] )); then
  alias root_path='git rev-parse --show-toplevel 2>/dev/null || echo .'
  alias root='cd $(root_path)'
fi
(( $+commands[mo] )) && alias mog='git rev-parse --show-toplevel >/dev/null 2>&1 || { echo "Error: not in git repository" >&2; false; } && mo --target="$(basename "$(root_path)")"'
# Go と pnpm の bin は .zshenv で PATH に足している。mise activate が足した PATH より前へ戻し,
# 対話シェルでは mise のツールより優先させる (typeset -U path なので重複せず先頭へ移る)。
[[ -n "$GOBIN" ]] && path=("$GOBIN" $path)
[[ -n "$PNPM_HOME" ]] && path=("$PNPM_HOME/bin" $path)
(( $+commands[codex] )) && source <(codex completion zsh 2>/dev/null) 2>/dev/null
(( $+commands[claude] )) && source "$HOME/.zsh/completions/_claude" 2>/dev/null
(( $+commands[qr] )) && alias qr="qrencode -t UTF8"
(( $+commands[uv] )) && eval "$(uv generate-shell-completion zsh 2>/dev/null)" 2>/dev/null
# Agent CLI は常時 --auto で起動する (権限を明示拒否以外すべて自動承認)
(( $+commands[opencode] )) && alias opcode='opencode --auto'
if (( $+commands[nvim] )); then
  alias ni="nvim"
  alias vi="nvim"
fi
# tinyvim: vim with minimal configuration
if [[ -f "$HOME/.vimrc.minimal" || -L "$HOME/.vimrc.minimal" ]]; then
  alias tinyvim='vim -u "$HOME/.vimrc.minimal"'
fi
if (( $+commands[fzf] )); then
  source <(fzf --zsh 2>/dev/null) 2>/dev/null || true
  [ -f "$HOME/.zsh/fzf.zsh" ] && source "$HOME/.zsh/fzf.zsh"
fi

## terminal configuration
zstyle ':completion:*' matcher-list 'm:{a-z}={A-Z}'

case "${TERM}" in
screen)
    TERM=xterm
    ;;
screen-256color)
    TERM=xterm-256color
    ;;
esac

case "${TERM}" in
xterm*|tmux*|screen*|alacritty*)
    export LSCOLORS=exfxcxdxbxegedabagacad
    export LS_COLORS='di=34:ln=35:so=32:pi=33:ex=31:bd=46;34:cd=43;34:su=41;30:sg=46;30:tw=42;30:ow=43;30'
    zstyle ':completion:*' list-colors 'di=34' 'ln=35' 'so=32' 'ex=31' 'bd=46;34' 'cd=43;34'
    ;;
kterm-color)
    stty erase '^H'
    export LSCOLORS=exfxcxdxbxegedabagacad
    export LS_COLORS='di=34:ln=35:so=32:pi=33:ex=31:bd=46;34:cd=43;34:su=41;30:sg=46;30:tw=42;30:ow=43;30'
    zstyle ':completion:*' list-colors 'di=34' 'ln=35' 'so=32' 'ex=31' 'bd=46;34' 'cd=43;34'
    ;;
kterm)
    stty erase '^H'
    ;;
cons25)
    unset LANG
    export LSCOLORS=ExFxCxdxBxegedabagacad

    # Remove incorrect PATH assignment (was: export PATH=/usr/bin/vim)
    export LS_COLORS='di=01;34:ln=01;35:so=01;32:ex=01;31:bd=46;34:cd=43;34:su=41;30:sg=46;30:tw=42;30:ow=43;30'
    zstyle ':completion:*' list-colors 'di=;34;1' 'ln=;35;1' 'so=;32;1' 'ex=31;1' 'bd=46;34' 'cd=43;34'
    ;;
jfbterm-color)
    export LSCOLORS=gxFxCxdxBxegedabagacad
    export LS_COLORS='di=01;36:ln=01;35:so=01;32:ex=01;31:bd=46;34:cd=43;34:su=41;30:sg=46;30:tw=42;30:ow=43;30'
    zstyle ':completion:*' list-colors 'di=;36;1' 'ln=;35;1' 'so=;32;1' 'ex=31;1' 'bd=46;34' 'cd=43;34'
    ;;
esac

# report process
REPORTTIME=3

# git-prompt
# macOS: Homebrew の zsh-git-prompt (git_super_status) を使う
# Linux (omarchy): bin/zsh_plugin.sh が取得する woefe 版 git-prompt.zsh (gitprompt) を使う
if [[ -n "$HOMEBREW_PREFIX" && -f "$HOMEBREW_PREFIX/opt/zsh-git-prompt/zshrc.sh" ]]; then
  source $HOMEBREW_PREFIX/opt/zsh-git-prompt/zshrc.sh
  [[ -f $HOME/.zsh/config/zsh-git-prompt.sh ]] && source $HOME/.zsh/config/zsh-git-prompt.sh
elif [[ -f $HOME/.zsh/git-prompt.zsh ]]; then
  [[ -f $HOME/.zsh/config/git-prompt.sh ]] && source $HOME/.zsh/config/git-prompt.sh
  source $HOME/.zsh/git-prompt.zsh
fi

[ -f $HOME/.zsh/mise_completion.zsh ] && source $HOME/.zsh/mise_completion.zsh
which less > /dev/null && source $HOME/.zsh/config/less.zsh

## Rex
# kwsk-board (Rex の進捗ボード) が進捗を作るモデル。会話の内容は, 選んだサービスに送られる
# マシンごとに変えるときは ~/.zshrc_local で上書きする
export KWSK_BOARD_MODEL=claude/sonnet
# export KWSK_BOARD_MODEL=claude/haiku
# export KWSK_BOARD_MODEL=codex/gpt-6.2-sol
# export KWSK_BOARD_MODEL=opencode/opencode-go/gpt-6-luna  # 例外的に使う

# Claude Code の画像プレビューを有効にする (リモートの Rex でも同じ)
[[ "$TERM_PROGRAM" == "rex" ]] && export CLAUDE_CODE_FORCE_TERMINAL_IMAGES=1

# OpenCode は Rex の通知方式を判定できないため指定する
[[ "$TERM_PROGRAM" == "rex" ]] && export OPENTUI_NOTIFICATION_PROTOCOL=osc777

## local configuration
[ -f $HOME/.zshrc_local ] && source $HOME/.zshrc_local

# start tmux via tmx for Alacritty, Ghostty and Foot
if command -v tmx >/dev/null 2>&1 && [[ -z "$TMUX" ]]; then
  if [[ "$TERM" == alacritty* ]]; then
    if ! tmux has-session -t alacritty 2>/dev/null; then
      tmx alacritty
    fi
  elif [[ "$TERM" == xterm-ghostty ]]; then
    if ! tmux has-session -t ghostty 2>/dev/null; then
      tmx ghostty
    fi
  # Omarchy の foot.ini は term=xterm-256color のため $TERM では判別できない。
  # foot はシェルを直接 spawn するので親プロセス名で判定する (footclient を含む)。
  elif [[ "$(ps -o comm= -p $PPID 2>/dev/null)" == foot* ]]; then
    if ! tmux has-session -t foot 2>/dev/null; then
      tmx foot
    fi
  fi
fi

[ -n "$ZSH_PROFILE" ] && zprof | less
