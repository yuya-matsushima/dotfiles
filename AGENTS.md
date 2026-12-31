# Repository Guidelines

このドキュメントは macOS および Linux (Omarchy / Arch) 向け dotfiles リポジトリに貢献する際の指針です。作業前に各セクションを確認し, ローカル環境での検証結果を明記してください。

## リポジトリ概要

これは macOS と Linux (Omarchy) の開発環境用 dotfiles リポジトリです。
Symbolic link を通じて各種ツールやアプリケーションの設定ファイルを管理し, 自動インストールスクリプトを提供しています。
macOS と Linux で設定が本質的に異なるものだけを `omarchy/` 配下に OS 別定義として置き, それ以外は共通の 1 ファイルで管理します。

## Language Instruction
- すべての回答は日本語で記述すること。
- 内部の思考プロセスやメモ, 構成検討は英語で行ってよいが, ユーザー向けレスポンスには含めないこと。
- 特定の言語やツールに対応した回答を求められた場合は, その言語やツールに関する知識を活用して回答してください。

## プロジェクト構成とモジュール整理
- ルートの `Makefile` がセットアップ全体を統括します。利用可能なターゲットは `make help` で確認します。
- `bin/` には POSIX 準拠のシェルスクリプトを配置し, `homebrew.sh` や `link.sh` が初期構築を担当します。Linux は `bin/omarchy.sh` が担当します。
- `bin/link.sh` は `uname` で OS を判定し, Linux では `omarchy/` 配下に同名の OS 別定義があればそちらを優先します。リンク先に実体ファイルがある場合は `*.bak.<timestamp>` へ退避してから symlink します (macOS 専用ターゲットは Linux で skip)。
- なぜ OS 別定義が必要か: macOS の Homebrew / GUI 前提の値 (Ghostty の Command キー, VimR, Hammerspoon 等) は Linux では成立しません。値が本質的に異なる設定だけを `omarchy/` に置き, それ以外は共通化します。
- ランタイム・CLI ツールのバージョンは `.config/mise/config.toml` で宣言的に管理し, `$HOME/.config/mise/config.toml` へ symlink されます。`mise use -g` は symlink 先 (リポジトリ内の config.toml) を書き換えるため, `git status` に差分が出ます。
- UI 設定は `iterm2/`, `KensingtonWorks/`, キーボードレイアウトは `via/` に置きます (いずれも macOS / GUI 前提)。
- 環境変数テンプレートは `envrc.template` にあり, 機密値は Git 管理外のローカル `.envrc` へ記録します。
- `tmp/` や `feature/` は作業用ディレクトリです。生成物や個人設定はコミット対象から除外してください。
- それぞれのツールの設定ファイルは `$HOME` ディレクトリに配置した際のファイル名やディレクトリ構造に基づいて配置されています。
- 例外として `_.gitignore` は Symbolic link 作成時に `.gitignore` としてリンクされます。
- `.gitconfig` は XDG 配置の `$HOME/.config/git/config` へリンクされます (omarchy 既定の git 設定を上書き)。
- Hex (音声入力) の語彙と Global モードの replacements は `hex/vocabulary.json` / `hex/replacements.json` を SSOT とし, symlink せず Hex の CLI で反映します (`settings.json` にはアプリが書き換える状態や API キーが同居するため)。`make hex_sync` で反映 (JSON に無い語彙は削除), `make hex_check` で差分確認, `make hex_export` で Hex 側の編集をリポジトリへ書き戻します。いずれも Hex の起動が必要です。

## ビルド・テスト・開発コマンド
- `make help` : サポートされるターゲットと概要を一覧表示します。
- `make setup` : 本機用フルセットアップ (Homebrew, アプリ, シンボリックリンク, mise 一式) を実行します。
- `make setup_develop` : 開発機向けの軽量構成を導入します。
- `make omarchy` : Linux (Omarchy / Arch) 向けにパッケージ導入・zsh 化・シンボリックリンクを実行します。
- `make link` / `make unlink` : `$HOME` 配下へシンボリックリンクを張る／解除します。
- `make mise_upgrade` : mise 管理のツールを最新化します。(`--bump` は `node = "lts"` を LTS でない最新版に書き換えるため使いません)

## Skill の利用
- コミットや PR 作成などの操作では, 利用可能な skill を優先的に使用してください。
- 手動の git コマンド直接実行は避け, skill が提供するフローに従ってください。
- user scope の skill は `.config/skills/skills.json` を SSOT とします。`mise run gh-skills` で宣言どおりに install / 更新, `mise run gh-skills:check` で差分確認, `mise run gh-skills:prune` で宣言外の gh 管理 skill を削除, `mise run gh-skills:force` で状態に関係なく再 install します。`gh skill install -g` で個別に入れた skill は宣言に追加してください。
- skill 管理の mise タスクはグローバル設定 (`~/.config/mise/config.toml`) に置いているため, dotfiles リポジトリ外 (`$HOME` 等) からでも実行できます。manifest と script は `make link` で `~/.config/skills/` に link されます。

## コーディングスタイルと命名規則
- スクリプトは `/bin/sh` シバンと `set -e` を基本とし, 四スペースインデントを推奨します。
- ファイル名は小文字 + アンダースコアで統一し, コマンド名は動作を端的に表す (例: `mac.sh`, `link.sh`) ようにします。
- シンボリックリンク時のリネームが必要な場合は `_.gitignore` のように先頭アンダースコアで表現し, リンク後の実ファイル名を推測しやすくします。

