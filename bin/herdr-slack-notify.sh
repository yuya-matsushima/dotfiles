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
#   - 状態が blocked (人間の対応待ち) に変化したときだけ保留を開始
#   - 同じ状態の連続はデデュープ
#   - HERDR_NOTIFY_DELAY_SECONDS (既定 5 秒) のデバウンス後にまだ blocked なら
#     一度だけ通知する。自動承認など一瞬の blocked は通知しない
#   - 待機中に状態が変わったら保留をキャンセル
#   - 待機中に herdr-app で確認されると (herdr.seen ラベルの更新) 保留をキャンセル
#   - 一度送信したら、次に blocked へ変化するまで再通知しない
#   - 通知には対応中の issue/PR (`owner/repo#123`) があればそれを表示する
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
#   SLACK_WEBHOOK_URL                     Slack Incoming Webhook URL
#   HERDR_NOTIFY_DRY_RUN=1                送信せずログだけ出す
#   HERDR_NOTIFY_STATES=blocked           通知対象の状態
#   HERDR_NOTIFY_DETAIL=1                 status.msg / title の自由文も通知に含める
#   HERDR_NOTIFY_DELAY_SECONDS=5          状態変化から通知するまでのデバウンス (秒)
#   HERDR_NOTIFY_SEEN_GRACE_SECONDS=5     blocked 直後の herdr.seen 更新を自動既読として無視する猶予 (秒)
#   HC_BIN=hc                             hc コマンドのパス
# ============================================================================

set -eu

DRY_RUN=${HERDR_NOTIFY_DRY_RUN:-0}
TARGET_STATES=${HERDR_NOTIFY_STATES:-blocked}
HC_CMD=${HC_BIN:-hc}
DELAY_SECONDS=${HERDR_NOTIFY_DELAY_SECONDS:-5}
SEEN_GRACE_SECONDS=${HERDR_NOTIFY_SEEN_GRACE_SECONDS:-5}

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
  HERDR_NOTIFY_STATES=blocked              Statuses to notify (default)
  HERDR_NOTIFY_DETAIL=1                    Include free-form status.msg/title in the message
  HERDR_NOTIFY_DELAY_SECONDS=5             Debounce before notifying (seconds)
  HERDR_NOTIFY_SEEN_GRACE_SECONDS=5        Ignore herdr.seen updates this soon after blocked (seconds)
  HC_BIN=hc                                Path to the hc command

By default only `blocked` (a person is needed) is notified. A blocked change is
debounced for HERDR_NOTIFY_DELAY_SECONDS to ignore transient permission
flickers, then notified once if it is still blocked. A held notification is
cancelled if the state changes or (after the grace period) the terminal is
checked in herdr-app (`herdr.seen` label updates). Once sent, the same blocked
state is not notified again until the next blocked change. If the terminal's
git repository/branch (or current PR) identifies an issue/PR, the message uses
`owner/repo#123`.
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

case "$DELAY_SECONDS" in
    ''|*[!0-9]*)
        log "HERDR_NOTIFY_DELAY_SECONDS must be a non-negative integer"
        exit 1
        ;;
esac

case "$SEEN_GRACE_SECONDS" in
    ''|*[!0-9]*)
        log "HERDR_NOTIFY_SEEN_GRACE_SECONDS must be a non-negative integer"
        exit 1
        ;;
esac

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

github_slug() {
    remote=$1
    remote=${remote%.git}
    case "$remote" in
        git@github.com:*)          remote=${remote#git@github.com:} ;;
        ssh://git@github.com/*)    remote=${remote#ssh://git@github.com/} ;;
        https://github.com/*)      remote=${remote#https://github.com/} ;;
        http://github.com/*)       remote=${remote#http://github.com/} ;;
        git://github.com/*)        remote=${remote#git://github.com/} ;;
        *) return 1 ;;
    esac
    case "$remote" in
        */*/*|/*|*/|"") return 1 ;;
        */*) printf '%s' "$remote" ;;
        *) return 1 ;;
    esac
}

number_from_branch() {
    branch=$1
    num=$(printf '%s\n' "$branch" |
        grep -Eo '(^|[/_-])(issue|issues|pr|pull)[/_-]?[0-9]+' 2>/dev/null |
        head -n 1 | grep -Eo '[0-9]+' | head -n 1)
    if [ -n "$num" ]; then
        printf '%s' "$num"
        return 0
    fi
    printf '%s\n' "$branch" | sed -n \
        's%^\(feat\|feature\|fix\|bugfix\|hotfix\|chore\|docs\|refactor\)/\(#\)\?\([0-9][0-9]*\)\([-_/].*\)\?$%\3%p' |
        head -n 1
}

number_from_text() {
    value=$1
    printf '%s\n' "$value" | grep -Eo '(^|[/_.-])(issue|issues|pr|pull)[/_-]?[0-9]+([^0-9]|$)' 2>/dev/null |
        head -n 1 | grep -Eo '[0-9]+' | head -n 1
}

issue_ref_from_text() {
    value=$1
    # GitHub URL (issues/123 or pull/123)
    ref=$(printf '%s\n' "$value" | sed -n \
        's%^.*github\.com/\([A-Za-z0-9_.-]*/[A-Za-z0-9_.-]*\)/\(issues\|pull\)/\([0-9][0-9]*\).*$%\1#\3%p' |
        head -n 1)
    if [ -n "$ref" ]; then
        printf '%s' "$ref"
        return 0
    fi
    # owner/repo#123
    printf '%s\n' "$value" | grep -Eo '[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[0-9]+' 2>/dev/null |
        head -n 1
}

