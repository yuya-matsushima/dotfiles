# /// script
# requires-python = ">=3.12"
# dependencies = ["textual==8.2.8"]
# ///
"""今のリポジトリの open な PR / Issue を一覧する TUI (Rex の右ペイン向け)。"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlsplit

from rich.style import Style
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.widgets import ListItem, ListView, Markdown, Static, Tab, Tabs

PR_LIMIT = 30
ISSUE_LIMIT = 50
COMMENT_LIMIT = 30

PR_FIELDS = (
    "number,title,state,author,isDraft,reviewDecision,statusCheckRollup,"
    "updatedAt,url,closingIssuesReferences"
)
# parent / subIssues には gh 2.94 以降が必要。PLAIN は古い gh や
# sub-issue のない GHES 向けの fallback。
ISSUE_FIELDS = (
    "number,title,state,author,labels,comments,updatedAt,url,parent,"
    "subIssues,subIssuesSummary,closedByPullRequestsReferences"
)
ISSUE_FIELDS_PLAIN = "number,title,state,author,labels,comments,updatedAt,url"
PR_DETAIL_FIELDS = (
    "number,title,body,additions,deletions,changedFiles,baseRefName,headRefName,"
    "isDraft,reviewDecision,statusCheckRollup,comments,url,state,createdAt,updatedAt"
)
ISSUE_DETAIL_FIELDS = "number,title,body,state,labels,comments,url,createdAt,updatedAt"

FAILING = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}

# (終了コード, stdout, stderr)
Result = tuple[int, str, str]
Runner = Callable[[list[str], str | None], Awaitable[Result]]


# ---------------------------------------------------------------------------
# UI に依存しない変換
# ---------------------------------------------------------------------------


def clean(value: object) -> str:
    """外部由来の文字列から端末の制御文字を取り除く。"""
    text = str(value or "").replace("\r\n", "\n")
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text)


def parse_github(url: str) -> str | None:
    """github.com の remote URL を owner/name にする。それ以外は None。"""
    m = re.search(
        r"(?:^|//|@)(?:ssh\.)?github\.com(?::\d+/|[:/])([^/\s]+)/([^/\s]+?)(?:\.git)?/?$",
        url.strip(),
    )
    return f"{m[1]}/{m[2]}" if m else None


def time_ago(iso: str | None, now: datetime | None = None) -> str:
    if not iso:
        return ""
    try:
        then = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return ""
    s = max(0, ((now or datetime.now(timezone.utc)) - then).total_seconds())
    if s < 60:
        return "now"
    for limit, unit, name in (
        (3600, 60, "m"),
        (86400, 3600, "h"),
        (86400 * 30, 86400, "d"),
        (86400 * 365, 86400 * 30, "mo"),
    ):
        if s < limit:
            return f"{int(s // unit)}{name}"
    return f"{int(s // (86400 * 365))}y"


def review_badge(decision: str | None) -> tuple[str, str] | None:
    return {
        "APPROVED": ("APPROVED", "green"),
        "CHANGES_REQUESTED": ("CHANGES", "red"),
        "REVIEW_REQUIRED": ("REVIEW", "dim"),
    }.get(decision or "")


def check_badge(item: dict) -> tuple[str, str] | None:
    checks = item.get("statusCheckRollup") or []
    if not checks:
        return None
    failing = pending = 0
    for check in checks:
        # CheckRun は status / conclusion, StatusContext は state を持つ
        conclusion = str(check.get("conclusion") or check.get("state") or "").upper()
        status = str(check.get("status") or "").upper()
        if conclusion in FAILING:
            failing += 1
        elif conclusion in ("", "PENDING", "EXPECTED") or (status and status != "COMPLETED"):
            pending += 1
    if failing:
        return (f"✗{failing}", "red")
    if pending:
        return (f"●{pending}", "yellow")
    return ("✓", "green")


@dataclass
class Row:
    item: dict
    depth: int = 0


def group_issues(issues: list[dict]) -> tuple[list[Row], dict[str, list[dict]]]:
    """sub-issue を親の下に並べた行と、親 URL → 子の対応を返す。

    番号は repo をまたぐと衝突するので URL で同一視する。描くのは 3 階層まで。
    それより深いものや循環するものは上の階層に残し、open な issue は必ず一度出す。
    """
    listed = {issue["url"]: issue for issue in issues}
    index = dict(listed)
    children: dict[str, list[dict]] = {}
    for issue in issues:
        nodes = (issue.get("subIssues") or {}).get("nodes") or []
        kids = [
            index.setdefault(node["url"], node) for node in nodes if node["url"] != issue["url"]
        ]
        kids.sort(key=lambda k: (k.get("state") == "CLOSED", k["number"]))
        if kids:
            children[issue["url"]] = kids

    shown: set[str] = set()
    trees: dict[str, list[Row]] = {}

    def walk(item: dict, depth: int, rows: list[Row]) -> None:
        shown.add(item["url"])
        rows.append(Row(item, depth))
        if depth >= 2:
            return
        for kid in children.get(item["url"], []):
            if kid["url"] not in shown:
                walk(kid, depth + 1, rows)

    def parent_url(issue: dict) -> str | None:
        return (issue.get("parent") or {}).get("url")

    def plant(issue: dict) -> None:
        trees[issue["url"]] = []
        walk(issue, 0, trees[issue["url"]])

    for issue in issues:
        if parent_url(issue) not in listed and issue["url"] not in shown:
            plant(issue)
    # 残りは深すぎる子か循環。親が表示済みのものから順に根にする。
    while rest := [issue for issue in issues if issue["url"] not in shown]:
        plant(next((i for i in rest if parent_url(i) in shown), rest[0]))

    rows = [row for issue in issues for row in trees.get(issue["url"], [])]
    return rows, children


def parse_stacks(data: object) -> dict[int, dict]:
    """stacks API の応答を PR 番号 → その PR を含む stack にする。"""
    result: dict[int, dict] = {}
    if not isinstance(data, list):
        return result
    # open な stack を後に処理して優先する
    for stack in sorted(data, key=lambda s: bool(s.get("open"))):
        members = [
            {**pr, "position": i + 1} for i, pr in enumerate(stack.get("pull_requests") or [])
        ]
        entry = {
            "number": stack.get("number"),
            "size": stack.get("size") or len(members),
            "members": members,
        }
        for member in members:
            result[member["number"]] = {**entry, "position": member["position"]}
    return result


def group_prs(prs: list[dict], stacks: dict[int, dict]) -> list[Row]:
    """stack の open な PR を、最下層の open PR の下に並べる。"""
    by_number = {pr["number"]: pr for pr in prs}
    under: dict[int, list[dict]] = {}
    placed: set[int] = set()
    seen: set[int] = set()
    for pr in prs:
        stack = stacks.get(pr["number"])
        if not stack or stack["number"] in seen:
            continue
        seen.add(stack["number"])
        present = [
            by_number[m["number"]]
            for m in stack["members"]
            if m["number"] in by_number and m["number"] not in placed
        ]
        if len(present) < 2:
            continue
        under[present[0]["number"]] = present[1:]
        placed.update(p["number"] for p in present[1:])
    rows: list[Row] = []
    for pr in prs:
        if pr["number"] in placed:
            continue
        rows.append(Row(pr))
        rows.extend(Row(kid, 1) for kid in under.get(pr["number"], []))
    return rows


def same_repo(ref: dict, repo: str) -> bool:
    repository = ref.get("repository") or {}
    owner = (repository.get("owner") or {}).get("login")
    name = repository.get("name")
    if not owner or not name:
        return True
    return f"{owner}/{name}".lower() == repo.lower()


@dataclass
class RepoData:
    repo: str
    root: str
    prs: list[dict] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)
    stacks: dict[int, dict] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.issue_rows, self.sub_issues = group_issues(self.issues)
        self.pr_rows = group_prs(self.prs, self.stacks)
        self.pr_by_number = {pr["number"]: pr for pr in self.prs}
        self.issue_by_url = {
            item["url"]: item for kids in self.sub_issues.values() for item in kids
        }
        self.issue_by_url.update({issue["url"]: issue for issue in self.issues})
        self.issue_prs: dict[str, list[dict]] = {}
        for issue in self.issues:
            refs = [
                self.pr_by_number.get(ref["number"], ref)
                for ref in issue.get("closedByPullRequestsReferences") or []
                if same_repo(ref, self.repo)
            ]
            if refs:
                self.issue_prs[issue["url"]] = refs
        self.pr_issues: dict[int, list[dict]] = {}
        for pr in self.prs:
            refs = [
                self.issue_by_url.get(ref["url"], ref)
                for ref in pr.get("closingIssuesReferences") or []
                if same_repo(ref, self.repo)
            ]
            if refs:
                self.pr_issues[pr["number"]] = refs


# ---------------------------------------------------------------------------
# 外部コマンド
# ---------------------------------------------------------------------------


class LoadError(Exception):
    pass


async def run_command(args: list[str], cwd: str | None = None) -> Result:
    env = {**os.environ, "GH_PROMPT_DISABLED": "1", "GIT_TERMINAL_PROMPT": "0"}
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            cwd=cwd,
            env=env,
            # 子プロセスに TUI の入力を読ませない
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as e:
        return (127, "", f"{args[0]}: {e.strerror}")
    try:
        out, err = await asyncio.wait_for(proc.communicate(), 30)
    except TimeoutError:
        return (124, "", f"{args[0]}: timeout")
    finally:
        if proc.returncode is None:
            proc.kill()
    return (proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace"))


def gh_error(stderr: str, fallback: str) -> LoadError:
    if "gh auth login" in stderr:
        return LoadError("gh が未認証です。`gh auth login` を実行して r で再取得してください。")
    return LoadError(clean(stderr).strip() or fallback)


def parse_json(text: str) -> object:
    try:
        return json.loads(text)
    except ValueError:
        raise LoadError("gh の出力を解析できませんでした。") from None


async def resolve_repo(run: Runner, cwd: str) -> tuple[str, str]:
    code, out, err = await run(["git", "rev-parse", "--show-toplevel"], cwd)
    if code == 127:
        raise LoadError(clean(err))
    if code != 0:
        raise LoadError("git リポジトリではありません。")
    root = out.strip()
    code, out, _ = await run(["git", "remote", "get-url", "origin"], root)
    repo = parse_github(out) if code == 0 else None
    if not repo:
        code, out, err = await run(
            ["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"], root
        )
        if code == 127 or "gh auth login" in err:
            raise gh_error(err, "gh repo view failed")
        repo = out.strip() if code == 0 else None
    if not repo:
        raise LoadError("GitHub のリポジトリではありません。")
    return repo, root


async def load_repo(run: Runner, cwd: str) -> RepoData:
    repo, root = await resolve_repo(run, cwd)

    def issue_list(fields: str) -> Awaitable[Result]:
        args = ["gh", "issue", "list", "--repo", repo, "--limit", str(ISSUE_LIMIT)]
        return run([*args, "--json", fields], root)

    prs, issues, stacks = await asyncio.gather(
        run(
            ["gh", "pr", "list", "--repo", repo, "--limit", str(PR_LIMIT), "--json", PR_FIELDS],
            root,
        ),
        issue_list(ISSUE_FIELDS),
        run(["gh", "api", f"repos/{repo}/stacks?per_page=100"], root),
    )
    if issues[0] != 0 and re.search(
        r"unknown json field|doesn't exist|does not exist|not supported", issues[2], re.I
    ):
        issues = await issue_list(ISSUE_FIELDS_PLAIN)
    if prs[0] != 0:
        raise gh_error(prs[2], "gh pr list failed")
    if issues[0] != 0:
        # issue を無効にしている repo でも PR は見せる
        if "disabled issues" not in issues[2]:
            raise gh_error(issues[2], "gh issue list failed")
        issues = (0, "[]", "")
    # stack がない・使えない repo は 404 になる。一覧全体は失敗させない。
    try:
        stack_map = parse_stacks(json.loads(stacks[1])) if stacks[0] == 0 else {}
    except (ValueError, KeyError, TypeError, AttributeError):
        stack_map = {}
    return RepoData(repo, root, parse_json(prs[1]), parse_json(issues[1]), stack_map)


def open_command(url: str, env: dict[str, str], platform: str) -> list[str] | None:
    """URL を開くコマンド。http(s) 以外は None。"""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    if env.get("REX_BLOCK"):
        # リモートの host で動いていても手元の Mac で開く
        return ["rex", "open", url]
    return ["open" if platform == "darwin" else "xdg-open", url]


# ---------------------------------------------------------------------------
# 表示
# ---------------------------------------------------------------------------


def link(text: str, url: str, style: str = "bold cyan underline") -> Text:
    """クリックでブラウザを開く文字列。"""
    return Text(text, style=Style.parse(style) + Style(meta={"url": url}))


def item_ref(item: dict, repo: str) -> str:
    """別 repo の sub-issue は repo 名を付けて区別する。"""
    m = re.match(r"https://github\.com/([^/]+/[^/]+)/", item.get("url") or "")
    prefix = m[1] if m and m[1].lower() != repo.lower() else ""
    return f"{prefix}#{item['number']}"


def row_text(row: Row, kind: str, data: RepoData) -> Text:
    item = row.item
    closed = item.get("state") == "CLOSED"
    indent = "  " * row.depth
    head = Text(indent)
    if row.depth:
        head.append("└ ", "dim")
    head.append_text(link(item_ref(item, data.repo), item["url"]))

    def badge(text: str, style: str) -> None:
        head.append(" ")
        head.append(text, style)

    if kind == "pr":
        if item.get("isDraft"):
            badge("DRAFT", "dim")
        for found in (review_badge(item.get("reviewDecision")), check_badge(item)):
            if found:
                badge(*found)
        stack = data.stacks.get(item["number"])
        if stack:
            badge(f"stack {stack['position']}/{stack['size']}", "magenta")
    else:
        if closed:
            badge("closed", "magenta")
        summary = item.get("subIssuesSummary") or {}
        if summary.get("total"):
            done = summary.get("completed", 0) >= summary["total"]
            badge(f"{summary.get('completed', 0)}/{summary['total']}", "green" if done else "yellow")
        if data.issue_prs.get(item["url"]):
            badge("PR", "cyan")
    if ago := time_ago(item.get("updatedAt")):
        badge(ago, "dim")

    title = indent + ("  " if row.depth else "") + clean(item.get("title")).replace("\n", " ")
    text = Text.assemble(head, "\n", title)
    if closed:
        text.stylize("dim")
    return text


def ref_line(item: dict, repo: str, note: str = "") -> Text:
    """詳細画面の関連 issue / PR の 1 行。"""
    line = Text("  ")
    line.append_text(link(item_ref(item, repo), item["url"]))
    if note:
        line.append(f" {note}", "dim")
    if title := clean(item.get("title")):
        line.append(" " + title.replace("\n", " "))
    if item.get("state") == "CLOSED":
        line.stylize("dim")
    return line


class Linked(Static):
    """link() の部分をクリックすると URL を開く Static。"""

    def on_click(self, event: events.Click) -> None:
        if url := event.style.meta.get("url"):
            # 行の選択 (詳細を開く) に伝えない
            event.stop()
            self.app.open_url(url)


class ItemRow(ListItem):
    def __init__(self, item: dict, kind: str, text: Text) -> None:
        super().__init__(Linked(text))
        self.item = item
        self.kind = kind


class RepoHub(App[None]):
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    #repo { height: 1; padding: 0 1; text-style: bold; text-wrap: nowrap; text-overflow: ellipsis; }
    #message { height: auto; padding: 1; }
    #list { height: 1fr; }
    #list Static { height: 2; text-wrap: nowrap; text-overflow: ellipsis; }
    #detail { height: 1fr; padding: 0 1; display: none; }
    #detail > Static { margin-bottom: 1; }
    #detail Markdown { padding: 0; margin-bottom: 1; }
    """
    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("escape", "back", "Back"),
        Binding("tab,shift+tab", "switch_tab", "Tab", priority=True),
        Binding("j", "move(1)", "Down"),
        Binding("k", "move(-1)", "Up"),
        Binding("o", "browse", "Browser"),
        Binding("r", "refresh", "Refresh"),
    ]

    def __init__(self, cwd: str | None = None, run: Runner = run_command) -> None:
        super().__init__()
        self.cwd = cwd or os.getcwd()
        self.run_cmd = run
        self.data: RepoData | None = None
        self.kind = "pr"
        self.cursor: dict[str, str] = {}  # タブごとの選択中 URL
        self.current: tuple[dict, str] | None = None  # 詳細に出している item
        self.details: dict[str, dict] = {}
        self._list_lock = asyncio.Lock()
        self._detail_lock = asyncio.Lock()

    def compose(self) -> ComposeResult:
        yield Static("Loading…", id="repo", markup=False)
        yield Tabs(Tab("PR", id="pr"), Tab("Issues", id="issues"))
        yield Static("読み込み中…", id="message", markup=False)
        yield ListView(id="list")
        yield VerticalScroll(id="detail")

    def on_mount(self) -> None:
        self.query_one("#list", ListView).focus()
        self.action_refresh()

    # -- 一覧 ---------------------------------------------------------------

    def action_refresh(self) -> None:
        self.details.clear()
        self.query_one("#repo", Static).update(self.repo_title("読み込み中…"))
        self.run_worker(self.load(), group="list", exclusive=True)

    def repo_title(self, status: str = "") -> Text:
        repo = self.data.repo if self.data else ""
        return Text(" ".join(part for part in (repo, status) if part))

    async def load(self) -> None:
        try:
            self.data = await load_repo(self.run_cmd, self.cwd)
            error = ""
        except LoadError as e:
            self.data, error = None, str(e)
        except Exception as e:  # traceback で画面を壊さない
            self.data, error = None, clean(f"読み込みに失敗しました: {e!r}")
        self.query_one("#repo", Static).update(self.repo_title() if self.data else Text("repo-hub"))
        for kind, label in (("pr", "PR"), ("issues", "Issues")):
            count = ""
            if self.data:
                count = f" {len(self.data.prs if kind == 'pr' else self.data.issues)}"
            self.query_one(f"Tabs #{kind}", Tab).label = label + count
        await self.show_list(error)
        if self.current:
            if self.data:
                self.load_detail(*self.current)
            else:
                self.action_back()

    async def show_list(self, error: str = "") -> None:
        async with self._list_lock:
            view = self.query_one("#list", ListView)
            message = self.query_one("#message", Static)
            kind = self.kind
            rows: list[Row] = []
            if self.data:
                rows = self.data.pr_rows if kind == "pr" else self.data.issue_rows
                if not rows:
                    error = "open な PR はありません。" if kind == "pr" else "open な Issue はありません。"
            elif not error:
                error = str(message.content)
            selected = self.cursor.get(kind)
            await view.clear()
            message.update(Text(error))
            message.display = bool(error) and not self.current
            if rows:
                await view.extend(
                    ItemRow(row.item, kind, row_text(row, kind, self.data)) for row in rows
                )
                view.index = next(
                    (i for i, row in enumerate(rows) if row.item["url"] == selected), 0
                )

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        if isinstance(event.item, ItemRow):
            self.cursor[event.item.kind] = event.item.item["url"]

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if isinstance(event.item, ItemRow):
            self.open_detail(event.item.item, event.item.kind)

    async def on_tabs_tab_activated(self, event: Tabs.TabActivated) -> None:
        kind = event.tab.id or "pr"
        if kind == self.kind:
            return
        self.kind = kind
        self.action_back()
        await self.show_list()

    def action_switch_tab(self) -> None:
        self.query_one(Tabs).active = "issues" if self.kind == "pr" else "pr"

    # -- 詳細 ---------------------------------------------------------------

    def open_detail(self, item: dict, kind: str) -> None:
        self.current = (item, kind)
        self.query_one("#list").display = False
        self.query_one("#message").display = False
        detail = self.query_one("#detail", VerticalScroll)
        detail.display = True
        detail.focus()
        detail.scroll_home(animate=False)
        self.load_detail(item, kind)

    def action_back(self) -> None:
        if not self.current:
            return
        self.current = None
        self.workers.cancel_group(self, "detail")
        self.query_one("#detail").display = False
        self.query_one("#message").display = bool(str(self.query_one("#message", Static).content))
        view = self.query_one("#list", ListView)
        view.display = True
        view.focus()

    def load_detail(self, item: dict, kind: str) -> None:
        self.run_worker(self.show_detail(item, kind), group="detail", exclusive=True)

    async def show_detail(self, item: dict, kind: str) -> None:
        url = item["url"]
        detail = self.details.get(url)
        if detail is None:
            await self.fill_detail(item, kind, [Static("読み込み中…", markup=False)])
            command = "pr" if kind == "pr" else "issue"
            fields = PR_DETAIL_FIELDS if kind == "pr" else ISSUE_DETAIL_FIELDS
            root = self.data.root if self.data else self.cwd
            code, out, err = await self.run_cmd(["gh", command, "view", url, "--json", fields], root)
            try:
                if code != 0:
                    raise gh_error(err, f"gh {command} view failed")
                detail = self.details[url] = parse_json(out)
            except LoadError as e:
                await self.fill_detail(item, kind, [Static(Text(str(e), "red"))])
                return
        try:
            widgets = self.detail_widgets(item, kind, detail)
        except Exception as e:  # traceback で画面を壊さない
            widgets = [Static(Text(clean(f"表示に失敗しました: {e!r}"), "red"))]
        await self.fill_detail(item, kind, widgets)

    async def fill_detail(self, item: dict, kind: str, widgets: list) -> None:
        async with self._detail_lock:
            data = self.data
            box = self.query_one("#detail", VerticalScroll)
            head = link(item_ref(item, data.repo if data else ""), item["url"])
            head.append(" " + clean(item.get("title")).replace("\n", " "), Style(bold=True))
            await box.remove_children()
            await box.mount_all([Linked(head), *widgets])

    def detail_widgets(self, item: dict, kind: str, detail: dict) -> list:
        data = self.data
        if not data:
            return []

        meta = Text(clean(detail.get("state")).lower())
        if kind == "pr":
            if detail.get("isDraft"):
                meta.append(" DRAFT", "dim")
            for found in (review_badge(detail.get("reviewDecision")), check_badge(detail)):
                if found:
                    meta.append(" ")
                    meta.append(*found)
            meta.append(
                f"\n{clean(detail.get('headRefName'))} → {clean(detail.get('baseRefName'))}"
                f"\n+{detail.get('additions', 0)} −{detail.get('deletions', 0)}"
                f" · {detail.get('changedFiles', 0)} files"
            )
        else:
            for label in detail.get("labels") or []:
                meta.append(f" [{clean(label.get('name'))}]", "cyan")
        widgets: list = [Static(meta)]

        def section(title: str, lines: list[Text]) -> None:
            if lines:
                widgets.append(Linked(Text("\n").join([Text(title, "bold dim"), *lines])))

        if kind == "pr":
            refs = []
            for issue in data.pr_issues.get(item["number"], []):
                refs.append(ref_line(issue, data.repo))
                if parent := issue.get("parent"):
                    refs.append(ref_line(parent, data.repo, "(親)"))
            section("LINKED ISSUES", refs)
            if stack := data.stacks.get(item["number"]):
                lines = []
                for member in stack["members"]:  # 下の層から
                    number = member["number"]
                    pr = data.pr_by_number.get(number)
                    state = "merged" if member.get("merged_at") else member.get("state", "")
                    note = f"{member['position']}/{stack['size']}"
                    if member.get("draft"):
                        note += " draft"
                    if state != "open":
                        note += f" {state}"
                    line = ref_line(
                        {
                            "number": number,
                            "url": f"https://github.com/{data.repo}/pull/{number}",
                            "title": (pr or {}).get("title")
                            or (member.get("head") or {}).get("ref"),
                        },
                        data.repo,
                        note,
                    )
                    if number == item["number"]:
                        line.stylize("reverse")
                    lines.append(line)
                section(f"STACK {stack['number']}", lines)
        else:
            if parent := item.get("parent"):
                section("PARENT", [ref_line(parent, data.repo)])
            section("PULL REQUESTS", [ref_line(p, data.repo) for p in data.issue_prs.get(item["url"], [])])
            section(
                "SUB-ISSUES",
                [
                    ref_line(kid, data.repo, "✓" if kid.get("state") == "CLOSED" else "○")
                    for kid in data.sub_issues.get(item["url"], [])
                ],
            )

        widgets.append(Markdown(clean(detail.get("body")).strip() or "*No description.*", open_links=False))
        comments = detail.get("comments") or []
        if len(comments) > COMMENT_LIMIT:
            widgets.append(
                Static(Text(f"古いコメント {len(comments) - COMMENT_LIMIT} 件は省略", "dim"))
            )
        for comment in comments[-COMMENT_LIMIT:]:
            author = clean((comment.get("author") or {}).get("login")) or "ghost"
            widgets.append(
                Static(Text(f"── @{author} {time_ago(comment.get('createdAt'))}", "bold dim"))
            )
            widgets.append(Markdown(clean(comment.get("body")), open_links=False))
        return widgets

    # -- 操作 ---------------------------------------------------------------

    def action_move(self, step: int) -> None:
        if self.current:
            self.query_one("#detail", VerticalScroll).scroll_relative(y=step * 2, animate=False)
            return
        view = self.query_one("#list", ListView)
        view.focus()
        view.action_cursor_down() if step > 0 else view.action_cursor_up()

    def action_browse(self) -> None:
        if self.current:
            self.open_url(self.current[0]["url"])
            return
        row = self.query_one("#list", ListView).highlighted_child
        if isinstance(row, ItemRow):
            self.open_url(row.item["url"])

    def on_markdown_link_clicked(self, event: Markdown.LinkClicked) -> None:
        event.stop()
        self.open_url(event.href)

    def open_url(self, url: str, *, new_tab: bool = True) -> None:
        """App.open_url を置き換え、すべてのリンクをここに通す。"""
        command = open_command(url, dict(os.environ), sys.platform)
        if not command:
            self.notify(f"開けない URL です: {clean(url)}", severity="warning", markup=False)
            return
        self.run_worker(self.spawn_browser(command), group="browser")

    async def spawn_browser(self, command: list[str]) -> None:
        code, _, err = await self.run_cmd(command, None)
        if code != 0:
            self.notify(
                f"ブラウザを開けませんでした: {clean(err).strip()}", severity="error", markup=False
            )


if __name__ == "__main__":
    RepoHub().run()