## テスト方針
- 新規スクリプトは `sh -n bin/<script>.sh` で文法チェックし, `make <target>` による実行検証を行います。
- 設定ファイル変更後は `make link` で再リンクし, `source ~/.zshrc` や iTerm2 プロファイル再読み込みなど対象ツールで動作確認します。
- 可能であれば `shellcheck` を走らせ, 手動検証が必要な場合は PR に再現手順と結果を添えてください。
- `shellcheck` はリポジトリ直下の `mise.toml` で導入します (リポジトリ内でのみ有効)。グローバルの `.config/mise/config.toml` には追加しないでください。

## 設定ファイル変更時の注意点
- 設定ファイルを変更した場合, そのツールの設定として問題ないか必ず確認してください。
  - 例えば `.zshrc` の場合 zsh 上で `source ~/.zshrc` を実行しエラーがないことを確認する必要があります。

## ローカル設定ファイル

マシン固有の設定や dotfiles リポジトリで管理したくない設定は, ローカル設定ファイルで管理できます。

### Vim

`~/.vimrc_local` を作成すると, `.vimrc` の読み込み後に自動的に source されます。

```vim
" 例: マシン固有のキーマップ
nnoremap <leader>local :echo "Local setting"<CR>
```

### Neovim

`~/.nvim_local.lua` を作成すると, `init.lua` の読み込み後に自動的に実行されます。

```lua
-- 例: オプションの上書き
local opt = vim.opt
opt.number = false

-- 例: カスタムキーマップ
local map = vim.keymap.set
map('n', '<leader>local', ':echo "Local setting"<CR>', { noremap = true })

-- 例: オートコマンド
local autocmd = vim.api.nvim_create_autocmd
autocmd('BufWritePre', {
  pattern = '*.custom',
  callback = function()
    -- カスタム処理
  end,
})
```

**注意事項**:
- これらのファイルはローカル環境専用であり, git 管理対象外です
- `.nvim_local.lua` は Lua 構文で記述する必要があります (VimScript は使用できません)
- プラグインの追加は lazy.nvim の仕組み上困難です (既存プラグインの設定上書きは可能)

### VimR

`~/.ginit_local.vim` を作成すると, `ginit.vim` の読み込み後に自動的に source されます。

```vim
" 例: VimR 固有のフォント設定
VimRSetFontAndSize "SF Mono", 16
VimRSetLinespacing 1.2
```

**注意事項**:
- VimR は Neovim の GUI クライアントのため, `~/.config/nvim/init.lua` の設定を共有します
- `ginit.vim` は VimScript で記述する必要があります (Lua は使用できません)
- VimR 固有のコマンドは `VimRSetFontAndSize` と `VimRSetLinespacing` のみです

### Git

`~/.config/git/local` を作成すると, `.gitconfig` の末尾で自動的に読み込まれます。ディレクトリごとにアカウントを切り替える場合は, ここに `includeIf` を記述します。

```gitconfig
# 例: ~/Project/Example/ 配下だけ別の設定を読み込む
[includeIf "gitdir:~/Project/Example/"]
	path = ~/.config/git/example
```

**注意事項**:
- `local` と, そこから読み込むファイルは git 管理対象外です。`$HOME/.config/git/` に直接作成し, リポジトリには追加しないでください
- このリポジトリは公開されているため, 取引先の名前やメールアドレスをファイル, ブランチ名, コミットメッセージ, PR に書かないでください

## コミットとプルリクエスト指針
- ブランチは用途別に `feature/<slug>`, `fix/<slug>`, `docs/<slug>`, `refactor/<slug>` を使用します。
- コミットメッセージは履歴に倣い `feat:` や `fix:` などの種別プレフィックスを付け, 必要に応じてチケット番号を `(例: feat: add new fzf helpers (#42))` の形式で追記します。
- 1 行目は 50 文字以内に収め, 詳細は箇条書きで記述します。英語／日本語いずれも可ですが統一性を意識してください。
- PR ではセットアップや検証手順を明記し, 関連 Issue, UI 変更時のスクリーンショットやログを添付します。
- PR 作成時は以下のコマンドを利用できます。

```bash
gh pr create --title "タイトル" --body "本文" --assignee @me
```

## Git 運用ルール
- main ブランチへの直接 push は禁止
- **コードや設定ファイルに変更を加える前に, 必ず適切なブランチを作成すること** (main 上での変更開始は禁止)
- 機能追加の場合には `feature/${branch_name}` ブランチを作成
- バグ修正の場合には `fix/${branch_name}` ブランチを作成
- ドキュメント更新の場合には `docs/${branch_name}` ブランチを作成
- リファクタリングの場合には `refactor/${branch_name}` ブランチを作成

## 開発フロー
1. main ブランチから新しいブランチを作成
2. 変更を実施
3. Pull Request を作成
4. レビュー完了後に main ブランチへマージ

## セキュリティと設定のヒント
- トークンや生成ファイルをコミットしないでください。秘密情報はローカル `.envrc` または未追跡ディレクトリで管理します。
- インストーラースクリプトの外部ダウンロードはバージョン固定を検討し, ブートストラップの再現性を保ってください。
