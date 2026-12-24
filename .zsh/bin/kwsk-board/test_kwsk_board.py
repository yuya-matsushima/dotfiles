# /// script
# requires-python = ">=3.12"
# dependencies = ["textual==8.2.8"]
# ///
"""進捗ボードのテスト。実行: uv run --script test_kwsk_board.py"""

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agents  # noqa: E402
import kwsk_board as pb  # noqa: E402
import worklog  # noqa: E402
from agents import Agent, Reader, Sub, Talk, Turn  # noqa: E402
from rich.style import Style  # noqa: E402
from textual.widgets import ListView, Static  # noqa: E402

AT = "2026-12-23T10:00:00.000Z"


def human(text, **extra):
    return {"type": "user", "origin": {"kind": "human"}, "timestamp": AT, "message": {"content": text}, **extra}


def says(*blocks):
    return {"type": "assistant", "timestamp": AT, "message": {"content": list(blocks)}}


def said(text):
    return says({"type": "text", "text": text})


def dump(path, rows, mode="w"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, mode) as f:
        f.writelines(json.dumps(row) + "\n" for row in rows)


class TempCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)


class ClaudeTest(TempCase):
    def talk(self, *rows):
        path = self.dir / "s.jsonl"
        dump(path, rows)
        return agents.ClaudeTalk(str(path))

    def test_only_human_input_becomes_a_turn(self):
        talk = self.talk(
            human("最初の指示<system-reminder>x</system-reminder>"),
            said("途中"),
            said("最後の返答"),
            {**human("通知"), "origin": {"kind": "task-notification"}},
            {**human("報告"), "origin": {"kind": "peer"}},
            human("meta", isMeta=True),
            human("子", isSidechain=True),
        ).update()
        self.assertEqual([(t.text, t.reply) for t in talk.turns], [("最初の指示", "最後の返答")])

    def test_message_sent_while_working(self):
        queued = {"type": "queued_command", "prompt": "追加の指示", "origin": {"kind": "human"}}
        note = {"type": "queued_command", "prompt": "通知", "origin": {"kind": "task-notification"}}
        talk = self.talk(
            human("a"),
            {"type": "attachment", "timestamp": AT, "attachment": queued},
            {"type": "attachment", "timestamp": AT, "attachment": note},
        ).update()
        self.assertEqual([t.text for t in talk.turns], ["a", "追加の指示"])

    def test_question_is_pending_until_answered(self):
        ask = {"type": "tool_use", "id": "q", "name": "AskUserQuestion", "input": {"questions": [{"question": "どちら?"}]}}
        reader = self.talk(human("a"), says(ask))
        self.assertEqual(reader.update().questions, ["どちら?"])
        answer = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "q"}]}}
        dump(self.dir / "s.jsonl", [answer], "a")
        self.assertEqual(reader.update().questions, [])

    def test_incomplete_line_is_read_next_time(self):
        reader = self.talk(human("a"))
        line = json.dumps(human("b")) + "\n"
        with open(self.dir / "s.jsonl", "a") as f:
            f.write(line[:20])
        self.assertEqual(len(reader.update().turns), 1)
        with open(self.dir / "s.jsonl", "a") as f:
            f.write(line[20:])
        self.assertEqual([t.text for t in reader.update().turns], ["a", "b"])

    def test_rewritten_file_is_read_again(self):
        path = self.dir / "a.jsonl"
        dump(path, [human("古い指示"), said("古い返答")])
        talk = agents.ClaudeTalk(path)
        talk.update()
        dump(path, [human("新")])
        self.assertEqual([t.text for t in talk.update().turns], ["新"])

    def test_slash_command_and_pr(self):
        link = {"type": "pr-link", "prNumber": 3, "prUrl": "https://github.com/o/r/pull/3"}
        talk = self.talk(
            human("<command-name>/commit</command-name><command-args>--auto</command-args>"), link, link
        ).update()
        self.assertEqual(talk.turns[0].text, "/commit --auto")
        self.assertEqual(talk.prs, {"https://github.com/o/r/pull/3": "#3"})

    def sub(self, key, parent=None, finished=False, age=0, where="", **extra):
        base = self.dir / "s/subagents" / where / f"agent-{key}"
        meta = {"description": key, "agentType": "t", **extra}
        if parent:
            meta["parentAgentId"] = parent
        if finished:
            meta["finished"] = True
        dump(base.with_suffix(".meta.json"), [meta])
        dump(base.with_suffix(".jsonl"), [{}])
        os.utime(base.with_suffix(".jsonl"), (time.time() - age,) * 2)

    def test_subagent_states(self):
        self.sub("done", finished=True)
        self.sub("run")
        self.sub("lost", age=agents.SUB_ALIVE * 2)
        self.sub("wait", finished=True)
        self.sub("kid", parent="wait", finished=True)
        self.sub("grandkid", parent="kid")
        for i in range(3):
            self.sub(f"w{i}", where="workflows/wf_1", inWorkflowRun=True, finished=True)
        subs = {s.name: (s.state, s.nested) for s in self.talk(human("a")).update().subs}
        self.assertEqual(
            subs,
            {"done": ("done", 0), "run": ("running", 0), "lost": ("lost", 0), "wait": ("waiting", 2), "wf_1": ("done", 3)},
        )


