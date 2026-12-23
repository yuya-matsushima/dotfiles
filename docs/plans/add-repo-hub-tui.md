# repo-hub TUI 追加計画

**ブランチ**: `feature/repo-hub-tui`

## 目的

Herdr 廃止 (PR #414) で消えた自作 mod `repo-hub` を, Rex の右ペインで動く TUI として作り直す。

## 要件

1. 開いた時点のペインのリポジトリの open issue / PR を一覧できる。
2. sub-issue は親 issue の下に, stack PR は最下層の open PR の下に入れ子で表示する。
3. 選択した issue / PR の詳細を同じペイン内に出し, 本文を Markdown としてレンダリングする。
4. 番号 (`#123`) はクリックで詳細, `cmd` + クリック (OSC 8) でブラウザを開く。
5. `prefix i` で右ペイン (幅 約 33%) を開閉する。`q` でも閉じる。

## 対象外

検索, フラット表示の切り替え, コメントの投稿, 自動更新, hunk 連携, 複数リポジトリの切り替え。

## 設計

### 配置

- `.zsh/bin/repo-hub/repo_hub.py`: 本体。`.zsh` はディレクトリごと link 済みなので `bin/link.sh` の変更は不要。
  起動は `uv run --script ~/.zsh/bin/repo-hub/repo_hub.py`。
- 依存は PEP 723 のインラインメタデータに書き, textual は `8.2.8` に固定する (`requires-python = ">=3.12"`)。
- テストは同じディレクトリの `test_repo_hub.py` (標準の `unittest`)。
- uv は macOS が Homebrew, Omarchy が mise で導入済み。

### データ取得

移植元: `git show 6c00fc5^:.config/herdr-app/mods/repo-hub/main.js`

- `git rev-parse --show-toplevel` → `origin` の URL を解析。だめなら `gh repo view`。
- `gh pr list` / `gh issue list` / `gh api repos/<repo>/stacks?per_page=100` を並行実行し, UI を固めない。
- field 一覧は移植元の `PR_FIELDS` / `ISSUE_FIELDS` を使う。古い gh 向けの `ISSUE_FIELDS_PLAIN` への fallback も残す。
- stacks API の失敗 (404 等) は「stack なし」として扱い, 一覧全体は失敗させない。
- `groupIssues` / `linkPrs` / `groupPrs` / stacks の変換は UI に依存しない純粋関数にする。
  移植元の `on` (リモート実行) は不要。Rex ではプログラム自体がセッションの host で動く。
- 深さ 3 以上の sub-issue も一覧から消さない (移植元と同じくトップに残す)。
- 詳細は選択時に `gh issue view` / `gh pr view` で取得する。

### 画面

- 幅 40 桁程度でも崩れないこと。
- PR / Issues の 2 タブ。行には番号, タイトル, PR は draft / review / checks の状態, stack 位置, sub-issue は進捗 (完了数/全体)。
- closed の sub-issue は薄く表示する。
- 詳細: 番号 + タイトル, 状態, 紐づく issue / PR, stack の全段, sub-issue, 本文 (Markdown), コメント (Markdown)。
- キー: `j`/`k`・矢印で移動, `enter` で詳細, `escape` / `h` で一覧へ, `backspace` で 1 つ前へ, `tab` でタブ切り替え, `o` でブラウザ, `r` で再取得, `q` で終了。
- マウス: クリックは詳細, 番号の `cmd` + クリックはブラウザ。本文中の `#123` も同じ。それ以外のリンクはブラウザで開く。
- 読み込み中, 0 件, git 外, GitHub 以外, gh 未認証をそれぞれ画面に表示し, traceback を出さない。
- タイトル等の外部由来の文字列を Textual の markup として解釈させない。

### ブラウザ

`REX_BLOCK` があれば `rex open <URL>`。リモートの host で動いていても手元の Mac で開く。
なければ macOS は `open`, Linux は `xdg-open`。`http(s)` 以外の URL は開かない。失敗は画面に通知する。

### Rex (`.config/rex/init.lua`)

- action `repo_hub_toggle` を追加し, `prefix i` (未使用) に割り当てる。
- `rex.session.view{}` の `active_window_id` の window だけを見て, label が `repo-hub` の block を探す。
  あれば `rex.call("block.close", { session_id = ..., block_id = ... })`, なければ `rex.session.new_split` で開く。
  label はタブ間で重複するので, label 指定の一発検索は使わない。
- `new_split` は `direction = "horizontal"`, `side = "after"`, `focus = true`。
  **`ratio` は左側 (before) の割合なので `0.67`。**
- `cwd = current_cwd()`, `interactive = true` (`lazygit_float` と同じ理由で PATH を揃える)。
- API のエラー (`nil, err`) は握りつぶさず `error` にする。

### ドキュメント

README の該当箇所に使い方を短く追記する (合う場所がなければ `docs/repo-hub.md`)。

## 検証

- 単体テスト: このリポジトリには open な sub-issue / stack がないため, fixture で入れ子を確認する。
  対象は 2 階層, 3 階層, closed の子, 親が一覧外, 一部 merged の stack, 循環, リモート URL の解析。
- Textual の `run_test()` (Pilot) で, 番号クリック / 行クリック / 幅 40 桁 / markup を含むタイトルを確認する。
- `rex config check` と, 実際の Rex ペインでの開閉・表示。幅が約 33% になるかも確認する
  (Rex の Autobalance splits がオンだと均等割りになる可能性がある)。
