#!/bin/sh

# Linux (omarchy / Arch) 向け Rex (AI エージェント向けターミナル) 導入。
#
# Rex は Arch 公式リポジトリにも AUR にも未収録のため, 公式インストーラで専用
# リポジトリを追加してパッケージを導入する。インストーラは Omarchy を検出すると
# `pacman -Syu` を避け, Rex パッケージだけを導入する。以降の更新は
# `omarchy update` が担当する。
#
# パッケージ導入後の `rex server install` は, このアカウントの systemd ユーザー
# ユニット (rex.socket) を有効化し, 可能なら linger も有効にする。これにより
# ログアウト中もサーバーが動き, 別マシンから SSH 経由で接続できる。
#
# 使い方: sh bin/omarchy/rex.sh   (通常は make omarchy / make omarchy_rex 経由)

set -e

if [ "$(uname -s)" != "Linux" ]; then
    echo "rex.sh: this script is for Linux only" >&2
    exit 1
fi

if [ "$(id -u)" -eq 0 ]; then
    echo "rex.sh: run this as your desktop user, not root" >&2
    echo "rex.sh: 'rex server install' configures the current account's user service" >&2
    exit 1
fi

if [ ! -d /run/systemd/system ]; then
    echo "rex.sh: systemd is not running; 'rex server install' needs it" >&2
    exit 1
fi

REX_INSTALLER_URL=https://pkgs.superlogical.com/rex/install.sh

# Rex の pacman リポジトリが有効か。`omarchy refresh pacman` などが
# /etc/pacman.conf を置き換えると, パッケージは残ったまま登録だけが消える。
rex_repo_enabled() {
    pacman-conf --repo-list 2>/dev/null | grep -qx rex
}

# 導入済みかつリポジトリも有効ならインストーラを実行しない。更新は Omarchy では
# `omarchy update` が行うため, make omarchy のたびに sudo やネットワークを要求しない。
# リポジトリが無ければ更新が届かないため, インストーラを再実行して登録し直す。
install_rex() {
    if command -v rex >/dev/null 2>&1 && rex_repo_enabled; then
        version=$(rex version 2>/dev/null | head -n 1) || version=
        echo "rex.sh: rex is already installed: ${version:-unknown}"
        return 0
    fi

    # パイプで直接 sh に渡さず, 一度ファイルに落としてから実行する。
    installer=$(mktemp)
    trap 'rm -f "$installer"' EXIT
    echo "rex.sh: installing rex from $REX_INSTALLER_URL"
    curl --proto '=https' --tlsv1.2 -fsSL "$REX_INSTALLER_URL" -o "$installer"
    sh "$installer"

    if ! command -v rex >/dev/null 2>&1; then
        echo "rex.sh: rex was not found on PATH after installation" >&2
        exit 1
    fi
}

# パッケージ導入直後の rex はサーバーを自動起動しないため, ユーザーユニットを
# 設定する。このコマンドは冪等で, 再実行しても既存の設定を壊さない。
setup_server() {
    if ! rex server install --help 2>/dev/null | grep -q '^ *rex server install'; then
        echo "rex.sh: this rex has no 'rex server install' command" >&2
        echo "rex.sh: update Rex with 'omarchy update' and run this script again" >&2
        exit 1
    fi
    rex server install
}

# Rex のクライアントは SSH 経由で接続する。sshd を自動で有効化はしないので,
# 無効なら手順だけ表示する。
check_sshd() {
    for unit in sshd ssh; do
        if systemctl is-enabled --quiet "$unit" 2>/dev/null; then
            if systemctl is-active --quiet "$unit" 2>/dev/null; then
                echo "rex.sh: $unit is running"
            else
                echo "rex.sh: $unit is enabled but not running" >&2
                echo "rex.sh: start it with: sudo systemctl start $unit" >&2
            fi
            return 0
        fi
    done
    echo "rex.sh: sshd is not enabled, but Rex clients connect over SSH" >&2
    echo "rex.sh: enable it with: sudo systemctl enable --now sshd" >&2
}

print_connect() {
    host=$(hostname 2>/dev/null || echo HOST)
    echo "rex.sh: from another machine, connect over SSH with:"
    echo "  rex -S ssh://$USER@$host ls"
    echo "  rex hosts add $host ssh://$USER@$host"
    echo "rex.sh: the first connection starts the server through rex.socket"
}

install_rex
setup_server
check_sshd
print_connect

echo "rex.sh: Rex is ready; updates arrive with 'omarchy update'"
