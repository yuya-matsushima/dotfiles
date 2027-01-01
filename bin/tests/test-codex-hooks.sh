#!/bin/sh
# ============================================================================
# test-codex-hooks.sh
#
# 回帰テスト:
#   1. Codex 用ガード (guard-protected-apply-patch.sh)
#      - 保護対象 / 非保護対象、拒否パターン / 許可パターンの判定
#      - 拒否時は hookSpecificOutput.permissionDecision == "deny" を返す
#      - いずれの経路も終了コードは 0
#      (guard-force-push.sh の判定は bin/tests/test-guard-force-push.sh で
#       Claude 版との相互一致も含めて検証する)
#   2. bin/agent_hooks.sh
#      - 一時 HOME 上での install → reinstall → uninstall の冪等性
#      - unrelated Hook の保持
#      - 生成 JSON が jq empty を通る
#      - Pi 拡張 (存在検査のみ, Linux のみ) が欠けていると install が失敗する
#   3. OpenCode 設定
#      - cli.json の JSON / schema
#   4. bin/link.sh
#      - クリーンな HOME にディレクトリを含む TARGETS を link できる
#        (Pi 拡張ファイルを含む)
#      - unlink で symlink のみ削除される
#
# 依存: sh (POSIX), jq
# 実行: sh bin/tests/test-codex-hooks.sh
# ============================================================================

set -eu

REPO_ROOT=$(cd "$(dirname "$0")/../.." && pwd)
GUARD_APPLY="$REPO_ROOT/.codex/hooks/guard-protected-apply-patch.sh"
GUARD_BASH="$REPO_ROOT/.codex/hooks/guard-force-push.sh"
AGENT_HOOKS="$REPO_ROOT/bin/agent_hooks.sh"
LINK_SH="$REPO_ROOT/bin/link.sh"
OPENCODE_CLI="$REPO_ROOT/.config/opencode/cli.json"

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

pass_count=0
fail_count=0
current_case=""

pass() {
    pass_count=$((pass_count + 1))
    printf '  ok  %s\n' "$current_case"
}

fail() {
    fail_count=$((fail_count + 1))
    printf '  NG  %s: %s\n' "$current_case" "$1" >&2
}

# assert_deny: JSON input -> exit code 0 and permissionDecision == "deny".
assert_deny() {
    guard="$1"
    input="$2"
    out=$(printf '%s' "$input" | sh "$guard") || {
        fail "guard exited non-zero"
        return
    }
    decision=$(printf '%s' "$out" | jq -r '.hookSpecificOutput.permissionDecision // ""' 2>/dev/null || echo "")
    if [ "$decision" != "deny" ]; then
        fail "expected deny, got '$decision' from output: $out"
        return
    fi
    pass
}

# assert_allow: JSON input -> exit code 0 and empty stdout.
assert_allow() {
    guard="$1"
    input="$2"
    out=$(printf '%s' "$input" | sh "$guard") || {
        fail "guard exited non-zero"
        return
    }
    if [ -n "$out" ]; then
        fail "expected empty stdout, got: $out"
        return
    fi
    pass
}

# ------------------------------------------------------------------
# 1. guard-protected-apply-patch.sh
# ------------------------------------------------------------------
echo "# guard-protected-apply-patch"

current_case="deny: Add File .env"
assert_deny "$GUARD_APPLY" '{"tool_input":{"command":"*** Begin Patch\n*** Add File: .env\n+SECRET=1\n*** End Patch\n"}}'

current_case="deny: Update File package-lock.json"
assert_deny "$GUARD_APPLY" '{"tool_input":{"command":"*** Update File: package-lock.json\n@@ ...\n"}}'

current_case="deny: Delete File yarn.lock"
assert_deny "$GUARD_APPLY" '{"tool_input":{"command":"*** Delete File: yarn.lock\n"}}'

current_case="deny: Move to Cargo.lock"
assert_deny "$GUARD_APPLY" '{"tool_input":{"command":"*** Update File: old.lock\n*** Move to: Cargo.lock\n"}}'

current_case="deny: Add File under .git/"
assert_deny "$GUARD_APPLY" '{"tool_input":{"command":"*** Add File: .git/hooks/pre-commit\n"}}'

current_case="deny: .env.local"
assert_deny "$GUARD_APPLY" '{"tool_input":{"command":"*** Add File: apps/web/.env.local\n"}}'

current_case="allow: normal source file"
assert_allow "$GUARD_APPLY" '{"tool_input":{"command":"*** Update File: src/main.rs\n@@ -1 +1 @@\n"}}'

