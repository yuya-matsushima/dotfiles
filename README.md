## dotfiles

このリポジトリは Yuya MATSUSHIMA の個人用 dotfiles を管理しています。
macOS と Linux (Omarchy / Arch) の両方の開発環境構築や設定の自動化を目的としています。

macOS と Linux で設定が本質的に異なるものだけを `omarchy/` 配下に OS 別定義として
置き、それ以外は共通の 1 ファイルで管理します (`bin/link.sh` が `uname` で解決)。

## コーディングスタイル

- ターミナルアプリは Ghostty がメインで、Alacritty から移行中です。
- Zsh 上で Tmux を使って作業します。
- CLI 上でもリッチな配色より、シンプルで見やすい表示を好みます。
- テキストエディタは Neovim をメインに使用し、互換性のため Vim 設定も保持しています。
- Vim キーバインドを多用します (Zsh, Tmux, Neovim など)。
- よく使うアプリケーションには Hammerspoon でキーボードショートカットを割り当てています。
- 旧来のコマンドは eza や dexide のような Rust 製アプリへ置き換える方針で、メリットがある場合は新しいツールを積極的に採用します。

## セットアップ

```sh
# for Main Machine (macOS)
make setup

# for Dev Machine (macOS)
make setup_develop

# for Linux (Omarchy / Arch)
make omarchy
```

`make omarchy` は CLI ツールの導入とログインシェルの zsh 化を行い、その後
`make link` を実行します。既に実体ファイルがある設定は `*.bak.<timestamp>` へ
退避してから symlink します。

Omarchy のシェルプラグインは `omarchy/plugins.txt` で宣言し, `make omarchy`
または `make omarchy_plugins` で導入・有効化します (OpenCode Go の使用量,
Lock Screen Explorer, KeyCastr 代替の Keystrokes など)。

Rex (AI エージェント向けターミナル) は `make omarchy_rex` で導入し, `rex server install`
でこのマシンを SSH 経由のリモートホストとして使えるようにします (`make omarchy` に含まれます)。

詳細 (zsh 導入・`chsh` の注意点・OS 別オーバーレイ) は [docs/omarchy.md](docs/omarchy.md) を参照してください。

### Rex の repo-hub (PR / Issue ペイン)

Rex で `prefix i` (`ctrl+e` → `i`) を押すと, フォーカス中のペインのリポジトリの
open な PR / Issue が右ペイン (幅 40%) に開きます。もう一度押すか `q` で閉じます。
sub-issue は親の下に, stack PR は最下層の open PR の下に並びます。
一覧には PR の作成者と担当者, 詳細にはレビュアーと状況も表示します。

| 操作 | 内容 |
| --- | --- |
| `j` / `k`, 矢印 | 移動 (詳細ではスクロール) |
| `gg` / `G` | 先頭 / 末尾へ移動 |
| `enter`, 行クリック (番号も含む) | 詳細を表示 |
| `escape` (詳細), `← 一覧` クリック | 一覧に戻る |
| `backspace`, `← #番号` クリック | 1 つ前の詳細に戻る (なければ一覧) |
| `h` / `l`, 左右の矢印 (一覧), `tab` | PR / Issues の切り替え |
| 本文のファイル (`path/to/file.md`) のリンクをクリック | 同じペインで GitHub の既定ブランチの内容を表示 |
| 番号やファイルを `cmd` + クリック, `o` | ブラウザで開く |
| それ以外の URL のリンクをクリック | ブラウザで開く |
| 詳細の中の Issue / PR 番号クリック | 同じペインで詳細を開く |
| `r` | 再取得 (自動更新はしません) |
| `q` | 閉じる |

`uv` と認証済みの `gh` が必要です。実装は `.zsh/bin/repo-hub/`, テストは
`uv run --script .zsh/bin/repo-hub/test_repo_hub.py` で実行します。

### kwsk-board (コーディングエージェントの進捗ボード)

Rex で `prefix a` (`ctrl+e` → `a`) を押すと, フォーカス中のペインと同じプロジェクトで動いている
Claude Code / Codex / OpenCode が右ペイン (幅 40%) に並びます。もう一度押すか `q` で閉じます。
ほかの window や Rex のセッション, 同じリポジトリの worktree で動いているものも含みます。
3 秒ごとに自動で更新します。開いたときに 1 つしかなければ, 一覧を飛ばして詳細を表示します。

| 操作 | 内容 |
| --- | --- |
| `j` / `k`, 矢印 | 移動 (詳細ではスクロール) |
| `gg` / `G` | 先頭 / 末尾へ移動 |
| `enter`, 行クリック | 詳細 (進捗, 委譲した作業, 指示の履歴, PR) を表示 |
| `escape` / `backspace`, `← 一覧` クリック | 一覧に戻る |
| ステップ / 指示の履歴の行をクリック, `tab` で選んで `enter` | ステップの結果, 指示と返答の全文を開閉 |
| 上の 2 つの見出しで同じ操作 | そのブロックをまとめて開閉 |
| `r` | 更新 (一覧では一覧, 詳細では進捗) |
| `q` | 閉じる |

- 進捗には「あなたの番 / 目的 / ステップ / 未解決の問い / 今も有効な方針」を出します。会話からの推定なので,
  根拠にした指示の番号を `[3]` のように添えます。調査や検討など, Issue のない作業でも使えます。
