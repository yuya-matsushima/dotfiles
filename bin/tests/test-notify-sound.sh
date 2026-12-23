#!/bin/sh
# ============================================================================
# test-notify-sound.sh
#
# 回帰テスト: .agents/hooks/notify-sound.sh
#   - 通常のターミナルでは再生コマンドを呼ぶ
#   - Rex の中では呼ばない (Rex 側の通知音に任せる)
#   - Rex の中でも tmux を挟む場合は呼ぶ
#   - いずれの経路も終了コードは 0
#
# 実際の音は鳴らさず, 偽の再生コマンドが呼ばれたかどうかで判定する。
#
# 依存: sh (POSIX)
# 実行: sh bin/tests/test-notify-sound.sh
# ============================================================================

set -eu

REPO_ROOT=$(cd "$(dirname "$0")/../.." && pwd)
SCRIPT="$REPO_ROOT/.agents/hooks/notify-sound.sh"

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

mkdir -p "$WORK/bin"
for player in afplay pw-play paplay canberra-gtk-play; do
    cat > "$WORK/bin/$player" <<'EOF'
#!/bin/sh
: > "$PLAYED_MARK"
EOF
    chmod +x "$WORK/bin/$player"
done

pass_count=0
fail_count=0

# check <名前> <played|silent> <TERM_PROGRAM> <TMUX>
check() {
    mark="$WORK/played"
    rm -f "$mark"
    status=0
    PATH="$WORK/bin:$PATH" PLAYED_MARK="$mark" TERM_PROGRAM="$3" TMUX="$4" \
        sh "$SCRIPT" </dev/null || status=$?

    # 再生はバックグラウンドで行われるため, 最大 2 秒待つ。
    # 鳴らないことの確認では 1 秒待って判定する。
    if [ "$2" = "played" ]; then limit=20; else limit=10; fi
    i=0
    while [ ! -e "$mark" ] && [ "$i" -lt "$limit" ]; do
        sleep 0.1
        i=$((i + 1))
    done
    if [ -e "$mark" ]; then actual=played; else actual=silent; fi

    if [ "$status" -eq 0 ] && [ "$actual" = "$2" ]; then
        pass_count=$((pass_count + 1))
        printf '  ok  %s\n' "$1"
    else
        fail_count=$((fail_count + 1))
        printf '  NG  %s: expected %s, got %s (exit %s)\n' "$1" "$2" "$actual" "$status"
    fi
}

check "ghostty では鳴らす" played ghostty ""
check "TERM_PROGRAM が空なら鳴らす" played "" ""
check "Rex では鳴らさない" silent rex ""
check "Rex 内の tmux では鳴らす" played rex "/tmp/tmux-501/default,1,0"

echo "passed: $pass_count, failed: $fail_count"
[ "$fail_count" -eq 0 ]