current_case="allow: missing tool_input"
assert_allow "$GUARD_APPLY" '{}'

current_case="allow: no patch headers"
assert_allow "$GUARD_APPLY" '{"tool_input":{"command":"echo hello"}}'

# 2. guard-force-push.sh
#   Claude 版 / Codex 版の判定と相互一致は bin/tests/test-guard-force-push.sh で
#   同一ケース群に対して検証する（共通判定 .agents/hooks/force-push-verdict.sh）。

# ------------------------------------------------------------------
# 3. agent_hooks.sh install / reinstall / uninstall
# ------------------------------------------------------------------
echo "# agent_hooks: install / reinstall / uninstall"

HOME_DIR="$WORK/home"
mkdir -p "$HOME_DIR/.agents/hooks" "$HOME_DIR/.codex/hooks" "$HOME_DIR/.claude/hooks" \
         "$HOME_DIR/.pi/agent/extensions/pi-permission-system"
cp "$REPO_ROOT/.agents/hooks/notify-sound.sh" "$HOME_DIR/.agents/hooks/"
cp "$REPO_ROOT/.claude/hooks/notify-rex.sh" "$HOME_DIR/.claude/hooks/"
cp "$REPO_ROOT/.agents/hooks/force-push-verdict.sh" "$HOME_DIR/.agents/hooks/"
cp "$REPO_ROOT/.agents/hooks/force-push-reason.sh" "$HOME_DIR/.agents/hooks/"
cp "$GUARD_APPLY" "$HOME_DIR/.codex/hooks/"
cp "$GUARD_BASH" "$HOME_DIR/.codex/hooks/"
# Pi は hook JSON ではなく拡張で完結するため, agent_hooks は存在検査のみ行う。
# 空ファイルで十分 (内容は pi 側が読み込む)。
touch "$HOME_DIR/.pi/agent/extensions/notify-sound.ts"
touch "$HOME_DIR/.pi/agent/extensions/guard-force-push.ts"
touch "$HOME_DIR/.pi/agent/extensions/pi-permission-system/config.json"

# Seed unrelated Claude hooks (guard-* から notify-sound / agent-status の legacy まで含める)
cat > "$HOME_DIR/.claude/settings.json" <<'JSON'
{
  "hooks": {
    "PreToolUse": [
      { "matcher": "Edit|Write|MultiEdit", "hooks": [
        { "type": "command", "command": "sh ~/.claude/hooks/guard-protected-files.sh", "timeout": 3 }
      ]}
    ],
    "Stop": [
      { "hooks": [
        { "type": "command", "command": "sh ~/.tmux/agent-status.sh idle", "timeout": 5 }
      ]}
    ],
    "Notification": [
      { "hooks": [
        { "type": "command", "command": "sh ~/.claude/hooks/notify-sound.sh", "timeout": 3 },
        { "type": "command", "command": "sh ~/.claude/hooks/user-unrelated.sh", "timeout": 3 }
      ]}
    ]
  }
}
JSON

HOME="$HOME_DIR" sh "$AGENT_HOOKS" install >/dev/null
HOME="$HOME_DIR" sh "$AGENT_HOOKS" install >/dev/null

current_case="claude Notification group count is 2 (unrelated + managed) after 2nd install"
count=$(jq '.hooks.Notification | length' "$HOME_DIR/.claude/settings.json")
if [ "$count" = "2" ]; then pass; else fail "expected 2, got $count"; fi

current_case="claude PreToolUse unrelated guard is preserved"
n=$(jq '[.hooks.PreToolUse[]?.hooks[]? | select(.command | contains("guard-protected-files.sh"))] | length' "$HOME_DIR/.claude/settings.json")
if [ "$n" = "1" ]; then pass; else fail "expected 1, got $n"; fi

current_case="claude Notification user-unrelated is preserved"
n=$(jq '[.hooks.Notification[]?.hooks[]? | select(.command | contains("user-unrelated.sh"))] | length' "$HOME_DIR/.claude/settings.json")
if [ "$n" = "1" ]; then pass; else fail "expected 1, got $n"; fi

current_case="claude legacy .claude/hooks/notify-sound.sh is removed"
n=$(jq '[.hooks.Notification[]?.hooks[]? | select(.command | contains(".claude/hooks/notify-sound.sh"))] | length' "$HOME_DIR/.claude/settings.json")
if [ "$n" = "0" ]; then pass; else fail "expected 0, got $n"; fi

