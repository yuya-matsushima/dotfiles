# 進捗ボード (progress-board) 追加計画

**ブランチ**: `feature/progress-board`

## 目的

複数のコーディングエージェントを並行して動かしているときに, 「何を任せて, どれが終わり, どれが自分待ちか」を
会話をさかのぼらずに把握する。Claude Code の mod
[status-board](https://github.com/HolyGrail/claude-mods/blob/main/plugins/status-board/README.ja.md)
を参考に, Rex の右ペインで動く TUI として作る。

## 要件

1. フォーカス中のペインと同じプロジェクトの Claude Code / Codex / OpenCode を一覧する。
   ほかの window とセッション, worktree も含め, 同じ window のものを先に並べる。
2. 稼働状態 (あなた待ち / 作業中 / 完了 / 待機) と, 直近の指示を出す。
3. 選ぶと, 委譲した subagent, 指示の履歴, PR を出す。孫以下の subagent は件数にまとめる。
4. 会話から「作業の地図」(あなたの番, 目的, ステップ, 未解決の問い, 今も有効な方針) を作り, 応答が終わる
   たびに更新する。調査・検討・実装のどれでも同じ枠を使う。数は総数が決まっているときだけ出す。
5. `prefix a` か `ctrl+shift+a` で開閉する。

`/clear` や `/resume` で会話が変わったら, ボードも新しい会話に切り替わる。

## 対象外

tmux の中のエージェント, 別 host のエージェント, Pi などほかのエージェント。

## ペインと会話の対応付け

`rex block call -b <block> process` の `foreground.pid` を起点にする (2026-12-23 に Linux で実測)。

| | 会話 ID | 会話の記録 |
| --- | --- | --- |
| Claude | `~/.claude/sessions/<pid>.json` | `~/.claude/projects/*/<ID>.jsonl` と `<ID>/subagents/` |
| Codex | `~/.codex/thread-writer-locks/<ID>.lock` を持つ pid (Linux は `/proc/locks`, macOS は `lsof`) | `~/.codex/state_5.sqlite` と rollout の JSONL |
| OpenCode | TUI plugin が `~/.local/state/progress-board/opencode/<block>.json` に書く | `~/.local/share/opencode/opencode.db` |

- OpenCode は会話を共有サーバーが持つため, pid からは引けない。
- Codex はプロセスの cwd も環境変数も読めない。cwd は起動元のシェルか会話の記録で補う。
- 稼働状態は Rex の `program_status` (OSC 7501) を使う。3 つとも同じ形式で報告する。
- プロジェクトは `git rev-parse --git-common-dir` で同一視する。

## 記録を読むときの注意

- Claude の人の指示は `origin.kind == "human"` の `user` 行。作業中に送った指示は
  `attachment` (`queued_command`) に残るので, 両方を読む。
- subagent の完了通知は, 配下の作業が残っていても `completed` になる。通知は使わず, `meta.json` の
  `finished` と配下の状態から「配下の完了待ち」を分ける。
- 完了の記録がなく 10 分以上書き込みがない subagent は「終了の記録なし」とする。
- Workflow の subagent は実行ごとに 1 行にまとめる。
- JSONL は 40MB を超えることがあるので, 2 回目以降は差分だけを読む。

## 作業の地図

- 前回の地図と増えた会話だけを渡す。返答から抜けたステップは前回のまま残し, 題も変えない。
- 「あなたの番」は, 引用が最後の返答に実在するかを照合し, 会話が進んだら消す。
- モデルは `config.toml` で指定する。うっかり変わると困るので, 画面や環境変数では切り替えず, 変更が
  `git diff` に出るようにする。
- 既定は Sonnet。Haiku と Codex の `gpt-6.2-sol` も使い, OpenCode の `gpt-6-luna` は例外的に使う。
  2026-12-23 に実際の会話 14 件で試し, 「あなたの番」の有無の判定は Sonnet と Haiku で一致した。1 回の費用は Sonnet が約 $0.03〜0.06,
  Haiku が約 $0.002〜0.006。OpenCode は DeepSeek 以外の安い 8 モデルを作り物の会話 3 場面で比べ, 判定が
  正しいもののうち速くて安いものを選んだ (Codex も同じ 3 場面だけで確認)。
- 記録の中の文章に釣られて操作しないよう, 道具を外して呼ぶ。Claude は `--tools ""`, OpenCode はすべて断る
  専用の agent。Codex はまとめて外す指定がないので機能を個別に止め, read-only の sandbox で動かす。
- 履歴を残さない。OpenCode にはその指定がないので, 自分で決めた ID で会話を作り, 終わったら消す。

### 今後

1. 事実での裏付け: 単一 Issue, 複数 Issue の並列, umbrella を, GitHub の Issue と PR の状態で確かめる。
   umbrella の作業ブランチに向けた PR は Issue の `closedByPullRequestsReferences` に出ないので,
   `gh pr list --base <作業ブランチ>` と本文の `Closes #番号` で対応付ける。
2. 判断の補足: キーを押したときだけ, コードや Issue を調べて「どんな場面の話か」を補う。

## 構成

- `.zsh/bin/progress-board/agents.py`: 読み取り (UI に依存しない)
- `.zsh/bin/progress-board/progress_board.py`: Textual の画面
- `.zsh/bin/progress-board/config.toml`: 使うモデル
- `.zsh/bin/progress-board/worklog.py`: 作業の地図の生成と検査, モデルの呼び出し
- `.zsh/bin/progress-board/test_progress_board.py`: テスト
- `.config/opencode/plugins/progress-board/`: 会話 ID を書き出す TUI plugin
- `.config/rex/init.lua`: `progress_board_toggle`。開閉の処理は repo-hub と共用する

## 検証

- 単体テスト: 3 種の記録の読み取り, subagent の状態, Pilot での画面操作。
- 実機: 3 種を Rex のペインで動かし, 一覧・詳細・地図・開閉を確認する。
- 未検証: macOS (`lsof` で Codex のロックの所有者が取れるか)。
