#!/bin/bash
# Claude Code statusline script
# Line 1: model, cost, effort, input/output tokens, context usage, rate limits
# Line 2: repository and current git branch (omitted outside a repo)
#
# Setup:
#   Add the following to ~/.claude/settings.json:
#
#   {
#     "statusLine": {
#       "type": "command",
#       "command": "/bin/sh /path/to/this/statusline.sh"
#     }
#   }
#
# Requirements:
#   - jq (brew install jq)

input=$(cat)

MODEL=$(echo "$input" | jq -r '.model.display_name // "Unknown"')
COST=$(echo "$input" | jq -r '.cost.total_cost_usd // 0' | xargs printf "%.2f")
# Format number with k/M suffix
format_tokens() {
    awk '{
        if ($1 >= 1000000) printf "%.1fM", $1/1000000
        else if ($1 >= 1000) printf "%.1fk", $1/1000
        else printf "%d", $1
    }'
}

INPUT_TOKENS=$(echo "$input" | jq -r '.context_window.total_input_tokens // 0' | format_tokens)
OUTPUT_TOKENS=$(echo "$input" | jq -r '.context_window.total_output_tokens // 0' | format_tokens)
CONTEXT_USED=$(echo "$input" | jq -r '.context_window.used_percentage // 0' | xargs printf "%.0f")

# Session effort level ("-" when the current model does not support effort)
EFFORT=$(echo "$input" | jq -r '.effort.level // "-"')

# Rate limit usage (empty when Claude Code does not report the window)
RATE_5H=$(echo "$input" | jq -r '.rate_limits.five_hour.used_percentage // empty | round')
RATE_7D=$(echo "$input" | jq -r '.rate_limits.seven_day.used_percentage // empty | round')

# Current git branch (short SHA when HEAD is detached, empty outside a repo)
CURRENT_DIR=$(echo "$input" | jq -r '.workspace.current_dir // .cwd // "."')
BRANCH=$(git -C "$CURRENT_DIR" symbolic-ref --quiet --short HEAD 2>/dev/null ||
    git -C "$CURRENT_DIR" rev-parse --short HEAD 2>/dev/null)

# Repository as owner/name from the origin remote, or the top-level directory without one
REPO=$(echo "$input" | jq -r '.workspace.repo | select(.name) | [.owner // empty, .name] | join("/")')
if [ -z "$REPO" ]; then
    REPO=$(basename "$(git -C "$CURRENT_DIR" rev-parse --show-toplevel 2>/dev/null)")
fi

# ANSI color codes
RED='\033[0;31m'
YELLOW='\033[1;33m'
GREEN='\033[0;32m'
CYAN='\033[0;36m'
NC='\033[0m'

# Color based on a usage percentage
usage_color() {
    if [ "$1" -gt 80 ]; then
        echo "$RED"
    elif [ "$1" -gt 60 ]; then
        echo "$YELLOW"
    else
        echo "$GREEN"
    fi
}

# Color based on effort level
case "$EFFORT" in
    high | xhigh | max) EFFORT_COLOR=$RED ;;
    medium) EFFORT_COLOR=$YELLOW ;;
    low)    EFFORT_COLOR=$GREEN ;;
    *)      EFFORT_COLOR=$CYAN ;;
esac

printf "%b%s%b | \$%s | ⚡%b%s%b | IN:%s OUT:%s | %b%s%%%b" \
    "$CYAN" "$MODEL" "$NC" \
    "$COST" \
    "$EFFORT_COLOR" "$EFFORT" "$NC" \
    "$INPUT_TOKENS" "$OUTPUT_TOKENS" \
    "$(usage_color "$CONTEXT_USED")" "$CONTEXT_USED" "$NC"

SEPARATOR=" | "
if [ -n "$RATE_5H" ]; then
    printf "%s5h:%b%s%%%b" "$SEPARATOR" "$(usage_color "$RATE_5H")" "$RATE_5H" "$NC"
    SEPARATOR=" "
fi
if [ -n "$RATE_7D" ]; then
    printf "%s7d:%b%s%%%b" "$SEPARATOR" "$(usage_color "$RATE_7D")" "$RATE_7D" "$NC"
fi
printf "\n"

if [ -n "$BRANCH" ]; then
    printf "%s:%b%s%b\n" "$REPO" "$CYAN" "$BRANCH" "$NC"
fi
