#!/bin/sh
# ============================================================================
# test-notify-rex.sh
#
# 回帰テスト: .claude/hooks/notify-rex.sh
#   - Rex の中では, 応答の冒頭を本文に入れた OSC 777 を返す
#   - 改行・制御文字・; でシーケンスが壊れない
#   - Rex 以外と, Rex の中の tmux では何も出さない
#   - 入力が壊れていても何も出さず, 終了コードは 0
#
# 依存: sh (POSIX), jq
# 実行: sh bin/tests/test-notify-rex.sh
# ============================================================================

set -eu

REPO_ROOT=$(cd "$(dirname "$0")/../.." && pwd)
SCRIPT="$REPO_ROOT/.claude/hooks/notify-rex.sh"

pass_count=0
fail_count=0

# check <名前> <期待する title;body (空なら出力なし)> <TERM_PROGRAM> <TMUX> <入力 JSON>
check() {
    status=0
    out=$(printf '%s' "$5" | TERM_PROGRAM="$3" TMUX="$4" sh "$SCRIPT") || status=$?

    if [ -z "$2" ]; then
        expected=""
    else
        expected=$(jq -nc --arg s "$2" \
            '{terminalSequence: ("\u001b]777;notify;" + $s + "\u0007")}')
    fi

    if [ "$status" -eq 0 ] && [ "$out" = "$expected" ]; then
        pass_count=$((pass_count + 1))
        printf '  ok  %s\n' "$1"
    else
        fail_count=$((fail_count + 1))
        printf '  NG  %s: expected %s, got %s (exit %s)\n' "$1" "$expected" "$out" "$status"
    fi
}

check "応答の内容を本文に入れる" "Claude Code · dotfiles;確認が終わりました。" rex "" \
    '{"cwd":"/home/u/dotfiles","last_assistant_message":"確認が終わりました。"}'
check "改行と制御文字を空白にする" "Claude Code · a;1 行目 2 行目 ]0 x" rex "" \
    '{"cwd":"/a","last_assistant_message":"1 行目\n\n2 行目\u001b]0\u0007x"}'
check "; を全角に置き換える" "Claude Code · a；b;x；y" rex "" \
    '{"cwd":"/a;b","last_assistant_message":"x;y"}'
# shellcheck disable=SC2016  # バッククォートは入力の一部。展開させない。
check "Markdown の記号を取り除く" "Claude Code · a;結果 完了 make test" rex "" \
    '{"cwd":"/a","last_assistant_message":"## 結果\n\n**完了** `make test`"}'
check "応答が空なら定型文にする" "Claude Code · a;応答が終わりました" rex "" \
    '{"cwd":"/a","last_assistant_message":""}'
check "項目が無くても動く" "Claude Code;応答が終わりました" rex "" '{}'

long=$(jq -nr '"あ" * 121')
cut=$(jq -nr '("あ" * 120) + "…"')
check "長い応答は 120 文字で切る" "Claude Code · a;$cut" rex "" \
    "{\"cwd\":\"/a\",\"last_assistant_message\":\"$long\"}"

check "Rex 以外では何も出さない" "" ghostty "" '{"last_assistant_message":"x"}'
check "TERM_PROGRAM が空なら何も出さない" "" "" "" '{"last_assistant_message":"x"}'
check "Rex 内の tmux では何も出さない" "" rex "/tmp/tmux-501/default,1,0" \
    '{"last_assistant_message":"x"}'
check "壊れた入力では何も出さない" "" rex "" '{broken'

echo "passed: $pass_count, failed: $fail_count"
[ "$fail_count" -eq 0 ]