current_case="claude legacy agent-status.sh is removed on install"
n=$(jq '[.hooks | .. | objects | select(has("command")) | .command | select(contains("agent-status.sh"))] | length' "$HOME_DIR/.claude/settings.json")
if [ "$n" = "0" ]; then pass; else fail "expected 0, got $n"; fi

current_case="claude shared notify-sound is registered once"
n=$(jq '[.hooks.Notification[]?.hooks[]? | select(.command | contains(".agents/hooks/notify-sound.sh"))] | length' "$HOME_DIR/.claude/settings.json")
if [ "$n" = "1" ]; then pass; else fail "expected 1, got $n"; fi

current_case="claude notify-rex is registered once on Stop"
n=$(jq '[.hooks.Stop[]?.hooks[]? | select(.command | contains(".claude/hooks/notify-rex.sh"))] | length' "$HOME_DIR/.claude/settings.json")
if [ "$n" = "1" ]; then pass; else fail "expected 1, got $n"; fi

current_case="codex PreToolUse has exactly 2 matcher groups"
n=$(jq '.hooks.PreToolUse | length' "$HOME_DIR/.codex/hooks.json")
if [ "$n" = "2" ]; then pass; else fail "expected 2, got $n"; fi

current_case="codex PermissionRequest group has 1 handler"
n=$(jq '.hooks.PermissionRequest[0].hooks | length' "$HOME_DIR/.codex/hooks.json")
if [ "$n" = "1" ]; then pass; else fail "expected 1, got $n"; fi

current_case="codex apply_patch matcher registered"
n=$(jq '[.hooks.PreToolUse[]? | select(.matcher == "^apply_patch$")] | length' "$HOME_DIR/.codex/hooks.json")
if [ "$n" = "1" ]; then pass; else fail "expected 1, got $n"; fi

current_case="codex Bash matcher registered"
n=$(jq '[.hooks.PreToolUse[]? | select(.matcher == "^Bash$")] | length' "$HOME_DIR/.codex/hooks.json")
if [ "$n" = "1" ]; then pass; else fail "expected 1, got $n"; fi

current_case="claude settings.json is valid JSON"
if jq empty "$HOME_DIR/.claude/settings.json"; then pass; else fail "invalid JSON"; fi

current_case="codex hooks.json is valid JSON"
if jq empty "$HOME_DIR/.codex/hooks.json"; then pass; else fail "invalid JSON"; fi

# Uninstall
HOME="$HOME_DIR" sh "$AGENT_HOOKS" uninstall >/dev/null

current_case="uninstall: claude unrelated guard is still preserved"
n=$(jq '[.hooks.PreToolUse[]?.hooks[]? | select(.command | contains("guard-protected-files.sh"))] | length' "$HOME_DIR/.claude/settings.json")
if [ "$n" = "1" ]; then pass; else fail "expected 1, got $n"; fi

current_case="uninstall: claude user-unrelated still preserved"
n=$(jq '[.hooks.Notification[]?.hooks[]? | select(.command | contains("user-unrelated.sh"))] | length' "$HOME_DIR/.claude/settings.json")
if [ "$n" = "1" ]; then pass; else fail "expected 1, got $n"; fi

current_case="uninstall: claude shared notify-sound removed"
n=$(jq '[.hooks | .. | objects | select(has("command")) | .command | select(contains(".agents/hooks/notify-sound.sh"))] | length' "$HOME_DIR/.claude/settings.json")
if [ "$n" = "0" ]; then pass; else fail "expected 0, got $n"; fi

current_case="uninstall: claude notify-rex removed"
n=$(jq '[.hooks | .. | objects | select(has("command")) | .command | select(contains(".claude/hooks/notify-rex.sh"))] | length' "$HOME_DIR/.claude/settings.json")
if [ "$n" = "0" ]; then pass; else fail "expected 0, got $n"; fi

current_case="uninstall: codex Codex-only guards removed"
n=$(jq '[.hooks | .. | objects | select(has("command")) | .command | select(contains(".codex/hooks/guard-"))] | length' "$HOME_DIR/.codex/hooks.json")
if [ "$n" = "0" ]; then pass; else fail "expected 0, got $n"; fi

# ------------------------------------------------------------------
# 4. OpenCode config
# ------------------------------------------------------------------
echo "# OpenCode config"

current_case="OpenCode CLI config is valid V2 JSON"
if jq -e '."$schema" == "https://opencode.ai/v2/cli.json"' "$OPENCODE_CLI" >/dev/null; then
    pass