class CodexTest(TempCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(agents, "CODEX_DIR", self.dir)
        patch.start()
        self.addCleanup(patch.stop)
        self.db = sqlite3.connect(self.dir / "state_5.sqlite")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            create table threads (id, rollout_path, cwd, title, name, agent_path, agent_nickname, agent_role);
            create table thread_spawn_edges (parent_thread_id, child_thread_id, status);
        """)

    def thread(self, key, *events, parent=None):
        path = self.dir / f"{key}.jsonl"
        dump(path, [{"type": "event_msg", "timestamp": AT, "payload": e} for e in events])
        self.db.execute("insert into threads values (?,?,?,?,?,?,?,?)", (key, str(path), "/w", f"{key} title\nx", None, f"/root/{key}", "nick", None))
        if parent:
            self.db.execute("insert into thread_spawn_edges values (?,?,'open')", (parent, key))
        self.db.commit()

    @staticmethod
    def item(kind, text):
        return {"type": "item_completed", "item": {"type": kind, "content": [{"type": "text", "text": text}]}}

    def test_turns_and_subagents(self):
        self.thread("root", self.item("UserMessage", "指示"), self.item("AgentMessage", "返答"))
        self.thread("kid", {"type": "task_started"}, {"type": "task_complete"}, parent="root")
        self.thread("grandkid", {"type": "task_started"}, parent="kid")
        agent = Agent("b", "w", "Codex", 1)
        # subagent の会話も同じ pid がロックを持つ
        Reader().fill(agent, {1: ["kid", "root"]})
        self.assertEqual((agent.note, agent.session_id, agent.cwd), ("", "root", "/w"))
        self.assertEqual(agent.talk.title, "root title")
        self.assertEqual([(t.text, t.reply) for t in agent.talk.turns], [("指示", "返答")])
        self.assertEqual(agent.talk.subs, [Sub("kid", "", "waiting", 1)])

    def test_before_first_input(self):
        agent = Agent("b", "w", "Codex", 1)
        Reader().fill(agent, {1: ["new"]})
        self.assertEqual((agent.session_id, agent.note), ("new", "まだ入力がありません"))

    def test_shared_server_thread_by_title(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.execute("create table threads (id, cwd, title, name)")
        db.execute("create table thread_spawn_edges (child_thread_id)")
        db.executemany(
            "insert into threads values (?, ?, ?, ?)",
            [
                ("one", "/r", "最初の指示", "三を返して"),
                ("two", "/r", "Run the shell command and explain", None),
                ("far", "/other", "x", "三を返して"),
                ("kid", "/r", "x", "三を返して"),
                ("same1", "/r", "x", "同じ名前"),
                ("same2", "/r", "x", "同じ名前"),
            ],
        )
        db.execute("insert into thread_spawn_edges values ('kid')")
        held = ["one", "two", "far", "kid", "same1", "same2"]
        for title, ids, expected in (
            ("三を返して | r", held, ["one"]),
            ("⠋ 三を返して | r", held, ["one"]),
            ("⠧ Run the shell com... | r", held, ["two"]),
            ("[ ! ] Action Required | 三を返して | r", held, ["one"]),
            ("[ . ] Action Required | Run the shell com... | r", held, ["two"]),
            ("三を返して | r", ["two"], []),  # 開いていない会話
            ("同じ名前 | r", held, []),
            ("... | r", held, []),
            ("r", held, []),  # 入力前
            ("", held, []),
        ):
            pane = Agent("b", "w", "Codex", 1, cwd="/r", pane_title=title)
            with self.subTest(title=title):
                self.assertEqual(agents.codex_by_title(db, pane, ids), expected)
        db.close()

    @unittest.skipUnless(sys.platform.startswith("linux"), "/proc/locks")
    def test_lock_owner(self):
        import fcntl

        (self.dir / "thread-writer-locks").mkdir()
        for name in ("held", "free"):
            (self.dir / f"thread-writer-locks/{name}.lock").touch()
        with open(self.dir / "thread-writer-locks/held.lock") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            self.assertEqual(agents.codex_threads(), {os.getpid(): ["held"]})


class OpenCodeTest(TempCase):
    def setUp(self):
        super().setUp()
        for name, value in (("OPENCODE_DB", self.dir / "o.db"), ("STATE_DIR", self.dir)):
            patch = mock.patch.object(agents, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        db = sqlite3.connect(self.dir / "o.db")
        db.executescript("""
            create table session_v2 (id, parent_id, title, agent, time_updated, time_busy, time_idle, idle_outcome);
            create table session_message (id, session_id, type, seq, time_created, time_updated, data);
            create table session_part (message_id, session_id, ordinal, type, data);
            insert into session_v2 values ('s', null, '題', 'build', 1, 1, 2, 'succeeded');
            insert into session_v2 values ('k', 's', '子', 'explore', 1, 5, 2, null);
            insert into session_v2 values ('f', 's', '失敗', 'explore', 0, 1, 2, 'failed');
            insert into session_message values ('m1', 's', 'user', 1, 1000, 1, '{"text":"指示"}');
            insert into session_message values ('m2', 's', 'assistant', 2, 2000, 1, '{}');
            insert into session_part values ('m2', 's', 0, 'reasoning', '{"text":"考え"}');
            insert into session_part values ('m2', 's', 1, 'text', '{"text":"返答"}');
        """)
        db.close()

    def fill(self, link):
        (self.dir / "opencode").mkdir(exist_ok=True)
        (self.dir / "opencode/b.json").write_text(json.dumps(link))
        agent = Agent("block:b", "w", "OpenCode", 1)
        Reader().fill(agent, {})
        return agent

    def test_linked_session(self):
        agent = self.fill({"pid": 1, "sessionID": "s"})
        self.assertEqual((agent.note, agent.talk.title), ("", "題"))
        self.assertEqual(agent.talk.turns, [Turn(1.0, "指示", "返答")])
        self.assertEqual([(s.name, s.state) for s in agent.talk.subs], [("子", "running"), ("失敗", "failed")])

    def test_stale_link_is_ignored(self):
        self.assertIn("特定できません", self.fill({"pid": 2, "sessionID": "s"}).note)
        self.assertEqual(self.fill({"pid": 1, "sessionID": None}).note, "まだ入力がありません")


class ScanTest(TempCase):
    def git(self, *args):
        ident = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", *ident, *args], check=True, capture_output=True)

    def test_status_of_front_process(self):
        records = [
            {"state": "done", "app": "claude-code", "owner": {"pid": 1}},
            {"state": "working", "app": "claude-code", "msg": "m", "owner": {"pid": 1}},
            {"state": "blocked", "app": "codex", "owner": {"pid": 2}},
        ]
        self.assertEqual(agents.pick_status(records, 1), ("claude-code", "working", "m"))
        self.assertEqual(agents.pick_status(records, 9), ("", "idle", ""))

    def test_same_project_including_worktree(self):
        repo, tree, other = self.dir / "repo", self.dir / "tree", self.dir / "other"
        for path in (repo, other):
            self.git("init", str(path))
        self.git("-C", str(repo), "commit", "--allow-empty", "-m", "x")
        self.git("-C", str(repo), "worktree", "add", str(tree))
        procs = {
            "a": {"foreground": {"pid": 1, "name": "claude", "cwd": str(tree)}},
            "b": {"foreground": {"pid": 2, "name": "opencode.exe", "cwd": str(repo)}},
            "c": {"foreground": {"pid": 3, "name": "claude", "cwd": str(other)}},
            "d": {"foreground": {"pid": 4, "name": "zsh", "cwd": str(repo)}},
            "e": {"foreground": {"pid": 5, "name": "claude", "cwd": str(repo)}},
            "f": {"foreground": {"pid": 6, "name": "claude", "cwd": str(repo)}},
        }
        windows = {"a": "w2", "e": "w1", "f": "w3"}
        blocks = [
            {"block_id": k, "window_id": windows.get(k, "w1"), "host_id": "far" if k == "e" else "h"}
            for k in [*procs, "me"]
        ]

        def rex(*args):
            if args[0] == "ls":
                return {"sessions": [{"session_id": "s"}, {"session_id": "s2"}]}
            if args[1] == "list":
                return {"blocks": [b for b in blocks if (b["block_id"] == "f") == (args[3] == "s2")]}
            options = dict(zip(args[2:6:2], args[3:7:2]))
            block, method = options["-b"], args[-1]
            # 本物と同じく, 別セッションのペインは -s がないと見つからない
            if block == "f" and options.get("-s") != "f":
                raise agents.RexError("not found")
            return procs[block] if method == "process" else {"records": []}

        with mock.patch.object(agents, "rex", rex), mock.patch.object(Reader, "fill"):
            scanner = agents.Scanner(str(repo), "me")
            found = scanner.scan()
        self.assertEqual(scanner.name, "repo")
        self.assertEqual([(a.block_id, a.kind, a.here) for a in found], [("b", "OpenCode", True), ("a", "Claude", False), ("f", "Claude", False)])
        self.assertEqual(pb.tree_tag(found[1], scanner.root), " [tree]")


class WrapTest(unittest.TestCase):
    def lines(self, text, width):
        cuts = [0, *pb.wrap_offsets(text, width), len(text)]
        rows = [text[a:b] for a, b in zip(cuts, cuts[1:])]
        self.assertEqual("".join(rows), text)
        for row in rows:
            self.assertLessEqual(pb.cell_len(row.rstrip()), width, row)
        return rows

    def test_japanese_fills_the_line(self):
        rows = self.lines("現在進めている pr の内容、コメントを確認し作業を引き継いでください", 30)
        self.assertEqual(rows[0], "現在進めている pr の内容、コメ")

    def test_words_and_punctuation(self):
        self.assertEqual(self.lines("hello world again", 11), ["hello world ", "again"])
        self.assertEqual(self.lines("あいう、え", 6), ["あい", "う、え"])
        self.assertEqual(self.lines("あい「うえ」", 6), ["あい", "「う", "え」"])
        self.assertEqual(self.lines("a" * 25, 10), ["a" * 10, "a" * 10, "a" * 5])
        self.assertEqual(self.lines("", 10), [""])
        for width in range(4, 40):
            self.lines("  → 検証用に（`rex block call`）を https://example.com/a/b/c で、確認。。。「」 ", width)


class FakeScanner:
    name, root = "proj", "/r"
    scans = 0

    def __init__(self, *found):
        self.found = list(found)

    def scan(self):
        self.scans += 1
        if isinstance(self.found[0] if self.found else None, Exception):
            raise self.found[0]
        return list(self.found)


def agent(key="a", **extra):
    talk = extra.pop("talk", None) or Talk(title=f"題{key}[/b]", turns=[Turn(time.time(), "指示[x]", "返答")])
    return Agent(key, "w", extra.pop("kind", "Claude"), 1, session_id=f"s{key}", talk=talk, here=True, **extra)


def reply_of(**extra):
    data = {
        "goal": "目的[/b]",
        "steps": [
            {"id": 1, "title": "調べる", "state": "done", "result": "分かった", "ref": 1},
            {"id": 2, "title": "作る", "state": "current", "ref": 9},
        ],
        "questions": [{"text": "残った問い", "ref": 1}],
        "policies": [],
        "ask": None,
    }
    return "```json\n" + json.dumps(data | extra, ensure_ascii=False) + "\n```"


async def make_map(agent):
    async def model(_name, _text):
        return reply_of(), (1200, 30)

    return await worklog.update(agent, model)


def shown(app, selector):
    return str(app.query_one(selector, Static).content)


def rows_of(app, selector):
    return "\n".join(str(item.content) for item in app.query(f"{selector} FoldRow"))


class BoardTest(TempCase, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        for patch in (
            mock.patch.object(worklog, "STATE_DIR", self.dir),
            mock.patch.dict(os.environ, {worklog.MODEL_ENV: ""}),
            mock.patch.object(worklog, "call_model", mock.AsyncMock(side_effect=AssertionError("呼ばない"))),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    async def test_list_detail_and_update(self):
        scanner = FakeScanner(agent("a", state="working", message="作業"), agent("b", kind="Codex"))
        app = pb.KwskBoard(scanner, make_map)
        async with app.run_test(size=(40, 30)) as pilot:
            await pilot.pause(0.2)
            self.assertEqual(app.selected_block(), "a")
            await pilot.press("j")
            self.assertEqual(app.selected_block(), "b")
            # 並びが変わっても選択を保つ
            scanner.found.insert(0, agent("c"))
            await app.load()
            await pilot.pause()
            self.assertEqual(app.selected_block(), "b")
            self.assertIn("一覧を更新", shown(app, "#keys"))
            scans = scanner.scans
            await pilot.press("r")
            await pilot.pause(0.1)
            self.assertGreater(scanner.scans, scans)
            await pilot.press("l")  # 移動のつもりで押しても開かない
            self.assertEqual(app.current, "")
            await pilot.press("enter")
            await pilot.pause()
            self.assertIn("題b[/b]", shown(app, "#head"))
            self.assertIn("指示[x]", rows_of(app, "#turns"))
            self.assertIn("進捗を更新", shown(app, "#keys"))
            await pilot.press("h")  # 移動のつもりで押しても閉じない
            self.assertEqual(app.current, "b")
            await pilot.press("escape")
            self.assertTrue(app.query_one("#list", ListView).display)
            self.assertEqual(app.selected_block(), "b")

    async def test_single_agent_opens_detail_only_at_start(self):
        scanner = FakeScanner()
        app = pb.KwskBoard(scanner, make_map)
        async with app.run_test() as pilot:
            await pilot.pause(0.2)
            self.assertEqual(app.current, "")
            scanner.found.append(agent("a"))
            await app.load()
            await pilot.pause()
            self.assertEqual(app.current, "a")
            self.assertIn("題a[/b]", shown(app, "#head"))
            await pilot.press("escape")
            await app.load()
            await pilot.pause()
            self.assertEqual(app.current, "")  # 一覧に戻ったら, そのまま
            self.assertTrue(app.query_one("#list", ListView).display)

    async def test_several_agents_start_with_list(self):
        scanner = FakeScanner(agent("a"), agent("b"))
        app = pb.KwskBoard(scanner, make_map)
        async with app.run_test() as pilot:
            await pilot.pause(0.2)
            scanner.found.pop()
            await app.load()
            await pilot.pause()
            self.assertEqual(app.current, "")  # 途中で 1 つに減っても切り替えない

    async def test_marks_show_where_more_is(self):
        app = pb.KwskBoard(FakeScanner(*[agent(f"a{n}") for n in range(30)]), make_map)
        async with app.run_test(size=(40, 20)) as pilot:
            await pilot.pause(0.3)
            box = app.query_one("#list")

            def marks():
                return box.border_title, box.border_subtitle

            self.assertEqual(box.scrollbar_size_vertical, 0)
            self.assertEqual(marks(), ("", "▼"))
            box.scroll_to(y=3, animate=False)
            await pilot.pause()
            self.assertEqual(marks(), ("▲", "▼"))
            box.scroll_end(animate=False)
            await pilot.pause()
            self.assertEqual(marks(), ("▲", ""))
            await pilot.resize_terminal(40, 200)  # 全部入れば消える
            await pilot.pause()
            self.assertEqual(marks(), ("", ""))

    async def test_marks_follow_content_loaded_later(self):
        app = pb.KwskBoard(FakeScanner(agent("a")), make_map)
        async with app.run_test(size=(60, 50)) as pilot:
            await pilot.pause(0.3)
            box = app.query_one("#detail")
            self.assertTrue(box.display)
            self.assertEqual(box.border_subtitle, "")
            more = Static("\n".join("x" * 60))
            await box.mount(more)
            await pilot.pause()
            self.assertEqual(box.scroll_y, 0)
            self.assertEqual(box.border_subtitle, "▼")
            await more.remove()
            await pilot.pause()
            self.assertEqual(box.border_subtitle, "")

    async def test_gg_and_G_jump_to_edges(self):
        app = pb.KwskBoard(FakeScanner(*[agent(f"a{n}") for n in range(30)]), make_map)
        async with app.run_test(size=(40, 20)) as pilot:
            await pilot.pause(0.3)
            box = app.query_one("#list")  # 0 番目は選べない見出し
            await pilot.press("G")
            await pilot.pause()
            self.assertEqual((box.index, box.border_subtitle), (30, ""))
            await pilot.press("g")
            self.assertEqual(box.index, 30)  # 1 回では動かない
            await pilot.press("k", "g")
            self.assertEqual(box.index, 29)  # 間に別のキーを挟んだら続きにしない
            await pilot.press("g")
            await pilot.pause()
            self.assertEqual((box.index, box.border_title), (1, ""))
            with mock.patch.object(pb, "G_WAIT", -1):  # 時間切れ
                await pilot.press("G", "g", "g")
            self.assertEqual(box.index, 30)

            await pilot.press("enter")
            await pilot.pause(0.3)
            detail = app.query_one("#detail")
            await detail.mount(Static("\n".join("x" * 60)))
            await pilot.pause()
            await pilot.press("G")
            await pilot.pause()
            self.assertGreater(detail.scroll_y, 0)
            self.assertEqual(detail.scroll_y, detail.max_scroll_y)
            await pilot.press("g", "g")
            await pilot.pause()
            self.assertEqual(detail.scroll_y, 0)

    async def test_blocks_open_and_close_together(self):
        found = agent("a", talk=Talk(turns=[Turn(1, "指示1", "返答1"), Turn(2, "指示2", "返答2")]))
        app = pb.KwskBoard(FakeScanner(found), make_map)
        async with app.run_test(size=(60, 60)) as pilot:
            await pilot.pause(0.3)
            steps, turns = app.query_one("#steps"), app.query_one("#turns")
            self.assertIn("調べる", rows_of(app, "#steps"))
            self.assertNotIn("分かった", rows_of(app, "#steps"))
            # 結果のないステップは開閉できない
            self.assertEqual([item.can_focus for item in steps.query(pb.FoldRow)], [True, False])
            await pilot.click(steps.query_one(pb.FoldTitle))
            self.assertIn("→ 分かった", rows_of(app, "#steps"))
            self.assertNotIn("返答", rows_of(app, "#turns"))  # ほかのブロックには影響しない
            await pilot.click(steps.query_one(pb.FoldTitle))
            self.assertNotIn("分かった", rows_of(app, "#steps"))
            # 一部だけ開いているときは, 残りも開く
            await pilot.click(list(turns.query(pb.FoldRow))[1])
            turns.query_one(pb.FoldTitle).focus()
            await pilot.press("enter")
            for reply in ("返答1", "返答2"):
                self.assertIn(reply, rows_of(app, "#turns"))
            await pilot.press("enter")
            self.assertNotIn("返答", rows_of(app, "#turns"))
            # 同時に描いても行は増えない
            found.talk.turns.append(Turn(3, "指示3", "返答3"))
            await asyncio.gather(*(app.show_detail() for _ in range(3)))
            self.assertEqual(len(turns.query(pb.FoldRow)), 3)

    async def test_turns_open_and_close(self):
        found = agent("a", talk=Talk(turns=[Turn(i, f"指示{i}\n続き{i}", f"返答{i}") for i in (1, 2, 3)]))
        app = pb.KwskBoard(FakeScanner(found), make_map)

        def rows():
            return {item.row.key[2]: str(item.content) for item in app.query("#turns FoldRow")}

        def opened():
            return [number for number, text in rows().items() if "返答" in text]

        async with app.run_test(size=(60, 60)) as pilot:
            await pilot.pause(0.3)
            self.assertEqual(list(rows()), [3, 2, 1])
            self.assertEqual(opened(), [])
            self.assertNotIn("続き1", rows()[1])
            await pilot.click(list(app.query("#turns FoldRow"))[2])
            self.assertEqual(opened(), [1])
            self.assertIn("続き1", rows()[1])
            # 指示が増えても, 開いたものとフォーカスは保つ
            focused = app.focused
            found.talk.turns.append(Turn(4, "指示4", "返答4"))
            await app.load()
            await pilot.pause()
            self.assertEqual(list(rows()), [4, 3, 2, 1])
            self.assertEqual(opened(), [1])
            self.assertIs(app.focused, focused)
            await pilot.press("enter")
            self.assertEqual(opened(), [])
            # 会話が変わったら作り直す
            found.session_id, found.talk = "other", Talk(turns=[Turn(9, "別", "返答9")])
            await app.load()
            await pilot.pause()
            self.assertEqual(opened(), [])
            self.assertEqual(list(rows()), [1])
            self.assertIn("別", rows()[1])

    async def test_closed_pane_returns_to_list(self):
        scanner = FakeScanner(agent("a"))
        app = pb.KwskBoard(scanner, make_map)
        async with app.run_test() as pilot:
            await pilot.pause(0.2)
            await pilot.press("enter")
            scanner.found.clear()
            await app.load()
            await pilot.pause()
            self.assertEqual(app.current, "")
            self.assertTrue(app.query_one("#message").display)

    async def test_rex_error_is_shown(self):
        app = pb.KwskBoard(FakeScanner(agents.RexError("no server")), make_map)
        async with app.run_test() as pilot:
            await pilot.pause(0.2)
            self.assertIn("no server", shown(app, "#message"))

    async def test_map_is_made_and_failure_keeps_it(self):
        calls = []

        async def count(agent):
            calls.append(agent.block_id)
            return await make_map(agent)

        async def fail(_):
            calls.append("fail")
            raise RuntimeError("だめ")

        found = agent("a")
        app = pb.KwskBoard(FakeScanner(found), count)
        async with app.run_test() as pilot:
            await pilot.pause(0.3)
            await pilot.press("enter")
            await pilot.pause()
            self.assertIn("目的[/b]", shown(app, "#goal"))
            self.assertIn("1.2k", shown(app, "#map-note"))
            await app.load()
            await pilot.pause(0.1)
            self.assertEqual(calls, ["a"])  # 会話が進んでいなければ作り直さない
            app.updater = fail
            found.talk.turns[-1].reply = "進んだ"
            for _ in range(3):
                await app.load()
                await pilot.pause(0.1)
            self.assertEqual(calls, ["a", "fail"])  # 同じ内容で失敗を繰り返さない
            self.assertIn("だめ", shown(app, "#map-note"))
            self.assertIn("調べる", rows_of(app, "#steps"))
            await pilot.press("r")
            await pilot.pause(0.2)
            self.assertEqual(calls, ["a", "fail", "fail"])

    async def test_working_agent_keeps_its_map(self):
        found = agent("a", state="working")
        await make_map(found)
        found.talk.turns[-1].reply = "途中"
        updater = mock.AsyncMock()
        app = pb.KwskBoard(FakeScanner(found), updater)
        async with app.run_test() as pilot:
            await pilot.pause(0.2)
            updater.assert_not_awaited()

    def test_rows(self):
        waiting = agent("a", talk=Talk(questions=["どちら?"], subs=[Sub("x", "", "running"), Sub("y")]))
        text = str(pb.agent_row(waiting, "/r"))
        self.assertIn("Blocked", text)
        self.assertIn("質問: どちら?", text)
        self.assertIn("委譲 実行中 1 / 全 2", text)

    def test_ask_makes_the_agent_wait_until_the_talk_moves(self):
        found = agent("a", state="done")
        ask = worklog.Ask("どちら?", [("青", "変わる")], quoted=True)
        board = worklog.Map(ask=ask, mark=worklog.mark_of(found.talk))
        self.assertIn("Blocked", str(pb.agent_row(found, "/r", board)))
        self.assertIn("1. 青", str(pb.ask_text(found, board)))
        found.talk.turns.append(Turn(2, "青で"))
        self.assertNotIn("Blocked", str(pb.agent_row(found, "/r", board)))
        self.assertFalse(pb.ask_text(found, board))

    def test_markdown_reply(self):
        source = (
            "## 結果\n**太字** と `a_b` と [名前](https://example.com/x) と <tag>\n\n- 一\n  - 二\n\n"
            "3. 三\n4. 四\n\n> 引用\n\n| a | b |\n| - | - |\n| 1 | **2** |\n\n```sh\nls *x*\n```\n\n---"
        )
        text = pb.markdown_text(source)
        self.assertEqual(
            text.plain.split("\n"),
            ["結果", "太字 と a_b と 名前 と <tag>", "・一", "  ・二", "3. 三", "4. 四", "│ 引用"]
            + ["a │ b", "1 │ 2", "  ls *x*", "───"],
        )
        bold = [text.plain[s.start : s.end] for s in text.spans if "bold" in str(s.style).split() and "not bold" not in str(s.style)]
        self.assertIn("結果", bold)
        self.assertEqual(pb.markdown_text("").plain, "")
        # 指示は人が書いたままの文字で出す
        shown = pb.turn_text(1, Turn(1, "**x**", "**y** [/b]"), True).plain
        self.assertIn("**x**", shown)
        # 水色は番号と時刻だけで, 本文は染めない
        row = pb.turn_text(1, Turn(1, "指示", "返答"), True)
        self.assertEqual(str(row.style), "")
        cyan = [row.plain[s.start : s.end] for s in row.spans if "cyan" in str(s.style)]
        self.assertEqual(len(cyan), 1)
        self.assertTrue(cyan[0].startswith("▾ [1]"))
        self.assertIn("→ y [/b]", shown)

    def test_every_step_state_is_drawable(self):
        for state in pb.STEP_STATES:
            for opened in (False, True):
                with self.subTest(state=state, opened=opened):
                    text = pb.step_text(worklog.Step(1, "題", state, result="結果", ref=1), opened)
                    # 間違った書式は, 画面に出すときに初めてエラーになる
                    for span in text.spans:
                        Style.parse(str(span.style))
                    self.assertEqual("結果" in text.plain, opened)

    def test_count_only_when_total_is_known(self):
        steps = [worklog.Step(1, "a", "done"), worklog.Step(2, "b"), worklog.Step(3, "c", "dropped")]
        self.assertEqual(pb.step_count(worklog.Map(steps=steps)), "")
        self.assertEqual(pb.step_count(worklog.Map(steps=steps, countable=True)), "1/2")


class WorklogTest(TempCase, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        for patch in (
            mock.patch.object(worklog, "STATE_DIR", self.dir),
            mock.patch.dict(os.environ, {worklog.MODEL_ENV: ""}),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    async def test_update_keeps_steps_and_sends_only_the_rest(self):
        turns = [Turn(1, "指示1", "返答1"), Turn(2, "指示2", "返答2")]
        found = agent("a", talk=Talk(turns=turns))
        first = await make_map(found)
        self.assertEqual([s.ref for s in first.steps], [1, 0])  # 実在しない番号は捨てる
        turns.append(Turn(3, "指示3", "返答3"))
        sent = []

        async def model(_name, text):
            sent.append(text)
            steps = [
                {"id": 2, "title": "別の題", "state": "done"},
                {"id": 3, "title": "出す", "state": "todo", "ref": 3},
            ]
            return reply_of(steps=steps), (1, 1)

        board = await worklog.update(found, model)
        self.assertNotIn("指示1", sent[0])
        self.assertIn("指示2", sent[0])
        self.assertEqual(
            [(s.title, s.state, s.added) for s in board.steps],
            [("調べる", "done", False), ("作る", "done", False), ("出す", "todo", True)],
        )
        self.assertEqual(worklog.load(found), board)

    def test_quote_is_checked(self):
        talk = Talk(turns=[Turn(1, "x", "案は 2 つです。**どちら** にしますか?")])
        for quote, expected in (("どちらにしますか?", True), ("消しますか?", False), ("", False)):
            ask = {"question": "q", "options": [], "quote": quote}
            self.assertEqual(worklog.parse(reply_of(ask=ask), talk, None).ask.quoted, expected)

    def test_broken_reply(self):
        for text in ("", "なし", "{}", "[1]", reply_of(steps=[])):
            with self.assertRaises(ValueError):
                worklog.parse(text, Talk(), None)

    def test_request_drops_old_turns(self):
        turns = [Turn(1, f"指示{i}", "x" * 3000) for i in range(60)]
        text = worklog.request(agent("a", talk=Talk(turns=turns)), None)
        self.assertIn("指示59", text)
        self.assertNotIn("指示0\n", text)
        self.assertIn("省略", text)

    async def test_model_from_env(self):
        def env(name):
            return mock.patch.dict(os.environ, {worklog.MODEL_ENV: name})

        for name in ("claude/haiku", "codex/gpt-6.2-sol", "opencode/opencode-go/gpt-6-luna"):
            with env(name):
                self.assertEqual(worklog.chosen(), name)
        with env(""):
            self.assertEqual(worklog.chosen(), "claude/sonnet")
        # 間違った指定では, 既定に戻さず, どこにも送らない
        model = mock.AsyncMock()
        for name in ("haiku", "claude/", "claude/--bad", "other/x"):
            with env(name), self.assertRaisesRegex(RuntimeError, name):
                await worklog.update(agent("a"), model)
        model.assert_not_awaited()

    async def test_replies_of_each_service(self):
        codex = [
            {"type": "item.completed", "item": {"type": "error", "message": "warn"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "答"}},
            {"type": "turn.completed", "usage": {"input_tokens": 5, "output_tokens": 2}},
        ]
        opencode = [
            {"type": "text", "part": {"text": "答"}},
            {"type": "step_finish", "part": {"tokens": {"input": 1, "output": 1, "reasoning": 1, "cache": {"write": 4}}}},
        ]
        claude = [{"result": "答", "usage": {"input_tokens": 5, "output_tokens": 2}}]
        for name, rows in (("claude/x", claude), ("codex/x", codex), ("opencode/x/y", opencode)):
            out = "\n".join(json.dumps(r) for r in rows)
            with mock.patch.object(worklog, "run", mock.AsyncMock(return_value=out)) as run:
                self.assertEqual(await worklog.call_model(name, "記録"), ("答", (5, 2)))
        # opencode は, 自分で作った会話だけを消す
        made, deleted = (call.args[0] for call in run.await_args_list)
        self.assertEqual(deleted[-1], made[made.index("--session") + 1])
        failed = json.dumps({"type": "turn.failed", "error": {"message": "上限"}})
        with mock.patch.object(worklog, "run", mock.AsyncMock(return_value=failed)):
            with self.assertRaisesRegex(RuntimeError, "上限"):
                await worklog.call_model("codex/x", "記録")


if __name__ == "__main__":
    unittest.main()
