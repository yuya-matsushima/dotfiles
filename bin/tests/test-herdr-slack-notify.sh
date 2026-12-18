#!/bin/sh
# herdr-slack-notify.sh の dry-run テスト。実際の Slack 送信は行わない。
# 偽の hc コマンドが NDJSON を流し、遅延通知・キャンセル・一度だけ通知・
# issue/PR 表示を確認する。

set -eu

SCRIPT=$(cd "$(dirname "$0")/.." && pwd)/herdr-slack-notify.sh
TMP=$(mktemp -d "${TMPDIR:-/tmp}/herdr-slack-notify-test.XXXXXX")
trap 'rm -rf "$TMP"' 0

wait_for() {
    file=$1
    pattern=$2
    i=0
    while [ "$i" -lt 50 ]; do
        grep -Fq -- "$pattern" "$file" 2>/dev/null && return 0
        sleep 0.1
        i=$((i + 1))
    done
    return 1
}

check() {
    if ! grep -Fq -- "$1" "$OUT"; then
        echo "FAIL: expected log: $1" >&2
        fail=1
    fi
}
reject() {
    if grep -Fq -- "$1" "$OUT"; then
        echo "FAIL: unexpected log: $1" >&2
        fail=1
    fi
}
fail=0

# 1) blocked は遅延後に一度だけ通知し、working / done は通知対象外。
FAKE_HC="$TMP/hc"
cat > "$FAKE_HC" <<'EOF'
#!/bin/sh
cat <<'JSON'
{"channel":null,"seq":1,"terminals":[{"address":"t1","name":"existing","cwd":"/tmp/project","labels":{"where":"project / 1"},"status":{"app":"opencode","state":"blocked"},"reported":true,"status_ms":1}]}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"working"},"status_ms":2}}}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"blocked","kind":"permission"},"status_ms":3}}}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"blocked","kind":"permission"},"status_ms":4}}}
JSON
sleep 2
cat <<'JSON'
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"done"},"status_ms":5}}}
JSON
sleep 5
EOF
chmod +x "$FAKE_HC"

OUT="$TMP/out.log"
HERDR_NOTIFY_DELAY_SECONDS=1 HC_BIN="$FAKE_HC" SLACK_WEBHOOK_URL="" \
    sh "$SCRIPT" --dry-run >/dev/null 2>"$OUT" &
PID=$!
wait_for "$OUT" "承認待ち" || true
sleep 1.2
kill "$PID" 2>/dev/null || true
wait "$PID" 2>/dev/null || true

check "dry-run: Herdr: project / 1 / existing (probe) — 承認待ち"
reject "permission"                       # 詳細は既定で送らない
reject "完了"                             # done は通知対象外
reject "existing (opencode) — 承認待ち" # 初期スナップショットは通知しない
reject "作業中"                          # working は通知対象外
count=$(grep -c "承認待ち" "$OUT" || true)
if [ "$count" -ne 1 ]; then
    echo "FAIL: blocked should notify once, got $count" >&2
    fail=1
fi

# 2) HERDR_NOTIFY_DETAIL=1 のときだけ詳細を含める。
OUT2="$TMP/out2.log"
HERDR_NOTIFY_DETAIL=1 HERDR_NOTIFY_DELAY_SECONDS=1 HC_BIN="$FAKE_HC" \
    SLACK_WEBHOOK_URL="" sh "$SCRIPT" --dry-run >/dev/null 2>"$OUT2" &
PID=$!
wait_for "$OUT2" "承認待ち: permission" || true
kill "$PID" 2>/dev/null || true
wait "$PID" 2>/dev/null || true
if ! grep -Fq "dry-run: Herdr: project / 1 / existing (probe) — 承認待ち: permission" "$OUT2"; then
    echo "FAIL: expected detail with HERDR_NOTIFY_DETAIL=1" >&2
    fail=1
fi

