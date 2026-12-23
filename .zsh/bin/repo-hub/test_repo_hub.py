# /// script
# requires-python = ">=3.12"
# dependencies = ["textual==8.2.8"]
# ///
"""repo_hub.py のテスト。実行: uv run --script test_repo_hub.py"""

import asyncio
import json
import os
import sys
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import repo_hub as hub  # noqa: E402
from textual.widgets import ListView, Markdown, Static  # noqa: E402

REPO = "o/r"


def url(number, kind="issues", repo=REPO):
    return f"https://github.com/{repo}/{kind}/{number}"


def node(number, state="OPEN", repo=REPO):
    return {"number": number, "state": state, "title": f"t{number}", "url": url(number, repo=repo)}


def issue(number, parent=None, kids=(), **extra):
    return {
        **node(number),
        "parent": node(parent) if parent else None,
        "subIssues": {"nodes": [k if isinstance(k, dict) else node(k) for k in kids]},
        **extra,
    }


def pr(number, **extra):
    return {"number": number, "title": f"pr{number}", "url": url(number, "pull"), **extra}


def stack(number, members, open_=True):
    """stacks API の実物と同じ形 (title / url / size はない)。"""
    return {
        "id": number,
        "number": number,
        "open": open_,
        "base": {"ref": "main"},
        "pull_requests": [
            {
                "number": n,
                "state": state,
                "draft": False,
                "merged_at": "2026-01-01T00:00:00Z" if state == "closed" else None,
                "head": {"ref": f"b{n}"},
            }
            for n, state in members
        ],
    }


def shape(rows):
    return [(row.item["number"], row.depth) for row in rows]


class GroupIssuesTest(unittest.TestCase):
    def test_two_levels_closed_child_last(self):
        rows, _ = hub.group_issues(
            [issue(3, parent=1), issue(1, kids=[node(2, "CLOSED"), 3])]
        )
        self.assertEqual(shape(rows), [(1, 0), (3, 1), (2, 1)])

    def test_three_levels_and_deeper(self):
        issues = [
            issue(1, kids=[2]),
            issue(2, parent=1, kids=[3]),
            issue(3, parent=2, kids=[4]),
            issue(4, parent=3, kids=[5]),
            issue(5, parent=4),
        ]
        rows, _ = hub.group_issues(issues)
        self.assertEqual(shape(rows), [(1, 0), (2, 1), (3, 2), (4, 0), (5, 1)])

    def test_parent_outside_list(self):
        rows, _ = hub.group_issues([issue(2, parent=99)])
        self.assertEqual(shape(rows), [(2, 0)])

    def test_parent_without_child_in_nodes(self):
        rows, _ = hub.group_issues([issue(1), issue(2, parent=1)])
        self.assertEqual(shape(rows), [(1, 0), (2, 0)])

    def test_cycle_and_self_reference(self):
        rows, _ = hub.group_issues(
            [
                issue(1, parent=2, kids=[2]),
                issue(2, parent=1, kids=[1]),
                issue(3, kids=[3]),
            ]
        )
        self.assertEqual(sorted(shape(rows)), [(1, 0), (2, 1), (3, 0)])

    def test_cross_repo_number_collision(self):
        rows, _ = hub.group_issues([issue(1, kids=[node(2, repo="x/y")]), issue(2)])
        self.assertEqual(shape(rows), [(1, 0), (2, 1), (2, 0)])
        self.assertEqual(hub.item_ref(rows[1].item, REPO), "x/y#2")
        self.assertEqual(hub.item_ref(rows[2].item, REPO), "#2")


class StackTest(unittest.TestCase):
    def test_members_nest_under_lowest_open(self):
        stacks = hub.parse_stacks([stack(7, [(1, "closed"), (2, "open"), (3, "open")])])
        self.assertEqual(stacks[3]["position"], 3)
        self.assertEqual(stacks[3]["size"], 3)
        rows = hub.group_prs([pr(3), pr(9), pr(2)], stacks)
        self.assertEqual(shape(rows), [(9, 0), (2, 0), (3, 1)])

    def test_single_open_member_stays(self):
        stacks = hub.parse_stacks([stack(7, [(1, "closed"), (2, "open")])])
        self.assertEqual(shape(hub.group_prs([pr(2)], stacks)), [(2, 0)])

    def test_open_stack_wins_and_bad_data(self):
        stacks = hub.parse_stacks(
            [stack(8, [(1, "open"), (2, "open")]), stack(7, [(1, "closed")], open_=False)]
        )
        self.assertEqual(stacks[1]["number"], 8)
        self.assertEqual(hub.parse_stacks({"message": "Not Found"}), {})