else
    fail "invalid JSON or schema"
fi

# ------------------------------------------------------------------
# 5. link.sh
# ------------------------------------------------------------------
echo "# link.sh"

LINK_HOME="$WORK/link_home"
mkdir -p "$LINK_HOME"
# link.sh uses HOME, pwd, and expects to be run from repo root. link mode takes no arg.
(cd "$REPO_ROOT" && HOME="$LINK_HOME" sh "$LINK_SH" >/dev/null)

current_case="link: ~/.agents/hooks is a symlink"
if [ -L "$LINK_HOME/.agents/hooks" ]; then pass; else fail "not a symlink"; fi

current_case="link: ~/.codex/hooks is a symlink"
if [ -L "$LINK_HOME/.codex/hooks" ]; then pass; else fail "not a symlink"; fi

current_case="link: ~/.claude/hooks is a symlink"
if [ -L "$LINK_HOME/.claude/hooks" ]; then pass; else fail "not a symlink"; fi

# macOS では Pi を使わないため, 共通設定は link しない。
if [ "$(uname -s)" = "Darwin" ]; then
    current_case="link: Pi config is not linked on macOS"
    if [ ! -e "$LINK_HOME/.pi" ]; then pass; else fail "unexpected ~/.pi"; fi
else
    current_case="link: Pi notify-sound extension is a symlink"
    if [ -L "$LINK_HOME/.pi/agent/extensions/notify-sound.ts" ]; then pass; else fail "not a symlink"; fi

    current_case="link: Pi force-push guard extension is a symlink"
    if [ -L "$LINK_HOME/.pi/agent/extensions/guard-force-push.ts" ]; then pass; else fail "not a symlink"; fi

    current_case="link: Pi permission config is a symlink"
    if [ -L "$LINK_HOME/.pi/agent/extensions/pi-permission-system/config.json" ]; then pass; else fail "not a symlink"; fi

    current_case="link: Pi global instructions (AGENTS.md) is a symlink"
    if [ -L "$LINK_HOME/.pi/agent/AGENTS.md" ]; then pass; else fail "not a symlink"; fi
fi

current_case="link: Claude settings.json is not symlinked"
if [ ! -e "$LINK_HOME/.claude/settings.json" ]; then pass; else fail "unexpected settings.json"; fi

current_case="link: Codex config.toml is not symlinked"
if [ ! -e "$LINK_HOME/.codex/config.toml" ]; then pass; else fail "unexpected config.toml"; fi

current_case="link: OpenCode config is a symlink"
if [ -L "$LINK_HOME/.config/opencode" ]; then pass; else fail "not a symlink"; fi

(cd "$REPO_ROOT" && HOME="$LINK_HOME" sh "$LINK_SH" unlink >/dev/null)

current_case="unlink: ~/.agents/hooks symlink is removed"
if [ ! -L "$LINK_HOME/.agents/hooks" ]; then pass; else fail "still a symlink"; fi

current_case="unlink: ~/.codex/hooks symlink is removed"
if [ ! -L "$LINK_HOME/.codex/hooks" ]; then pass; else fail "still a symlink"; fi

current_case="unlink: Pi notify-sound extension symlink is removed"
if [ ! -L "$LINK_HOME/.pi/agent/extensions/notify-sound.ts" ]; then pass; else fail "still a symlink"; fi

current_case="unlink: Pi global instructions (AGENTS.md) symlink is removed"
if [ ! -L "$LINK_HOME/.pi/agent/AGENTS.md" ]; then pass; else fail "still a symlink"; fi

# macOS 相当 (uname -s が Darwin) では OpenCode の設定を link し, Pi の設定は link しない。
# 残っている Pi のリンクは unlink で掃除する。
LINK_HOME_MAC="$WORK/link_home_mac"
FAKEBIN="$WORK/fakebin"
mkdir -p "$LINK_HOME_MAC" "$FAKEBIN"
cat > "$FAKEBIN/uname" <<'EOF'
#!/bin/sh
[ "$1" = "-s" ] && { echo Darwin; exit 0; }
exec /usr/bin/uname "$@"
EOF
chmod +x "$FAKEBIN/uname"

(cd "$REPO_ROOT" && PATH="$FAKEBIN:$PATH" HOME="$LINK_HOME_MAC" sh "$LINK_SH" >/dev/null)

current_case="link (macOS): OpenCode config is a symlink"
if [ -L "$LINK_HOME_MAC/.config/opencode" ]; then pass; else fail "not a symlink"; fi