# 3) Webhook URL が curl の引数 (プロセス一覧) に出ないこと。
mkdir -p "$TMP/bin"
ARGS="$TMP/curl.args"
cat > "$TMP/bin/curl" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "$CURL_ARGS_FILE"
cat >/dev/null
exit 0
EOF
chmod +x "$TMP/bin/curl"
OUT3="$TMP/out3.log"
PATH="$TMP/bin:$PATH" CURL_ARGS_FILE="$ARGS" \
    HERDR_NOTIFY_DELAY_SECONDS=1 \
    SLACK_WEBHOOK_URL="https://hooks.slack.com/services/TEST/SECRET" \
    HC_BIN="$FAKE_HC" sh "$SCRIPT" >/dev/null 2>"$OUT3" &
PID=$!
wait_for "$OUT3" "sent notification" || true
kill "$PID" 2>/dev/null || true
wait "$PID" 2>/dev/null || true
if ! grep -Fq "sent notification" "$OUT3"; then
    echo "FAIL: expected sent notification log" >&2
    fail=1
fi
if grep -Fq "SECRET" "$ARGS" 2>/dev/null || grep -Fq "SECRET" "$OUT3" 2>/dev/null; then
    echo "FAIL: webhook URL leaked in argv or log" >&2
    fail=1
fi

# 4) 一瞬だけ blocked になってすぐ working に戻る (自動承認) 場合は送らない。
FAKE_HC_FLICKER="$TMP/hc-flicker"
cat > "$FAKE_HC_FLICKER" <<'EOF'
#!/bin/sh
cat <<'JSON'
{"channel":null,"seq":1,"terminals":[{"address":"t1","name":"existing","cwd":"/tmp/project","labels":{"where":"project / 1"},"status":{"app":"opencode","state":"working"},"reported":true,"status_ms":1}]}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"working"},"status_ms":2}}}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"blocked","kind":"permission"},"status_ms":3}}}
JSON
sleep 0.1
cat <<'JSON'
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"working"},"status_ms":4}}}
JSON
sleep 5
EOF
chmod +x "$FAKE_HC_FLICKER"
OUT4="$TMP/out4.log"
HERDR_NOTIFY_DELAY_SECONDS=1 HC_BIN="$FAKE_HC_FLICKER" SLACK_WEBHOOK_URL="" \
    sh "$SCRIPT" --dry-run >/dev/null 2>"$OUT4" &
PID=$!
sleep 1.6
kill "$PID" 2>/dev/null || true
wait "$PID" 2>/dev/null || true
if grep -Fq "dry-run: Herdr:" "$OUT4" 2>/dev/null; then
    echo "FAIL: transient blocked should not notify" >&2
    fail=1
fi

# 5) 待機中に herdr-app で確認済み (herdr.seen 更新) になったら送らない。
FAKE_HC_SEEN="$TMP/hc-seen"
cat > "$FAKE_HC_SEEN" <<'EOF'
#!/bin/sh
cat <<'JSON'
{"channel":null,"seq":1,"terminals":[{"address":"t1","name":"existing","cwd":"/tmp/project","labels":{"where":"project / 1","herdr.seen":"1"},"status":{"app":"opencode","state":"working"},"reported":true,"status_ms":1}]}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"working"},"status_ms":2}}}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"blocked","kind":"permission"},"status_ms":3}}}
{"jsonrpc":"2.0","method":"event","params":{"type":"labels","terminal":"t1","data":{"labels":{"herdr.seen":"2"}}}}
JSON
sleep 5
EOF
chmod +x "$FAKE_HC_SEEN"
OUT5="$TMP/out5.log"
HERDR_NOTIFY_DELAY_SECONDS=1 HERDR_NOTIFY_SEEN_GRACE_SECONDS=0 \
    HC_BIN="$FAKE_HC_SEEN" SLACK_WEBHOOK_URL="" \
    sh "$SCRIPT" --dry-run >/dev/null 2>"$OUT5" &
PID=$!
wait_for "$OUT5" "cancelled pending notification (seen in herdr-app): t1" || true
sleep 1.5
kill "$PID" 2>/dev/null || true
wait "$PID" 2>/dev/null || true
if ! grep -Fq "cancelled pending notification (seen in herdr-app): t1" "$OUT5"; then
    echo "FAIL: expected pending notification to be cancelled when seen" >&2
    fail=1
