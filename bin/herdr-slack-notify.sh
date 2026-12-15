#!/bin/sh
# ============================================================================
# herdr-slack-notify.sh
#
# herdr-core のターミナル状態変化を監視し、Slack Incoming Webhook へ通知する。
# iPhone の Slack アプリは Slack の APNs 通知で受け取るため、Herdr 側で
# APNs を扱う必要はない。
#
# 仕組み:
#   - `hc events --json` を常駐で購読 (初期スナップショットは通知しない)
#   - 状態が blocked / error / done に変化したときだけ通知
#   - 同じ状態の連続や初期状態はデデュープ
#   - PC 操作中 (離席判定ファイルが無く、セッションもロックされていない) は保留し、
#     idle 判定 (swayidle が 180 秒無操作で作成する away ファイル) またはロックで送信
#   - 送信待ちの間に状態が変わったら保留をキャンセル
#   - Webhook URL は環境変数 SLACK_WEBHOOK_URL から読む (ログに出さない)
#
# Webhook URL は公開リポジトリに置かず、リポジトリ外の
#   ~/.config/herdr-slack-notify/env
# に chmod 600 で保存する:
#   SLACK_WEBHOOK_URL=https://hooks.slack.com/services/T.../B.../...
#
# 使い方:
#   sh bin/herdr-slack-notify.sh [--dry-run] [--help]
#
# 環境変数:
#   SLACK_WEBHOOK_URL                  Slack Incoming Webhook URL
#   HERDR_NOTIFY_DRY_RUN=1             送信せずログだけ出す
#   HERDR_NOTIFY_STATES=blocked,error,done  通知対象の状態
#   HERDR_NOTIFY_DETAIL=1              status.msg / title の自由文も通知に含める
#   HERDR_NOTIFY_DELAY_SECONDS=0       状態変化から通知までの追加遅延 (秒)
#   HERDR_NOTIFY_POLL_SECONDS=5        保留中の離席判定を確認する間隔 (秒)
#   HERDR_NOTIFY_AWAY_FILE             swayidle が置く away マーカーのパス
#   HC_BIN=hc                          hc コマンドのパス
# ============================================================================

set -eu

DRY_RUN=${HERDR_NOTIFY_DRY_RUN:-0}
TARGET_STATES=${HERDR_NOTIFY_STATES:-blocked,error,done}
HC_CMD=${HC_BIN:-hc}
DELAY_SECONDS=${HERDR_NOTIFY_DELAY_SECONDS:-0}
POLL_SECONDS=${HERDR_NOTIFY_POLL_SECONDS:-5}
AWAY_FILE=${HERDR_NOTIFY_AWAY_FILE:-${XDG_STATE_HOME:-$HOME/.local/state}/herdr-slack-notify/away}
SESSION_ID=${XDG_SESSION_ID:-}

usage() {
    cat <<'EOF'
herdr-slack-notify.sh - send herdr-core program status changes to Slack

Usage:
  sh bin/herdr-slack-notify.sh [--dry-run] [--help]

Secrets:
  Save the Slack Incoming Webhook URL outside this repository:
    ~/.config/herdr-slack-notify/env
  with mode 600:
    SLACK_WEBHOOK_URL=https://hooks.slack.com/services/T.../B.../...

Environment:
  SLACK_WEBHOOK_URL                        Slack Incoming Webhook URL
  HERDR_NOTIFY_DRY_RUN=1                   Log only; never post
  HERDR_NOTIFY_STATES=blocked,error,done   Statuses to notify (default)
  HERDR_NOTIFY_DETAIL=1                    Include free-form status.msg/title in the message
  HERDR_NOTIFY_DELAY_SECONDS=0             Extra delay before notifying (seconds)
  HERDR_NOTIFY_POLL_SECONDS=5              How often to recheck away state while pending
  HERDR_NOTIFY_AWAY_FILE=<path>            Away marker file maintained by swayidle
  HC_BIN=hc                                Path to the hc command

Notifications are held while the PC is active and sent when away (idle marker
from swayidle after 180s without input, or session locked).
EOF
}

case "${1:-}" in
    "")
        ;;
    --dry-run)
        DRY_RUN=1
        ;;
    --help|-h)
        usage
        exit 0
        ;;
    *)
        echo "herdr-slack-notify.sh: unknown argument: $1 (try --help)" >&2
        exit 2
        ;;
esac

log() {
    printf '%s herdr-slack-notify: %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$*" >&2
}

state_label() {
    case "$1" in
        blocked) printf '承認待ち' ;;
        error)   printf 'エラー' ;;
        done)    printf '完了' ;;
        working) printf '作業中' ;;
        idle)    printf '待機中' ;;
        *)       printf '%s' "$1" ;;
    esac
}

