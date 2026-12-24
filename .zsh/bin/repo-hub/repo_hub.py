# /// script
# requires-python = ">=3.12"
# dependencies = ["textual==8.2.8"]
# ///
"""今のリポジトリの open な PR / Issue を一覧する TUI (Rex の右ペイン向け)。"""

from __future__ import annotations

import ast
import asyncio
import base64
import json
import os
import posixpath
import re
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import quote, unquote, urlsplit

from markdown_it import MarkdownIt
from markdown_it.token import Token
from rich.style import Style
from rich.syntax import Syntax
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.content import Content, Span
from textual.style import Style as ContentStyle
from textual.widgets import ListItem, ListView, Markdown, Static, Tab, Tabs
from textual.widgets._markdown import MarkdownBlock

PR_LIMIT = 30
ISSUE_LIMIT = 50
COMMENT_LIMIT = 30
FILE_LINE_LIMIT = 3000

PR_FIELDS = (
    "number,title,state,author,assignees,isDraft,reviewDecision,statusCheckRollup,"
    "createdAt,url,closingIssuesReferences"
)
# parent / subIssues には gh 2.94 以降が必要。PLAIN は古い gh や
# sub-issue のない GHES 向けの fallback。
ISSUE_FIELDS = (
    "number,title,state,author,assignees,labels,comments,createdAt,url,parent,"
    "subIssues,subIssuesSummary,closedByPullRequestsReferences"
)
ISSUE_FIELDS_PLAIN = "number,title,state,author,assignees,labels,comments,createdAt,url"
PR_DETAIL_FIELDS = (
    "number,title,body,additions,deletions,changedFiles,baseRefName,headRefName,"
    "isDraft,reviewDecision,statusCheckRollup,comments,url,state,"
    "closingIssuesReferences,author,assignees,createdAt,reviewRequests,latestReviews"
)
ISSUE_DETAIL_FIELDS_PLAIN = (
    "number,title,body,state,labels,comments,url,author,assignees,createdAt"
)
ISSUE_DETAIL_FIELDS = (
    f"{ISSUE_DETAIL_FIELDS_PLAIN},parent,subIssues,closedByPullRequestsReferences"
)
# gh や GHES が新しい field を知らないときのエラー
UNSUPPORTED = re.compile(r"unknown json field|doesn't exist|does not exist|not supported", re.I)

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


def iso_date(iso: str | None, now: datetime | None = None) -> str:
    """ローカル時刻の ISO 8601 表記。今日なら時刻 (18:02), それ以外は日付 (2026-12-23)。"""
    try:
        then = datetime.fromisoformat((iso or "").replace("Z", "+00:00")).astimezone()
    except ValueError:
        return ""
    today = (now or datetime.now(timezone.utc)).astimezone().date()
    return then.strftime("%H:%M") if then.date() == today else then.date().isoformat()


def review_badge(decision: str | None) -> tuple[str, str] | None:
    return {
        "APPROVED": ("APPROVED", "green"),
        "CHANGES_REQUESTED": ("CHANGES", "red"),
        "REVIEW_REQUIRED": ("REVIEW", "dim"),
    }.get(decision or "")


DRAFT = (" DRAFT ", "bold black on yellow")
REVIEW_STATES = {
    "APPROVED": ("✓", "green"),
    "CHANGES_REQUESTED": ("✗ 変更依頼", "red"),
    "COMMENTED": ("コメント", "dim"),
    "DISMISSED": ("取り消し", "dim"),
}


def user_name(user: dict | None) -> str:
    """@login。レビュー依頼先が team のときは slug か name。"""
    user = user or {}
    name = user.get("login") or user.get("slug") or user.get("name")
    return "@" + clean(name).removeprefix("app/") if name else ""


def assignee_names(item: dict) -> list[str]:
    return [name for user in item.get("assignees") or [] if (name := user_name(user))]