fi
if grep -Fq "dry-run: Herdr:" "$OUT5" 2>/dev/null; then
    echo "FAIL: seen notification should not be sent" >&2
    fail=1
fi

# 5b) blocked 直後の herdr.seen 更新は、herdr-app が表示中なだけの自動既読として
#     無視し、通知をキャンセルしない。
FAKE_HC_EARLY_SEEN="$TMP/hc-early-seen"
cat > "$FAKE_HC_EARLY_SEEN" <<'EOF'
#!/bin/sh
cat <<'JSON'
{"channel":null,"seq":1,"terminals":[{"address":"t1","name":"existing","cwd":"/tmp/project","labels":{"where":"project / 1","herdr.seen":"1"},"status":{"app":"opencode","state":"working"},"reported":true,"status_ms":1}]}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"working"},"status_ms":2}}}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"blocked","kind":"permission"},"status_ms":3}}}
JSON
sleep 0.1
cat <<'JSON'
{"jsonrpc":"2.0","method":"event","params":{"type":"labels","terminal":"t1","data":{"labels":{"herdr.seen":"2"}}}}
JSON
sleep 5
EOF
chmod +x "$FAKE_HC_EARLY_SEEN"
OUT5B="$TMP/out5b.log"
HERDR_NOTIFY_DELAY_SECONDS=1 HERDR_NOTIFY_SEEN_GRACE_SECONDS=5 \
    HC_BIN="$FAKE_HC_EARLY_SEEN" SLACK_WEBHOOK_URL="" \
    sh "$SCRIPT" --dry-run >/dev/null 2>"$OUT5B" &
PID=$!
wait_for "$OUT5B" "dry-run: Herdr: project / 1 / existing (probe) — 承認待ち" || true
kill "$PID" 2>/dev/null || true
wait "$PID" 2>/dev/null || true
if ! grep -Fq "ignored early herdr.seen update" "$OUT5B"; then
    echo "FAIL: expected early herdr.seen update to be ignored" >&2
    fail=1
fi
if ! grep -Fq "dry-run: Herdr: project / 1 / existing (probe) — 承認待ち" "$OUT5B"; then
    echo "FAIL: early herdr.seen update should not cancel notification" >&2
    fail=1
fi

# 6) 送信後に同じ blocked が続いても、seen 更新や重複 status で再通知しない。
FAKE_HC_ONCE="$TMP/hc-once"
cat > "$FAKE_HC_ONCE" <<'EOF'
#!/bin/sh
cat <<'JSON'
{"channel":null,"seq":1,"terminals":[{"address":"t1","name":"existing","cwd":"/tmp/project","labels":{"where":"project / 1","herdr.seen":"1"},"status":{"app":"opencode","state":"working"},"reported":true,"status_ms":1}]}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"working"},"status_ms":2}}}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"blocked","kind":"permission"},"status_ms":3}}}
JSON
sleep 2
cat <<'JSON'
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"blocked","kind":"permission"},"status_ms":4}}}
{"jsonrpc":"2.0","method":"event","params":{"type":"labels","terminal":"t1","data":{"labels":{"herdr.seen":"2"}}}}
JSON
sleep 5
EOF
chmod +x "$FAKE_HC_ONCE"
OUT6="$TMP/out6.log"
HERDR_NOTIFY_DELAY_SECONDS=1 HC_BIN="$FAKE_HC_ONCE" SLACK_WEBHOOK_URL="" \
    sh "$SCRIPT" --dry-run >/dev/null 2>"$OUT6" &
PID=$!
wait_for "$OUT6" "承認待ち" || true
sleep 1.5
kill "$PID" 2>/dev/null || true
wait "$PID" 2>/dev/null || true
count=$(grep -c "dry-run: Herdr: .* — 承認待ち" "$OUT6" || true)
if [ "$count" -ne 1 ]; then
    echo "FAIL: sent blocked notification should not repeat, got $count" >&2
    fail=1
fi