is_target_state() {
    case ",$TARGET_STATES," in
        *",$1,"*) return 0 ;;
        *) return 1 ;;
    esac
}

is_away() {
    if [ -f "$AWAY_FILE" ]; then
        return 0
    fi
    if [ -n "$SESSION_ID" ] && command -v loginctl >/dev/null 2>&1; then
        locked=$(loginctl show-session "$SESSION_ID" -p LockedHint --value 2>/dev/null || true)
        if [ "$locked" = "yes" ]; then
            return 0
        fi
    fi
    return 1
}

case "$DELAY_SECONDS" in
    ''|*[!0-9]*)
        log "HERDR_NOTIFY_DELAY_SECONDS must be a non-negative integer"
        exit 1
        ;;
esac

if [ -z "$SESSION_ID" ] && command -v loginctl >/dev/null 2>&1; then
    SESSION_ID=$(loginctl show-user "$USER" -p Display --value 2>/dev/null | head -n 1 || true)
fi

mkdir -p "$(dirname "$AWAY_FILE")"

if ! command -v "$HC_CMD" >/dev/null 2>&1; then
    log "hc command not found: $HC_CMD"
    exit 1
fi

if ! command -v jq >/dev/null 2>&1; then
    log "jq is required"
    exit 1
fi

if [ "$DRY_RUN" != "1" ] && [ -z "${SLACK_WEBHOOK_URL:-}" ]; then
    log "SLACK_WEBHOOK_URL is not set; running in dry-run mode"
    DRY_RUN=1
fi

if [ "$DRY_RUN" != "1" ] && ! command -v curl >/dev/null 2>&1; then
    log "curl is required to send notifications"
    exit 1
fi

STATE_DIR=$(mktemp -d "${TMPDIR:-/tmp}/herdr-slack-notify.XXXXXX")
cleanup() {
    rm -rf "$STATE_DIR"
}
trap cleanup 0
trap 'cleanup; exit 0' 1 2 15

notify_slack() {
    text=$1
    if [ "$DRY_RUN" = "1" ]; then
        log "dry-run: $text"
        return 0
    fi
    # Webhook URL を argv に出さないよう、curl の設定は stdin (-K -) で渡し、
    # 本文は 600 権限の一時ファイルから読む。
    payload_file="$STATE_DIR/slack-payload.$$.json"
    jq -cn --arg text "$text" '{text: $text}' > "$payload_file"
    url_config=$(jq -rn --arg u "$SLACK_WEBHOOK_URL" '$u | @json')
    if printf 'url = %s\n' "$url_config" |
        curl -fsS --max-time 10 -K - -H 'Content-Type: application/json' \
            --data-binary @"$payload_file" >/dev/null 2>&1; then
        log "sent notification"
    else
        log "send failed"
    fi
    rm -f "$payload_file"
}