current_case="link (macOS): Pi config is not linked"
if [ ! -e "$LINK_HOME_MAC/.pi" ]; then pass; else fail "unexpected ~/.pi"; fi

mkdir -p "$LINK_HOME_MAC/.pi/agent"
ln -s "$REPO_ROOT/.pi/agent/AGENTS.md" "$LINK_HOME_MAC/.pi/agent/AGENTS.md"
(cd "$REPO_ROOT" && PATH="$FAKEBIN:$PATH" HOME="$LINK_HOME_MAC" sh "$LINK_SH" unlink >/dev/null)

current_case="unlink (macOS): OpenCode symlink is removed"
if [ ! -L "$LINK_HOME_MAC/.config/opencode" ]; then pass; else fail "still a symlink"; fi

current_case="unlink (macOS): stale Pi link is removed"
if [ ! -L "$LINK_HOME_MAC/.pi/agent/AGENTS.md" ]; then pass; else fail "still a symlink"; fi

# 既存の実ディレクトリがある場合 link.sh は *.bak.<timestamp> へ退避してから link する
LINK_HOME_CONFLICT="$WORK/link_home_conflict"
mkdir -p "$LINK_HOME_CONFLICT/.codex/hooks"
current_case="link: 実ディレクトリがある場合は退避して link する"
if (cd "$REPO_ROOT" && HOME="$LINK_HOME_CONFLICT" sh "$LINK_SH" >/dev/null 2>&1); then
    pass
else
    fail "expected zero exit"
fi

current_case="link: 実ディレクトリは *.bak.<timestamp> へ退避される"
if ls "$LINK_HOME_CONFLICT/.codex/hooks.bak."* >/dev/null 2>&1; then pass; else fail "no backup created"; fi

current_case="link: 退避後に .codex/hooks は symlink になる"
if [ -L "$LINK_HOME_CONFLICT/.codex/hooks" ]; then pass; else fail "not a symlink"; fi

current_case="link: 既存ディレクトリ配下にネストした symlink を作らない"
if [ ! -L "$LINK_HOME_CONFLICT/.codex/hooks/hooks" ]; then pass; else fail "nested symlink created"; fi

# グローバル ignore は ~/.config/git/ignore へ link し, 旧配置の ~/.gitignore は掃除する
LINK_HOME_GIT="$WORK/link_home_git"
mkdir -p "$LINK_HOME_GIT/.config/git"
echo "local" > "$LINK_HOME_GIT/.config/git/ignore"
ln -s "$REPO_ROOT/_.gitignore" "$LINK_HOME_GIT/.gitignore"
ln -s "$REPO_ROOT/.gitconfig" "$LINK_HOME_GIT/.config/git/config"
(cd "$REPO_ROOT" && HOME="$LINK_HOME_GIT" sh "$LINK_SH" >/dev/null)

current_case="link: ~/.config/git/ignore is a symlink"
if [ -L "$LINK_HOME_GIT/.config/git/ignore" ]; then pass; else fail "not a symlink"; fi

current_case="link: 旧配置を指す ~/.config/git/config は張り直される"
if [ "$LINK_HOME_GIT/.config/git/config" -ef "$REPO_ROOT/.config/git/config" ]; then pass; else fail "not relinked"; fi

current_case="link: 既存の ~/.config/git/ignore は退避される"
if ls "$LINK_HOME_GIT/.config/git/ignore.bak."* >/dev/null 2>&1; then pass; else fail "no backup created"; fi

current_case="link: 旧配置の ~/.gitignore リンクは削除される"
if [ ! -L "$LINK_HOME_GIT/.gitignore" ]; then pass; else fail "still a symlink"; fi

# 利用者が自分で置いた ~/.gitignore には触らない
echo "mine" > "$LINK_HOME_GIT/.gitignore"
(cd "$REPO_ROOT" && HOME="$LINK_HOME_GIT" sh "$LINK_SH" >/dev/null)
current_case="link: 実ファイルの ~/.gitignore は残す"
if [ -f "$LINK_HOME_GIT/.gitignore" ]; then pass; else fail "removed"; fi

# ------------------------------------------------------------------
# 集計
# ------------------------------------------------------------------
echo ""
echo "=========================================="
printf '  passed: %d\n' "$pass_count"
printf '  failed: %d\n' "$fail_count"
echo "=========================================="

if [ "$fail_count" -gt 0 ]; then
    exit 1
fi
exit 0