# 7) 対応中の issue/PR が git リポジトリ/ブランチから分かれば owner/repo#N を出す。
ISSUE_REPO="$TMP/issue-repo"
mkdir -p "$ISSUE_REPO"
git -C "$ISSUE_REPO" init -q
git -C "$ISSUE_REPO" remote add origin git@github.com:fillin-inc/internal-skills.git
git -C "$ISSUE_REPO" checkout -q -b feat/101-approval
FAKE_HC_ISSUE="$TMP/hc-issue"
cat > "$FAKE_HC_ISSUE" <<'EOF'
#!/bin/sh
cat <<JSON
{"channel":null,"seq":1,"terminals":[{"address":"t1","name":"existing","cwd":"$ISSUE_REPO","labels":{"where":"internal-skills / 1"},"status":{"app":"opencode","state":"working"},"reported":true,"status_ms":1}]}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"working"},"status_ms":2}}}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"blocked","kind":"permission"},"status_ms":3}}}
JSON
sleep 5
EOF
chmod +x "$FAKE_HC_ISSUE"
OUT7="$TMP/out7.log"
ISSUE_REPO="$ISSUE_REPO" HERDR_NOTIFY_DELAY_SECONDS=1 HC_BIN="$FAKE_HC_ISSUE" \
    SLACK_WEBHOOK_URL="" sh "$SCRIPT" --dry-run >/dev/null 2>"$OUT7" &
PID=$!
wait_for "$OUT7" "fillin-inc/internal-skills#101" || true
kill "$PID" 2>/dev/null || true
wait "$PID" 2>/dev/null || true
if ! grep -Fq "dry-run: Herdr: fillin-inc/internal-skills#101 (probe) — 承認待ち" "$OUT7"; then
    echo "FAIL: expected issue/PR ref in notification" >&2
    cat "$OUT7" >&2
    fail=1
fi

# 8) 待機中に working を挟んで blocked に戻った場合は旧タイマーを破棄し、
#    新しい blocked から改めて待つ。送信後に再度 blocked になればまた通知する。
FAKE_HC_REBLOCK="$TMP/hc-reblock"
cat > "$FAKE_HC_REBLOCK" <<'EOF'
#!/bin/sh
cat <<'JSON'
{"channel":null,"seq":1,"terminals":[{"address":"t1","name":"existing","cwd":"/tmp/project","labels":{"where":"project / 1"},"status":{"app":"opencode","state":"working"},"reported":true,"status_ms":1}]}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"working"},"status_ms":2}}}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"blocked","kind":"permission"},"status_ms":3}}}
JSON
sleep 0.4
cat <<'JSON'
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"working"},"status_ms":4}}}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"blocked","kind":"permission"},"status_ms":5}}}
JSON
sleep 1.5
cat <<'JSON'
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"working"},"status_ms":6}}}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"blocked","kind":"permission"},"status_ms":7}}}
JSON
sleep 5
EOF
chmod +x "$FAKE_HC_REBLOCK"
OUT8="$TMP/out8.log"
HERDR_NOTIFY_DELAY_SECONDS=1 HC_BIN="$FAKE_HC_REBLOCK" SLACK_WEBHOOK_URL="" \
    sh "$SCRIPT" --dry-run >/dev/null 2>"$OUT8" &
PID=$!
i=0
while [ "$i" -lt 50 ] && [ "$(grep -c "dry-run: Herdr: .* — 承認待ち" "$OUT8" 2>/dev/null || true)" -lt 2 ]; do
    sleep 0.1
    i=$((i + 1))
done
sleep 0.3
kill "$PID" 2>/dev/null || true
wait "$PID" 2>/dev/null || true
count=$(grep -c "dry-run: Herdr: .* — 承認待ち" "$OUT8" || true)
if [ "$count" -ne 2 ]; then
    echo "FAIL: expected two notifications for two distinct blocked transitions, got $count" >&2
    fail=1
fi

if [ "$fail" -ne 0 ]; then
    echo "--- log ---" >&2
    cat "$OUT" >&2
    exit 1
fi
echo "ok"