class SmallTest(unittest.TestCase):
    def test_parse_github(self):
        for remote in (
            "git@github.com:o/r.git",
            "https://github.com/o/r",
            "https://user@github.com/o/r.git/",
            "ssh://git@github.com/o/r.git",
            "ssh://git@ssh.github.com:443/o/r.git",
        ):
            self.assertEqual(hub.parse_github(remote + "\n"), REPO, remote)
        for remote in ("git@gitlab.com:o/r.git", "https://notgithub.com/o/r", ""):
            self.assertIsNone(hub.parse_github(remote), remote)

    def test_check_badge(self):
        def badge(*checks):
            return hub.check_badge({"statusCheckRollup": list(checks)})

        ok = {"status": "COMPLETED", "conclusion": "SUCCESS"}
        self.assertIsNone(badge())
        self.assertEqual(badge(ok, {"state": "SUCCESS"}), ("✓", "green"))
        self.assertEqual(badge(ok, {"status": "IN_PROGRESS", "conclusion": ""}), ("●1", "yellow"))
        self.assertEqual(badge({"state": "PENDING"}), ("●1", "yellow"))
        self.assertEqual(badge({"state": "ERROR"}, ok), ("✗1", "red"))

    def test_open_command(self):
        u = url(1)
        self.assertEqual(hub.open_command(u, {"REX_BLOCK": "b"}, "linux"), ["rex", "open", u])
        self.assertEqual(hub.open_command(u, {}, "darwin"), ["open", u])
        self.assertEqual(hub.open_command(u, {}, "linux"), ["xdg-open", u])
        for bad in ("file:///etc/passwd", "javascript:alert(1)", "-a", "#x", "docs/a.md", "http://"):
            self.assertIsNone(hub.open_command(bad, {}, "darwin"), bad)


class Fake:
    """git / gh / ブラウザの代役。実コマンドは一切実行しない。"""

    def __init__(self, prs=(), issues=(), stacks=None, detail=None, fail=None):
        self.prs, self.issues, self.stacks = list(prs), list(issues), stacks
        self.detail = detail or {}
        self.fail = fail or {}
        self.calls = []
        self.opened = []

    async def __call__(self, args, cwd=None):
        self.calls.append(args)
        if args[0] in ("open", "xdg-open") or args[:2] == ["rex", "open"]:
            self.opened.append(args[-1])
            return (0, "", "")
        key = " ".join(args[:3])
        if key in self.fail:
            return self.fail[key]
        if key == "git rev-parse --show-toplevel":
            return (0, "/repo\n", "")
        if key == "git remote get-url":
            return (0, "git@github.com:o/r.git\n", "")
        if key == "gh pr list":
            return (0, json.dumps(self.prs), "")
        if key == "gh issue list":
            return (0, json.dumps(self.issues), "")
        if args[:2] == ["gh", "api"]:
            return (0, json.dumps(self.stacks), "") if self.stacks else (1, "", "HTTP 404")
        if args[2] == "view":
            return (0, json.dumps(self.detail), "")
        raise AssertionError(args)


EVIL = "bad [/] [link=https://evil.example] [@click=app.quit]x[/] \x1b[31m"


class AppTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # 代役を通らない起動があれば失敗させる
        patcher = mock.patch(
            "asyncio.create_subprocess_exec", side_effect=AssertionError("real command")
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    async def settle(self, app, pilot):
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

    def rows(self, app):
        return list(app.query_one("#list", ListView).children)

    def text(self, app):
        return "\n".join(str(w.content) for w in app.query(Static))

    async def test_click_number_opens_browser_and_row_opens_detail(self):
        fake = Fake(
            prs=[pr(1, title=EVIL)],
            detail={"body": "[docs](https://example.com/x)", "state": "OPEN", "comments": []},
        )
        app = hub.RepoHub("/repo", fake)
        async with app.run_test(size=(40, 30)) as pilot:
            await self.settle(app, pilot)
            row = self.rows(app)[0].query_one(Static)
            self.assertIn("[/] [link=", str(row.content))
            self.assertNotIn("\x1b", str(row.content))

            await pilot.click(row, offset=(1, 0))  # "#1" の上
            await self.settle(app, pilot)
            self.assertEqual(fake.opened, [url(1, "pull")])
            self.assertIsNone(app.current)

            await pilot.click(row, offset=(5, 1))  # タイトル行
            await self.settle(app, pilot)
            self.assertIsNotNone(app.current)
            self.assertTrue(app.query_one("#detail").display)
            self.assertFalse(app.query_one("#list").display)

            # 本文のリンク
            await pilot.click(app.query_one(Markdown).query("MarkdownBlock").first(), offset=(1, 0))
            await self.settle(app, pilot)
            self.assertEqual(fake.opened[-1], "https://example.com/x")

            # 詳細の番号
            await pilot.click("#detail Linked", offset=(0, 0))
            await self.settle(app, pilot)
            self.assertEqual(fake.opened[-1], url(1, "pull"))

            await pilot.press("escape")
            self.assertTrue(app.query_one("#list").display)
            self.assertFalse(app.query_one("#detail").display)

    async def test_keys_tabs_and_narrow_nesting(self):
        fake = Fake(
            prs=[pr(3), pr(2)],
            stacks=[stack(7, [(1, "closed"), (2, "open"), (3, "open")])],
            issues=[
                issue(10, kids=[11, node(12, "CLOSED")], subIssuesSummary={"total": 2, "completed": 1}),
                issue(11, parent=10, title="長いタイトル" * 20),
            ],
            detail={"body": "# h\n\nbody", "state": "OPEN", "comments": []},
        )
        app = hub.RepoHub("/repo", fake)
        async with app.run_test(size=(40, 30)) as pilot:
            await self.settle(app, pilot)
            self.assertEqual([r.item["number"] for r in self.rows(app)], [2, 3])
            self.assertIn("stack 3/3", self.text(app))

            await pilot.press("j", "enter")
            await self.settle(app, pilot)
            self.assertIn("STACK 7", self.text(app))
            self.assertIn("#1 1/3 merged b1", self.text(app))

            await pilot.press("escape", "tab")
            await self.settle(app, pilot)
            self.assertEqual([r.item["number"] for r in self.rows(app)], [10, 11, 12])
            self.assertIn("1/2", self.text(app))
            for row in self.rows(app):
                self.assertEqual(row.region.height, 2)
                self.assertLessEqual(row.region.width, 40)

            await pilot.press("enter")
            await self.settle(app, pilot)
            self.assertIn("SUB-ISSUES", self.text(app))
            await pilot.press("o")
            await self.settle(app, pilot)
            self.assertEqual(fake.opened, [url(10)])

            # 再取得しても詳細に留まる
            await pilot.press("r")
            await self.settle(app, pilot)
            self.assertIn("SUB-ISSUES", self.text(app))

            # タブを往復しても選択位置を保つ
            await pilot.press("tab")
            await self.settle(app, pilot)
            self.assertEqual(app.query_one("#list", ListView).highlighted_child.item["number"], 3)

            await pilot.press("q")
        self.assertFalse(app.is_running)

    async def messages(self, fake):
        app = hub.RepoHub("/repo", fake)
        async with app.run_test(size=(40, 30)) as pilot:
            await self.settle(app, pilot)
            await pilot.press("j", "enter", "o")
            return str(app.query_one("#message", Static).content)

    async def test_messages(self):
        top = "git rev-parse --show-toplevel"
        self.assertIn(
            "git リポジトリではありません", await self.messages(Fake(fail={top: (128, "", "x")}))
        )
        self.assertIn(
            "GitHub のリポジトリではありません",
            await self.messages(
                Fake(
                    fail={
                        "git remote get-url": (0, "git@gitlab.com:o/r.git", ""),
                        "gh repo view": (1, "", "no known GitHub host"),
                    }
                )
            ),
        )
        auth = (4, "", "To get started with GitHub CLI, please run:  gh auth login")
        self.assertIn("未認証", await self.messages(Fake(fail={"gh pr list": auth})))
        self.assertIn(
            "[/] boom", await self.messages(Fake(fail={"gh pr list": (1, "", "[/] boom")}))
        )
        self.assertIn("open な PR はありません", await self.messages(Fake()))

    async def test_old_gh_falls_back_and_stacks_failure_is_ignored(self):
        calls = []
        fake = Fake(prs=[pr(1)], issues=[{**node(5)}])

        async def run(args, cwd=None):
            calls.append(args)
            if args[:3] == ["gh", "issue", "list"] and args[-1] == hub.ISSUE_FIELDS:
                return (1, "", 'Unknown JSON field: "parent"')
            return await fake(args, cwd)

        data = await hub.load_repo(run, "/repo")
        self.assertEqual(shape(data.issue_rows), [(5, 0)])
        self.assertEqual(data.stacks, {})
        self.assertIn(hub.ISSUE_FIELDS_PLAIN, [c[-1] for c in calls])


if __name__ == "__main__":
    unittest.main()
