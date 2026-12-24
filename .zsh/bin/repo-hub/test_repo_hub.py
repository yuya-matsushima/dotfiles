# /// script
# requires-python = ">=3.12"
# dependencies = ["textual==8.2.8"]
# ///
"""repo_hub.py のテスト。実行: uv run --script test_repo_hub.py"""

import asyncio
import base64
import json
import os
import sys
import unittest
from datetime import datetime, timedelta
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

    def test_iso_date(self):
        now = datetime(2026, 12, 23, 18, 2).astimezone()
        self.assertEqual(hub.iso_date(now.replace(hour=9, minute=5).isoformat(), now), "09:05")
        self.assertEqual(hub.iso_date((now - timedelta(days=1)).isoformat(), now), "2026-12-22")
        self.assertEqual(hub.iso_date(None), "")
        self.assertEqual(hub.iso_date("bad"), "")

    def test_split_refs(self):
        def urls(text):
            return [(t, u) for t, u in hub.split_refs(text, REPO) if u]

        self.assertEqual(urls("親は#12。(#3)"), [("#12", url(12)), ("#3", url(3))])
        self.assertEqual(urls("a/b#4 を見る"), [("a/b#4", url(4, repo="a/b"))])
        self.assertEqual(urls("abc#1 &#39; #abc #1a ##2 x/#3"), [])
        self.assertEqual("".join(t for t, _ in hub.split_refs("x #1 y", REPO)), "x #1 y")

    def test_parse_ref(self):
        self.assertEqual(hub.parse_ref(url(1) + "#issuecomment-2"), (REPO, "issues", 1))
        self.assertEqual(hub.parse_ref(url(1, "pull")), (REPO, "pr", 1))
        self.assertIsNone(hub.parse_ref(url(1, "pull") + "/files"))
        self.assertIsNone(hub.parse_ref("https://example.com/o/r/issues/1"))

    def test_file_url(self):
        blob = f"https://github.com/{REPO}/blob/HEAD"
        for href, expected in {
            "docs/a.md": f"{blob}/docs/a.md",
            "./docs/a.md#L3": f"{blob}/docs/a.md#L3",
            "/docs/a.md": f"{blob}/docs/a.md",
            "../../a.md": f"{blob}/a.md",
            "#section": "#section",
            "mailto:a@example.com": "mailto:a@example.com",
            "//example.com/x": "//example.com/x",
            "https://example.com/x": "https://example.com/x",
        }.items():
            with self.subTest(href=href):
                self.assertEqual(hub.file_url(href, REPO), expected)
        self.assertEqual(hub.file_url("../b.md", REPO, "v1", "docs/x"), f"https://github.com/{REPO}/blob/v1/docs/b.md")
        self.assertEqual(hub.file_url("/b.md", REPO, "v1", "docs/x"), f"https://github.com/{REPO}/blob/v1/b.md")
        self.assertEqual(hub.parse_file(f"{blob}/a%20b/%E7%AE%A1.md#L3"), (REPO, "HEAD", "a b/管.md"))
        self.assertIsNone(hub.parse_file(url(1)))
        html = hub.markdown_parser(REPO).render("[a](./knowledge/管理.md)")
        self.assertIn(f'href="{blob}/knowledge/%E7%AE%A1%E7%90%86.md"', html)

    def test_markdown_refs_skip_code_and_links(self):
        html = hub.markdown_parser(REPO).render("#1 `#2` [#3](https://e.com)\n\n    #4\n")
        self.assertEqual(html.count("<a "), 2)
        self.assertIn(f'<a href="{url(1)}">#1</a>', html)

    def test_people(self):
        def users(*names):
            return [{"login": name} for name in names]

        def row(item, kind):
            data = hub.RepoData(REPO, "/repo")
            return hub.row_text(hub.Row(item), kind, data).plain.split("\n")[0]

        mine = pr(1, author={"login": "ann"}, assignees=users("ann"), isDraft=True)
        self.assertEqual(row(mine, "pr"), "#1  DRAFT  @ann")
        other = pr(1, author={"login": "app/bot"}, assignees=users("ann", "bob"))
        self.assertEqual(row(other, "pr"), "#1 @bot 担当 @ann @bob")
        self.assertEqual(row(issue(2, author={"login": "ann"}), "issues"), "#2")
        self.assertEqual(row(issue(2, assignees=users("bob")), "issues"), "#2 担当 @bob")

        reviewed = {
            **other,
            "reviewRequests": [{"login": "cat"}, {"name": "Core", "slug": "core"}],
            "latestReviews": [
                {"author": {"login": "cat"}, "state": "APPROVED"},
                {"author": {"login": "dan"}, "state": "CHANGES_REQUESTED"},
                {"author": {"login": "eve"}, "state": "PENDING"},
            ],
        }
        self.assertEqual(
            hub.people_text(reviewed, "pr").plain,
            "作成 @bot\n担当 @ann @bob\nレビュー @cat 待ち @core 待ち @dan ✗ 変更依頼",
        )
        self.assertEqual(hub.people_text({"author": None}, "issues").plain, "作成 @ghost\n担当 なし")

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
        self.by_url = any(key.startswith("https://") for key in self.detail)
        self.fail = fail or {}
        self.files = {}  # "パス?ref=..." -> bytes か contents API の応答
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
        if args[:2] == ["gh", "api"] and "/contents/" in args[2]:
            found = self.files.get(args[2].split("/contents/")[1])
            if found is None:
                return (1, "", "gh: Not Found (HTTP 404)")
            if isinstance(found, bytes):
                encoded = base64.encodebytes(found).decode()
                found = {"type": "file", "encoding": "base64", "content": encoded}
            return (0, json.dumps(found), "")
        if args[:2] == ["gh", "api"]:
            return (0, json.dumps(self.stacks), "") if self.stacks else (1, "", "HTTP 404")
        if args[2] == "view":
            detail = self.detail.get(args[3], {}) if self.by_url else self.detail
            if isinstance(detail, tuple):
                return detail
            return (0, json.dumps(detail), "")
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

    async def test_click_row_opens_detail_and_body_link_opens_browser(self):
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
            self.assertEqual(fake.opened, [])
            self.assertIsNotNone(app.current)
            await pilot.press("escape")

            await pilot.click(row, offset=(5, 1))  # タイトル行
            await self.settle(app, pilot)
            self.assertIsNotNone(app.current)
            self.assertTrue(app.query_one("#detail").display)
            self.assertFalse(app.query_one("#list").display)

            # 本文のリンク
            await pilot.click(app.query_one(Markdown).query("MarkdownBlock").first(), offset=(1, 0))
            await self.settle(app, pilot)
            self.assertEqual(fake.opened[-1], "https://example.com/x")

            # 詳細の先頭の番号とタイトルは, cmd なしのクリックでは何もしない
            current, opened = app.current, len(fake.opened)
            for x in (0, 5):
                await pilot.click("#detail Linked", offset=(x, 0))
                await self.settle(app, pilot)
            self.assertEqual(len(fake.opened), opened)
            self.assertIs(app.current, current)

            await pilot.press("escape")
            self.assertTrue(app.query_one("#list").display)
            self.assertFalse(app.query_one("#detail").display)

    async def test_compact_headings(self):
        body = "## A\n\n- a\n\n## B\n\ntext\n\n### C\n\n1. c\n"
        fake = Fake(prs=[pr(1)], detail={"body": body, "state": "OPEN", "comments": []})
        app = hub.RepoHub("/repo", fake)
        async with app.run_test(size=(40, 30)) as pilot:
            await self.settle(app, pilot)
            await pilot.press("enter")
            await self.settle(app, pilot)
            markdown = app.query_one(Markdown)
            top = markdown.region.y
            rows = [(w.region.y - top, w.region.height) for w in markdown.children]
            # 見出しの上下は 1 行。先頭の見出しの上は詰める
            self.assertEqual(rows, [(0, 1), (2, 1), (4, 1), (6, 1), (8, 1), (10, 1)])

    async def test_marks_show_where_more_is(self):
        app = hub.RepoHub("/repo", Fake(prs=[pr(n) for n in range(1, 31)]))
        async with app.run_test(size=(40, 20)) as pilot:
            await self.settle(app, pilot)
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
        fake = Fake(prs=[pr(1)], detail={"body": "a", "state": "OPEN", "comments": []})
        app = hub.RepoHub("/repo", fake)
        async with app.run_test(size=(40, 30)) as pilot:
            await self.settle(app, pilot)
            await pilot.press("enter")
            await self.settle(app, pilot)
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
        fake = Fake(prs=[pr(n) for n in range(1, 31)], detail={"body": "a", "state": "OPEN", "comments": []})
        app = hub.RepoHub("/repo", fake)
        async with app.run_test(size=(40, 20)) as pilot:
            await self.settle(app, pilot)
            box = app.query_one("#list")
            await pilot.press("G")
            await pilot.pause()
            self.assertEqual((box.index, box.border_subtitle), (29, ""))
            await pilot.press("g")
            self.assertEqual(box.index, 29)  # 1 回では動かない
            await pilot.press("k", "g")
            self.assertEqual(box.index, 28)  # 間に別のキーを挟んだら続きにしない
            await pilot.press("g")
            await pilot.pause()
            self.assertEqual((box.index, box.border_title), (0, ""))
            with mock.patch.object(hub, "G_WAIT", -1):  # 時間切れ
                await pilot.press("G", "g", "g")
            self.assertEqual(box.index, 29)

            await pilot.press("enter")
            await self.settle(app, pilot)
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

    async def test_heading_styles(self):
        body = "\n\n".join(f"{'#' * level} h{level}" for level in range(1, 7))
        fake = Fake(prs=[pr(1)], detail={"body": body, "state": "OPEN", "comments": []})
        app = hub.RepoHub("/repo", fake)
        async with app.run_test(size=(40, 30)) as pilot:
            await self.settle(app, pilot)
            await pilot.press("enter")
            await self.settle(app, pilot)
            headings = list(app.query_one(Markdown).children)
            styles = [(bool(h.styles.text_style.bold), bool(h.styles.text_style.underline)) for h in headings]
            self.assertEqual(styles, [(True, True)] * 3 + [(False, True)] * 3)
            self.assertEqual(headings[0].styles.content_align_horizontal, "left")
            self.assertEqual({h.styles.color.hex for h in headings[:3]}, {"#6CB6FF"})

    async def test_refs_open_inside_and_back_walks_history(self):
        def view(link, body, **extra):
            return {"number": hub.parse_ref(link)[2], "title": "T" + link[-2:], "url": link,
                    "body": body, "state": "OPEN", "comments": [], **extra}

        fake = Fake(
            issues=[issue(10, kids=[11]), issue(11, parent=10)],
            detail={
                url(10): view(url(10), "x\n\n" * 40, subIssues={"nodes": [node(11)]}),
                url(11): view(url(11), "#12", parent=node(10)),
                # 番号だけでは issue か PR か分からない
                url(12): view(url(12, "pull"), ""),
                url(12, "pull"): view(
                    url(12, "pull"), "a/b#5", headRefName="feat", closingIssuesReferences=[node(11)]
                ),
                url(5, repo="a/b"): (1, "", "not found"),
            },
        )
        app = hub.RepoHub("/repo", fake)
        async with app.run_test(size=(40, 30)) as pilot:
            async def click_body():
                block = app.query_one(Markdown).query("MarkdownBlock").first()
                await pilot.click(block, offset=(1, 0))
                await self.settle(app, pilot)

            def current():
                return hub.parse_ref(app.current[0]["url"]), app.current[1]

            await self.settle(app, pilot)
            await pilot.press("tab")
            await self.settle(app, pilot)
            await pilot.press("enter")
            await self.settle(app, pilot)
            await pilot.press("j")
            scroll = app.query_one("#detail").scroll_y
            self.assertGreater(scroll, 0)
            section = next(w for w in app.query(hub.Linked) if "SUB-ISSUES" in str(w.content))
            await pilot.click(section, offset=(3, 1))
            await self.settle(app, pilot)
            self.assertEqual(current(), ((REPO, "issues", 11), "issues"))
            self.assertIn("← #10", str(app.query_one("#back").content))

            await click_body()  # #12 は PR
            self.assertEqual(current(), ((REPO, "pr", 12), "pr"))
            self.assertIn("feat", self.text(app))
            self.assertIn("LINKED ISSUES", self.text(app))

            await click_body()  # 取得できない別 repo
            self.assertIn("not found", self.text(app))
            self.assertEqual(fake.opened, [])

            await pilot.press("backspace")
            await self.settle(app, pilot)
            self.assertEqual(current()[0], (REPO, "pr", 12))
            await pilot.click("#back", offset=(16, 0))  # "← #11 (backspace)" の上
            await self.settle(app, pilot)
            self.assertEqual(current()[0], (REPO, "issues", 11))
            await pilot.press("backspace")
            await self.settle(app, pilot)
            self.assertEqual(current()[0], (REPO, "issues", 10))
            self.assertEqual(app.query_one("#detail").scroll_y, scroll)
            await pilot.press("backspace")
            self.assertIsNone(app.current)
            self.assertTrue(app.query_one("#list").display)

            # 辿った先からでも一覧へ直接戻り, 履歴は残らない
            for key in ("escape", None):
                with self.subTest(key=key):
                    app.open_ref(url(10))
                    await self.settle(app, pilot)
                    app.open_ref(url(11))
                    await self.settle(app, pilot)
                    self.assertEqual(len(app.history), 1)
                    if key:
                        await pilot.press(key)
                    else:
                        await pilot.click("#back", offset=(3, 0))
                    await pilot.pause()
                    self.assertIsNone(app.current)
                    self.assertEqual(app.history, [])
                    self.assertTrue(app.query_one("#list").display)

    async def test_numbers_are_terminal_links(self):
        """cmd + クリックで端末が開けるよう, 番号に OSC 8 が付いている。"""

        def links(widget):
            return {
                segment.style.link
                for y in range(widget.size.height)
                for segment in widget.render_line(y)
                if segment.style and segment.style.link
            }

        body = "#7 [x](https://example.com/x) [f](docs/a.md)"
        fake = Fake(
            issues=[issue(10, kids=[11])],
            detail={"body": body, "state": "OPEN", "comments": [], "subIssues": {"nodes": [node(11)]}},
        )
        app = hub.RepoHub("/repo", fake)
        async with app.run_test(size=(60, 30)) as pilot:
            await self.settle(app, pilot)
            await pilot.press("tab")
            await self.settle(app, pilot)
            self.assertEqual(links(self.rows(app)[0].query_one(Static)), {url(10)})
            await pilot.press("enter")
            await self.settle(app, pilot)
            head, _, section = list(app.query("#detail > Static"))[:3]
            self.assertEqual(links(head), {url(10)})
            self.assertEqual(links(section), {url(11)})
            block = app.query_one(Markdown).query("MarkdownBlock").first()
            self.assertEqual(
                links(block),
                {url(7), "https://example.com/x", f"https://github.com/{REPO}/blob/HEAD/docs/a.md"},
            )

    async def test_browser_falls_back_when_rex_refuses(self):
        class Refusing(Fake):
            async def __call__(self, args, cwd=None):
                if args[0] == "rex":
                    self.calls.append(args)
                    return (1, "", "Rex.app is not accepting actions.")
                return await super().__call__(args, cwd)

        for platform, opened, notices in (("darwin", [url(1, "pull")], 0), ("linux", [], 1)):
            fake = Refusing(prs=[pr(1)])
            app = hub.RepoHub("/repo", fake)
            with (
                self.subTest(platform=platform),
                mock.patch.dict(os.environ, {"REX_BLOCK": "b"}),
            ):
                async with app.run_test(size=(40, 30)) as pilot:
                    await self.settle(app, pilot)
                    with mock.patch.object(hub.sys, "platform", platform):
                        await pilot.press("o")
                        await self.settle(app, pilot)
                    self.assertIn(["rex", "open", url(1, "pull")], fake.calls)
                    self.assertEqual(fake.opened, opened)
                    self.assertEqual(len(app._notifications), notices)

    async def test_hjkl_and_arrows_on_list(self):
        fake = Fake(
            prs=[pr(3), pr(2)],
            issues=[issue(10), issue(11)],
            detail={"body": "b", "state": "OPEN", "comments": []},
        )
        app = hub.RepoHub("/repo", fake)
        async with app.run_test(size=(40, 30)) as pilot:
            await self.settle(app, pilot)
            view = app.query_one("#list", ListView)
            for left, down, up, right in (("h", "j", "k", "l"), ("left", "down", "up", "right")):
                with self.subTest(right=right):
                    await pilot.press(down)
                    self.assertEqual(view.index, 1)
                    await pilot.press(up)
                    self.assertEqual(view.index, 0)
                    for key, kind in ((right, "issues"), (right, "issues"), (left, "pr"), (left, "pr")):
                        await pilot.press(key)
                        await self.settle(app, pilot)
                        self.assertEqual(app.kind, kind)
                        self.assertEqual(self.rows(app)[0].kind, kind)

            # タブをクリックした後も一覧を操作できる
            await pilot.click("#issues")
            await self.settle(app, pilot)
            await pilot.press("down", "left")
            await self.settle(app, pilot)
            self.assertEqual(app.kind, "pr")

            # 詳細では h / l や左右の矢印を押しても, 閉じずタブも変わらない
            await pilot.press("l")
            await self.settle(app, pilot)
            await pilot.press("enter")
            await self.settle(app, pilot)
            await pilot.press("l", "right", "left", "h")
            await self.settle(app, pilot)
            self.assertIsNotNone(app.current)
            self.assertEqual(app.kind, "issues")

    async def test_file_links_open_inside(self):
        fake = Fake(
            prs=[pr(1)],
            detail={"body": "[f](docs/管理.md)", "state": "OPEN", "comments": []},
        )
        fake.files = {
            "docs/%E7%AE%A1%E7%90%86.md?ref=HEAD": "---\nid: 1\n---\n[s](./run.sh)\n".encode(),
            "docs/run.sh?ref=HEAD": b"echo hi\n" * 3 + b"\x1b[31m",
            "docs/a.png?ref=HEAD": b"\x89PNG\xff",
            "docs/big?ref=HEAD": {"type": "file", "encoding": "none", "content": ""},
            "docs?ref=HEAD": [
                {"type": "file", "name": "run.sh", "path": "docs/run.sh"},
                {"type": "dir", "name": "sub", "path": "docs/sub"},
            ],
        }
        blob = f"https://github.com/{REPO}/blob/HEAD"
        app = hub.RepoHub("/repo", fake)
        async with app.run_test(size=(60, 30)) as pilot:
            async def show(link):
                app.open_ref(link)
                await self.settle(app, pilot)
                return self.text(app)

            await self.settle(app, pilot)
            await pilot.press("enter")
            await self.settle(app, pilot)
            block = app.query_one(Markdown).query("MarkdownBlock").first()
            await pilot.click(block, offset=(0, 0))
            await self.settle(app, pilot)
            self.assertEqual(app.current[1], "file")
            self.assertIn("docs/管理.md", self.text(app))
            fence, link = list(app.query_one(Markdown).children)[:2]
            self.assertEqual(type(fence).__name__, "MarkdownFence")

            await pilot.click(link, offset=(0, 0))  # ファイルの場所から辿る相対リンク
            await self.settle(app, pilot)
            self.assertEqual(app.current[0]["path"], "docs/run.sh")
            self.assertIn("← 管理.md", str(app.query_one("#back").content))
            code = list(app.query("#detail > Static"))[-1].content
            self.assertEqual(code.lexer.name, "Bash")
            self.assertNotIn("\x1b", code.code)

            self.assertEqual(fake.opened, [])
            await pilot.press("o")
            await self.settle(app, pilot)
            self.assertEqual(fake.opened, [f"{blob}/docs/run.sh"])

            await pilot.press("backspace", "backspace")
            await self.settle(app, pilot)
            self.assertEqual(app.current[1], "pr")

            self.assertIn("sub/\nrun.sh", await show(f"{blob}/docs"))
            self.assertIn("テキストではない", await show(f"{blob}/docs/a.png"))
            self.assertIn("表示できません", await show(f"{blob}/docs/big"))
            self.assertIn("ありません", await show(f"{blob}/none.md"))
            await pilot.press("escape")
            self.assertTrue(app.query_one("#list").display)

    async def test_back_to_list(self):
        fake = Fake(
            prs=[pr(3), pr(2)],
            detail={"body": "line\n\n" * 60, "state": "OPEN", "comments": []},
        )
        app = hub.RepoHub("/repo", fake)
        async with app.run_test(size=(40, 30)) as pilot:
            await self.settle(app, pilot)
            await pilot.press("j")
            self.assertFalse(app.query_one("#back").display)
            for key in ("escape", "backspace", None):
                with self.subTest(key=key):
                    await pilot.press("enter")
                    await self.settle(app, pilot)
                    self.assertTrue(app.query_one("#back").display)
                    if key:
                        await pilot.press(key)
                    else:  # スクロールしていてもクリックできる
                        await pilot.press("j", "j", "j")
                        self.assertGreater(app.query_one("#detail").scroll_y, 0)
                        await pilot.click("#back", offset=(3, 0))
                    await pilot.pause()
                    self.assertIsNone(app.current)
                    self.assertTrue(app.query_one("#list").display)
                    self.assertFalse(app.query_one("#back").display)
                    self.assertEqual(app.query_one("#list", ListView).index, 1)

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