def people_text(item: dict, kind: str) -> Text:
    """詳細に出す作成者, 担当者, レビュアー。"""
    created = iso_date(item.get("createdAt"))
    text = Text("作成 ", "dim")
    text.append(f"{user_name(item.get('author')) or '@ghost'} {created}".rstrip(), "not dim")
    text.append("\n担当 ")
    text.append(" ".join(assignee_names(item)) or "なし", "not dim")
    if kind != "pr":
        return text
    # 再依頼された人は latestReviews にも残るので, 依頼中を優先する
    waiting = [name for user in item.get("reviewRequests") or [] if (name := user_name(user))]
    reviews = [(name, ("待ち", "yellow")) for name in waiting]
    for review in item.get("latestReviews") or []:
        name = user_name(review.get("author"))
        state = REVIEW_STATES.get(review.get("state"))
        if name and state and name not in waiting:
            reviews.append((name, state))
    if reviews:
        text.append("\nレビュー")
        for name, (label, style) in reviews:
            text.append(f" {name} ", "not dim")
            text.append(label, style if style == "dim" else f"not dim {style}")
    return text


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


def parse_ref(url: str) -> tuple[str, str, int] | None:
    """issue / PR の URL を (repo, kind, 番号) にする。それ以外の URL は None。"""
    m = re.match(
        r"https://github\.com/([\w.-]+/[\w.-]+)/(issues|pull)/(\d+)/?(?:[?#].*)?$", url, re.A
    )
    return (m[1], "pr" if m[2] == "pull" else "issues", int(m[3])) if m else None


def split_refs(text: str, repo: str) -> list[tuple[str, str | None]]:
    """本文を #12 / owner/repo#12 の前後で切り, (文字列, URL か None) に分ける。

    issue か PR かは番号だけでは分からないので, URL は issues で作り, 取得時に直す。
    """
    parts: list[tuple[str, str | None]] = []
    end = 0
    pattern = r"(?<![\w/&#.-])([\w.-]+/[\w.-]+)?#(\d{1,9})(?!\w)"
    for m in re.finditer(pattern, text, re.A):
        parts.append((text[end : m.start()], None))
        parts.append((m[0], f"https://github.com/{m[1] or repo}/issues/{m[2]}"))
        end = m.end()
    parts.append((text[end:], None))
    return [part for part in parts if part[0]]


def parse_file(url: str) -> tuple[str, str, str] | None:
    """GitHub のファイル / フォルダの URL を (repo, ref, パス) にする。それ以外は None。"""
    m = re.match(
        r"https://github\.com/([\w.-]+/[\w.-]+)/(?:blob|tree)/([^/?#]+)/([^?#]+)", url, re.A
    )
    return (m[1], unquote(m[2]), unquote(m[3]).rstrip("/")) if m else None


def file_url(href: str, repo: str, ref: str = "HEAD", base: str = "") -> str:
    """repo 内のファイルへの相対リンクを GitHub の URL にする。それ以外はそのまま返す。

    base はリンクが書かれたファイルのフォルダ。issue / PR の本文には基準になる
    場所がないので, repo の直下から辿る。
    """
    try:
        parts = urlsplit(href)
    except ValueError:
        return href
    if parts.scheme or parts.netloc or not parts.path:
        return href
    # 先頭に / を付けて正規化すると, ../ で repo の外に出ない
    folder = "" if parts.path.startswith("/") else quote(base)
    path = posixpath.normpath(posixpath.join("/", folder, parts.path.lstrip("/")))
    query = f"?{parts.query}" if parts.query else ""
    fragment = f"#{parts.fragment}" if parts.fragment else ""
    return f"https://github.com/{repo}/blob/{quote(ref)}{path.rstrip('/')}{query}{fragment}"


def markdown_parser(repo: str, ref: str = "HEAD", base: str = "") -> MarkdownIt:
    """#12 と相対リンクを GitHub へのリンクにする Markdown パーサー。

    コードと既存のリンクの中の #12 は変えない。
    """

    def link_refs(state) -> None:
        for block in state.tokens:
            if block.type != "inline":
                continue
            children: list[Token] = []
            in_link = 0
            for token in block.children or []:
                in_link += token.nesting if token.type in ("link_open", "link_close") else 0
                if token.type == "link_open":
                    token.attrs["href"] = file_url(
                        str(token.attrs.get("href") or ""), repo, ref, base
                    )
                if token.type != "text" or in_link:
                    children.append(token)
                    continue
                for text, url in split_refs(token.content, repo):
                    child = Token("text", "", 0, content=text)
                    if url:
                        opening = Token("link_open", "a", 1, attrs={"href": url})
                        children += [opening, child, Token("link_close", "a", -1)]
                    else:
                        children.append(child)
            block.children = children

    parser = MarkdownIt("gfm-like")
    parser.core.ruler.push("github_refs", link_refs)
    return parser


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
        self.by_url = {**self.issue_by_url, **{pr["url"]: pr for pr in self.prs}}
        self.issue_prs: dict[str, list[dict]] = {}
        for issue in self.issues:
            refs = [
                self.pr_by_number.get(ref["number"], ref)
                for ref in issue.get("closedByPullRequestsReferences") or []
                if same_repo(ref, self.repo)
            ]
            if refs:
                self.issue_prs[issue["url"]] = refs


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
    if issues[0] != 0 and UNSUPPORTED.search(issues[2]):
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