find_issue_ref() {
    cwd=$1
    hint=$2
    [ -n "$cwd" ] || return 0

    from_hint=$(issue_ref_from_text "$hint")
    if [ -n "$from_hint" ]; then
        printf '%s' "$from_hint"
        return 0
    fi

    remote=$(git -C "$cwd" remote get-url origin 2>/dev/null || true)
    repo=$(github_slug "$remote" 2>/dev/null || true)
    [ -n "$repo" ] || return 0

    num=$(printf '%s\n' "$cwd" | grep -Eo '(^|[/_-])(issue|issues|pr|pull)[/_-]?[0-9]+' 2>/dev/null |
        head -n 1 | grep -Eo '[0-9]+' | head -n 1)
    if [ -z "$num" ]; then
        branch=$(git -C "$cwd" symbolic-ref --short -q HEAD 2>/dev/null || true)
        num=$(number_from_branch "$branch")
    fi
    if [ -z "$num" ]; then
        num=$(number_from_text "$hint")
    fi
    if [ -z "$num" ] && command -v gh >/dev/null 2>&1; then
        pr_json=$(cd "$cwd" 2>/dev/null &&
            { command -v timeout >/dev/null 2>&1 &&
                timeout 3 gh pr view --json number,url 2>/dev/null ||
                gh pr view --json number,url 2>/dev/null; } || true)
        num=$(printf '%s' "$pr_json" | jq -r '.number // empty' 2>/dev/null || true)
        if [ -n "$num" ]; then
            pr_url=$(printf '%s' "$pr_json" | jq -r '.url // empty' 2>/dev/null || true)
            pr_ref=$(issue_ref_from_text "$pr_url")
            if [ -n "$pr_ref" ]; then
                printf '%s' "$pr_ref"
                return 0
            fi
        fi
    fi
    [ -n "$num" ] || return 0
    printf '%s#%s' "$repo" "$num"
}

notify_event() {
    addr=$1
    state=$2
    meta="$STATE_DIR/$addr.meta.json"

    where=""
    name=""
    app=""
    detail=""
    cwd=""
    hint=""
    if [ -f "$meta" ]; then
        where=$(jq -r '.labels.where // empty' "$meta" 2>/dev/null || true)
        name=$(jq -r 'if (.name // "") != "" then .name else (.title // "") end' "$meta" 2>/dev/null || true)
        cwd=$(jq -r '.cwd // empty' "$meta" 2>/dev/null || true)
        app=$(jq -r '.status.app // empty' "$meta" 2>/dev/null || true)
        hint=$(jq -r '[(.status.title // empty), (.status.msg // empty), (.title // empty)]
            | map(select(. != "")) | join("\n")' "$meta" 2>/dev/null || true)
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

    issue_ref=$(find_issue_ref "$cwd" "$hint" 2>/dev/null || true)
    if [ -n "$issue_ref" ]; then
        title="$issue_ref"
    elif [ -n "$where" ] && [ "$where" != "$name" ]; then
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
    rm -f "$STATE_DIR/$1.pending" "$STATE_DIR/$1.pending_at"
}

schedule_notify() {
    addr=$1
    state=$2
    pending="$STATE_DIR/$addr.pending"
    token="$state.$(date +%s%N 2>/dev/null || date +%s)"
    printf '%s\n' "$token" > "$pending"
    date +%s > "$STATE_DIR/$addr.pending_at"
    (
        remaining=$DELAY_SECONDS
        while [ "$remaining" -gt 0 ]; do
            [ -f "$pending" ] || exit 0
            [ "$(cat "$pending" 2>/dev/null || true)" = "$token" ] || exit 0
            sleep 1
            remaining=$((remaining - 1))
        done
        [ -f "$pending" ] || exit 0
        [ "$(cat "$pending" 2>/dev/null || true)" = "$token" ] || exit 0
        curstate=$(cat "$STATE_DIR/$addr.state" 2>/dev/null || true)
        if [ "$curstate" = "$state" ]; then
            notify_event "$addr" "$state"
        fi
        rm -f "$pending" "$STATE_DIR/$addr.pending_at"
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
            old_seen=$(jq -r '.labels["herdr.seen"] // empty' "$meta" 2>/dev/null || true)
            new_seen=$(printf '%s' "$ev" | jq -r '.data.labels["herdr.seen"] // empty' 2>/dev/null || true)
            tmp="$STATE_DIR/labels.$$"
            printf '%s' "$ev" |
                jq -c --slurpfile old "$meta" \
                    '($old[0].labels // {}) + (.data.labels // {}) as $labels
                     | $old[0] | .labels = $labels' > "$tmp" &&
                mv "$tmp" "$meta"
            if [ -n "$new_seen" ] && [ "$new_seen" != "$old_seen" ] &&
                [ -f "$STATE_DIR/$addr.pending" ]; then
                pending_at=$(cat "$STATE_DIR/$addr.pending_at" 2>/dev/null || printf '0')
                now=$(date +%s)
                age=$((now - pending_at))
                if [ "$age" -lt "$SEEN_GRACE_SECONDS" ]; then
                    log "ignored early herdr.seen update (passive viewer?): $addr (${age}s)"
                else
                    log "cancelled pending notification (seen in herdr-app): $addr"
                    cancel_pending "$addr"
                fi
            fi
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
