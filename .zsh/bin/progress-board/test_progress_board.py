# /// script
# requires-python = ">=3.12"
# dependencies = ["textual==8.2.8"]
# ///
"""進捗ボードのテスト。実行: uv run --script test_progress_board.py"""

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
import progress_board as pb  # noqa: E402
from agents import Agent, Reader, Sub, Talk, Turn  # noqa: E402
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
        }
        windows = {"a": "w2", "e": "w1"}
        blocks = [
            {"block_id": k, "window_id": windows.get(k, "w1"), "host_id": "far" if k == "e" else "h"}
            for k in [*procs, "me"]
        ]

        def rex(*args):
            if args[0] == "ls":
                return {"sessions": [{"session_id": "s"}]}
            if args[1] == "list":
                return {"blocks": blocks}
            return procs[args[3]] if args[4] == "process" else {"records": []}

        with mock.patch.object(agents, "rex", rex), mock.patch.object(Reader, "fill"):
            scanner = agents.Scanner(str(repo), "me")
            found = scanner.scan()
        self.assertEqual(scanner.name, "repo")
        self.assertEqual([(a.block_id, a.kind, a.here) for a in found], [("b", "OpenCode", True), ("a", "Claude", False)])
        self.assertEqual(pb.tree_tag(found[1], scanner.root), " [tree]")


class FakeScanner:
    name, root = "proj", "/r"

    def __init__(self, *found):
        self.found = list(found)

    def scan(self):
        if isinstance(self.found[0] if self.found else None, Exception):
            raise self.found[0]
        return list(self.found)


def agent(key="a", **extra):
    talk = extra.pop("talk", None) or Talk(title=f"題{key}[/b]", turns=[Turn(time.time(), "指示[x]", "返答")])
    return Agent(key, "w", extra.pop("kind", "Claude"), 1, session_id=f"s{key}", talk=talk, here=True, **extra)


def shown(app, selector):
    return str(app.query_one(selector, Static).content)


class BoardTest(TempCase, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(pb, "STATE_DIR", self.dir)
        patch.start()
        self.addCleanup(patch.stop)

    async def test_list_detail_and_update(self):
        scanner = FakeScanner(agent("a", state="working", message="作業"), agent("b", kind="Codex"))
        app = pb.ProgressBoard(scanner)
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
            await pilot.press("enter")
            await pilot.pause()
            self.assertIn("題b[/b]", shown(app, "#head"))
            self.assertIn("指示[x]", shown(app, "#turns"))
            await pilot.press("escape")
            self.assertTrue(app.query_one("#list", ListView).display)
            self.assertEqual(app.selected_block(), "b")

    async def test_closed_pane_returns_to_list(self):
        scanner = FakeScanner(agent("a"))
        app = pb.ProgressBoard(scanner)
        async with app.run_test() as pilot:
            await pilot.pause(0.2)
            await pilot.press("enter")
            scanner.found.clear()
            await app.load()
            await pilot.pause()
            self.assertEqual(app.current, "")
            self.assertTrue(app.query_one("#message").display)

    async def test_rex_error_is_shown(self):
        app = pb.ProgressBoard(FakeScanner(agents.RexError("no server")))
        async with app.run_test() as pilot:
            await pilot.pause(0.2)
            self.assertIn("no server", shown(app, "#message"))

    async def test_summary_is_saved_and_failure_keeps_it(self):
        async def ok(_):
            return "## 目的\n- x"

        async def fail(_):
            raise RuntimeError("だめ")

        app = pb.ProgressBoard(FakeScanner(agent("a")), ok)
        async with app.run_test() as pilot:
            await pilot.pause(0.2)
            await pilot.press("enter", "s")
            await pilot.pause(0.2)
            self.assertEqual((self.dir / "summaries/claude-sa.md").read_text(), "## 目的\n- x")
            self.assertIn("時点の要約", shown(app, "#board-note"))
            app.summarizer = fail
            await pilot.press("s")
            await pilot.pause(0.2)
            self.assertIn("だめ", shown(app, "#board-note"))
            self.assertTrue(app.query_one("#board").display)

    def test_rows(self):
        waiting = agent("a", talk=Talk(questions=["どちら?"], subs=[Sub("x", "", "running"), Sub("y")]))
        text = str(pb.agent_row(waiting, "/r"))
        self.assertIn("あなた待ち", text)
        self.assertIn("質問: どちら?", text)
        self.assertIn("委譲 実行中 1 / 全 2", text)

    def test_summary_input_drops_old_turns(self):
        turns = [Turn(1, f"指示{i}", "x" * 3000) for i in range(50)]
        text = pb.summary_input(agent("a", talk=Talk(turns=turns)))
        self.assertIn("指示49", text)
        self.assertNotIn("指示0\n", text)
        self.assertIn("省略", text)


if __name__ == "__main__":
    unittest.main()