notify_event() {
    addr=$1
    state=$2
    meta="$STATE_DIR/$addr.meta.json"

    where=""
    name=""
    app=""
    detail=""
    if [ -f "$meta" ]; then
        where=$(jq -r '.labels.where // empty' "$meta" 2>/dev/null || true)
        name=$(jq -r 'if (.name // "") != "" then .name else (.title // "") end' "$meta" 2>/dev/null || true)
        cwd=$(jq -r '.cwd // empty' "$meta" 2>/dev/null || true)
        app=$(jq -r '.status.app // empty' "$meta" 2>/dev/null || true)
        if [ "${HERDR_NOTIFY_DETAIL:-0}" = "1" ]; then
            detail=$(jq -r '[(.status.kind // empty), (.status.msg // empty), (.status.title // empty)]
                | map(select(. != "")) | join(": ")' "$meta" 2>/dev/null || true)
        fi
        if [ -z "$where" ] && [ -n "$cwd" ]; then
            where=$(basename "$cwd")
        fi
    fi
    if [ -z "$name" ]; then
        name="$addr"
    fi

    if [ -n "$where" ] && [ "$where" != "$name" ]; then
        title="$where / $name"
    elif [ -n "$where" ]; then
        title="$where"
    else
        title="$name"
    fi

    text="Herdr: $title"
    if [ -n "$app" ]; then
        text="$text ($app)"
    fi
    text="$text — $(state_label "$state")"
    if [ -n "$detail" ]; then
        text="$text: $detail"
    fi
    notify_slack "$text"
}

cancel_pending() {
    rm -f "$STATE_DIR/$1.pending"
}

schedule_notify() {
    addr=$1
    state=$2
    pending="$STATE_DIR/$addr.pending"
    token="$state.$(date +%s%N 2>/dev/null || date +%s)"
    printf '%s\n' "$token" > "$pending"
    if [ "$DELAY_SECONDS" = "0" ] && is_away; then
        notify_event "$addr" "$state"
        rm -f "$pending"
        return 0
    fi
    (
        if [ "$DELAY_SECONDS" != "0" ]; then
            sleep "$DELAY_SECONDS"
        fi
        while :; do
            [ -f "$pending" ] || exit 0
            cur=$(cat "$pending" 2>/dev/null || true)
            [ "$cur" = "$token" ] || exit 0
            if is_away; then
                curstate=$(cat "$STATE_DIR/$addr.state" 2>/dev/null || true)
                if [ "$curstate" = "$state" ]; then
                    notify_event "$addr" "$state"
                fi
                rm -f "$pending"
                exit 0
            fi
            sleep "$POLL_SECONDS"
        done
    ) &
}

handle_event() {
    ev=$1
    type=$(printf '%s' "$ev" | jq -r '.type // empty' 2>/dev/null) || return 0
    addr=$(printf '%s' "$ev" | jq -r '.terminal // empty' 2>/dev/null) || return 0
    [ -n "$type" ] && [ -n "$addr" ] || return 0

    meta="$STATE_DIR/$addr.meta.json"
    statef="$STATE_DIR/$addr.state"

    case "$type" in
        snapshot|created)
            printf '%s' "$ev" | jq -c '.data' > "$meta"
            printf '%s' "$ev" | jq -r '.data.status.state // empty' > "$statef"
            ;;
        labels)
            [ -f "$meta" ] || printf '{}' > "$meta"
            tmp="$STATE_DIR/labels.$$"
            printf '%s' "$ev" |
                jq -c --slurpfile old "$meta" \
                    '($old[0].labels // {}) + (.data.labels // {}) as $labels
                     | $old[0] | .labels = $labels' > "$tmp" &&
                mv "$tmp" "$meta"
            ;;
        foreground)
            [ -f "$meta" ] || printf '{}' > "$meta"
            tmp="$STATE_DIR/foreground.$$"
            printf '%s' "$ev" |
                jq -c --slurpfile old "$meta" \
                    '($old[0]) as $o | .data.foreground as $fg
                     | $o | .foreground = $fg' > "$tmp" &&
                mv "$tmp" "$meta"
            ;;
        status)
            newstate=$(printf '%s' "$ev" | jq -r '.data.status.state // empty' 2>/dev/null || true)
            reported=$(printf '%s' "$ev" | jq -r '.data.reported // false' 2>/dev/null || true)
            oldstate=""
            if [ -f "$statef" ]; then
                oldstate=$(cat "$statef" 2>/dev/null || true)
            fi
            if [ -f "$meta" ]; then
                tmp="$STATE_DIR/status.$$"
                printf '%s' "$ev" |
                    jq -c --slurpfile old "$meta" \
                        '($old[0]) as $o | .data as $d
                         | $o | .status = $d.status
                         | .status_ms = $d.status_ms
                         | .reported = $d.reported' > "$tmp" &&
                    mv "$tmp" "$meta"
            fi
            printf '%s' "$newstate" > "$statef"
            if [ "$newstate" != "$oldstate" ]; then
                if [ "$reported" = "true" ] && [ -n "$newstate" ] &&
                    is_target_state "$newstate"; then
                    schedule_notify "$addr" "$newstate"
                else
                    cancel_pending "$addr"
                fi
            fi
            ;;
        removed)
            cancel_pending "$addr"
            rm -f "$meta" "$statef"
            ;;
    esac
}

process_line() {
    line=$1
    kind=$(printf '%s' "$line" | jq -r '
        if .method == "event" then "event"
        elif has("terminals") then "snapshot"
        else empty end' 2>/dev/null) || return 0

    case "$kind" in
        snapshot)
            printf '%s' "$line" |
                jq -c '.terminals[]? | {type: "snapshot", terminal: .address, data: .}' |
                while IFS= read -r ev; do
                    [ -n "$ev" ] && handle_event "$ev"
                done
            ;;
        event)
            printf '%s' "$line" |
                jq -c '.params | {type: (.type // empty), terminal: (.terminal // empty), data: (.data // {})}' |
                while IFS= read -r ev; do
                    [ -n "$ev" ] && handle_event "$ev"
                done
            ;;
    esac
}

log "watching herdr events (states: $TARGET_STATES, delay: ${DELAY_SECONDS}s, dry-run: $DRY_RUN)"
while :; do
    if "$HC_CMD" events --json 2>/dev/null | while IFS= read -r line || [ -n "$line" ]; do
        [ -n "$line" ] && process_line "$line"
    done; then
        :
    fi
    log "event stream closed; reconnecting in 2s"
    sleep 2
done
