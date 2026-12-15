#!/bin/sh
# herdr-slack-notify.sh の dry-run テスト。実際の Slack 送信は行わない。
# 偽の hc コマンドが NDJSON を流し、通知対象・重複抑止・初期スナップショットの
# 無視を確認する。

set -eu

SCRIPT=$(cd "$(dirname "$0")/.." && pwd)/herdr-slack-notify.sh
TMP=$(mktemp -d "${TMPDIR:-/tmp}/herdr-slack-notify-test.XXXXXX")
trap 'rm -rf "$TMP"' 0

FAKE_HC="$TMP/hc"
cat > "$FAKE_HC" <<'EOF'
#!/bin/sh
cat <<'JSON'
{"channel":null,"seq":1,"terminals":[{"address":"t1","name":"existing","cwd":"/tmp/project","labels":{"where":"project / 1"},"status":{"app":"opencode","state":"blocked"},"reported":true,"status_ms":1}]}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"working"},"status_ms":2}}}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"blocked","kind":"permission"},"status_ms":3}}}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"blocked","kind":"permission"},"status_ms":4}}}
{"jsonrpc":"2.0","method":"event","params":{"type":"status","terminal":"t1","data":{"records":{},"reported":true,"status":{"app":"probe","state":"done"},"status_ms":5}}}
JSON
sleep 5
EOF
chmod +x "$FAKE_HC"

AWAY="$TMP/away"
touch "$AWAY"

OUT="$TMP/out.log"
HERDR_NOTIFY_AWAY_FILE="$AWAY" HC_BIN="$FAKE_HC" SLACK_WEBHOOK_URL="" \
    sh "$SCRIPT" --dry-run >/dev/null 2>"$OUT" &
PID=$!
i=0
while [ "$i" -lt 30 ] && ! grep -Fq "完了" "$OUT" 2>/dev/null; do
    sleep 0.1
    i=$((i + 1))
done
kill "$PID" 2>/dev/null || true
wait "$PID" 2>/dev/null || true

fail=0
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

check "dry-run: Herdr: project / 1 / existing (probe) — 承認待ち"
reject "permission"                       # 詳細は既定で送らない
check "dry-run: Herdr: project / 1 / existing (probe) — 完了"
reject "existing (opencode) — 承認待ち" # 初期スナップショットは通知しない
reject "作業中"                          # working は通知対象外

count=$(grep -c "承認待ち" "$OUT" || true)
if [ "$count" -ne 1 ]; then
    echo "FAIL: blocked should notify once, got $count" >&2
    fail=1
fi

# HERDR_NOTIFY_DETAIL=1 のときだけ自由文の詳細を含める。
OUT2="$TMP/out2.log"
HERDR_NOTIFY_DETAIL=1 HERDR_NOTIFY_AWAY_FILE="$AWAY" HC_BIN="$FAKE_HC" \
    SLACK_WEBHOOK_URL="" sh "$SCRIPT" --dry-run >/dev/null 2>"$OUT2" &
PID=$!
i=0
while [ "$i" -lt 30 ] && ! grep -Fq "完了" "$OUT2" 2>/dev/null; do
    sleep 0.1
    i=$((i + 1))
done
kill "$PID" 2>/dev/null || true
wait "$PID" 2>/dev/null || true
if ! grep -Fq "dry-run: Herdr: project / 1 / existing (probe) — 承認待ち: permission" "$OUT2"; then
    echo "FAIL: expected detail with HERDR_NOTIFY_DETAIL=1" >&2
    fail=1
fi

# Webhook URL が curl の引数 (プロセス一覧) に出ないこと。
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
    HERDR_NOTIFY_AWAY_FILE="$AWAY" \
    SLACK_WEBHOOK_URL="https://hooks.slack.com/services/TEST/SECRET" \
    HC_BIN="$FAKE_HC" sh "$SCRIPT" >/dev/null 2>"$OUT3" &
PID=$!
i=0
while [ "$i" -lt 30 ] && ! grep -Fq "sent notification" "$OUT3" 2>/dev/null; do
    sleep 0.1
    i=$((i + 1))
done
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

# PC 操作中 (away マーカー無し) は保留し、away になったら送る。
AWAY4="$TMP/away-presence"
OUT4="$TMP/out4.log"
HERDR_NOTIFY_AWAY_FILE="$AWAY4" HERDR_NOTIFY_POLL_SECONDS=0.2 \
    HC_BIN="$FAKE_HC" SLACK_WEBHOOK_URL="" sh "$SCRIPT" --dry-run >/dev/null 2>"$OUT4" &
PID=$!
sleep 0.8
if grep -Fq "dry-run: Herdr:" "$OUT4" 2>/dev/null; then
    echo "FAIL: notification should be held while PC is active" >&2
    fail=1
fi
touch "$AWAY4"
i=0
while [ "$i" -lt 30 ] && ! grep -Fq "完了" "$OUT4" 2>/dev/null; do
    sleep 0.1
    i=$((i + 1))
done
kill "$PID" 2>/dev/null || true
wait "$PID" 2>/dev/null || true
if ! grep -Fq "dry-run: Herdr: project / 1 / existing (probe) — 完了" "$OUT4"; then
    echo "FAIL: expected notification after becoming away" >&2
    fail=1
fi

if [ "$fail" -ne 0 ]; then
    echo "--- log ---" >&2
    cat "$OUT" >&2
    exit 1
fi
echo "ok"