- ボードを開いている間, 応答が終わるたびに更新し, 使ったトークン数を表示します。ステップの数 (`3/5`) は,
  総数が決まっている作業だけに出します。
- 使うモデルは `.zshrc` の `KWSK_BOARD_MODEL` で指定します (既定は `claude/sonnet`)。マシンごとに変えるときは
  `~/.zshrc_local` で上書きします。ボードを開き直すと反映されます。
- **会話の内容は, 選んだサービスに送られます。** 別のエージェントの会話も同じです。
- 進捗は `~/.local/state/kwsk-board/maps/` に保存し, 30 日更新がなければ消します。
- OpenCode の会話は `.config/opencode/plugins/kwsk-board` が書き出す ID で特定します。
- tmux の中で動いているエージェントは対象外です。
- 会話の記録は各エージェントの内部ファイルから読むため, 更新で読めなくなることがあります。

`uv` が必要です。実装は `.zsh/bin/kwsk-board/`, テストは
`uv run --script .zsh/bin/kwsk-board/test_kwsk_board.py` で実行します。

### Rex の通知に内容を表示する

Claude Code の完了, Codex の状態報告, OpenCode の質問には内容が無く, Rex の通知はセッション名や固定文だけになります。
OpenCode は完了を報告しません。
応答の内容も表示するため, 次の方法で本文付きの通知を送ります。

- Claude Code: Stop hook の `.claude/hooks/notify-rex.sh` が応答の冒頭を送ります (`make agent_hooks` で登録)。
- Codex: `~/.codex/config.toml` の `[tui]` に `notification_method = "osc9"` を設定します。
- OpenCode: `.config/opencode/plugins/notify-rex` が完了時に応答の冒頭を, 質問時に質問文を送ります。
  Rex の中では `.zshrc` が `OPENTUI_NOTIFICATION_PROTOCOL` を設定します。

Rex の Settings > Notifications では, System Notifications の Terminal notifications をオンにし,
Program Activity の Done は通知だけをオフにします (名前だけの完了通知と重なるため)。

## コーディングエージェントの共通設定例

Claude Code と Codex は、認証・端末固有パス・プロジェクト履歴などを実設定に
保持するため、設定ファイル全体を symlink しません。dotfiles では、別環境でも
利用できる共通部分だけを次の設定例として管理します。

- `.claude/settings.example.json`
- `.codex/config.example.toml`
- `.codex/hooks.example.json`

これらは `bin/link.sh` の対象外です。ホストの `~/.claude/settings.json` と
`~/.codex/config.toml` は各マシンの実ファイルとして維持します。hooks や
statusline のように端末固有情報を含まない既存設定は、従来どおり symlink します。
OpenCode は macOS と Linux の両方で使い, 共通設定 (`.config/opencode`) を
どちらでも symlink します。macOS では mise (`npm:@opencode/cli`) で導入します。

Pi も Linux でのみ使います。`~/.pi/agent` 全体は symlink せず、認証 (`auth.json`)、
セッション (`sessions/`)、導入済みパッケージ (`npm/`) は端末固有のため各マシンの実
ファイルとして維持し、共通部分だけを symlink します。Pi を使わない macOS では
これらも link しません。

- `.pi/agent/settings.json` (既定プロバイダー/モデル, `theme`, `packages`。Pi は Linux 専用のため `omarchy/` との二重管理はしない)
- `.pi/agent/keybindings.json` (`pi-vim` 用のキーバインド)
- `.pi/agent/AGENTS.md` (グローバル指示。日本語で回答する方針など)
- `.pi/agent/extensions/notify-sound.ts` (承認待ちの通知音)
- `.pi/agent/extensions/guard-force-push.ts` (共有ロジックを使う force-push ガード)
- `.pi/agent/extensions/pi-permission-system/config.json` (権限ポリシー)

`pi` 本体は Linux では Omarchy の `/etc/mise/conf.d/omarchy-tools.toml` が管理します
(`omarchy/.config/mise/config.toml` には書かない。macOS では使いません)。
認証は `OPENCODE_API_KEY` 環境変数か、`pi` 内の `/login` で設定します。
`OPENCODE_API_KEY` は `.zsh/credentials.zsh` を source する対話シェルでのみ設定されるため,
ランチャーなど環境を引き継がない起動経路では見えないことがあります。
`settings.json` の `packages` で宣言した拡張 (`pi-vim`, `pi-web-search`,
`pi-mcp-adapter` など) は初回起動時に自動導入されます。権限まわり
(`@gotgenes/pi-permission-system`, `cc-safety-net`) は供給網リスクを抑えるため
バージョンを固定しています。

`pi-code` は内包する subagent / plan-mode / MCP flag / web search に加え, Claude Code の
hooks と MCP も既存拡張 (`pi-subagents` / `@narumitw/pi-plan-mode` / `pi-mcp-adapter` /
`pi-web-search` / `notify-sound.ts`) と衝突するため,
`packages` の object 形式で該当 extension だけ除外して読み込みます。hooks を除外しないと,
通知音が二重に鳴ります。
`pi-web-access` は `pi-web-search` と `web_search` が重複するため導入しません。

通知音は `make agent_hooks` の対象に含まれます。Pi 側は
`~/.pi/agent/extensions/*.ts` が自動で読み込まれるため、登録作業は不要です。
