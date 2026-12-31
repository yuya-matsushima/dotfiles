#!/bin/sh
# Antigravity CLI statusline script
# Line 1: model, cost (if reported), effort, input/output tokens, context usage, quota usage, mode
# Line 2: repository and current git branch (omitted outside a repo)
#
# Setup:
#   Add the following to ~/.gemini/antigravity-cli/settings.json
#   (or run `/statusline ~/.gemini/antigravity-cli/statusline.sh` in agy):
#
#   {
#     "statusLine": {
#       "type": "command",
#       "command": "sh ~/.gemini/antigravity-cli/statusline.sh"
#     }
#   }
#
# Requirements:
#   - jq (brew install jq)

set -e

input=$(cat)
if [ -z "$input" ]; then
    exit 0
fi

# Validate JSON payload before extracting fields
if ! printf '%s' "$input" | jq -e 'type == "object"' >/dev/null 2>&1; then
    exit 0
fi

# Format number with k/M suffix
format_tokens() {
    awk '{
        if ($1 >= 1000000) printf "%.1fM", $1/1000000
        else if ($1 >= 1000) printf "%.1fk", $1/1000
        else printf "%d", $1
    }'
}

# ANSI color codes
RED='\033[0;31m'
YELLOW='\033[1;33m'
GREEN='\033[0;32m'
CYAN='\033[0;36m'
GRAY='\033[0;90m'
NC='\033[0m'

# Color based on a usage percentage
usage_color() {
    if [ "$1" -gt 80 ]; then
        printf '%s' "$RED"
    elif [ "$1" -gt 60 ]; then
        printf '%s' "$YELLOW"
    else
        printf '%s' "$GREEN"
    fi
}

# Reasoning effort level ("-" when the current model does not report effort)
EFFORT=$(printf '%s' "$input" | jq -r '.model.effort // "-"')