def link(text: str, url: str, *, inside: bool = False) -> Text:
    """issue / PR の番号。cmd + クリックは端末がリンク (OSC 8) としてブラウザで開く。

    端末は cmd をプログラムに伝えないので, ここで決めるのは cmd なしの動作だけ:
    inside ならこのペインで詳細を開く。それ以外は何もしない (一覧では行の選択になる)。
    """
    style = Style(link=url, meta={"ref": url} if inside else None)
    return Text(text, style=Style.parse("bold cyan underline") + style)


_token_to_content = MarkdownBlock._token_to_content


def _content_with_links(self: MarkdownBlock, token: Token) -> Content:
    """本文のリンクにも OSC 8 を付ける。Textual はクリックの action しか付けない。"""
    content = _token_to_content(self, token)
    spans = []
    for span in content.spans:
        style = span.style
        action = style.meta.get("@click") if isinstance(style, ContentStyle) else None
        if isinstance(action, str) and action.startswith("link("):
            href = ast.literal_eval(action[len("link(") : -1])
            if open_command(href, {}, ""):
                style += ContentStyle(link=href)
        spans.append(Span(span.start, span.end, style))
    return Content(content.plain, spans=spans)


# 差し替え用の公開 API がない。textual のバージョンは固定している。
MarkdownBlock._token_to_content = _content_with_links


def item_ref(item: dict, repo: str) -> str:
    """別 repo の sub-issue は repo 名を付けて区別する。ファイルはファイル名。"""
    if "path" in item:
        return clean(posixpath.basename(item["path"]))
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
            badge(*DRAFT)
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
    if created := iso_date(item.get("createdAt")):
        badge(created, "dim")
    assignees = assignee_names(item)
    if kind == "pr" and (author := user_name(item.get("author"))):
        badge(author, "dim")
        # 自分で担当している PR に同じ名前を 2 回出さない
        assignees = [name for name in assignees if name != author]
    if assignees:
        badge("担当 " + " ".join(assignees), "dim")

    title = indent + ("  " if row.depth else "") + clean(item.get("title")).replace("\n", " ")
    text = Text.assemble(head, "\n", title)
    if closed:
        text.stylize("dim")
    return text


def ref_line(item: dict, repo: str, note: str = "") -> Text:
    """詳細画面の関連 issue / PR の 1 行。"""
    line = Text("  ")
    line.append_text(link(item_ref(item, repo), item["url"], inside=True))
    if note:
        line.append(f" {note}", "dim")
    if title := clean(item.get("title")):
        line.append(" " + title.replace("\n", " "))
    if item.get("state") == "CLOSED":
        line.stylize("dim")
    return line


class Linked(Static):
    """link(inside=True) の部分をクリックすると詳細を開く Static。"""

    def on_click(self, event: events.Click) -> None:
        if url := event.style.meta.get("ref"):
            event.stop()
            self.app.open_ref(url)


class BackBar(Static):
    """クリックで一覧に, 辿ってきた番号の部分なら 1 つ前に戻る。スクロールしても見えるよう詳細の外に置く。"""

    def on_click(self, event: events.Click) -> None:
        if event.style.meta.get("back"):
            self.app.action_back()
        else:
            self.app.action_close_detail()


class ItemRow(ListItem):
    def __init__(self, item: dict, kind: str, text: Text) -> None:
        super().__init__(Linked(text))
        self.item = item
        self.kind = kind


G_WAIT = 1.0  # gg の 2 つ目を待つ秒数 (vim の timeoutlen と同じ)


