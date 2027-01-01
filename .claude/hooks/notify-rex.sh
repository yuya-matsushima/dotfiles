#!/bin/sh
# ============================================================================
# notify-rex.sh
#
# Hook event : Stop
#
# 目的:
#   Rex の中で Claude Code の応答が終わったとき, 応答の冒頭を本文に入れた
#   デスクトップ通知を送る。
#   Claude Code が Rex に送る完了の状態報告 (OSC 7501 の state=done) には本文が
#   無く, Rex の完了通知だけでは何が終わったのか分からないため。
#
# 備考:
#   - 名前だけの完了通知と二重になるため, Rex の Settings > Notifications >
#     Program Activity で Done の通知だけをオフにし, System Notifications の
#     Terminal notifications をオンにして使う。
#   - Rex 以外のターミナルでは何もしない。tmux を挟む場合も, 通知が Rex に
#     届かない可能性があるため何もしない。
#   - hook は端末に直接書き込めないので, エスケープシーケンス (OSC 777) を
#     terminalSequence で返し, Claude Code に出力してもらう。
#   - 通知は補助機能なので, 失敗しても何も出さず exit 0 で終える。
#
# 入力:
#   stdin に Claude Code から hook 用の JSON。last_assistant_message と cwd を参照。
# ============================================================================

set -eu

[ "${TERM_PROGRAM:-}" = "rex" ] || exit 0
[ -z "${TMUX:-}" ] || exit 0

# 制御文字はシーケンスを壊し, ; は OSC 777 の区切りと衝突するため置き換える。
# Markdown の記号 (* ` #) は通知では読みにくいだけなので取り除く。
jq -c '
    def clean: gsub("[[:cntrl:]]+"; " ") | gsub(";"; "；");
    def shorten($n): if length > $n then .[0:$n] + "…" else . end;
    ((.cwd // "") | split("/") | last // "" | clean) as $dir
    | ((.last_assistant_message // "")
        | gsub("[*`#]+"; "") | clean | gsub(" +"; " ") | ltrimstr(" ")
        | shorten(120)) as $body
    | {
        terminalSequence: (
            "\u001b]777;notify;Claude Code"
            + (if $dir == "" then "" else " · " + $dir end)
            + ";" + (if $body == "" then "応答が終わりました" else $body end)
            + "\u0007"
        )
    }
' 2>/dev/null || exit 0