# Strip trailing effort suffix from display_name (e.g. "Gemini Helium (High)") when
# model.effort is reported separately, to avoid redundant "Model (High) | ⚡high".
MODEL=$(printf '%s' "$input" | jq -r '
    (.model.display_name // .model.id // "Unknown") as $m |
    if (.model.effort // "") != "" then
        $m | sub(" \\((low|medium|high|extra|xhigh|max)\\)$"; ""; "i")
    else
        $m
    end
')
COST_RAW=$(printf '%s' "$input" | jq -r '.cost.total_usd // empty')
COST=""
if [ -n "$COST_RAW" ]; then
    COST=$(printf '%.2f' "$COST_RAW" 2>/dev/null || true)
fi

INPUT_TOKENS=$(printf '%s' "$input" | jq -r '.context_window.total_input_tokens // 0' | format_tokens)
OUTPUT_TOKENS=$(printf '%s' "$input" | jq -r '.context_window.total_output_tokens // 0' | format_tokens)
CONTEXT_USED=$(printf '%s' "$input" | jq -r '(.context_window.used_percentage // 0) | round | if . < 0 then 0 elif . > 100 then 100 else . end')

# Quota usage percentage (converted from remaining_fraction / remaining_percentage to used %)
RATE_5H=$(printf '%s' "$input" | jq -r '
    def used_pct:
        if . == null then empty
        elif (.remaining_fraction // null) != null then
            ((1 - .remaining_fraction) * 100) | round
        elif (.remaining_percentage // null) != null then
            (100 - .remaining_percentage) | round
        elif (.used_percentage // null) != null then
            .used_percentage | round
        else empty
        end |
        if . < 0 then 0 elif . > 100 then 100 else . end;
    def pick($q; $preferred; $pattern):
        if ($q | type) != "object" then null
        elif ($preferred != "" and ($q | has($preferred))) then $q[$preferred]
        else ($q | to_entries | map(select(.key | test($pattern))) | .[0].value) // null
        end;
    (.model.quota_bucket // "") as $mb |
    (if ($mb | endswith("-5h")) then $mb
     elif ($mb | endswith("-weekly")) then ($mb | sub("-weekly$"; "-5h"))
     else "gemini-5h" end) as $pref |
    pick(.quota; $pref; "5h") | used_pct
')

RATE_7D=$(printf '%s' "$input" | jq -r '
    def used_pct:
        if . == null then empty
        elif (.remaining_fraction // null) != null then
            ((1 - .remaining_fraction) * 100) | round
        elif (.remaining_percentage // null) != null then
            (100 - .remaining_percentage) | round
        elif (.used_percentage // null) != null then
            .used_percentage | round
        else empty
        end |
        if . < 0 then 0 elif . > 100 then 100 else . end;
    def pick($q; $preferred; $pattern):
        if ($q | type) != "object" then null
        elif ($preferred != "" and ($q | has($preferred))) then $q[$preferred]
        else ($q | to_entries | map(select(.key | test($pattern))) | .[0].value) // null
        end;
    (.model.quota_bucket // "") as $mb |
    (if ($mb | endswith("-weekly")) then $mb
     elif ($mb | endswith("-5h")) then ($mb | sub("-5h$"; "-weekly"))
     else "gemini-weekly" end) as $pref |
    pick(.quota; $pref; "weekly|7d") | used_pct
')

RATE_FALLBACK=""
if [ -z "$RATE_5H" ] && [ -z "$RATE_7D" ]; then
    RATE_FALLBACK=$(printf '%s' "$input" | jq -r '
        def used_pct:
            if . == null then empty
            elif (.remaining_fraction // null) != null then
                ((1 - .remaining_fraction) * 100) | round
            elif (.remaining_percentage // null) != null then
                (100 - .remaining_percentage) | round
            elif (.used_percentage // null) != null then
                .used_percentage | round
            else empty
            end |
            if . < 0 then 0 elif . > 100 then 100 else . end;
        (.model.quota_bucket // "") as $mb |
        if ($mb != "" and ((.quota | type) == "object") and (.quota | has($mb))) then
            .quota[$mb] | used_pct
        else empty
        end
    ')
fi

# Current directory & git branch (prefer .vcs.branch, fall back to git)
CURRENT_DIR=$(printf '%s' "$input" | jq -r '.workspace.current_dir // .workspace.project_dir // .cwd // "."')
BRANCH=$(printf '%s' "$input" | jq -r '.vcs.branch // empty')
if [ -z "$BRANCH" ]; then
    BRANCH=$(git -C "$CURRENT_DIR" symbolic-ref --quiet --short HEAD 2>/dev/null ||
        git -C "$CURRENT_DIR" rev-parse --short HEAD 2>/dev/null || true)
fi

# Repository as owner/name from origin remote, or top-level directory name
REPO=""
if [ -n "$BRANCH" ]; then
    REMOTE_URL=$(git -C "$CURRENT_DIR" remote get-url origin 2>/dev/null || true)
    if [ -n "$REMOTE_URL" ]; then
        REPO=$(printf '%s' "$REMOTE_URL" | sed -E 's#\.git$##; s#^[a-zA-Z0-9._-]+@[^:]+:##; s#^[a-zA-Z]+://[^/]+/##')
    fi
    if [ -z "$REPO" ]; then
        TOPLEVEL=$(git -C "$CURRENT_DIR" rev-parse --show-toplevel 2>/dev/null || true)
        if [ -n "$TOPLEVEL" ]; then
            REPO=$(basename "$TOPLEVEL")
        fi
    fi
fi

# Execution mode from Shift+Tab (omitted when in "default" mode)
MODE=$(printf '%s' "$input" | jq -r '(.cycle_mode // "default") | if . == "" then "default" else . end')

# Color based on execution mode
case "$MODE" in
    plan)         MODE_COLOR=$CYAN ;;
    auto)         MODE_COLOR=$YELLOW ;;
    accept-edits) MODE_COLOR=$GREEN ;;
    *)            MODE_COLOR=$GRAY ;;
esac

# Color based on effort level
case "$EFFORT" in
    high | xhigh | max) EFFORT_COLOR=$RED ;;
    medium) EFFORT_COLOR=$YELLOW ;;
    low)    EFFORT_COLOR=$GREEN ;;
    *)      EFFORT_COLOR=$CYAN ;;
esac

printf '%b%s%b' "$CYAN" "$MODEL" "$NC"
if [ -n "$COST" ]; then
    printf ' | $%s' "$COST"
fi
printf ' | ⚡%b%s%b | IN:%s OUT:%s | %b%s%%%b' \
    "$EFFORT_COLOR" "$EFFORT" "$NC" \
    "$INPUT_TOKENS" "$OUTPUT_TOKENS" \
    "$(usage_color "$CONTEXT_USED")" "$CONTEXT_USED" "$NC"

SEPARATOR=" | "
if [ -n "$RATE_5H" ]; then
    printf '%s5h:%b%s%%%b' "$SEPARATOR" "$(usage_color "$RATE_5H")" "$RATE_5H" "$NC"
    SEPARATOR=" "
fi
if [ -n "$RATE_7D" ]; then
    printf '%s7d:%b%s%%%b' "$SEPARATOR" "$(usage_color "$RATE_7D")" "$RATE_7D" "$NC"
fi
if [ -z "$RATE_5H" ] && [ -z "$RATE_7D" ] && [ -n "$RATE_FALLBACK" ]; then
    printf '%sq:%b%s%%%b' "$SEPARATOR" "$(usage_color "$RATE_FALLBACK")" "$RATE_FALLBACK" "$NC"
fi
printf ' | %b%s%b\n' "$MODE_COLOR" "$MODE" "$NC"

if [ -n "$BRANCH" ]; then
    if [ -n "$REPO" ]; then
        printf '%b%s%b:%b%s%b\n' "$GRAY" "$REPO" "$NC" "$CYAN" "$BRANCH" "$NC"
    else
        printf '%b%s%b\n' "$CYAN" "$BRANCH" "$NC"
    fi
fi