class MoreMarks:
    """スクロールバーの代わりに, 続きがある側の端へ ▲ / ▼ を出す。

    枠の行は常に確保するので, 印が出たり消えたりしても中身はずれない。
    """

    def on_resize(self) -> None:
        self.mark_more()

    def watch_virtual_size(self) -> None:  # 中身だけが増減したときは Resize が届かない
        self.mark_more()

    def watch_scroll_y(self, old: float, new: float) -> None:
        super().watch_scroll_y(old, new)
        self.mark_more()

    def mark_more(self) -> None:
        self.border_title = "▲" if round(self.scroll_y) > 0 else ""
        self.border_subtitle = "▼" if round(self.scroll_y) < self.max_scroll_y else ""


class ItemList(MoreMarks, ListView):
    """左右でタブを切り替える一覧。詳細では h が「一覧に戻る」なので, ここだけに置く。"""

    BINDINGS = [
        Binding("h,left", "app.show_tab('pr')", "PR"),
        Binding("l,right", "app.show_tab('issues')", "Issues"),
    ]


class Detail(MoreMarks, VerticalScroll):
    pass


class RepoHub(App[None]):
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    #repo { height: 1; padding: 0 1; text-style: bold; text-wrap: nowrap; text-overflow: ellipsis; }
    #message { height: auto; padding: 1; }
    #list { height: 1fr; }
    /* スクロールバーは出さず, 上下の枠に ▲ / ▼ を出す (MoreMarks) */
    #list, #detail {
        scrollbar-size-vertical: 0;
        border-top: blank;
        border-bottom: blank;
        border-title-align: center;
        border-subtitle-align: center;
        border-title-color: $text-muted;
        border-subtitle-color: $text-muted;
    }
    #list Static { height: 2; text-wrap: nowrap; text-overflow: ellipsis; }
    #back { height: 1; padding: 0 1; color: $text-muted; display: none; }
    #back:hover { color: $text; background: $boost; }
    #detail { height: 1fr; padding: 0 1; display: none; }
    #detail > Static { margin-bottom: 1; }
    #detail Markdown { padding: 0; margin-bottom: 1; }
    /* 見出しは上下 1 行に詰める (標準は上 2 行・下 1 行) */
    #detail MarkdownHeader { margin: 1 0; }
    #detail MarkdownHeader:first-child { margin: 0 0 1 0; }
    /* h1-h3 は明るい青 (標準の青は暗い背景で読みにくい) の太字 + 下線, h4-h6 は下線のみ */
    #detail MarkdownHeader { text-style: underline; }
    #detail MarkdownH1, #detail MarkdownH2, #detail MarkdownH3 {
        color: #6cb6ff;
        text-style: bold underline;
    }
    #detail MarkdownH1 { content-align: left middle; }
    """
    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("escape", "close_detail", "List"),
        Binding("backspace", "back", "Back"),
        Binding("tab,shift+tab", "switch_tab", "Tab", priority=True),
        Binding("j", "move(1)", "Down"),
        Binding("k", "move(-1)", "Up"),
        Binding("g", "top", "Top"),
        Binding("G", "edge(False)", "Bottom"),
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
        # 辿ってきた詳細 (item, kind, スクロール位置)
        self.history: list[tuple[dict, str, float]] = []
        self.details: dict[str, dict] = {}
        self.g_at: float | None = None  # 1 つ目の g を押した時刻
        self._list_lock = asyncio.Lock()
        self._detail_lock = asyncio.Lock()

    def compose(self) -> ComposeResult:
        yield Static("Loading…", id="repo", markup=False)
        yield Tabs(Tab("PR", id="pr"), Tab("Issues", id="issues"))
        yield Static("読み込み中…", id="message", markup=False)
        yield ItemList(id="list")
        yield BackBar("← 一覧 (esc)", id="back", markup=False)
        yield Detail(id="detail")

    def on_mount(self) -> None:
        # タブをクリックしてもキー操作は一覧に残す
        self.query_one(Tabs).can_focus = False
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
                self.action_close_detail()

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
        self.action_close_detail()
        await self.show_list()

    def action_switch_tab(self) -> None:
        self.action_show_tab("issues" if self.kind == "pr" else "pr")

    def action_show_tab(self, kind: str) -> None:
        self.query_one(Tabs).active = kind

    # -- 詳細 ---------------------------------------------------------------

    def open_detail(self, item: dict, kind: str, scroll: float = 0) -> None:
        self.current = (item, kind)
        self.query_one("#list").display = False
        self.query_one("#message").display = False
        back = self.query_one("#back", BackBar)
        label = Text("← 一覧 (esc)")
        if self.history:
            to = item_ref(self.history[-1][0], self.data.repo if self.data else "")
            label.append("  ")
            label.append(f"← {to} (backspace)", Style(meta={"back": True}))
        back.update(label)
        back.display = True
        detail = self.query_one("#detail", VerticalScroll)
        detail.display = True
        detail.focus()
        detail.scroll_home(animate=False)
        self.load_detail(item, kind, scroll)

    def open_ref(self, url: str) -> None:
        """詳細の中の issue / PR / ファイルを, 戻れるように今の詳細を積んで開く。"""
        if file := parse_file(url):
            if self.current:
                if self.current[0]["url"] == url:
                    return
                self.history.append((*self.current, self.query_one("#detail").scroll_y))
            self.open_detail({"url": url, "path": file[2]}, "file")
            return
        ref = parse_ref(url)
        if not ref:
            self.open_url(url)
            return
        repo, kind, number = ref
        url = f"https://github.com/{repo}/{'pull' if kind == 'pr' else 'issues'}/{number}"
        if self.current:
            if parse_ref(self.current[0]["url"]) in (ref, (repo, "pr", number)):
                return
            self.history.append((*self.current, self.query_one("#detail").scroll_y))
        known = self.data.by_url if self.data else {}
        self.open_detail(known.get(url) or {"number": number, "url": url}, kind)

    def action_back(self) -> None:
        if self.history:
            self.open_detail(*self.history.pop())
        else:
            self.action_close_detail()

    def action_close_detail(self) -> None:
        self.history.clear()
        if not self.current:
            return
        self.current = None
        self.workers.cancel_group(self, "detail")
        self.query_one("#detail").display = False
        self.query_one("#back").display = False
        self.query_one("#message").display = bool(str(self.query_one("#message", Static).content))
        view = self.query_one("#list", ListView)
        view.display = True
        view.focus()

    def load_detail(self, item: dict, kind: str, scroll: float = 0) -> None:
        self.run_worker(self.show_detail(item, kind, scroll), group="detail", exclusive=True)

    async def fetch_file(self, url: str, root: str) -> dict:
        repo, ref, path = parse_file(url)
        api = f"repos/{repo}/contents/{quote(path)}?ref={quote(ref, safe='')}"
        code, out, err = await self.run_cmd(["gh", "api", api], root)
        if code != 0:
            if "HTTP 404" in err:
                where = "既定ブランチ" if ref == "HEAD" else clean(ref)
                raise LoadError(f"{where}にこのファイルはありません。o でブラウザを開きます。")
            raise gh_error(err, "gh api failed")
        found = parse_json(out)
        if isinstance(found, list):  # フォルダ
            return {"entries": found}
        # 1 MB を超えると encoding が none になり, 中身は返らない
        if found.get("type") != "file" or found.get("encoding") != "base64":
            raise LoadError("ここでは表示できません。o でブラウザを開きます。")
        try:
            return {"content": base64.b64decode(found["content"]).decode()}
        except ValueError:
            raise LoadError("テキストではないため表示できません。o でブラウザを開きます。") from None

    async def fetch_detail(self, url: str, kind: str) -> dict:
        root = self.data.root if self.data else self.cwd
        if kind == "file":
            return await self.fetch_file(url, root)

        async def view(command: str, fields: str) -> Result:
            return await self.run_cmd(["gh", command, "view", url, "--json", fields], root)

        if kind == "issues":
            code, out, err = await view("issue", ISSUE_DETAIL_FIELDS)
            if code != 0 and UNSUPPORTED.search(err):
                code, out, err = await view("issue", ISSUE_DETAIL_FIELDS_PLAIN)
        else:
            code, out, err = await view("pr", PR_DETAIL_FIELDS)
        if code != 0:
            raise gh_error(err, "gh view failed")
        detail = parse_json(out)
        # 本文の #12 が PR だったとき, gh issue view は PR の URL を返す
        actual = parse_ref(detail.get("url") or "")
        if kind == "issues" and actual and actual[1] == "pr":
            return await self.fetch_detail(detail["url"], "pr")
        return detail

    async def show_detail(self, item: dict, kind: str, scroll: float = 0) -> None:
        url = item["url"]
        detail = self.details.get(url)
        if detail is None:
            await self.fill_detail(item, [Static("読み込み中…", markup=False)])
            try:
                detail = self.details[url] = await self.fetch_detail(url, kind)
            except LoadError as e:
                await self.fill_detail(item, [Static(Text(str(e), "red"))])
                return
        item = {**item, **detail}
        if ref := parse_ref(item["url"]):
            kind = ref[1]
        self.current = (item, kind)
        try:
            widgets = self.detail_widgets(item, kind)
        except Exception as e:  # traceback で画面を壊さない
            widgets = [Static(Text(clean(f"表示に失敗しました: {e!r}"), "red"))]
        await self.fill_detail(item, widgets)
        if scroll:
            box = self.query_one("#detail", VerticalScroll)
            self.call_after_refresh(box.scroll_to, y=scroll, animate=False)

    async def fill_detail(self, item: dict, widgets: list) -> None:
        async with self._detail_lock:
            data = self.data
            box = self.query_one("#detail", VerticalScroll)
            # link() に直接 append するとタイトルまでリンクになる
            head = Text()
            label = clean(item.get("path")) or item_ref(item, data.repo if data else "")
            head.append_text(link(label, item["url"]))
            head.append(" " + clean(item.get("title")).replace("\n", " "), Style(bold=True))
            await box.remove_children()
            await box.mount_all([Linked(head), *widgets])

    def file_widgets(self, item: dict) -> list:
        repo, ref, path = parse_file(item["url"])
        if "entries" in item:
            lines = []
            for entry in sorted(item["entries"], key=lambda e: (e["type"] != "dir", e["name"])):
                target = file_url("/" + quote(entry["path"]), repo, ref)
                name = clean(entry["name"]) + ("/" if entry["type"] == "dir" else "")
                lines.append(link(name, target, inside=True))
            return [Linked(Text("\n").join(lines))]

        lines = clean(item["content"]).splitlines()
        text = "\n".join(lines[:FILE_LINE_LIMIT])
        widgets: list = []
        if path.lower().endswith((".md", ".markdown", ".mdx")):
            # frontmatter は見出しと誤解釈されるので, コードとして見せる
            text = re.sub(r"\A---\n(.*?)\n---(?:\n|\Z)", r"```yaml\n\1\n```\n", text, flags=re.S)
            base = posixpath.dirname(path)
            widgets.append(
                Markdown(
                    text,
                    open_links=False,
                    parser_factory=lambda: markdown_parser(repo, ref, base),
                )
            )
        else:
            lexer = Syntax.guess_lexer(path, text)
            widgets.append(
                Static(
                    Syntax(text, lexer, line_numbers=True, word_wrap=True, background_color="default")
                )
            )
        if len(lines) > FILE_LINE_LIMIT:
            note = f"残り {len(lines) - FILE_LINE_LIMIT} 行は省略。o でブラウザを開きます。"
            widgets.append(Static(Text(note, "dim")))
        return widgets

    def detail_widgets(self, item: dict, kind: str) -> list:
        if kind == "file":
            return self.file_widgets(item)
        data = self.data
        if not data:
            return []
        ref = parse_ref(item["url"])
        repo = ref[0] if ref else data.repo

        def known(refs: list[dict] | None) -> list[dict]:
            # 一覧にあるものはタイトルや状態が揃っている
            return [data.by_url.get(ref["url"], ref) for ref in refs or []]

        meta = Text(clean(item.get("state")).lower())
        if kind == "pr":
            if item.get("isDraft"):
                meta.append(" ")
                meta.append(*DRAFT)
            for found in (review_badge(item.get("reviewDecision")), check_badge(item)):
                if found:
                    meta.append(" ")
                    meta.append(*found)
            meta.append(
                f"\n{clean(item.get('headRefName'))} → {clean(item.get('baseRefName'))}"
                f"\n+{item.get('additions', 0)} −{item.get('deletions', 0)}"
                f" · {item.get('changedFiles', 0)} files"
            )
        else:
            for label in item.get("labels") or []:
                meta.append(f" [{clean(label.get('name'))}]", "cyan")
        widgets: list = [Static(Text("\n").join([meta, people_text(item, kind)]))]

        def section(title: str, lines: list[Text]) -> None:
            if lines:
                widgets.append(Linked(Text("\n").join([Text(title, "bold dim"), *lines])))

        if kind == "pr":
            refs = []
            for issue in known(item.get("closingIssuesReferences")):
                refs.append(ref_line(issue, data.repo))
                if parent := issue.get("parent"):
                    refs.append(ref_line(parent, data.repo, "(親)"))
            section("LINKED ISSUES", refs)
            stack = data.stacks.get(item["number"])
            if stack and repo.lower() == data.repo.lower():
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
            section(
                "PULL REQUESTS",
                [
                    ref_line(p, data.repo)
                    for p in known(item.get("closedByPullRequestsReferences"))
                ],
            )
            kids = known((item.get("subIssues") or {}).get("nodes"))
            kids.sort(key=lambda k: (k.get("state") == "CLOSED", k["number"]))
            section(
                "SUB-ISSUES",
                [
                    ref_line(kid, data.repo, "✓" if kid.get("state") == "CLOSED" else "○")
                    for kid in kids
                ],
            )

        def markdown(text: str) -> Markdown:
            return Markdown(text, open_links=False, parser_factory=lambda: markdown_parser(repo))

        widgets.append(markdown(clean(item.get("body")).strip() or "*No description.*"))
        comments = item.get("comments") or []
        if len(comments) > COMMENT_LIMIT:
            widgets.append(
                Static(Text(f"古いコメント {len(comments) - COMMENT_LIMIT} 件は省略", "dim"))
            )
        for comment in comments[-COMMENT_LIMIT:]:
            author = clean((comment.get("author") or {}).get("login")) or "ghost"
            widgets.append(
                Static(Text(f"── @{author} {iso_date(comment.get('createdAt'))}", "bold dim"))
            )
            widgets.append(markdown(clean(comment.get("body"))))
        return widgets

    # -- 操作 ---------------------------------------------------------------

    async def on_event(self, event: events.Event) -> None:
        if isinstance(event, events.Key) and event.key != "g":
            self.g_at = None  # 間に別のキーを挟んだら gg にしない
        await super().on_event(event)

    def action_top(self) -> None:
        """vim の gg。G_WAIT 秒以内に続けて 2 回押したら先頭へ。"""
        now = time.monotonic()
        if self.g_at is None or now - self.g_at > G_WAIT:
            self.g_at = now
            return
        self.g_at = None
        self.action_edge(True)

    def action_edge(self, top: bool) -> None:
        """一覧では選択を, 詳細では表示を先頭 / 末尾へ移す。"""
        if self.current:
            box = self.query_one("#detail", VerticalScroll)
        else:
            box = self.query_one("#list", ListView)
            box.focus()
            if len(box):
                box.index = 0 if top else len(box) - 1
        box.scroll_home(animate=False) if top else box.scroll_end(animate=False)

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
        self.open_ref(event.href)

    def open_url(self, url: str, *, new_tab: bool = True) -> None:
        """App.open_url を置き換え、すべてのリンクをここに通す。"""
        command = open_command(url, dict(os.environ), sys.platform)
        if not command:
            self.notify(f"開けない URL です: {clean(url)}", severity="warning", markup=False)
            return
        self.run_worker(self.spawn_browser(command), group="browser")

    async def spawn_browser(self, command: list[str]) -> None:
        code, _, err = await self.run_cmd(command, None)
        if code != 0 and command[0] == "rex" and sys.platform == "darwin":
            # Rex の Remote Control がオフだと rex open は断られる。Mac なら直接開ける。
            code, _, err = await self.run_cmd(["open", command[-1]], None)
        if code != 0:
            self.notify(
                f"ブラウザを開けませんでした。番号の cmd + クリックでも開けます: {clean(err).strip()}",
                severity="error",
                markup=False,
            )


def report_app() -> None:
    """Rex のペインのアイコンを Python ではなく GitHub にする (OSC 7501 の app)。"""
    if os.environ.get("REX_BLOCK") and sys.stdout.isatty():
        sys.stdout.write("\x1b]7501;state=idle:app=gh\x1b\\")
        sys.stdout.flush()


if __name__ == "__main__":
    report_app()
    RepoHub().run()
