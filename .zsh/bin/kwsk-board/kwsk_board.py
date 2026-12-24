# /// script
# requires-python = ">=3.12"
# dependencies = ["textual==8.2.8"]
# ///
"""同じプロジェクトで動くコーディングエージェントの進捗を一覧する TUI (Rex の右ペイン向け)。"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from functools import lru_cache, partial

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import textual.content
import worklog
from agents import Agent, RexError, Scanner, Sub, Turn, clean, first_line
from markdown_it import MarkdownIt
from rich.cells import cell_len
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.widgets import ListItem, ListView, Static
from worklog import Map

INTERVAL = 3.0
SUBS_SHOWN = 12

STATES = {
    "blocked": ("◆", "bold red", "Blocked"),
    "working": ("●", "yellow", "Working"),
    "done": ("✓", "green", "Done"),
    "idle": ("○", "dim", "Idle"),
}
SUB_STATES = {
    "running": ("●", "yellow", "実行中"),
    "waiting": ("◐", "yellow", "配下の完了待ち"),
    "done": ("✓", "green", ""),
    "failed": ("✗", "red", "失敗"),
    "lost": ("?", "dim", "終了の記録なし"),
}
KIND_STYLES = {"Claude": "#d97757", "Codex": "#6cb6ff", "OpenCode": "#b294bb"}

STEP_STATES = {
    "done": ("✓", "green"),
    "current": ("▶", "yellow"),
    "todo": ("○", "dim"),
    "dropped": ("－", "dim"),
}
LIST_KEYS = "enter 詳細  r 一覧を更新  q 閉じる"
DETAIL_KEYS = "esc 一覧  r 進捗を更新  q 閉じる"
# 同時に作る進捗の数
MAP_WORKERS = 2


# ---------------------------------------------------------------------------
# 折り返し
# ---------------------------------------------------------------------------

# 行頭に置かない文字と, 行末に置かない文字
NO_START = "、。，．,.・：；:;？！?!）)」』】〕］］｝}〉》”’ー々ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶ…"
NO_END = "（(「『【〔［[｛{〈《“‘"
WIDE = "\u1100-\u115f\u2e80-\ua4cf\uac00-\ud7a3\uf900-\ufaff\ufe30-\ufe6f\uff00-\uff60\uffe0-\uffe6"
# 行を分けない単位: 全角 1 文字か半角の単語に, 前後の約物と後ろの空白を付けたもの
WRAP_UNIT = re.compile(
    rf"\s*[{re.escape(NO_END)}]*(?:[{WIDE}]|[^\s{WIDE}{re.escape(NO_END)}]+)?[{re.escape(NO_START)}]*\s*"
)


def wrap_offsets(text: str, width: int, fold: bool = True) -> list[int]:
    """折り返す位置。日本語は空白がなくても文字の間で折る。

    Textual は空白だけを区切りとみなすので, 空白のない長い文が丸ごと次の行へ送られ,
    その手前で行が途切れてしまう。
    """
    offsets: list[int] = []
    used = at = 0
    while at < len(text):
        end = WRAP_UNIT.match(text, at).end()
        unit = text[at:end]
        if used and used + cell_len(unit.rstrip()) > width:
            offsets.append(at)
            used = 0
        if fold and cell_len(unit.rstrip()) > width:  # 長い URL など
            for index, char in enumerate(unit, at):
                if used and used + cell_len(char) > width and not char.isspace():
                    offsets.append(index)
                    used = 0
                used += cell_len(char)
        else:
            used += cell_len(unit)
        at = end
    return offsets


# 差し替える口がないので置き換える (textual は版を固定している)
textual.content.divide_line = wrap_offsets


# ---------------------------------------------------------------------------
# 表示用の変換
# ---------------------------------------------------------------------------


def clock(at: float, now: float | None = None) -> str:
    """今日なら 18:02, それ以外は 12/23 18:02。"""
    if not at:
        return ""
    then = datetime.fromtimestamp(at)
    today = datetime.fromtimestamp(now or time.time()).date()
    if then.date() == today:
        return then.strftime("%H:%M")
    return f"{then.month}/{then.day} {then:%H:%M}"


def fresh_ask(agent: Agent, board: Map | None) -> worklog.Ask | None:
    """いま有効な「あなたの番」。会話が進んでいたら古いので出さない。"""
    if not board or agent.state == "working" or board.mark != worklog.mark_of(agent.talk):
        return None
    return board.ask


def agent_state(agent: Agent, board: Map | None = None) -> str:
    """答えるまで進まないものは, Rex への報告によらず Blocked にする。"""
    waiting = agent.talk.questions or fresh_ask(agent, board)
    return "blocked" if waiting else agent.state


def tree_tag(agent: Agent, root: str) -> str:
    """ボードと別の作業ツリーで動いているときの印。"""
    return f" [{clean(os.path.basename(agent.root))}]" if agent.root not in ("", root) else ""


def subs_summary(subs: list[Sub]) -> str:
    if not subs:
        return ""
    active = sum(sub.state in ("running", "waiting") for sub in subs)
    return f"委譲 実行中 {active} / 全 {len(subs)}" if active else f"委譲 {len(subs)} 件 (実行中なし)"


def step_count(board: Map) -> str:
    """総数が決まっている作業だけ, 済みの数を出す。"""
    steps = [step for step in board.steps if step.state != "dropped"]
    if not board.countable or not steps:
        return ""
    return f"{sum(step.state == 'done' for step in steps)}/{len(steps)}"


def current_step(board: Map) -> str:
    return next((step.title for step in board.steps if step.state == "current"), "")


def agent_row(agent: Agent, root: str, board: Map | None = None) -> Text:
    state = agent_state(agent, board)
    mark, style, label = STATES.get(state, STATES["idle"])
    text = Text()
    text.append(f"{mark} ", style)
    text.append(agent.kind, f"bold {KIND_STYLES[agent.kind]}")
    text.append(f" {label}", style)
    text.append(tree_tag(agent, root), "cyan")
    text.append(f"  {agent.talk.title or agent.note or '(無題)'}")
    if board and board.goal:
        text.append(f"\n  目的 {board.goal}")
    if board and (step := current_step(board)):
        count = step_count(board)
        text.append(f"\n  ▶ {f'{count} ' if count else ''}{step}", "yellow")
    if agent.talk.questions:
        text.append(f"\n  質問: {first_line(agent.talk.questions[0])}", "red")
    elif ask := fresh_ask(agent, board):
        text.append(f"\n  質問: {ask.question}", "red")
    elif state in ("working", "blocked") and agent.message:
        text.append(f"\n  {first_line(agent.message)}", "dim")
    if agent.talk.turns:
        turn = agent.talk.turns[-1]
        text.append(f"\n  {clock(turn.at)} 指示: {first_line(turn.text)}", "dim")
    if subs := subs_summary(agent.talk.subs):
        text.append(f"\n  {subs}", "dim")
    return text


def ref_mark(ref: int) -> str:
    return f" [{ref}]" if ref else ""


def ask_text(agent: Agent, board: Map | None) -> Text:
    """あなたの番。元の返答にあった選択肢と推奨だけを出す。"""
    ask = fresh_ask(agent, board)
    if not ask:
        return Text()
    text = Text("あなたの番", "bold red")
    text.append(f"\n{ask.question}", "not bold default")
    for number, (option, effect) in enumerate(ask.options, 1):
        text.append(f"\n{number}. {option}", "not bold default")
        if effect:
            text.append(f"\n   → {effect}", "not bold default dim")
    if ask.recommend:
        text.append(f"\n推奨: {ask.recommend}", "not bold default")
    if not ask.quoted:
        text.append("\n元の文と照合できません。ペインで確かめてください", "not bold yellow")
    return text


def goal_text(board: Map | None) -> Text:
    if not board:
        return Text()
    return Text("目的 ", "bold").append(board.goal or "(不明)", "not bold")


def fold_mark(opened: bool) -> str:
    return "▾" if opened else "▸"


def step_text(step: worklog.Step, opened: bool) -> Text:
    """ステップ 1 件。結果は開いたときだけ出す。"""
    mark, style = STEP_STATES[step.state]
    text = Text()
    text.append(f"{fold_mark(opened)} " if step.result else "  ", "cyan")
    text.append(f"{mark} ", style)
    text.append(step.title, "dim" if step.state in ("todo", "dropped") else "")
    if step.added:
        text.append(" (追加)", "cyan")
    text.append(ref_mark(step.ref), "dim")
    if opened and step.result:
        text.append(f"\n     → {step.result}")
    return text


def notes_text(board: Map | None) -> Text:
    """未解決の問いと, 今も有効な方針。"""
    blocks = []
    for title, items in (
        ("未解決の問い", board.questions if board else []),
        ("今も有効な方針", board.policies if board else []),
    ):
        if items:
            text = Text(title, "bold")
            for item in items:
                text.append(f"\n・{item.text}", "not bold")
                text.append(ref_mark(item.ref), "not bold dim")
            blocks.append(text)
    return Text("\n\n").join(blocks)


def tokens_text(tokens: tuple[int, int]) -> str:
    read, wrote = (f"{n / 1000:.1f}k" if n >= 1000 else str(n) for n in tokens)
    return f"読み {read} / 出力 {wrote} トークン"


def subs_text(subs: list[Sub]) -> Text:
    text = Text("委譲した作業", "bold")
    for sub in subs[:SUBS_SHOWN]:
        mark, style, label = SUB_STATES.get(sub.state, SUB_STATES["lost"])
        text.append(f"\n{mark} ", f"not bold {style}")
        text.append(first_line(sub.name), "not bold")
        notes = [sub.kind, f"配下 {sub.nested} 件" if sub.nested else "", label]
        if note := " · ".join(n for n in notes if n):
            text.append(f"  {note}", "not bold dim")
    if len(subs) > SUBS_SHOWN:
        text.append(f"\n  ほか {len(subs) - SUBS_SHOWN} 件", "not bold dim")
    return text


def head_text(agent: Agent, root: str, board: Map | None = None) -> Text:
    mark, style, label = STATES.get(agent_state(agent, board), STATES["idle"])
    text = Text()
    text.append(agent.kind, f"bold {KIND_STYLES[agent.kind]}")
    text.append(f" {agent.talk.title or '(無題)'}", "bold")
    text.append(f"\n{mark} {label}", style)
    text.append(tree_tag(agent, root), "cyan")
    if agent.message and agent_state(agent, board) in ("working", "blocked"):
        text.append(f"  {first_line(agent.message)}", "dim")
    if agent.note:
        text.append(f"\n{agent.note}", "dim")
    for question in agent.talk.questions:
        text.append(f"\n質問: {question}", "red")
    if agent.talk.prs:
        text.append("\nPR")
        for url, name in agent.talk.prs.items():
            text.append(" ")
            text.append(name, f"cyan link {url}")
    return text


def turn_text(number: int, turn: Turn, opened: bool) -> Text:
    """指示 1 件。番号は, 進捗に付けた根拠の [番号] と対応する。閉じているときは見出しの 1 行だけ。"""
    text = Text()  # ここで色を付けると, 後ろに足す本文まで染まる
    text.append(f"{fold_mark(opened)} [{number}] {clock(turn.at)} ", "cyan")
    if not opened:
        return text.append(first_line(turn.text))
    text.append(turn.text.strip(), "bold")
    if turn.reply:
        text.append("\n→ ", "dim")
        text.append_text(reply_text(turn.reply))
    return text


@lru_cache(maxsize=1024)  # 3 秒ごとの更新で, 同じ返答を何度も変換しない
def reply_text(reply: str) -> Text:
    return markdown_text(reply)


# html=False: <block> のような文字列を, タグとして捨てずにそのまま出す
MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
INLINE_STYLES = {"strong": "bold", "em": "italic", "s": "strike", "link": "underline"}


def inline_text(tokens: list, base: str) -> Text:
    text = Text()
    styles: list[str] = []
    for token in tokens:
        name = token.type.removesuffix("_open").removesuffix("_close")
        if name in INLINE_STYLES:
            if token.nesting > 0:
                styles.append(INLINE_STYLES[name])
            else:
                styles.pop()
        elif token.type in ("softbreak", "hardbreak"):
            text.append("\n")
        else:  # text, code_inline, image (代替テキスト)
            code = ["not dim cyan"] if token.type == "code_inline" else []
            text.append(token.content, " ".join([base, *styles, *code]))
    return text


def markdown_text(source: str) -> Text:
    """Markdown を色付きの文字にする。ペインが狭いので, 段落の間の空行は入れない。"""
    rows: list[Text] = []
    lists: list[int | None] = []  # 入れ子のリスト。番号付きなら次の番号
    cells: list[Text] = []
    lead = ""  # 次の行に付ける行頭の印
    quotes = 0
    in_cell = False
    base = plain = "not bold"
    for token in MARKDOWN.parse(source):
        kind = token.type
        if kind == "heading_open":
            base = "not dim bold"
        elif kind == "heading_close":
            base = plain
        elif kind in ("bullet_list_open", "ordered_list_open"):
            lists.append(int(token.attrs.get("start", 1)) if kind.startswith("ordered") else None)
        elif kind in ("bullet_list_close", "ordered_list_close"):
            lists.pop()
            lead = "  " if lists else ""
        elif kind == "list_item_open":
            number = lists[-1]
            lead = "・" if number is None else f"{number}. "
            if number is not None:
                lists[-1] = number + 1
        elif kind in ("blockquote_open", "blockquote_close"):
            quotes += token.nesting
        elif kind in ("th_open", "td_open", "th_close", "td_close"):
            in_cell = token.nesting > 0
        elif kind == "tr_open":
            cells = []
        elif kind == "tr_close":
            rows.append(Text(" │ ", plain).join(cells))
        elif kind == "hr":
            rows.append(Text("───", plain))
        elif kind in ("fence", "code_block"):
            rows += [Text(f"  {line}", "not bold not dim cyan") for line in token.content.splitlines()]
        elif kind == "inline":
            text = inline_text(token.children or [], base)
            if in_cell:
                cells.append(text)
                continue
            indent = "  " * max(len(lists) - 1, 0) + "│ " * quotes
            for line in text.split("\n"):
                rows.append(Text(indent + lead, plain).append_text(line))
                lead = "  " if lists else ""
    return Text("\n").join(rows)


# ---------------------------------------------------------------------------
# 画面
# ---------------------------------------------------------------------------


class GroupRow(ListItem):
    def __init__(self, title: str) -> None:
        super().__init__(Static(Text(title, "bold dim")), disabled=True)


class AgentRow(ListItem):
    def __init__(self, agent: Agent, text: Text) -> None:
        super().__init__(Static(text))
        self.block_id = agent.block_id


class BackBar(Static):
    def on_click(self) -> None:
        self.app.action_close_detail()


class Fold(Static, can_focus=True):
    """クリックか enter で開閉する行。"""

    BINDINGS = [Binding("enter", "toggle", "Toggle")]

    def on_click(self) -> None:
        if self.can_focus and not self.screen.get_selected_text():  # 文字の選択では開閉しない
            self.action_toggle()

    def action_toggle(self) -> None:
        raise NotImplementedError


@dataclass
class Row:
    """ブロックの 1 行。source が同じなら描き直さない。"""

    key: tuple  # (会話 ID, ブロック, 番号)
    source: object
    render: Callable[[bool], Text]
    foldable: bool = True


class FoldRow(Fold):
    def __init__(self, row: Row) -> None:
        super().__init__(markup=False)
        self.row = row
        self.drawn: object = None

    def draw(self, opened: set[tuple]) -> None:
        is_open = self.row.key in opened
        if self.drawn != (self.row.source, is_open):
            self.drawn = (self.row.source, is_open)
            self.can_focus = self.row.foldable
            # 畳めない行は, 途中で切ると読む手段がないので折り返す
            self.set_class(is_open or not self.row.foldable, "wrapped")
            self.set_class(is_open, "opened")
            self.update(self.row.render(is_open))

    def action_toggle(self) -> None:
        self.app.toggle({self.row.key})


class FoldTitle(Fold):
    """見出し。ブロックの行をまとめて開閉する。"""

    def action_toggle(self) -> None:
        self.parent.toggle_all()


class Block(Vertical):
    """見出しと, 開閉できる行の並び。"""

    def compose(self) -> ComposeResult:
        yield FoldTitle(markup=False)
        yield Vertical()

    async def show(self, title: str, rows: list[Row]) -> None:
        self.title = title
        self.display = bool(rows)
        box = self.query_one(Vertical)
        wanted = {row.key: row for row in rows}
        old = {item.row.key: item for item in box.query(FoldRow)}
        kept = [key for key in old if key in wanted]
        if kept != [key for key in wanted if key in old]:
            kept = []  # 並びが変わった
        await box.remove_children([item for key, item in old.items() if key not in kept])
        # 増えた行だけ足して, 残りの行とフォーカスは保つ
        if not kept:
            await box.mount(*(FoldRow(row) for row in rows))
        else:
            for index, row in enumerate(rows):
                if row.key in kept:
                    old[row.key].row = row
                else:
                    end = index >= len(box.children)
                    await box.mount(FoldRow(row), before=None if end else index)
        self.draw()

    def foldable(self) -> set[tuple]:
        return {item.row.key for item in self.query(FoldRow) if item.row.foldable}

    def draw(self) -> None:
        opened = self.app.opened
        for item in self.query(FoldRow):
            item.draw(opened)
        keys = self.foldable()
        head = self.query_one(FoldTitle)
        head.can_focus = bool(keys)
        mark = f"{fold_mark(keys <= opened)} " if keys else ""
        # 行の三角 (水色) とは役割が違うので, 見出しの文字と同じ色にする
        head.update(Text(mark + self.title, "bold"))

    def toggle_all(self) -> None:
        """1 つでも閉じていれば全部開き, 全部開いていれば閉じる。"""
        keys = self.foldable()
        self.app.toggle(keys if keys <= self.app.opened else keys - self.app.opened)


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


class AgentList(MoreMarks, ListView):
    pass


class Detail(MoreMarks, VerticalScroll):
    pass


class KwskBoard(App[None]):
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    #title { height: 1; padding: 0 1; text-style: bold; text-wrap: nowrap; text-overflow: ellipsis; }
    #message { height: auto; padding: 1; color: $text-muted; }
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
    #list ListItem { height: auto; padding: 0 1; }
    #list AgentRow { margin-bottom: 1; }
    #list Static { height: auto; text-wrap: nowrap; text-overflow: ellipsis; }
    #back { height: 1; padding: 0 1; color: $text-muted; display: none; }
    #back:hover { color: $text; background: $boost; }
    #detail { height: 1fr; padding: 0 1; display: none; }
    #detail > Static { height: auto; margin-bottom: 1; }
    Block { height: auto; margin-bottom: 1; }
    Block Vertical { height: auto; }
    FoldTitle { height: 1; }
    FoldRow { height: auto; text-wrap: nowrap; text-overflow: ellipsis; }
    FoldRow.wrapped { text-wrap: wrap; text-overflow: fold; }
    #turns FoldRow.opened { margin-bottom: 1; }
    Fold:focus { background: $boost; }
    #keys { height: 1; padding: 0 1; color: $text-muted; text-wrap: nowrap; text-overflow: ellipsis; }
    """
    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("escape,backspace", "close_detail", "List"),
        Binding("j", "move(1)", "Down"),
        Binding("k", "move(-1)", "Up"),
        Binding("g", "top", "Top"),
        Binding("G", "edge(False)", "Bottom"),
        Binding("r", "refresh", "Refresh"),
    ]

    def __init__(self, scanner: Scanner | None = None, updater=worklog.update) -> None:
        super().__init__()
        self.scanner = scanner or Scanner(os.getcwd(), os.environ.get("REX_BLOCK", ""))
        self.updater = updater
        self.agents: list[Agent] = []
        self.current = ""  # 詳細に出しているペイン
        self.opening = True  # まだエージェントを 1 つも見つけていない
        self.maps: dict[str, Map | None] = {}  # 会話 ID → 進捗
        self.mapping: set[str] = set()  # 進捗を作っている会話
        self.errors: dict[str, tuple[str, str]] = {}  # 会話 ID → (失敗したときの会話の印, 理由)
        self.slots = asyncio.Semaphore(MAP_WORKERS)
        self.opened: set[tuple] = set()  # 開いている行 (Row.key)
        self.drawn: dict[str, object] = {}  # 描いた内容。同じなら描き直さない
        self.g_at: float | None = None  # 1 つ目の g を押した時刻
        self._list_lock = asyncio.Lock()
        self._detail_lock = asyncio.Lock()

    def compose(self) -> ComposeResult:
        yield Static(f"進捗ボード · {clean(self.scanner.name)}", id="title", markup=False)
        yield Static("読み込み中…", id="message", markup=False)
        yield AgentList(id="list")
        yield BackBar("← 一覧 (esc)", id="back", markup=False)
        with Detail(id="detail"):
            yield Static(id="head", markup=False)
            yield Static(id="ask", markup=False)
            yield Static(id="goal", markup=False)
            yield Block(id="steps")
            yield Static(id="notes", markup=False)
            yield Static(id="map-note", markup=False)
            yield Static(id="subs", markup=False)
            yield Block(id="turns")
        yield Static(LIST_KEYS, id="keys", markup=False)

    def on_mount(self) -> None:
        self.query_one("#list", ListView).focus()
        worklog.prune()
        self.run_worker(self.poll(), group="poll")

    # -- 読み込み -----------------------------------------------------------

    async def poll(self) -> None:
        while True:
            await self.load()
            await asyncio.sleep(INTERVAL)

    async def action_refresh(self) -> None:
        """一覧では一覧を, 詳細では進捗を更新する。"""
        if self.current:
            await self.remap()
            return
        self.run_worker(self.load(), group="load", exclusive=True)

    async def load(self) -> None:
        async with self._list_lock:
            error = ""
            try:
                self.agents = await asyncio.to_thread(self.scanner.scan)
            except RexError as e:
                self.agents, error = [], f"Rex に接続できません: {e}"
            except Exception as e:  # traceback で画面を壊さない
                self.agents, error = [], clean(f"読み込みに失敗しました: {e!r}")
            self.refresh_maps()
            await self.show_list(error or "このプロジェクトで動いているエージェントはありません。")
            if self.opening and self.agents:
                # 選ぶものがなければ一覧を飛ばす。開いた直後だけで, あとから画面は切り替えない
                self.opening = False
                if len(self.agents) == 1 and not self.current:
                    await self.open_detail(self.agents[0].block_id)
                    return
            await self.show_detail()

    async def show_list(self, empty: str) -> None:
        message = self.query_one("#message", Static)
        message.update(Text(empty))
        message.display = not self.agents and not self.current
        rows = [
            (a.block_id, a.here, agent_row(a, self.scanner.root, self.map_of(a)))
            for a in self.agents
        ]
        if self.drawn.get("list") == rows:
            return
        view = self.query_one("#list", ListView)
        shape = [(block_id, here) for block_id, here, _ in rows]
        if self.drawn.get("shape") == shape:
            # 並びが同じなら中身だけ替えて, 選択とスクロールを保つ
            for item, (_, _, text) in zip(view.query(AgentRow), rows, strict=True):
                item.query_one(Static).update(text)
        else:
            selected = self.selected_block()
            items: list[ListItem] = []
            group = None
            for agent, (_, here, text) in zip(self.agents, rows, strict=True):
                if here != group:
                    items.append(GroupRow("この window" if here else "ほかの window"))
                    group = here
                items.append(AgentRow(agent, text))
            await view.clear()
            await view.extend(items)
            choices = [i for i, item in enumerate(items) if isinstance(item, AgentRow)]
            view.index = next(
                (i for i in choices if items[i].block_id == selected),
                choices[0] if choices else None,
            )
        self.drawn.update(list=rows, shape=shape)

    def selected_block(self) -> str:
        row = self.query_one("#list", ListView).highlighted_child
        return row.block_id if isinstance(row, AgentRow) else ""

    def target(self) -> Agent | None:
        """操作の対象。詳細を開いていればそれ, なければ一覧で選択中のもの。"""
        block_id = self.current or self.selected_block()
        return next((a for a in self.agents if a.block_id == block_id), None)

    # -- 詳細 ---------------------------------------------------------------

    async def on_list_view_selected(self, event: ListView.Selected) -> None:
        if isinstance(event.item, AgentRow):
            await self.open_detail(event.item.block_id)

    async def open_detail(self, block_id: str) -> None:
        self.current = block_id
        self.drawn.pop("detail", None)
        self.toggle_detail(True)
        self.query_one("#detail", VerticalScroll).scroll_home(animate=False)
        await self.show_detail()

    def toggle_detail(self, shown: bool) -> None:
        self.query_one("#list").display = not shown
        self.query_one("#message").display = not shown and not self.agents
        self.query_one("#back").display = shown
        self.query_one("#keys", Static).update(DETAIL_KEYS if shown else LIST_KEYS)
        detail = self.query_one("#detail", VerticalScroll)
        detail.display = shown
        (detail if shown else self.query_one("#list", ListView)).focus()

    async def show_detail(self) -> None:
        async with self._detail_lock:  # 自動更新とキー操作が重なっても, 行を二重に足さない
            await self._show_detail()

    async def _show_detail(self) -> None:
        if not self.current:
            return
        agent = self.target()
        if not agent:
            self.action_close_detail()
            self.notify("ペインが閉じられたか, エージェントが終了しました。", markup=False)
            return
        board = self.map_of(agent)
        parts = {
            "#head": head_text(agent, self.scanner.root, board),
            "#ask": ask_text(agent, board),
            "#goal": goal_text(board),
            "#notes": notes_text(board),
            "#map-note": self.map_note(agent, board),
            "#subs": subs_text(agent.talk.subs) if agent.talk.subs else Text(),
        }
        await self.show_blocks(agent, board)
        if self.drawn.get("detail") == parts:
            return
        self.drawn["detail"] = parts
        for selector, text in parts.items():
            part = self.query_one(selector, Static)
            part.update(text)
            part.display = bool(text)

    async def show_blocks(self, agent: Agent, board: Map | None) -> None:
        steps = [
            Row((agent.session_id, "steps", s.id), replace(s), partial(step_text, s), bool(s.result))
            for s in (board.steps if board else [])
        ]
        count = step_count(board) if board else ""
        await self.query_one("#steps", Block).show(f"ステップ{f'  {count}' if count else ''}", steps)
        turns = [
            Row((agent.session_id, "turns", n), (t.at, t.text, t.reply), partial(turn_text, n, t))
            for n, t in enumerate(agent.talk.turns, 1)
        ]
        title = f"指示の履歴 (新しい順, 全 {len(turns)} 件)"
        await self.query_one("#turns", Block).show(title, turns[::-1])

    def toggle(self, keys: set[tuple]) -> None:
        self.opened ^= keys
        for block in self.query(Block):
            block.draw()

    def map_note(self, agent: Agent, board: Map | None) -> Text:
        if agent.session_id in self.mapping:
            return Text("進捗を更新しています…", "yellow")
        if failed := self.errors.get(agent.session_id):
            return Text(f"進捗を更新できませんでした: {failed[1]} · r でやり直し", "red")
        if not board:
            return Text("進捗はまだありません · r で作成", "dim") if agent.talk.turns else Text()
        stale = board.mark != worklog.mark_of(agent.talk)
        return Text(
            f"会話からの推定 · {clock(board.at)} 時点{' · その後に動きあり' if stale else ''}"
            f" · {board.model} · {tokens_text(board.tokens)}",
            "dim",
        )

    # -- 進捗 -------------------------------------------------------------

    def map_of(self, agent: Agent) -> Map | None:
        if not agent.session_id:
            return None
        if agent.session_id not in self.maps:
            self.maps[agent.session_id] = worklog.load(agent)
        return self.maps[agent.session_id]

    def refresh_maps(self) -> None:
        """応答が終わった会話の進捗を更新する。作業の始まりには, 最初の進捗だけ下書きする。"""
        for agent in self.agents:
            if not agent.session_id or not agent.talk.turns:
                continue
            board = self.map_of(agent)
            mark = worklog.mark_of(agent.talk)
            if board and (agent.state == "working" or board.mark == mark):
                continue
            if self.errors.get(agent.session_id, ("",))[0] == mark:
                continue  # 同じ内容では自動でやり直さない
            self.start_map(agent)

    def start_map(self, agent: Agent, force: bool = False) -> None:
        if agent.session_id not in self.mapping:
            self.mapping.add(agent.session_id)
            self.errors.pop(agent.session_id, None)
            self.run_worker(self.make_map(agent, force), group="map")

    async def make_map(self, agent: Agent, force: bool) -> None:
        key = agent.session_id
        mark = worklog.mark_of(agent.talk)
        try:
            async with self.slots:
                mark = worklog.mark_of(agent.talk)
                saved = worklog.load(agent)
                if not force and saved and saved.mark == mark:
                    self.maps[key] = saved  # ほかのペインのボードが先に作っていた
                else:
                    self.maps[key] = await self.updater(agent)
        except TimeoutError:
            self.errors[key] = (mark, "時間切れ")
        except (OSError, RuntimeError, ValueError) as e:
            self.errors[key] = (mark, clean(e))
        finally:
            self.mapping.discard(key)
        async with self._list_lock:
            await self.show_list("")
            await self.show_detail()

    def action_close_detail(self) -> None:
        if self.current:
            self.current = ""
            self.toggle_detail(False)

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
            # 見出しの行は選べないので飛ばす
            rows = [i for i, row in enumerate(box.children) if not row.disabled]
            if rows:
                box.index = rows[0 if top else -1]
        box.scroll_home(animate=False) if top else box.scroll_end(animate=False)

    def action_move(self, step: int) -> None:
        if self.current:
            self.query_one("#detail", VerticalScroll).scroll_relative(y=step * 2, animate=False)
            return
        view = self.query_one("#list", ListView)
        view.action_cursor_down() if step > 0 else view.action_cursor_up()

    async def remap(self) -> None:
        agent = self.target()
        if not agent:
            return
        if not agent.session_id or not agent.talk.turns:
            self.notify("会話がまだありません。", severity="warning", markup=False)
            return
        self.start_map(agent, force=True)
        await self.show_detail()


def report_app() -> None:
    """Rex のペインのアイコンを Python ではなく稼働状況の波形にする (OSC 7501 の app)。

    Rex が知らない名前だと Python のアイコンに戻るので, 同梱のアイコンがある top を名乗る。
    """
    if os.environ.get("REX_BLOCK") and sys.stdout.isatty():
        sys.stdout.write("\x1b]7501;state=idle:app=top\x1b\\")
        sys.stdout.flush()


if __name__ == "__main__":
    report_app()
    KwskBoard().run()
